"""Trading engine: runs through the market day, manages stops, entries, add-ons, exits and square-off.

The engine only manages positions it opened itself (tracked in state/positions_meta.json).
Your existing long-term holdings are reported but never sold by the bot.
"""
from __future__ import annotations

import datetime as dt
import time

from .risk import RiskManager
from .strategy import delivery_signal, intraday_signal, market_regime, trail_stop
from .util import STATE, log, load_json, now_ist, save_json


def _hm(s: str) -> dt.time:
    h, m = s.split(":")
    return dt.time(int(h), int(m))


class Engine:
    def __init__(self, cfg: dict, broker, plan: dict | None, live: bool):
        self.cfg, self.b, self.live = cfg, broker, live
        self.mode, self.r = cfg["mode"], cfg["risk"]
        cash = broker.funds()
        cap = plan["trading_capital"] if plan and "trading_capital" in plan else cash
        if cap <= 0:
            log("Trading capital from your budget plan is 0: the bot will analyse and report but not open trades.")
        self.capital = min(cap, cash) if live else cap
        self.risk = RiskManager(cfg, self.capital)
        self.meta_file = STATE / "positions_meta.json"
        self.meta: dict = load_json(self.meta_file, {})
        self.pnl_file = STATE / "pnl.json"
        self.pnl: dict = load_json(self.pnl_file, {"realized_total": 0.0, "history": []})
        self.daily: dict = {}
        self.events: list[dict] = []
        self.regime = {"regime": "unknown", "risk_scale": 0.5, "notes": []}
        self.signals: list[dict] = []

    # ------------------------------------------------------------------ helpers
    def save(self):
        save_json(self.meta_file, self.meta)

    def event(self, kind, text):
        self.events.append({"time": f"{now_ist():%H:%M}", "kind": kind, "text": text})
        log(f"[{kind}] {text}")

    def price(self, key) -> float:
        m = self.meta.get(key, {})
        if m.get("opt"):
            o = m["opt"]
            return self.b.option_quote(o["underlying"], dt.date.fromisoformat(o["expiry"]), o["right"], o["strike"])
        return self.b.ltp(key)

    def ai_ok(self, sym):
        """New buys need AI-council consensus BUY when require_consensus is on. Exits never wait for AI."""
        if not self.cfg.get("ai", {}).get("require_consensus_for_buys", True):
            return True
        from .ai_council import last_council
        c = last_council()
        if not c.get("ok") or not str(c.get("asked", "")).startswith(f"{now_ist():%Y-%m-%d}"):
            return "no council run today" if self.cfg.get("ai", {}).get("block_without_council", False) else True
        d = c.get("consensus", {}).get(sym, {}).get("decision")
        return True if d == "BUY" else (d or "no opinion")

    def recently_closed(self, sym, days=5) -> bool:
        cutoff = f"{now_ist() - dt.timedelta(days=days):%Y-%m-%d}"
        return any(h["symbol"] == sym and h["date"] >= cutoff for h in self.pnl["history"])

    def equity(self) -> float:
        """Bot equity = trading capital + realized P&L so far + open (unrealized) P&L.
        Computed from the bot's own books so it works the same in paper and live."""
        eq = self.capital + self.pnl["realized_total"]
        for k, m in self.meta.items():
            try:
                eq += (self.price(k) - m["entry"]) * m["qty"]
            except Exception:
                pass
        return eq

    def order(self, kind, sym, side, qty, reason, opening, **opt) -> dict | None:
        if qty <= 0:
            return None
        ok, why = self.risk.approve(side, opening, len(self.meta), kind)
        if not ok:
            self.event("BLOCKED", f"{side} {qty} {sym}: {why}")
            return None
        try:
            ltp = self.b.option_quote(sym, opt["expiry"], opt["right"], opt["strike"]) if opt else self.b.ltp(sym)
        except Exception as e:
            self.event("ERROR", f"quote {sym}: {e}")
            return None
        buf = self.r["limit_buffer_pct"] / 100
        px = ltp * (1 + buf) if side == "buy" else ltp * (1 - buf)
        product = "options" if opt else (self.mode["intraday_product"] if kind == "intraday" else self.mode["delivery_product"])
        res = self.b.place(sym, side, qty, px, product, **opt)
        self.risk.record(kind, sym, side, qty, round(px, 2), reason, res)
        tag = "LIVE" if self.live else "PAPER"
        if res.get("ok"):
            self.event(f"{tag} {side.upper()}", f"{qty} x {sym} @ ~{res.get('price', px):.2f} — {reason}")
            res["fill"] = res.get("price", ltp)
        else:
            self.event("REJECTED", f"{side} {qty} {sym}: {res.get('raw')}")
            return None
        return res

    # ------------------------------------------------------------------ morning
    def load_daily(self):
        wl = set(self.cfg["watchlist"]["delivery"]) | {k for k, m in self.meta.items() if m["kind"] == "delivery"}
        idx = self.cfg["watchlist"]["index_code"]
        for s in [idx, *sorted(wl)]:
            try:
                self.daily[s] = self.b.candles(s, "1day", 420)
            except Exception as e:
                log(f"daily candles {s}: {e}")
        self.regime = market_regime(self.daily.get(idx))
        nifty = self.daily.get(idx)
        self.signals = []
        for s in self.cfg["watchlist"]["delivery"]:
            sig = delivery_signal(self.daily.get(s), nifty, self.r["atr_stop_mult"])
            sig["symbol"] = s
            self.signals.append(sig)
        self.signals.sort(key=lambda x: -x.get("score", 0))
        for n in self.regime["notes"]:
            self.event("MARKET", n)

    # ------------------------------------------------------------------ delivery
    def manage_delivery(self):
        for sym, m in list(self.meta.items()):
            if m["kind"] != "delivery":
                continue
            try:
                ltp = self.b.ltp(sym)
            except Exception:
                continue
            df = self.daily.get(sym)
            if df is not None and len(df) > 20:
                new_stop = trail_stop(df, m["stop"], self.r["trail_atr_mult"])
                if new_stop > m["stop"]:
                    m["stop"] = round(new_stop, 2)
                    self.event("TRAIL", f"{sym} stop raised to {m['stop']}")
            sig = next((s for s in self.signals if s["symbol"] == sym), {})
            if ltp <= m["stop"]:
                if self.order("delivery", sym, "sell", m["qty"], f"STOP-LOSS hit ({ltp:.2f} <= {m['stop']})", False):
                    self._close(sym, ltp)
                continue
            if sig.get("action") == "exit":
                if self.order("delivery", sym, "sell", m["qty"], "trend broke: " + "; ".join(sig.get("reasons", [])[:2]), False):
                    self._close(sym, ltp)
                continue
            gain_r = (ltp - m["entry"]) / max(m["init_risk"], 1e-6)
            if gain_r >= self.r["add_on_winner_R"] and not m.get("added") and sig.get("score", 0) >= 70:
                halted, _ = self.risk.halted()
                if not halted and not self.risk.drawdown_paused(self.equity()):
                    qty = self.risk.size(ltp, m["entry"], self.b.funds(), 0.5 * self.regime["risk_scale"])
                    self.event("INVEST MORE", f"{sym} up {gain_r:.1f}R with strong trend (score {sig['score']}); adding {qty}")
                    res = self.order("delivery", sym, "buy", qty, "add to winner", True) if qty else None
                    if res:
                        m["entry"] = (m["entry"] * m["qty"] + res["fill"] * qty) / (m["qty"] + qty)
                        m["qty"] += qty
                        m["added"] = True
                        m["stop"] = max(m["stop"], round(m["entry"], 2))   # whole position now at breakeven or better
        self.save()

    def new_delivery_entries(self):
        if not self.mode["enable_delivery"]:
            return
        eq = self.equity()
        if self.risk.drawdown_paused(eq):
            self.event("PAUSED", f"Drawdown >= {self.r['max_drawdown_pct']}% from peak: no new buys")
            return
        scale = self.regime["risk_scale"] if self.r["regime_filter"] else 1.0
        for sig in self.signals:
            sym = sig["symbol"]
            if sig.get("action") != "buy" or sym in self.meta or self.recently_closed(sym):
                continue
            ai = self.ai_ok(sym)
            if ai is not True:
                self.event("AI VETO", f"{sym}: rules say BUY but AI council says {ai} — skipped")
                continue
            qty = self.risk.size(sig["ltp"], sig["stop"], self.b.funds(), scale)
            if qty == 0:
                continue
            res = self.order("delivery", sym, "buy", qty, f"score {sig['score']}: " + "; ".join(sig["reasons"][:3]), True)
            if res:
                f = res["fill"]
                stop = round(f - (sig["ltp"] - sig["stop"]), 2)
                self.meta[sym] = {"kind": "delivery", "qty": qty, "entry": f, "stop": stop, "init_risk": f - stop,
                                  "opened": f"{now_ist():%Y-%m-%d}"}
                self.save()

    # ------------------------------------------------------------------ intraday
    def intraday_tick(self, t: dt.time):
        sq = _hm(self.r["intraday_squareoff_time"])
        for sym, m in list(self.meta.items()):
            if m["kind"] != "intraday":
                continue
            try:
                ltp = self.b.ltp(sym)
            except Exception:
                continue
            long = m["qty"] > 0
            hit_stop = ltp <= m["stop"] if long else ltp >= m["stop"]
            hit_tgt = ltp >= m["target"] if long else ltp <= m["target"]
            if hit_stop or hit_tgt or t >= sq:
                why = "STOP-LOSS" if hit_stop else "TARGET" if hit_tgt else "square-off time"
                if self.order("intraday", sym, "sell" if long else "buy", abs(m["qty"]), why, False):
                    self._close(sym, ltp)
            else:   # move stop to breakeven after 1R
                r1 = abs(m["entry"] - m["init_stop"])
                if (long and ltp - m["entry"] >= r1) or (not long and m["entry"] - ltp >= r1):
                    if m["stop"] != m["entry"]:
                        m["stop"] = m["entry"]; self.event("TRAIL", f"{sym} intraday stop -> breakeven")
        if not self.mode["enable_intraday"] or not (dt.time(9, 30) <= t <= dt.time(14, 30)):
            return
        if self.risk.drawdown_paused(self.equity()):
            return
        for sym in self.cfg["watchlist"]["intraday"]:
            if sym in self.meta or self.recently_closed(sym, 0):
                continue
            try:
                df5 = self.b.candles(sym, "5minute", 5)
            except Exception:
                continue
            sig = intraday_signal(df5, self.mode["intraday_allow_short"])
            if sig["action"] not in ("buy", "short"):
                continue
            qty = self.risk.size(sig["ltp"], sig["stop"], self.b.funds(), self.regime["risk_scale"])
            side = "buy" if sig["action"] == "buy" else "sell"
            res = self.order("intraday", sym, side, qty, "; ".join(sig["reasons"]), True)
            if res:
                f = res["fill"]
                dist = abs(sig["ltp"] - sig["stop"])          # keep the same risk distance from the actual fill
                stop = round(f - dist if side == "buy" else f + dist, 2)
                tgt = round(f + 2 * dist if side == "buy" else f - 2 * dist, 2)
                self.meta[sym] = {"kind": "intraday", "qty": qty if side == "buy" else -qty, "entry": f,
                                  "stop": stop, "init_stop": stop, "target": tgt,
                                  "init_risk": dist, "opened": f"{now_ist():%Y-%m-%d %H:%M}"}
                self.save()

    # ------------------------------------------------------------------ F&O (option buying only = loss capped at premium)
    def next_expiry(self) -> dt.date:
        d = now_ist().date()
        wd = self.cfg["fno"]["expiry_weekday"]
        return d + dt.timedelta(days=(wd - d.weekday()) % 7)

    def fno_tick(self, t: dt.time):
        f = self.cfg["fno"]
        for key, m in list(self.meta.items()):
            if m["kind"] != "fno":
                continue
            try:
                p = self.price(key)
            except Exception:
                continue
            if p <= m["entry"] * (1 - f["option_stop_pct"] / 100) or p >= m["entry"] * (1 + f["option_target_pct"] / 100) \
                    or t >= dt.time(15, 0):
                o = m["opt"]
                why = "option STOP" if p < m["entry"] else "option TARGET" if p > m["entry"] * 1.3 else "time exit"
                if self.order("fno", o["underlying"], "sell", m["qty"], why, False,
                              expiry=dt.date.fromisoformat(o["expiry"]), right=o["right"], strike=o["strike"]):
                    self._close(key, p)
        if not self.mode["enable_fno"] or self.regime["regime"] == "bear" or not (dt.time(9, 45) <= t <= dt.time(13, 30)):
            return
        if self.risk.st["fno_trades"] >= f["max_fno_trades_per_day"] or any(m["kind"] == "fno" for m in self.meta.values()):
            return
        exp = self.next_expiry()
        if exp == now_ist().date():
            return   # no buying on expiry day
        try:
            sig = intraday_signal(self.b.candles(f["underlying"], "5minute", 5), allow_short=True)
        except Exception:
            return
        if sig["action"] not in ("buy", "short"):
            return
        right = "call" if sig["action"] == "buy" else "put"
        strike = round(sig["ltp"] / f["strike_step"]) * f["strike_step"]
        try:
            prem = self.b.option_quote(f["underlying"], exp, right, strike)
        except Exception as e:
            self.event("ERROR", f"option quote: {e}"); return
        lots = int(f["max_premium_per_trade"] // (prem * f["lot_size"]))
        if lots < 1:
            self.event("SKIP", f"{f['underlying']} {strike}{right[0].upper()}E premium {prem} x lot too costly for cap"); return
        qty = lots * f["lot_size"]
        res = self.order("fno", f["underlying"], "buy", qty, f"index {sig['action']} breakout; max loss = premium",
                         True, expiry=exp, right=right, strike=strike)
        if res:
            key = res.get("key") or f"{f['underlying']}{exp:%d%b}{int(strike)}{right[0].upper()}E"
            self.meta[key] = {"kind": "fno", "qty": qty, "entry": res["fill"], "stop": res["fill"] * (1 - f["option_stop_pct"] / 100),
                              "init_risk": res["fill"] * f["option_stop_pct"] / 100, "opened": f"{now_ist():%Y-%m-%d %H:%M}",
                              "opt": {"underlying": f["underlying"], "expiry": exp.isoformat(), "right": right, "strike": strike}}
            self.save()

    # ------------------------------------------------------------------ kill switch flatten
    def flatten_intraday(self, why):
        for key, m in list(self.meta.items()):
            if m["kind"] in ("intraday", "fno"):
                try:
                    p = self.price(key)
                except Exception:
                    p = m["entry"]
                if m["kind"] == "fno":
                    o = m["opt"]
                    ok = self.order("fno", o["underlying"], "sell", m["qty"], why, False,
                                    expiry=dt.date.fromisoformat(o["expiry"]), right=o["right"], strike=o["strike"])
                else:
                    ok = self.order("intraday", key, "sell" if m["qty"] > 0 else "buy", abs(m["qty"]), why, False)
                if ok:
                    self._close(key, p)

    def _close(self, key, price):
        m = self.meta.pop(key, None)
        if m:
            pnl = (price - m["entry"]) * m["qty"]
            self.pnl["realized_total"] += pnl
            self.pnl["history"].append({"date": f"{now_ist():%Y-%m-%d %H:%M}", "symbol": key, "kind": m["kind"],
                                        "qty": m["qty"], "entry": m["entry"], "exit": price, "pnl": round(pnl, 2)})
            save_json(self.pnl_file, self.pnl)
            self.event("CLOSED", f"{key} P&L ≈ ₹{pnl:,.0f}")
        self.save()

    # ------------------------------------------------------------------ main loop
    def run_day(self, poll_sec: int = 60, until: dt.time = dt.time(15, 30), once: bool = False):
        self.load_daily()
        entries_done = False
        while True:
            t = now_ist().time()
            day_pnl = self.risk.update_equity(self.equity())
            halted, why = self.risk.halted()
            if halted:
                self.flatten_intraday(f"kill switch: {why}")
            self.manage_delivery()
            if not entries_done and t >= dt.time(9, 20) and not halted:
                self.new_delivery_entries(); entries_done = True
            if not halted:
                self.intraday_tick(t)
                self.fno_tick(t)
            else:
                self.intraday_tick(dt.time(23, 59))   # exits only
            if once or t >= until:
                break
            time.sleep(poll_sec)
        self.risk.update_equity(self.equity())
        return self.summary()

    def summary(self) -> dict:
        eq = self.equity()
        pos = []
        for k, m in self.meta.items():
            try:
                p = self.price(k)
            except Exception:
                p = m["entry"]
            pos.append({**m, "symbol": k, "ltp": p, "pnl": (p - m["entry"]) * m["qty"]})
        return {"mode": "LIVE" if self.live else "PAPER", "capital": self.capital, "equity": eq,
                "day_pnl": eq - (self.risk.st["start_equity"] or eq), "peak": self.risk.st.get("peak_equity"),
                "killed": self.risk.st["killed"], "kill_reason": self.risk.st["kill_reason"],
                "regime": self.regime, "positions": pos, "events": self.events, "signals": self.signals}

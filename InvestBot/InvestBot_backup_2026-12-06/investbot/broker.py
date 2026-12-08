"""Broker layer: ICICI Direct Breeze (live) and a paper-trading simulator.

Both expose the same methods so the trading engine never needs to know which is in use.
Breeze accepts LIMIT orders only, so exits use a 'marketable limit' (LTP -/+ small buffer).
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

import pandas as pd

from .util import STATE, log, load_json, save_json

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _iso(d: dt.datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def tick_round(price: float, tick: float = 0.05) -> float:
    return round(round(price / tick) * tick, 2)


class BreezeBroker:
    name = "ICICI Breeze"

    def __init__(self, api_key: str, api_secret: str, session_token: str):
        from breeze_connect import BreezeConnect  # pip install breeze-connect
        self.api = BreezeConnect(api_key=api_key)
        self.api.generate_session(api_secret=api_secret, session_token=session_token)
        self.map_file = STATE / "breeze_codes.json"
        self.codes = load_json(self.map_file, {})

    # ---------- symbol mapping (NSE symbol -> ICICI code, e.g. RELIANCE -> RELIND)
    def code(self, sym: str) -> str:
        if sym in self.codes:
            return self.codes[sym]
        c = sym
        try:
            r = self.api.get_names(exchange_code="NSE", stock_code=sym)
            c = (r or {}).get("isec_stock_code") or sym
        except Exception as e:  # noqa
            log(f"get_names failed for {sym}: {e}")
        self.codes[sym] = c
        save_json(self.map_file, self.codes)
        return c

    @staticmethod
    def _ok(r):
        if not isinstance(r, dict) or r.get("Status") not in (200, "200") or r.get("Success") is None:
            raise RuntimeError(f"Breeze error: {r.get('Error') if isinstance(r, dict) else r}")
        return r["Success"]

    # ---------- market data
    def ltp(self, sym: str) -> float:
        r = self._ok(self.api.get_quotes(stock_code=self.code(sym), exchange_code="NSE", product_type="cash",
                                          expiry_date="", right="", strike_price=""))
        return float(r[0]["ltp"])

    def candles(self, sym: str, interval: str = "1day", days: int = 400) -> pd.DataFrame:
        end = dt.datetime.utcnow()
        start = end - dt.timedelta(days=days)
        chunk = dt.timedelta(days=900 if interval == "1day" else 10 if interval == "5minute" else 2)
        rows, t0 = [], start
        while t0 < end:
            t1 = min(t0 + chunk, end)
            try:
                rows += self._ok(self.api.get_historical_data_v2(
                    interval=interval, from_date=_iso(t0), to_date=_iso(t1),
                    stock_code=self.code(sym), exchange_code="NSE", product_type="cash"))
            except Exception as e:
                log(f"candles {sym} {t0:%Y-%m-%d}: {e}")
            t0 = t1
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        df["datetime"] = pd.to_datetime(df["datetime"])
        df = df.drop_duplicates("datetime").set_index("datetime").sort_index()
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df[["open", "high", "low", "close", "volume"]].dropna()

    def option_quote(self, underlying, expiry: dt.date, right, strike) -> float:
        r = self._ok(self.api.get_quotes(stock_code=underlying, exchange_code="NFO", product_type="options",
                                          expiry_date=f"{expiry:%Y-%m-%d}T06:00:00.000Z", right=right,
                                          strike_price=str(int(strike))))
        return float(r[0]["ltp"])

    # ---------- account
    def funds(self) -> float:
        r = self._ok(self.api.get_funds())
        for k in ("unallocated_balance", "allocated_equity", "total_bank_balance"):
            if r.get(k) not in (None, ""):
                return float(r[k])
        return 0.0

    def holdings(self) -> dict:
        today = dt.datetime.utcnow()
        try:
            r = self._ok(self.api.get_portfolio_holdings(exchange_code="NSE", from_date=_iso(today - dt.timedelta(days=3650)),
                                                         to_date=_iso(today), stock_code="", portfolio_type=""))
        except Exception as e:
            log(f"holdings: {e}")
            return {}
        inv = {v: k for k, v in self.codes.items()}
        out = {}
        for h in r or []:
            q = int(float(h.get("quantity", 0) or 0))
            if q:
                sym = inv.get(h["stock_code"], h["stock_code"])
                out[sym] = {"qty": q, "avg": float(h.get("average_price", 0) or 0), "product": "cash"}
        return out

    def positions(self) -> dict:
        try:
            r = self._ok(self.api.get_portfolio_positions())
        except Exception as e:
            log(f"positions: {e}")
            return {}
        inv = {v: k for k, v in self.codes.items()}
        out = {}
        for p in r or []:
            q = int(float(p.get("quantity", 0) or 0))
            if q and p.get("segment", "equity") == "equity":
                sym = inv.get(p["stock_code"], p["stock_code"])
                sign = -1 if str(p.get("action", "buy")).lower() == "sell" else 1
                out[sym] = {"qty": sign * q, "avg": float(p.get("average_price", 0) or 0),
                            "product": p.get("product_type", "margin")}
        return out

    # ---------- orders
    def place(self, sym, side, qty, price, product="cash", **opt) -> dict:
        args = dict(stock_code=self.code(sym) if not opt else sym, exchange_code=opt.get("exchange", "NSE"),
                    product=product, action=side, order_type="limit", stoploss="", quantity=str(int(qty)),
                    price=str(tick_round(price)), validity="day", user_remark="InvestBot")
        if opt:
            args.update(expiry_date=f"{opt['expiry']:%Y-%m-%d}T06:00:00.000Z", right=opt["right"],
                        strike_price=str(int(opt["strike"])))
        r = self.api.place_order(**args)
        ok = isinstance(r, dict) and r.get("Status") in (200, "200")
        return {"ok": ok, "raw": r, "price": tick_round(price), "qty": int(qty)}


class PaperBroker:
    """Simulated account. Uses a real data source for prices; fills marketable limits at LTP."""
    name = "Paper (simulated)"

    def __init__(self, data_source, starting_cash: float):
        self.data = data_source
        self.file = STATE / "paper_account.json"
        self.acct = load_json(self.file, {"cash": starting_cash, "pos": {}, "realized": 0.0})

    def ltp(self, sym):
        return self.data.ltp(sym)

    def candles(self, sym, interval="1day", days=400):
        return self.data.candles(sym, interval, days)

    def option_quote(self, *a):
        return self.data.option_quote(*a)

    def funds(self):
        return self.acct["cash"]

    def holdings(self):
        return {k: v for k, v in self.acct["pos"].items() if v["product"] == "cash"}

    def positions(self):
        return {k: v for k, v in self.acct["pos"].items() if v["product"] != "cash"}

    def place(self, sym, side, qty, price, product="cash", **opt):
        key = sym if not opt else f"{sym}{opt['expiry']:%d%b}{int(opt['strike'])}{opt['right'][0].upper()}E"
        try:
            ltp = self.option_quote(sym, opt["expiry"], opt["right"], opt["strike"]) if opt else self.ltp(sym)
        except Exception as e:
            return {"ok": False, "raw": str(e)}
        marketable = (side == "buy" and price >= ltp) or (side == "sell" and price <= ltp)
        if not marketable:
            return {"ok": False, "raw": f"limit {price} not marketable vs LTP {ltp}"}
        fill = ltp
        p = self.acct["pos"].get(key, {"qty": 0, "avg": 0.0, "product": product})
        signed = qty if side == "buy" else -qty
        if side == "buy" and fill * qty > self.acct["cash"] + 1e-6 and p["qty"] >= 0:
            return {"ok": False, "raw": "insufficient paper cash"}
        new_q = p["qty"] + signed
        if p["qty"] == 0 or (p["qty"] > 0) == (signed > 0):          # opening / adding
            p["avg"] = (p["avg"] * abs(p["qty"]) + fill * qty) / abs(new_q)
        else:                                                          # reducing / closing
            closed = min(qty, abs(p["qty"]))
            self.acct["realized"] += (fill - p["avg"]) * closed * (1 if p["qty"] > 0 else -1)
        self.acct["cash"] -= fill * signed
        p["qty"] = new_q
        if new_q == 0:
            self.acct["pos"].pop(key, None)
        else:
            self.acct["pos"][key] = p
        save_json(self.file, self.acct)
        return {"ok": True, "raw": "paper fill", "price": fill, "qty": int(qty), "key": key}

"""Risk manager: position sizing, daily loss kill-switch, drawdown circuit breaker, order throttle.

Every order the engine wants to send must pass through `RiskManager.approve()`.
"""
from __future__ import annotations

import csv
import math
import time

from .util import KILL_FILE, LOGS, STATE, log, load_json, now_ist, save_json


class RiskManager:
    def __init__(self, cfg: dict, capital: float):
        self.r = cfg["risk"]
        self.capital = capital
        self.file = STATE / "risk_state.json"
        today = f"{now_ist():%Y-%m-%d}"
        st = load_json(self.file, {})
        if st.get("date") != today:
            st = {"date": today, "start_equity": None, "killed": False, "kill_reason": "",
                  "intraday_trades": 0, "fno_trades": 0, "peak_equity": st.get("peak_equity")}
        self.st = st
        self._order_times: list[float] = []
        self.audit = LOGS / "orders_audit.csv"

    def save(self):
        save_json(self.file, self.st)

    # ---------- equity tracking / circuit breakers
    def update_equity(self, equity: float):
        if self.st["start_equity"] is None:
            self.st["start_equity"] = equity
        self.st["peak_equity"] = max(self.st.get("peak_equity") or equity, equity)
        day_pnl = equity - self.st["start_equity"]
        limit = self.capital * self.r["max_daily_loss_pct"] / 100
        if day_pnl <= -limit and not self.st["killed"]:
            self.kill(f"Daily loss {day_pnl:,.0f} hit limit -{limit:,.0f}")
        self.save()
        return day_pnl

    @property
    def drawdown_pct(self) -> float:
        pk = self.st.get("peak_equity")
        eq = self.st.get("last_equity") or pk
        return 0.0 if not pk else max(0.0, (pk - eq) / pk * 100)

    def drawdown_paused(self, equity: float) -> bool:
        self.st["last_equity"] = equity
        pk = self.st.get("peak_equity") or equity
        return (pk - equity) / pk * 100 >= self.r["max_drawdown_pct"]

    def kill(self, reason: str):
        self.st["killed"] = True
        self.st["kill_reason"] = reason
        log(f"KILL SWITCH: {reason}")
        self.save()

    def halted(self) -> tuple[bool, str]:
        if KILL_FILE.exists():
            return True, "STOP file present"
        if self.st["killed"]:
            return True, self.st["kill_reason"]
        return False, ""

    # ---------- sizing
    def size(self, entry: float, stop: float, cash: float, risk_scale: float = 1.0) -> int:
        """Shares such that (entry-stop)*qty <= risk budget, value <= max position, value <= cash."""
        per_share_risk = abs(entry - stop)
        if per_share_risk <= 0 or entry <= 0:
            return 0
        risk_amt = self.capital * self.r["risk_per_trade_pct"] / 100 * risk_scale
        by_risk = risk_amt / per_share_risk
        by_pos = self.capital * self.r["max_position_pct"] / 100 / entry
        by_cash = cash * 0.98 / entry
        return max(0, int(math.floor(min(by_risk, by_pos, by_cash))))

    # ---------- per-order gate
    def approve(self, side: str, opening: bool, n_open: int, kind: str = "delivery") -> tuple[bool, str]:
        halted, why = self.halted()
        if halted and opening:
            return False, f"halted: {why}"
        # exits are always allowed (even when halted) — protecting capital comes first
        now = time.time()
        self._order_times = [t for t in self._order_times if now - t < 60]
        if len(self._order_times) >= self.r["max_orders_per_minute"]:
            return False, "order throttle"
        if opening:
            if n_open >= self.r["max_open_positions"]:
                return False, "max open positions"
            if kind == "intraday" and self.st["intraday_trades"] >= self.r["intraday_max_trades"]:
                return False, "intraday trade limit"
        self._order_times.append(now)
        return True, "ok"

    def record(self, kind, sym, side, qty, price, reason, result):
        if kind == "intraday" and side == "buy":
            self.st["intraday_trades"] += 1
        if kind == "fno" and side == "buy":
            self.st["fno_trades"] += 1
        self.save()
        new = not self.audit.exists()
        with open(self.audit, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "kind", "symbol", "side", "qty", "price", "reason", "ok", "broker_response"])
            w.writerow([f"{now_ist():%Y-%m-%d %H:%M:%S}", kind, sym, side, qty, price, reason,
                        result.get("ok"), str(result.get("raw"))[:300]])

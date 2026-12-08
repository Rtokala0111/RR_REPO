"""Backtest the delivery strategy on past daily candles with the same stop/trailing/sizing rules.
Use it to see how the rules behaved historically (incl. worst drawdown) before trusting them with money.
Past results do not guarantee future results."""
from __future__ import annotations

import math

import pandas as pd

from .indicators import atr, max_drawdown
from .strategy import delivery_signal


def backtest(data: dict[str, pd.DataFrame], nifty: pd.DataFrame, capital: float, risk_pct=1.0, pos_pct=10.0,
             atr_mult=2.0, trail_mult=2.5, max_open=8, cost_pct=0.15) -> dict:
    dates = nifty.index[210:]
    cash, pos, trades, curve, last_exit = capital, {}, [], [], {}
    for d in dates:
        n_hist = nifty[nifty.index <= d].tail(260)
        for sym in list(pos):
            df = data[sym][data[sym].index <= d].tail(260)
            if df.empty or df.index[-1] != d:
                continue
            p = pos[sym]; c = df["close"].iloc[-1]; lo = df["low"].iloc[-1]
            a = atr(df).iloc[-1]
            p["stop"] = max(p["stop"], df["close"].iloc[-20:].max() - trail_mult * a)
            sig = delivery_signal(df, n_hist, atr_mult) if len(df) >= 210 else {"action": "hold"}
            exit_px = p["stop"] if lo <= p["stop"] else c if sig["action"] == "exit" else None
            if exit_px:
                exit_px = min(exit_px, df["open"].iloc[-1]) if lo <= p["stop"] else exit_px   # gap-down realism
                cash += exit_px * p["qty"] * (1 - cost_pct / 100)
                trades.append({"symbol": sym, "entry": p["entry"], "exit": exit_px, "qty": p["qty"],
                               "pnl": (exit_px - p["entry"]) * p["qty"], "opened": p["date"], "closed": d})
                del pos[sym]
                last_exit[sym] = d
        equity = cash + sum(data[s][data[s].index <= d]["close"].iloc[-1] * p["qty"] for s, p in pos.items())
        for sym, df_all in data.items():
            if sym in pos or len(pos) >= max_open or (sym in last_exit and (d - last_exit[sym]).days < 7):
                continue
            df = df_all[df_all.index <= d].tail(260)
            if len(df) < 210 or df.index[-1] != d:
                continue
            sig = delivery_signal(df, n_hist, atr_mult)
            if sig["action"] == "buy":
                risk = sig["ltp"] - sig["stop"]
                qty = int(min(equity * risk_pct / 100 / risk, equity * pos_pct / 100 / sig["ltp"], cash * .98 / sig["ltp"]))
                if qty > 0:
                    cash -= sig["ltp"] * qty * (1 + cost_pct / 100)
                    pos[sym] = {"qty": qty, "entry": sig["ltp"], "stop": sig["stop"], "date": d}
        curve.append((d, cash + sum(data[s][data[s].index <= d]["close"].iloc[-1] * p["qty"] for s, p in pos.items())))
    eq = pd.Series(dict(curve))
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-6)
    t = pd.DataFrame(trades)
    bh = nifty["close"].loc[dates]
    return {"final": float(eq.iloc[-1]), "cagr": ((eq.iloc[-1] / capital) ** (1 / yrs) - 1) * 100,
            "max_dd": max_drawdown(eq), "trades": len(t),
            "win_rate": float((t["pnl"] > 0).mean() * 100) if len(t) else 0,
            "avg_win": float(t[t.pnl > 0].pnl.mean()) if len(t) and (t.pnl > 0).any() else 0,
            "avg_loss": float(t[t.pnl <= 0].pnl.mean()) if len(t) and (t.pnl <= 0).any() else 0,
            "nifty_cagr": ((bh.iloc[-1] / bh.iloc[0]) ** (1 / yrs) - 1) * 100, "nifty_dd": max_drawdown(bh),
            "curve": eq, "trade_list": t}

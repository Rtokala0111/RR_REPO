"""Signal logic. Rule-based and transparent: every signal carries its reasons.

delivery_signal : daily candles -> trend-following swing/long-term entries and exits
intraday_signal : 5-minute candles -> opening-range breakout confirmed by VWAP & volume
market_regime   : Nifty trend + volatility -> how much risk to take today
"""
from __future__ import annotations

import pandas as pd

from .indicators import atr, ema, macd, rsi, sma, vwap


def market_regime(nifty: pd.DataFrame) -> dict:
    if nifty is None or len(nifty) < 210:
        return {"regime": "unknown", "risk_scale": 0.5, "notes": ["Not enough index history"]}
    c = nifty["close"]
    e50, s200 = ema(c, 50).iloc[-1], sma(c, 200).iloc[-1]
    vol20 = c.pct_change().rolling(20).std().iloc[-1] * (252 ** 0.5) * 100
    last = c.iloc[-1]
    notes = [f"Nifty {last:,.0f} | 50-EMA {e50:,.0f} | 200-DMA {s200:,.0f} | 20d vol {vol20:.1f}%"]
    if last > e50 > s200:
        regime, scale = "bull", 1.0
    elif last > s200:
        regime, scale = "neutral", 0.75
    else:
        regime, scale = "bear", 0.5
    if vol20 > 22:
        scale *= 0.6
        notes.append("High volatility: position sizes reduced")
    return {"regime": regime, "risk_scale": round(scale, 2), "nifty": last, "vol": vol20, "notes": notes}


def delivery_signal(df: pd.DataFrame, nifty: pd.DataFrame | None = None, atr_mult: float = 2.0) -> dict:
    if df is None or len(df) < 210:
        return {"action": "skip", "score": 0, "reasons": ["insufficient history"]}
    c, v = df["close"], df["volume"]
    e20, e50, s200 = ema(c, 20), ema(c, 50), sma(c, 200)
    r = rsi(c)
    _, _, hist = macd(c)
    a = atr(df).iloc[-1]
    last = c.iloc[-1]
    ret3m = (last / c.iloc[-63] - 1) * 100
    score, why = 0, []

    if last > e50.iloc[-1] > s200.iloc[-1]:
        score += 30; why.append("uptrend (price > 50-EMA > 200-DMA)")
    elif last > s200.iloc[-1]:
        score += 15; why.append("above 200-DMA")
    if ret3m > 0:
        score += min(20, ret3m * 2); why.append(f"3-month return {ret3m:+.1f}%")
    if 45 <= r.iloc[-1] <= 65:
        score += 15; why.append(f"RSI {r.iloc[-1]:.0f} healthy (not overbought)")
    if hist.iloc[-1] > 0 and hist.iloc[-1] > hist.iloc[-2]:
        score += 15; why.append("MACD momentum rising")
    if v.iloc[-5:].mean() > v.iloc[-50:].mean():
        score += 10; why.append("volume above average")
    if nifty is not None and len(nifty) > 63:
        rs = ret3m - (nifty["close"].iloc[-1] / nifty["close"].iloc[-63] - 1) * 100
        if rs > 0:
            score += 10; why.append(f"outperforming Nifty by {rs:.1f}%")
    extended = last > e20.iloc[-1] * 1.06
    if extended:
        why.append("price stretched >6% above 20-EMA: wait for pullback")

    exit_sig = (last < e50.iloc[-1] and hist.iloc[-1] < 0) or score < 35
    if score >= 70 and r.iloc[-1] < 70 and not extended:
        action = "buy"
    elif exit_sig:
        action = "exit"
    else:
        action = "hold"
    return {"action": action, "score": round(score), "reasons": why, "ltp": float(last), "atr": float(a),
            "stop": float(last - atr_mult * a), "rsi": float(r.iloc[-1])}


def intraday_signal(df5: pd.DataFrame, allow_short: bool = False) -> dict:
    """Opening range = first 15 minutes (3 x 5-min bars) of today."""
    if df5 is None or df5.empty:
        return {"action": "none", "reasons": ["no data"]}
    today = df5.index[-1].date()
    d = df5[df5.index.date == today]
    if len(d) < 5:
        return {"action": "none", "reasons": ["opening range forming"]}
    orh, orl = d["high"].iloc[:3].max(), d["low"].iloc[:3].min()
    vw = vwap(d).iloc[-1]
    last = d["close"].iloc[-1]
    vol_ok = d["volume"].iloc[-1] > d["volume"].iloc[:-1].mean()
    a = atr(df5.tail(60)).iloc[-1]
    if last > orh and last > vw and vol_ok:
        stop = max(orl, last - 1.5 * a)
        return {"action": "buy", "ltp": float(last), "stop": float(stop), "target": float(last + 2 * (last - stop)),
                "reasons": [f"broke opening-range high {orh:.2f}", f"above VWAP {vw:.2f}", "volume surge"]}
    if allow_short and last < orl and last < vw and vol_ok:
        stop = min(orh, last + 1.5 * a)
        return {"action": "short", "ltp": float(last), "stop": float(stop), "target": float(last - 2 * (stop - last)),
                "reasons": [f"broke opening-range low {orl:.2f}", f"below VWAP {vw:.2f}", "volume surge"]}
    return {"action": "none", "reasons": ["no breakout"], "ltp": float(last)}


def trail_stop(df: pd.DataFrame, entry_stop: float, mult: float) -> float:
    """Ratchet stop up (never down): highest close since entry minus mult x ATR."""
    a = atr(df).iloc[-1]
    hi = df["close"].iloc[-20:].max()
    return max(entry_stop, float(hi - mult * a))

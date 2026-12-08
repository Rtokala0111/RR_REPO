"""Technical indicators and performance statistics (pure pandas/numpy)."""
import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def macd(s: pd.Series, fast=12, slow=26, sig=9):
    line = ema(s, fast) - ema(s, slow)
    signal = ema(line, sig)
    return line, signal, line - signal


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def vwap(df: pd.DataFrame) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3
    vol = df["volume"].replace(0, np.nan).fillna(1)
    return (tp * vol).cumsum() / vol.cumsum()


def max_drawdown(s: pd.Series) -> float:
    """Max drawdown as a positive percent."""
    if len(s) < 2:
        return 0.0
    peak = s.cummax()
    return float(((peak - s) / peak).max() * 100)


def cagr(s: pd.Series, years: float) -> float | None:
    """CAGR % over the last `years` of a date-indexed series."""
    if s.empty:
        return None
    end = s.index[-1]
    start_date = end - pd.Timedelta(days=int(365.25 * years))
    past = s[s.index <= start_date]
    if past.empty:
        return None
    v0, v1 = past.iloc[-1], s.iloc[-1]
    if v0 <= 0:
        return None
    return float(((v1 / v0) ** (1 / years) - 1) * 100)


def sharpe_sortino(s: pd.Series, rf_pct: float = 6.5, periods: int = 252):
    r = s.pct_change().dropna()
    if len(r) < 30:
        return None, None
    ex = r - rf_pct / 100 / periods
    sd = r.std()
    dd = r[r < 0].std()
    sh = float(ex.mean() / sd * np.sqrt(periods)) if sd > 0 else None
    so = float(ex.mean() / dd * np.sqrt(periods)) if dd and dd > 0 else None
    return sh, so

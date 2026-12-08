"""Broker-free market data, so analysis works even without any broker API.

* Stock / index prices & candles : Yahoo Finance via `yfinance` (NSE symbols + ".NS", Nifty = ^NSEI)
* ISIN -> NSE symbol             : NSE's public equity list (EQUITY_L.csv), cached daily;
                                   override any mapping in state/isin_map.csv  (isin,symbol)
* Mutual fund NAV by ISIN        : AMFI NAVAll.txt (free, official)
"""
from __future__ import annotations

import csv
import io

import pandas as pd

from .util import CACHE, STATE, log, now_ist

INDEX = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN"}
NSE_LIST = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"


def _get(url):
    import requests
    r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"})
    r.raise_for_status()
    return r


class YahooData:
    """Same interface as a broker's data side: ltp(), candles(), option_quote()."""
    name = "Yahoo Finance"

    def __init__(self):
        self._cache: dict = {}

    @staticmethod
    def ticker(sym: str) -> str:
        return INDEX.get(sym, sym if sym.startswith("^") or "." in sym else f"{sym}.NS")

    def candles(self, sym: str, interval: str = "1day", days: int = 400) -> pd.DataFrame:
        import yfinance as yf
        key = (sym, interval, days)
        if key in self._cache:
            return self._cache[key]
        iv = {"1day": "1d", "5minute": "5m", "1minute": "1m", "30minute": "30m"}.get(interval, "1d")
        period = f"{min(days, 59)}d" if iv != "1d" else f"{max(1, days // 365 + 1)}y"
        df = yf.download(self.ticker(sym), period=period, interval=iv, progress=False, auto_adjust=False)
        if df is None or df.empty:
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
        if df.index.tz is not None:
            df.index = df.index.tz_convert("Asia/Kolkata").tz_localize(None)
        df = df.tail(days if iv == "1d" else 100000)
        self._cache[key] = df
        return df

    def ltp(self, sym: str) -> float:
        import yfinance as yf
        try:
            p = yf.Ticker(self.ticker(sym)).fast_info["last_price"]
            if p:
                return float(p)
        except Exception:
            pass
        df = self.candles(sym, "1day", 5)
        if df.empty:
            raise RuntimeError(f"no price for {sym}")
        return float(df["close"].iloc[-1])

    def option_quote(self, *a):
        raise RuntimeError("Option prices need a broker API (ICICI Breeze). F&O stays off in broker-free mode.")


# ------------------------------------------------------------------ ISIN mapping
def isin_to_symbol() -> dict[str, str]:
    f = CACHE / f"nse_equity_{now_ist():%Y%m}.csv"
    m: dict[str, str] = {}
    try:
        if not f.exists():
            f.write_bytes(_get(NSE_LIST).content)
        for row in csv.DictReader(io.StringIO(f.read_text(encoding="utf-8", errors="ignore"))):
            row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            if row.get("ISIN NUMBER") and row.get("SYMBOL"):
                m[row["ISIN NUMBER"]] = row["SYMBOL"]
    except Exception as e:
        log(f"NSE symbol list unavailable ({e}); add mappings in state/isin_map.csv")
    ov = STATE / "isin_map.csv"
    if ov.exists():
        for row in csv.DictReader(ov.open(encoding="utf-8")):
            if row.get("isin") and row.get("symbol"):
                m[row["isin"].strip()] = row["symbol"].strip()
    else:
        ov.write_text("isin,symbol\n", encoding="utf-8")
    return m


def amfi_by_isin() -> dict[str, dict]:
    """ISIN -> {code, name, nav} from AMFI's daily NAV file (both growth & reinvest ISIN columns)."""
    f = CACHE / f"amfi_{now_ist():%Y%m%d}.txt"
    try:
        if not f.exists():
            f.write_text(_get("https://www.amfiindia.com/spages/NAVAll.txt").text, encoding="utf-8")
    except Exception as e:
        log(f"AMFI NAV file unavailable: {e}")
        return {}
    out = {}
    for line in f.read_text(encoding="utf-8").splitlines():
        p = line.split(";")
        if len(p) >= 6 and p[0].strip().isdigit():
            # AMFI added "Plan" and "Option" columns in late 2026: code;isin;isin;name;plan;option;nav;date
            full, navs = (" - ".join(x.strip() for x in p[3:6]), p[6]) if len(p) >= 8 else (p[3].strip(), p[4])
            try:
                nav = float(navs)
            except ValueError:
                continue
            for isin in (p[1].strip(), p[2].strip()):
                if isin.startswith("INF"):
                    out[isin] = {"code": int(p[0]), "name": full, "nav": nav}
    return out


def price_portfolio(pf: dict, data: YahooData | None = None) -> dict:
    """Adds live price, symbol and current value to each holding."""
    data = data or YahooData()
    syms, funds = isin_to_symbol(), None
    for h in pf.get("holdings", []):
        h["live_value"], h["symbol"] = h.get("value"), None
        try:
            if h["type"] == "equity" and h["isin"] in syms:
                h["symbol"] = syms[h["isin"]]
                h["ltp"] = data.ltp(h["symbol"])
                h["live_value"] = h["ltp"] * h["qty"]
            elif h["type"] == "mf":
                funds = funds if funds is not None else amfi_by_isin()
                f = funds.get(h["isin"]) or ({"code": h.get("amfi"), "nav": None} if h.get("amfi") else None)
                if f and f.get("nav"):
                    h["amfi_code"], h["ltp"] = f["code"], f["nav"]
                    h["live_value"] = f["nav"] * h["qty"]
                    h["name"] = f.get("name") or h["name"]
        except Exception as e:
            h["price_error"] = str(e)[:120]
    pf["live_total"] = round(sum(h.get("live_value") or 0 for h in pf.get("holdings", [])), 2)
    pf["priced_at"] = f"{now_ist():%Y-%m-%d %H:%M}"
    return pf

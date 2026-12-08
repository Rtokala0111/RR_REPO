"""Net worth: one number across every asset you own, minus what you owe.

Sources, in order of trust:
  1. Synced demat / mutual-fund statements (state/portfolio.json, priced live)
  2. Your insurance portfolio from Policy Tracker (its local digest file, read-only)
  3. Assets you enter yourself on the Net Worth tab (state/assets.json):
     bank balances, FDs, NPS/EPF/PPF, gold & SGB, bonds, real estate, AIF/PMS, crypto, UAE holdings, loans
     Anything with a market ticker (crypto, UAE stocks, gold ETF, REITs) is re-priced live every day.

A snapshot is saved each day to state/networth_history.json so the dashboard can chart the trend.
"""
from __future__ import annotations

import json
from pathlib import Path

from .util import STATE, load_json, log, now_ist, save_json

ASSETS_FILE = STATE / "assets.json"
HISTORY_FILE = STATE / "networth_history.json"
POLICY_DIGEST_CANDIDATES = [
    Path.home() / "Documents" / "Insurance - RR" / "PolicyTracker Data" / "data_users_local_digest.json",
    Path.home() / "Documents" / "PolicyTracker Data" / "data_users_local_digest.json",
]

# class -> (label, bucket used for allocation advice)
CLASSES = {
    "bank": ("Bank balance", "cash"), "fd": ("Fixed deposit", "debt"), "nps": ("NPS", "retirement"),
    "epf": ("EPF / PPF", "retirement"), "gold": ("Gold / SGB / gold ETF", "gold"), "bond": ("Bonds (G-sec, corporate, RBI)", "debt"),
    "reit": ("REIT / InvIT", "real_estate"), "real_estate": ("Real estate (property)", "real_estate"),
    "aif": ("AIF / PMS", "alternatives"), "crypto": ("Crypto", "alternatives"), "uae": ("UAE stocks / funds", "equity"),
    "equity_other": ("Other equity (US stocks etc.)", "equity"), "other": ("Other asset", "other"),
    "loan": ("Loan / liability (enter as positive)", "liability"),
}

# Accounts seen in your Gmail on 2026-12-06. Balances are not in the emails (bank PDFs are password-locked),
# so each starts at 0: type the balance once on the Net Worth tab and update it when you like.
SEED = [
    *[{"cls": "bank", "name": f"{b} savings", "value": 0} for b in
      ("HDFC Bank", "ICICI Bank", "SBI", "Kotak A/c X1705", "Kotak A/c X2015", "IDFC First", "IndusInd", "RBL", "PNB")],
    {"cls": "fd", "name": "HDFC Bank fixed deposits (Nizamabad)", "value": 0},
    {"cls": "nps", "name": "NPS (Protean)", "value": 0},
    {"cls": "gold", "name": "Gold / Sovereign Gold Bonds", "value": 0},
    {"cls": "real_estate", "name": "Property (home / plots)", "value": 0},
]


def load_assets() -> list[dict]:
    a = load_json(ASSETS_FILE, None)
    if a is None:
        a = [dict(x, id=i + 1, updated="") for i, x in enumerate(SEED)]
        save_json(ASSETS_FILE, a)
    return a


def save_asset(item: dict) -> list[dict]:
    assets = load_assets()
    item = {k: item.get(k) for k in ("id", "cls", "name", "value", "ticker", "qty", "note", "currency")}
    item["cls"] = item["cls"] if item["cls"] in CLASSES else "other"
    item["value"] = float(item.get("value") or 0)
    item["qty"] = float(item["qty"]) if item.get("qty") not in (None, "") else None
    item["updated"] = f"{now_ist():%Y-%m-%d}"
    if item.get("id"):
        assets = [dict(a, **item) if a["id"] == int(item["id"]) else a for a in assets]
    else:
        item["id"] = max([a["id"] for a in assets] or [0]) + 1
        assets.append(item)
    save_json(ASSETS_FILE, assets)
    return assets


def delete_asset(aid: int) -> list[dict]:
    assets = [a for a in load_assets() if a["id"] != int(aid)]
    save_json(ASSETS_FILE, assets)
    return assets


def _fx(cur: str) -> float:
    """Rupees per 1 unit of currency (AED, USD...). Falls back to fixed rates if offline."""
    cur = (cur or "INR").upper()
    if cur == "INR":
        return 1.0
    fallback = {"AED": 23.0, "USD": 84.5}
    try:
        import yfinance as yf
        px = yf.Ticker(f"{cur}INR=X").history(period="5d")["Close"].dropna()
        return float(px.iloc[-1]) if len(px) else fallback.get(cur, 1.0)
    except Exception:
        return fallback.get(cur, 1.0)


def _live_price(ticker: str) -> float | None:
    try:
        import yfinance as yf
        px = yf.Ticker(ticker).history(period="5d")["Close"].dropna()
        return float(px.iloc[-1]) if len(px) else None
    except Exception:
        return None


def insurance_from_policy_tracker() -> dict:
    for p in POLICY_DIGEST_CANDIDATES:
        d = load_json(p, None)
        if d:
            due = sorted(d.get("due") or [], key=lambda x: x.get("date", ""))
            return {"value": float(d.get("ins") or 0), "at": d.get("at", ""), "due": due[:15], "file": str(p)}
    return {"value": 0, "due": [], "at": "", "file": ""}


def compute(reprice: bool = True) -> dict:
    pf = load_json(STATE / "portfolio.json", {})
    def _sum(*types):
        return sum((h.get("live_value") or h.get("value") or 0) for h in pf.get("holdings", []) if (h.get("type") or "equity") in types)
    eq, mf, bonds, sgb = _sum("equity"), _sum("mf"), _sum("bond"), _sum("sgb")
    assets = load_assets()
    fx_cache, changed = {}, False
    for a in assets:
        cur = (a.get("currency") or "INR").upper()
        if reprice and a.get("ticker") and a.get("qty"):
            px = _live_price(a["ticker"])
            if px:
                fx_cache.setdefault(cur, _fx(cur))
                a["value"] = round(px * a["qty"] * fx_cache[cur], 2)
                a["live"] = f"{px:,.2f} {cur} @ {now_ist():%d %b %H:%M}"
                changed = True
    if changed:
        save_json(ASSETS_FILE, assets)
    ins = insurance_from_policy_tracker()
    by_class: dict[str, float] = {"equity (demat)": eq, "mutual funds": mf, "bonds / NCDs (demat)": bonds,
                                  "sovereign gold bonds (demat)": sgb, "insurance (surrender/fund value)": ins["value"]}
    bucket: dict[str, float] = {"equity": eq + mf, "debt": bonds, "gold": sgb, "insurance": ins["value"]}
    liabilities = 0.0
    for a in assets:
        label, b = CLASSES.get(a["cls"], CLASSES["other"])
        v = float(a.get("value") or 0)
        if a["cls"] == "loan":
            liabilities += v
            continue
        by_class[label] = by_class.get(label, 0) + v
        bucket[b] = bucket.get(b, 0) + v
    gross = sum(by_class.values())
    out = {"at": f"{now_ist():%Y-%m-%d %H:%M}", "gross": round(gross), "liabilities": round(liabilities),
           "net": round(gross - liabilities), "by_class": {k: round(v) for k, v in by_class.items() if v},
           "by_bucket": {k: round(v) for k, v in bucket.items() if v}, "insurance": ins, "assets": assets,
           "missing": [a["name"] for a in assets if not a.get("value") and a["cls"] != "loan"]}
    hist = load_json(HISTORY_FILE, [])
    today = f"{now_ist():%Y-%m-%d}"
    hist = [h for h in hist if h["date"] != today] + [{"date": today, "net": out["net"], "gross": out["gross"]}]
    save_json(HISTORY_FILE, hist[-800:])
    out["history"] = hist[-365:]
    save_json(STATE / "networth.json", {k: v for k, v in out.items() if k not in ("assets", "history")})
    log(f"Net worth {out['net']:,.0f} (gross {out['gross']:,.0f}, liabilities {out['liabilities']:,.0f})")
    return out

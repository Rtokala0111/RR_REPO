"""Mutual fund survey, ranking, switch and top-up advice.

Data (free, no login): AMFI daily NAV file for the full scheme universe, mfapi.in for NAV history.
ICICI Breeze has no mutual-fund order API, so this module ADVISES; you place MF orders
in the ICICI Direct app (or the AMC site) yourself.
"""
from __future__ import annotations

import csv
import datetime as dt
import re

import pandas as pd

from .indicators import cagr, max_drawdown, sharpe_sortino
from .util import CACHE, STATE, log, load_json, now_ist, save_json

AMFI_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
MFAPI = "https://api.mfapi.in/mf/{}"
EQUITY_HINTS = ("equity", "elss", "index", "cap", "hybrid", "balanced", "flexi", "focused", "value", "sectoral")


def _get(url, timeout=30):
    import requests
    r = requests.get(url, timeout=timeout, headers={"User-Agent": "InvestBot/1.0"})
    r.raise_for_status()
    return r


def load_universe(categories: list[str], per_cat: int) -> dict[str, list[dict]]:
    cache = CACHE / f"amfi_{now_ist():%Y%m%d}.txt"
    if not cache.exists():
        cache.write_text(_get(AMFI_URL).text, encoding="utf-8")
    return parse_amfi(cache.read_text(encoding="utf-8"), categories, per_cat)


def parse_amfi(text: str, categories: list[str], per_cat: int) -> dict[str, list[dict]]:
    out = {c: [] for c in categories}
    cur = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r".*Schemes\s*\((.+)\)", line)
        if m:
            label = m.group(1)
            cur = next((c for c in categories if c.lower() in label.lower()), None)
            continue
        if cur and ";" in line:
            p = line.split(";")
            if len(p) < 6 or not p[0].isdigit():
                continue
            # AMFI added "Plan" and "Option" columns in late 2026: code;isin;isin;name;plan;option;nav;date
            full, navs = (" - ".join(x.strip() for x in p[3:6]), p[6]) if len(p) >= 8 else (p[3].strip(), p[4])
            name = full.lower()
            if "direct" in name and "growth" in name and not any(x in name for x in ("idcw", "dividend", "bonus", "segregated")):
                try:
                    nav = float(navs)
                except ValueError:
                    continue
                out[cur].append({"code": int(p[0]), "name": full, "nav": nav, "category": cur})
    for c in out:   # older scheme codes ~ older, more established funds
        out[c] = sorted(out[c], key=lambda x: x["code"])[:per_cat]
    return out


def nav_history(code: int) -> pd.Series:
    f = CACHE / f"nav_{code}_{now_ist():%Y%m%d}.json"
    data = load_json(f, None)
    if data is None:
        data = _get(MFAPI.format(code)).json()
        save_json(f, data)
    rows = data.get("data", [])
    s = pd.Series({pd.to_datetime(r["date"], format="%d-%m-%Y"): float(r["nav"]) for r in rows if r.get("nav")})
    return s.sort_index()


def fund_metrics(s: pd.Series, rf: float) -> dict:
    if len(s) < 250:
        return {}
    sh, so = sharpe_sortino(s.tail(756), rf)
    roll = (s / s.shift(250) - 1).dropna().tail(750) * 100     # rolling 1y returns (last ~3y)
    hi52 = s.tail(250).max()
    return {"nav": float(s.iloc[-1]), "r1": cagr(s, 1), "r3": cagr(s, 3), "r5": cagr(s, 5),
            "sharpe": sh, "sortino": so, "mdd3": max_drawdown(s.tail(756)),
            "roll_med": float(roll.median()) if len(roll) else None,
            "roll_min": float(roll.min()) if len(roll) else None,
            "from_high": float((s.iloc[-1] / hi52 - 1) * 100), "years": (s.index[-1] - s.index[0]).days / 365}


def rank_category(funds: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(funds)
    if df.empty:
        return df
    w = {"r3": .30, "r5": .15, "r1": .10, "roll_med": .15, "sharpe": .15, "mdd3": .10, "roll_min": .05}
    score = pd.Series(0.0, index=df.index)
    for col, wt in w.items():
        if col not in df or df[col].isna().all():
            continue
        pct = df[col].rank(pct=True, ascending=(col != "mdd3"))
        score += pct.fillna(0.3) * wt
    df["score"] = (score * 100).round(1)
    return df.sort_values("score", ascending=False).reset_index(drop=True)


def survey(cfg: dict, fetch=nav_history) -> dict[str, pd.DataFrame]:
    m = cfg["mutual_funds"]
    uni = load_universe(m["categories"], m["max_funds_per_category"])
    ranked = {}
    for cat, funds in uni.items():
        rows = []
        for f in funds:
            try:
                met = fund_metrics(fetch(f["code"]), m["risk_free_rate"])
            except Exception as e:
                log(f"NAV {f['code']}: {e}")
                continue
            if met and met.get("years", 0) >= 1:
                rows.append({**f, **met})
        ranked[cat] = rank_category(rows)
        log(f"MF survey: {cat} ranked {len(rows)} funds")
    save_json(STATE / "mf_survey.json", {k: v.head(10).to_dict("records") for k, v in ranked.items()})
    return ranked


# ---------------- holdings review ----------------
def read_holdings() -> list[dict]:
    f = STATE / "mf_holdings.csv"
    if not f.exists():
        f.write_text("scheme_code,units,avg_nav,purchase_date,monthly_sip\n", encoding="utf-8")
        return []
    with open(f, encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh) if r.get("scheme_code")]


def review_holdings(cfg: dict, ranked: dict[str, pd.DataFrame], fetch=nav_history, holdings: list[dict] | None = None) -> list[dict]:
    m = cfg["mutual_funds"]
    out = []
    for h in (holdings if holdings is not None else read_holdings()):
        code = int(h["scheme_code"]); units = float(h["units"]); avg = float(h["avg_nav"])
        bought = dt.date.fromisoformat(h.get("purchase_date") or "2000-01-01")
        date_unknown = not h.get("purchase_date")
        cat, rank_row, peers = None, None, None
        for c, df in ranked.items():
            if not df.empty and code in set(df["code"]):
                cat, peers = c, df
                rank_row = df[df["code"] == code].iloc[0]
        try:
            s = fetch(code)
            met = fund_metrics(s, m["risk_free_rate"])
        except Exception as e:
            out.append({"code": code, "advice": "DATA ERROR", "why": [str(e)]}); continue
        nav = met.get("nav", avg)
        value, gain = units * nav, units * (nav - avg)
        held_days = (now_ist().date() - bought).days
        is_equity = cat is None or any(x in (cat or "").lower() for x in EQUITY_HINTS)
        load = m["default_exit_load_pct"] if held_days < m["default_exit_load_days"] else 0.0
        if is_equity:
            tax = max(0, gain - m["equity_ltcg_exemption"]) * m["equity_ltcg_rate"] / 100 if held_days >= 365 \
                else max(0, gain) * m["equity_stcg_rate"] / 100
        else:
            tax = max(0, gain) * 0.30   # debt: taxed at slab; 30% assumed worst case
        cost = tax + value * load / 100
        why, advice, target = [], "HOLD", None
        if peers is not None and rank_row is not None:
            pos = int(peers.index[peers["code"] == code][0]) + 1
            best = peers.iloc[0]
            why.append(f"Rank {pos}/{len(peers)} in {cat} (score {rank_row['score']})")
            gap = (best.get("r3") or 0) - (met.get("r3") or 0)
            bottom_half = pos > len(peers) / 2
            if bottom_half and gap > m["switch_underperf_pct"] and best["code"] != code:
                yearly_edge = value * gap / 100
                if cost < yearly_edge:
                    advice, target = "SWITCH", best
                    why.append(f"Best peer {best['name']} beats it by {gap:.1f}%/yr over 3y "
                               f"(~₹{yearly_edge:,.0f}/yr) vs switch cost ~₹{cost:,.0f}")
                else:
                    advice = "REVIEW"
                    why.append(f"Underperforms by {gap:.1f}%/yr but switch cost ₹{cost:,.0f} is high now"
                               + (f"; exit load ends in {m['default_exit_load_days']-held_days} days" if load else ""))
            elif bottom_half:
                advice = "WATCH"; why.append("Bottom half of category; not yet a big enough gap to switch")
            if pos <= max(3, len(peers) // 4) and met.get("from_high", 0) <= -m["dip_alert_pct"]:
                advice = "INVEST MORE"
                why.append(f"Quality fund {met['from_high']:.1f}% below 52-week high: good top-up opportunity")
        else:
            why.append("Category not in survey list — add it to config to get ranking")
        if date_unknown:
            why.append("purchase date/cost unknown — tax estimate assumes long-term holding")
        out.append({"code": code, "name": (rank_row["name"] if rank_row is not None else h.get("name") or str(code)), "category": cat,
                    "units": units, "nav": nav, "value": value, "gain": gain, "held_days": held_days,
                    "switch_cost": cost, "advice": advice, "why": why,
                    "target": (dict(target) if target is not None else None)})
    return out

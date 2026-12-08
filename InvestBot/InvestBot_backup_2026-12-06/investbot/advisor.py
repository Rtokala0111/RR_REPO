"""One place that runs the whole daily routine. Used by the dashboard and by `python main.py daily`.

  sync    -> read statements from Gmail, rebuild your portfolio
  analyse -> live prices, rule-based signals on everything you hold + the watchlist, MF ranking, news
  council -> ask Claude / ChatGPT / Gemini, combine by vote
  report  -> HTML report, emailed
"""
from __future__ import annotations

import os

from .ai_council import convene, last_council
from .market import YahooData, price_portfolio
from .portfolio import load_portfolio, sync_portfolio
from .strategy import delivery_signal, market_regime
from .util import STATE, load_env, load_json, log, now_ist, save_json


def get_data(cfg):
    """Breeze data if an ICICI session exists today, else Yahoo Finance (no login needed)."""
    load_env()
    sess = load_json(STATE / "session.json", {})
    key = os.environ.get("BREEZE_API_KEY", "")
    if key and not key.startswith("your") and sess.get("date") == f"{now_ist():%Y-%m-%d}":
        try:
            from .broker import BreezeBroker
            return BreezeBroker(os.environ["BREEZE_API_KEY"], os.environ["BREEZE_API_SECRET"], sess["token"])
        except Exception as e:
            log(f"Breeze unavailable ({e}); using Yahoo Finance")
    return YahooData()


def analyse(cfg, data=None, progress=lambda m: None) -> dict:
    data = data or get_data(cfg)
    progress("Pricing your portfolio")
    pf = price_portfolio(load_portfolio(), data)
    save_json(STATE / "portfolio.json", pf)
    progress("Reading market trend")
    idx = cfg["watchlist"]["index_code"]
    try:
        nifty = data.candles(idx, "1day", 420)
    except Exception:
        nifty = None
    regime = market_regime(nifty)
    held = [h["symbol"] for h in pf.get("holdings", []) if h.get("symbol")]
    syms = list(dict.fromkeys(held + cfg["watchlist"]["delivery"]))
    signals = {}
    for i, s in enumerate(syms):
        progress(f"Analysing {s} ({i + 1}/{len(syms)})")
        try:
            sig = delivery_signal(data.candles(s, "1day", 420), nifty, cfg["risk"]["atr_stop_mult"])
        except Exception as e:
            sig = {"action": "skip", "score": 0, "reasons": [str(e)[:80]]}
        sig["symbol"], sig["held"] = s, s in held
        signals[s] = sig
    out = {"at": f"{now_ist():%Y-%m-%d %H:%M}", "regime": regime, "signals": signals,
           "portfolio": pf, "data_source": getattr(data, "name", "?")}
    # mutual funds
    progress("Surveying mutual funds (AMFI)")
    try:
        from .mutual_funds import read_holdings, review_holdings, survey
        ranked = survey(cfg)
        mf_rows = read_holdings()
        known = {int(r["scheme_code"]) for r in mf_rows}
        for h in pf.get("holdings", []):
            if h.get("type") == "mf" and h.get("amfi_code") and int(h["amfi_code"]) not in known:
                avg = (h["cost"] / h["qty"]) if h.get("cost") else h.get("ltp") or h["rate"]
                mf_rows.append({"scheme_code": h["amfi_code"], "units": h["qty"], "avg_nav": avg,
                                "purchase_date": "", "name": h["name"]})
        out["mf_review"] = review_holdings(cfg, ranked, holdings=mf_rows)
        out["mf_top"] = {c: df.head(3)[["code", "name", "r1", "r3", "r5", "sharpe", "mdd3", "score"]].to_dict("records")
                         for c, df in ranked.items() if not df.empty}
    except Exception as e:
        out["mf_error"] = str(e)[:200]; log(f"MF: {e}")
    progress("Scanning news")
    try:
        from .news import fetch_headlines, score_sentiment
        news = fetch_headlines(cfg["news"]["feeds"])
        out["news"], out["mood"] = news, score_sentiment(news, syms)
    except Exception as e:
        out["news"], out["mood"] = [], {"label": "unknown", "score": 0}
    save_json(STATE / "analysis.json", out)
    return out


def council_context(an: dict) -> dict:
    pf = an.get("portfolio", {})
    total = pf.get("live_total") or pf.get("total_value") or 1
    plan = (load_json(STATE / "budget.json", {}) or {}).get("plan") or {}
    sig = an.get("signals", {})
    return {
        "investor": {"risk_profile": plan.get("profile"), "monthly_invest": plan.get("monthly_invest"),
                     "notes": plan.get("notes")},
        "market": {"regime": an.get("regime"), "news_mood": an.get("mood", {}).get("label"),
                   "headlines": [n["title"] for n in an.get("news", [])[:20]]},
        "holdings": [{"symbol": h.get("symbol") or h["name"], "name": h["name"], "type": h["type"], "qty": h["qty"],
                      "value": round(h.get("live_value") or h["value"]),
                      "weight_pct": round((h.get("live_value") or h["value"]) / total * 100, 1),
                      "rule_signal": (sig.get(h.get("symbol")) or {}).get("action"),
                      "rule_score": (sig.get(h.get("symbol")) or {}).get("score")}
                     for h in pf.get("holdings", [])],
        "candidates": [{"symbol": s, "rule_signal": v["action"], "score": v.get("score"), "why": v.get("reasons", [])[:3]}
                       for s, v in sig.items() if not v.get("held") and v.get("action") == "buy"],
        "mutual_funds": [{"symbol": r.get("name"), "advice": r.get("advice"), "why": r.get("why")}
                         for r in an.get("mf_review", [])],
        "rule_signals": {s: v["action"] for s, v in sig.items()},
    }


def run_council(cfg, an=None) -> dict:
    an = an or load_json(STATE / "analysis.json", {})
    ctx = council_context(an)
    res = convene(cfg, {k: v for k, v in ctx.items() if k != "rule_signals"} | {"rule_signals": ctx["rule_signals"]})
    return res


def make_report(cfg, an=None, council=None, trade=None) -> str:
    from .news import ai_commentary
    from .planner import load_plan
    from .report import build_report, save_and_email
    an = an or load_json(STATE / "analysis.json", {})
    council = council or last_council()
    summary = trade or {"mode": "ADVISORY", "capital": 0, "equity": an.get("portfolio", {}).get("live_total", 0),
                        "day_pnl": 0, "killed": False, "kill_reason": "", "regime": an.get("regime", {"regime": "unknown",
                        "risk_scale": 0, "notes": []}), "positions": [], "events": [],
                        "signals": sorted(an.get("signals", {}).values(), key=lambda s: -s.get("score", 0))}
    html = build_report(summary, None, an.get("mf_review"), load_plan(), an.get("news"), an.get("mood"),
                        None, None, portfolio=an.get("portfolio"), council=council, mf_top=an.get("mf_top"))
    return save_and_email(cfg, html)


def daily(cfg, sync=True, progress=lambda m: None) -> dict:
    res = {}
    if sync:
        progress("Reading your statements from Gmail")
        try:
            res["sync"] = sync_portfolio()
        except Exception as e:
            res["sync_error"] = str(e); log(f"sync: {e}")
    an = analyse(cfg, progress=progress)
    progress("Asking the AI council")
    res["council"] = run_council(cfg, an)
    progress("Writing report")
    res["report"] = make_report(cfg, an, res["council"])
    return res

"""Health check: tells you in plain words what works, what doesn't, and how to fix it."""
from __future__ import annotations

import importlib.util
import os

from .util import ROOT, STATE, load_env, load_json, now_ist


def _has(mod):
    return importlib.util.find_spec(mod) is not None


def _set(k):
    v = os.environ.get(k, "")
    return bool(v) and not v.startswith("your") and "xxxx" not in v


def check(cfg: dict) -> list[dict]:
    load_env()
    r = []
    add = lambda item, ok, fix="", level="must": r.append({"item": item, "ok": ok, "fix": "" if ok else fix, "level": level})
    add(".env file exists", (ROOT / ".env").exists(), "Copy .env.example to .env (START_INVESTBOT.bat does this).")
    for m, why, lvl in [("pandas", "analysis", "must"), ("requests", "internet", "must"), ("yfinance", "live prices", "must"),
                        ("pypdf", "reading statements", "must"), ("casparser", "mutual-fund CAS statements", "nice"),
                        ("breeze_connect", "ICICI live trading", "nice")]:
        add(f"Python package {m} ({why})", _has(m), "Run START_INVESTBOT.bat once (it installs packages).", lvl)
    add("Gmail connected (EMAIL_USER + EMAIL_APP_PASSWORD)", _set("EMAIL_USER") and _set("EMAIL_APP_PASSWORD"),
        "Create a Gmail App Password (myaccount.google.com > Security > App passwords) and paste it in .env.")
    add("PAN for opening statements (STATEMENT_PAN)", _set("STATEMENT_PAN"),
        "Type your PAN after STATEMENT_PAN= in .env. It stays on your PC and only opens your statement PDFs.")
    ai = [n for n, k in (("Claude", "ANTHROPIC_API_KEY"), ("ChatGPT", "OPENAI_API_KEY"), ("Gemini", "GEMINI_API_KEY")) if _set(k)]
    add(f"AI council members: {', '.join(ai) or 'none'}", len(ai) >= 2,
        "Add at least 2 of ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY in .env for real consensus.",
        "must" if not ai else "nice")
    pf = load_json(STATE / "portfolio.json", {})
    add(f"Portfolio synced ({len(pf.get('holdings', []))} holdings, {pf.get('synced', 'never')})", bool(pf.get("holdings")),
        "Click 'Sync from Gmail' on the Home tab.")
    plan = (load_json(STATE / "budget.json", {}) or {}).get("plan")
    add("Budget questionnaire done", bool(plan), "Fill the Budget tab.")
    if plan:
        add(f"Monthly surplus {plan.get('monthly_surplus', 0):,.0f}", plan.get("monthly_surplus", 0) > 0,
            "Income minus expenses minus EMIs is zero or negative, so the plan invests nothing each month. "
            "Re-check the numbers in the Budget tab.", "nice")
        add(f"Trading capital {plan.get('trading_capital', 0):,.0f}", plan.get("trading_capital", 0) > 0,
            "The bot will only advise (no paper/live trades) until trading capital is above 0. Set it in the Budget tab.", "nice")
    breeze = _set("BREEZE_API_KEY") and _set("BREEZE_API_SECRET")
    add("Live trading broker API (ICICI Breeze)", breeze,
        "Optional. Your Gmail shows HDFC Bank and Aditya Birla Money accounts, not ICICI Direct. "
        "Live auto-trading needs a broker that offers an API; until then the bot advises + paper-trades.", "nice")
    from .notify import channel
    ch = channel()
    add(f"Notifications: {ch}", ch.startswith("whatsapp"),
        "Free WhatsApp alerts: save +34 644 51 95 23, WhatsApp it 'I allow callmebot to send me messages', then put "
        "WHATSAPP_PHONE and CALLMEBOT_APIKEY in .env.", "nice")
    from .assistant import _omniai
    add("Free AI engine (OmniAI) for the Vriddhi chat adviser", bool(_omniai()),
        "Start OmniAI from its Desktop shortcut once; ArthaVriddhi finds it automatically.", "nice")
    add("Mode", True, "", "info")
    r[-1]["item"] = f"Mode: {cfg['mode']['trading_mode'].upper()} | intraday {'on' if cfg['mode']['enable_intraday'] else 'off'}" \
                    f" | F&O {'on' if cfg['mode']['enable_fno'] else 'off'}"
    return r

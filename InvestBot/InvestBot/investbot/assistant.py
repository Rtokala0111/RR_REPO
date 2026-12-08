"""Vriddhi — the chat adviser inside ArthaVriddhi.

* Talks to you about your whole portfolio (net worth, review findings, MFs, stocks, opportunities, insurance).
* Uses FREE AI first through OmniAI (your local multi-AI engine, http://127.0.0.1:8811/v1), then any paid key in .env.
* Doctor mode: reads the recent errors in logs/ and the health check, explains the cause and offers one-click
  repairs from a fixed safe list (it never edits code or touches money on its own).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .util import LOGS, ROOT, STATE, load_env, load_json, log, now_ist, save_json

CHAT_FILE = STATE / "chat.json"

SYSTEM = """You are Vriddhi, the personal wealth adviser inside the ArthaVriddhi app, for one Indian investor
(resident India, also runs a UAE FZ-LLC). You see their live data in the CONTEXT block.
Be specific to their data, use ₹ and Indian tax rules (LTCG 12.5% above ₹1.25L for equity, slab for debt,
30% crypto). Prefer low-cost, diversified, tax-efficient moves. Never promise returns. Short answers,
bullets, and end with the one next step. You are not SEBI-registered: say so only when recommending a trade.
If the user reports an app error, explain the likely cause from LOGS and suggest a repair id from REPAIRS."""

REPAIRS = {
    "install_packages": "Reinstall the Python packages the app needs",
    "reset_corrupt_state": "Back up and reset any unreadable state file",
    "clear_cache": "Clear downloaded price/NAV cache",
    "resume_trading": "Remove the emergency STOP file",
    "rerun_daily": "Run the full daily check again",
}


# ------------------------------------------------------------------ AI routing
def _omniai():
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "OmniAI" / "connection.json"
    c = load_json(p, None)
    return (c["base_url"], c["api_key"]) if c and c.get("base_url") else None


def chat_complete(messages: list[dict], max_tokens: int = 1200) -> tuple[str, str]:
    """Returns (answer, provider). Tries OmniAI (free) -> Claude -> OpenAI -> Gemini."""
    import requests
    load_env()
    errs = []
    oa = _omniai()
    if oa:
        try:
            r = requests.post(oa[0].rstrip("/") + "/chat/completions", timeout=180,
                              headers={"Authorization": f"Bearer {oa[1]}"},
                              json={"model": "auto", "messages": messages, "max_tokens": max_tokens})
            if r.status_code < 300:
                return r.json()["choices"][0]["message"]["content"], "OmniAI (free)"
            errs.append(f"OmniAI HTTP {r.status_code}")
        except Exception as e:
            errs.append(f"OmniAI not running ({type(e).__name__})")
    from .ai_council import ask_claude, ask_gemini, ask_openai
    from .util import load_config
    cfg = load_config()["ai"]
    sys_msg = "\n".join(m["content"] for m in messages if m["role"] == "system")
    convo = "\n\n".join(f"{m['role'].upper()}: {m['content']}" for m in messages if m["role"] != "system")
    for key, fn, model in (("ANTHROPIC_API_KEY", ask_claude, cfg["claude_model"]),
                           ("OPENAI_API_KEY", ask_openai, cfg["openai_model"]),
                           ("GEMINI_API_KEY", ask_gemini, cfg["gemini_model"])):
        if os.environ.get(key):
            try:
                return fn(convo, model, False, system=sys_msg), key.split("_")[0].title()
            except Exception as e:
                errs.append(f"{key.split('_')[0]}: {str(e)[:80]}")
    raise RuntimeError("No AI reachable. Start OmniAI (Desktop shortcut) or add a key in .env. " + "; ".join(errs))


# ------------------------------------------------------------------ context
def recent_errors(n: int = 12) -> list[str]:
    out = []
    for f in sorted(LOGS.glob("*.log"))[-3:]:
        txt = f.read_text(encoding="utf-8", errors="ignore").splitlines()
        out += [l for l in txt if re.search(r"fail|error|traceback|exception|not connected", l, re.I)]
    return out[-n:]


def context() -> dict:
    from .health import check
    from .util import load_config
    nw = load_json(STATE / "networth.json", {})
    rv = load_json(STATE / "review.json", {})
    an = load_json(STATE / "analysis.json", {})
    op = load_json(STATE / "opportunities.json", {})
    pf = load_json(STATE / "portfolio.json", {})
    return {
        "today": f"{now_ist():%Y-%m-%d %H:%M} IST",
        "net_worth": {k: nw.get(k) for k in ("net", "gross", "liabilities", "by_class", "by_bucket")},
        "insurance_due": ((nw.get("insurance") or {}).get("due") or [])[:8],
        "holdings": [{"name": h.get("name"), "type": h.get("type"), "value": round(h.get("live_value") or h.get("value") or 0)}
                     for h in pf.get("holdings", [])][:60],
        "review_findings": [{k: f[k] for k in ("severity", "title", "action")} for f in rv.get("findings", [])][:20],
        "accounts_seen_in_gmail": rv.get("facts"),
        "mf_advice": [{"name": r.get("name"), "advice": r.get("advice"), "why": r.get("why")} for r in an.get("mf_review") or []],
        "market": {"regime": (an.get("regime") or {}).get("regime"), "mood": (an.get("mood") or {}).get("label")},
        "opportunities": [{k: o.get(k) for k in ("class", "name", "view", "r3m", "r1y")} for o in op.get("items", [])],
        "budget": (load_json(STATE / "budget.json", {}) or {}).get("answers"),
        "app_health_problems": [h["item"] + " → " + h["fix"] for h in check(load_config()) if not h["ok"] and h["level"] != "info"],
    }


def ask(question: str, doctor: bool = False) -> dict:
    hist = load_json(CHAT_FILE, [])
    ctx = context()
    sys_prompt = SYSTEM + "\n\nCONTEXT:\n" + json.dumps(ctx, default=str)[:14000]
    if doctor or re.search(r"\b(error|fail|broken|not working|crash|fix|repair|bug)\b", question, re.I):
        sys_prompt += "\n\nLOGS (recent errors):\n" + "\n".join(recent_errors()) + \
                      "\n\nREPAIRS you may suggest (by id, user clicks to run): " + json.dumps(REPAIRS)
    msgs = [{"role": "system", "content": sys_prompt}] + \
           [{"role": m["role"], "content": m["content"]} for m in hist[-10:]] + [{"role": "user", "content": question}]
    answer, provider = chat_complete(msgs)
    suggested = [r for r in REPAIRS if r in answer]
    hist += [{"role": "user", "content": question, "at": f"{now_ist():%H:%M}"},
             {"role": "assistant", "content": answer, "at": f"{now_ist():%H:%M}", "provider": provider, "repairs": suggested}]
    save_json(CHAT_FILE, hist[-60:])
    return {"answer": answer, "provider": provider, "repairs": suggested, "history": hist[-30:]}


def diagnose() -> dict:
    """Doctor without AI: rule-based causes for the most common failures, plus suggested repairs."""
    errs = recent_errors(30)
    found = []
    joined = "\n".join(errs)
    if "Gmail not connected" in joined or "AUTHENTICATIONFAILED" in joined:
        found.append(("Gmail sync can't log in", "Put a Gmail App Password in EMAIL_APP_PASSWORD in .env (not your normal password).", None))
    if re.search(r"No module named|ImportError|ModuleNotFoundError", joined):
        found.append(("A Python package is missing", "Reinstall packages.", "install_packages"))
    if re.search(r"JSONDecodeError|Expecting value", joined):
        found.append(("A saved state file is corrupted", "Back it up and reset it.", "reset_corrupt_state"))
    if re.search(r"could not open PDF|incorrect password|PdfReadError", joined, re.I):
        found.append(("Statement PDFs can't be opened", "Check STATEMENT_PAN (uppercase PAN) and CAS_PASSWORD in .env.", None))
    if re.search(r"HTTP 429|rate limit", joined, re.I):
        found.append(("An AI or data source is rate-limiting", "Wait a few minutes; OmniAI fails over automatically.", None))
    if (ROOT / "STOP").exists():
        found.append(("Emergency STOP is on", "Trading is halted until you resume.", "resume_trading"))
    return {"errors": errs[-10:], "causes": [{"problem": a, "fix": b, "repair": c} for a, b, c in found]}


def repair(rid: str) -> dict:
    if rid not in REPAIRS:
        return {"ok": False, "msg": "Unknown repair"}
    log(f"repair requested: {rid}")
    if rid == "install_packages":
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")],
                           capture_output=True, text=True, timeout=600)
        return {"ok": r.returncode == 0, "msg": (r.stdout + r.stderr)[-600:] or "Packages installed."}
    if rid == "reset_corrupt_state":
        bad = []
        for f in STATE.glob("*.json"):
            try:
                json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                f.replace(f.with_suffix(f".corrupt-{now_ist():%Y%m%d%H%M}.bak")); bad.append(f.name)
        return {"ok": True, "msg": f"Reset: {', '.join(bad) or 'nothing was corrupted'}."}
    if rid == "clear_cache":
        from .util import CACHE
        n = 0
        for f in CACHE.glob("*"):
            if f.is_file():
                f.unlink(); n += 1
        return {"ok": True, "msg": f"Cleared {n} cached files."}
    if rid == "resume_trading":
        (ROOT / "STOP").unlink(missing_ok=True)
        return {"ok": True, "msg": "Emergency stop removed."}
    if rid == "rerun_daily":
        return {"ok": True, "msg": "Use the ▶ Run my full daily check button.", "job": "daily"}
    return {"ok": False, "msg": "?"}

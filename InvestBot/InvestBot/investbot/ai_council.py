"""AI Council: asks Claude, ChatGPT and Gemini the same question, then combines their answers by vote.

Why a council: one AI can be confidently wrong. A recommendation only counts as CONSENSUS when at least
2 models agree (or the only model you configured agrees with the rule-based signal). Disagreement = HOLD.
Exits/stop-losses never wait for the AI: protecting capital is rule-based and immediate.

Keys go in .env: ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY (any subset works).
With `web_search = true` each model is allowed to search the internet for fresh news before answering.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re

from .util import STATE, log, now_ist, save_json, load_json

ACTIONS = ("BUY", "ADD", "HOLD", "TRIM", "EXIT", "SWITCH", "AVOID")

SYSTEM = """You are a careful, risk-first Indian equity and mutual-fund analyst advising ONE retail investor.
Rules: use the data provided plus (if available) a quick web search for news from the last 7 days.
Never promise returns. Prefer HOLD when evidence is weak. Flag concentration risk, debt, and liquidity.
Reply with ONLY a JSON object, no prose, in this exact shape:
{"market_view": "1-2 sentences",
 "items": [{"symbol": "<as given>", "action": "BUY|ADD|HOLD|TRIM|EXIT|SWITCH|AVOID",
            "confidence": 0.0-1.0, "reason": "<= 25 words", "risk": "<= 15 words"}],
 "portfolio_advice": ["<= 25 words each, max 5"],
 "warnings": ["<= 20 words each"]}"""


def _extract_json(text: str) -> dict | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except Exception:
            return None


def _post(url, headers, body, timeout=120):
    import requests
    r = requests.post(url, headers=headers, json=body, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


# ------------------------------------------------------------------ providers
def ask_claude(prompt, model, web, system=None):
    system = system or SYSTEM
    key = os.environ.get("ANTHROPIC_API_KEY")
    h = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    body = {"model": model, "max_tokens": 3000, "system": system, "messages": [{"role": "user", "content": prompt}]}
    if web:
        try:
            j = _post("https://api.anthropic.com/v1/messages", h,
                      {**body, "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 4}]})
            return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
        except Exception as e:
            log(f"Claude web search unavailable, retrying without: {e}")
    j = _post("https://api.anthropic.com/v1/messages", h, body)
    return "".join(b.get("text", "") for b in j.get("content", []))


def ask_openai(prompt, model, web, system=None):
    system = system or SYSTEM
    key = os.environ.get("OPENAI_API_KEY")
    h = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if web:
        try:
            j = _post("https://api.openai.com/v1/responses", h,
                      {"model": model, "instructions": system, "input": prompt, "tools": [{"type": "web_search"}]})
            if j.get("output_text"):
                return j["output_text"]
            return "".join(c.get("text", "") for o in j.get("output", []) for c in (o.get("content") or [])
                           if c.get("type") in ("output_text", "text"))
        except Exception as e:
            log(f"OpenAI web search unavailable, retrying without: {e}")
    j = _post("https://api.openai.com/v1/chat/completions", h,
              {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
    return j["choices"][0]["message"]["content"]


def ask_gemini(prompt, model, web, system=None):
    system = system or SYSTEM
    key = os.environ.get("GEMINI_API_KEY")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    h = {"x-goog-api-key": key, "Content-Type": "application/json"}
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    if web:
        try:
            j = _post(url, h, {**body, "tools": [{"google_search": {}}]})
            return "".join(p.get("text", "") for c in j.get("candidates", []) for p in c.get("content", {}).get("parts", []))
        except Exception as e:
            log(f"Gemini search grounding unavailable, retrying without: {e}")
    j = _post(url, h, body)
    return "".join(p.get("text", "") for c in j.get("candidates", []) for p in c.get("content", {}).get("parts", []))


PROVIDERS = {"Claude": ("ANTHROPIC_API_KEY", ask_claude, "claude_model"),
             "ChatGPT": ("OPENAI_API_KEY", ask_openai, "openai_model"),
             "Gemini": ("GEMINI_API_KEY", ask_gemini, "gemini_model")}


def available(cfg) -> list[str]:
    on = cfg.get("ai", {}).get("providers", list(PROVIDERS))
    return [n for n, (k, _, _) in PROVIDERS.items() if n in on and os.environ.get(k)]


# ------------------------------------------------------------------ council
def build_prompt(context: dict) -> str:
    return ("Today is " + f"{now_ist():%A %d %B %Y}" + " (India). Review this investor's situation and give a recommendation "
            "for EVERY symbol listed under 'holdings' and 'candidates' and 'mutual_funds'.\n\nDATA:\n"
            + json.dumps(context, default=str, ensure_ascii=False)[:30000])


def convene(cfg: dict, context: dict) -> dict:
    names = available(cfg)
    if not names:
        return {"ok": False, "error": "No AI keys in .env (ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY)",
                "members": [], "consensus": {}}
    a = cfg.get("ai", {})
    prompt, web = build_prompt(context), a.get("web_search", True)
    answers = {}

    def run(n):
        k, fn, model_key = PROVIDERS[n]
        raw = fn(prompt, a.get(model_key), web)
        return n, _extract_json(raw), raw

    with cf.ThreadPoolExecutor(len(names)) as ex:
        for fut in cf.as_completed([ex.submit(run, n) for n in names]):
            try:
                n, js, raw = fut.result()
                answers[n] = js or {"error": "unreadable answer", "raw": raw[:500]}
            except Exception as e:
                answers[str(e)[:20]] = {"error": str(e)[:300]}
                log(f"AI member failed: {e}")
    res = combine(answers, context.get("rule_signals", {}), a.get("min_agree", 2))
    res["asked"] = f"{now_ist():%Y-%m-%d %H:%M}"
    save_json(STATE / "ai_council.json", res)
    return res


def combine(answers: dict, rule_signals: dict, min_agree: int = 2) -> dict:
    ok = {n: v for n, v in answers.items() if isinstance(v, dict) and "items" in v}
    votes: dict[str, dict] = {}
    for n, v in ok.items():
        for it in v.get("items", []):
            sym = str(it.get("symbol", "")).upper().strip()
            act = str(it.get("action", "HOLD")).upper().strip()
            if not sym or act not in ACTIONS:
                continue
            d = votes.setdefault(sym, {"votes": {}, "reasons": []})
            d["votes"][n] = act
            d["reasons"].append(f"{n} ({float(it.get('confidence') or 0):.0%}): {it.get('reason', '')}"
                                + (f" — risk: {it['risk']}" if it.get("risk") else ""))
    need = min(min_agree, max(1, len(ok)))
    consensus = {}
    for sym, d in votes.items():
        tally: dict[str, int] = {}
        for act in d["votes"].values():
            grp = "BUY" if act in ("BUY", "ADD") else "SELL" if act in ("EXIT", "TRIM", "AVOID") else act
            tally[grp] = tally.get(grp, 0) + 1
        best, cnt = max(tally.items(), key=lambda x: x[1])
        rule = (rule_signals.get(sym) or "").upper()
        if len(ok) == 1 and best in ("BUY", "SELL"):      # single AI must agree with the rules
            agree = (best == "BUY" and rule == "BUY") or (best == "SELL" and rule in ("EXIT", "SELL"))
            final = best if agree else "HOLD"
        else:
            final = best if cnt >= need else "HOLD"
        consensus[sym] = {"decision": final, "agree": f"{cnt}/{len(d['votes'])}", "votes": d["votes"],
                          "rule": rule or "-", "reasons": d["reasons"]}
    return {"ok": bool(ok), "members": list(answers), "answers": answers, "consensus": consensus,
            "market_views": {n: v.get("market_view") for n, v in ok.items()},
            "advice": sorted({x for v in ok.values() for x in (v.get("portfolio_advice") or [])}),
            "warnings": sorted({x for v in ok.values() for x in (v.get("warnings") or [])})}


def last_council() -> dict:
    return load_json(STATE / "ai_council.json", {})


ASK_SYSTEM = ("You are a careful Indian markets and personal-finance analyst. Answer the investor's question using the "
              "portfolio data given and a quick web search for current facts where useful. Be specific and practical, "
              "mention the main risk, never promise returns, and keep it under 200 words.")


def ask_all(cfg: dict, question: str, context: dict) -> dict:
    """Free-form question to every configured AI; returns each answer side by side."""
    names = available(cfg)
    a = cfg.get("ai", {})
    prompt = f"QUESTION: {question}\n\nMY DATA:\n" + json.dumps(context, default=str, ensure_ascii=False)[:20000]
    out = {}

    def run(n):
        k, fn, mk = PROVIDERS[n]
        return n, fn(prompt, a.get(mk), a.get("web_search", True), ASK_SYSTEM)

    if True:
        with cf.ThreadPoolExecutor(max(1, len(names))) as ex:
            for fut in cf.as_completed([ex.submit(run, n) for n in names]):
                try:
                    n, txt = fut.result(); out[n] = txt
                except Exception as e:
                    out[f"error {len(out)}"] = str(e)[:300]
    return out

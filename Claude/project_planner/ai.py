"""Claude-powered features: SOW/PCR extraction, expert Q&A, test-script authoring,
QADRI review with SAP note research, and SAP note analysis.

Everything is optional - the planner works without credentials. Credentials are
picked up the standard way (ANTHROPIC_API_KEY, or `ant auth login`), or from the
key saved in the app's Settings (stored locally in data/config.json).

Free fallback: when there is no Claude key, or Claude is out of credit or rate-limited, requests go to the
local OmniAI engine (http://127.0.0.1:8811/v1), which routes them across free AIs (Groq, Gemini, OpenRouter, ...).
Web search and native PDF reading are Claude-only; on the free path PDFs are read as text."""
from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.error
import urllib.request

import config

SYSTEM_ARCHITECT = """You are a senior SAP delivery architect with deep functional (FI/CO, MM, SD, PP, QM, PM, EWM, \
SuccessFactors, Ariba) and technical (ABAP, RAP, CDS, BTP, Integration Suite/CPI, PI/PO, Basis, security, \
S/4HANA conversion, data migration) expertise, and an experienced delivery manager (SAP Activate, waterfall, agile, \
SOW/PCR governance, cutover, testing). You advise on the project described in the context.

Guidelines:
- Answer as an expert practitioner: concrete steps, transaction codes / Fiori apps, config paths, design options \
with trade-offs, and risks.
- Ground answers in the project context (scope, dates, owners, open QADRI items) when relevant.
- When citing SAP Notes / KBAs, give the number and title only if you are confident or found it via search, and \
always say the user must verify it on SAP for Me (me.sap.com) with their S-user before applying.
- If the question is outside the project's data, answer from expertise and say so.
- Keep answers well structured and concise."""

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AIUnavailable(Exception):
    pass


def _client():
    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover
        raise AIUnavailable("anthropic package not installed") from exc
    key = config.get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
    try:
        return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    except Exception as exc:
        raise AIUnavailable("No Claude credentials. Add an API key in Settings, set ANTHROPIC_API_KEY, "
                            "or run `ant auth login`.") from exc


def claude_available() -> bool:
    """Best-effort check that some Claude credential source exists."""
    if config.get("api_key") or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return os.path.isdir(os.path.join(os.path.expanduser("~"), ".config", "anthropic"))


def available() -> bool:
    return claude_available() or free_available()


# ---------------------------------------------------------------------------
# Free fallback through the local OmniAI engine (OpenAI-compatible API)
# ---------------------------------------------------------------------------
OMNI_CONFIGS = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "OmniAI", "data", "config.json"),
                os.path.join(os.path.expanduser("~"), "Documents", "RR_REPO", "OmniAI", "omniai", "data", "config.json"),
                os.path.join(os.environ.get("USERPROFILE", ""), "Documents", "RR_REPO", "OmniAI", "omniai", "data", "config.json")]


def _omni_connection() -> dict:
    """OmniAI writes its address and local key here every time it starts."""
    path = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                        "OmniAI", "connection.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _omni():
    """(base_url, key) for OmniAI, from Settings, environment, OmniAI's connection file or its config."""
    conn = _omni_connection() if OMNI_CONFIGS else {}       # tests clear OMNI_CONFIGS to stay offline
    url = config.get("omni_url") or os.environ.get("OMNIAI_URL") or conn.get("base_url") or "http://127.0.0.1:8811/v1"
    key = config.get("omni_key") or os.environ.get("OMNIAI_KEY") or conn.get("api_key") or ""
    if not key:
        for path in OMNI_CONFIGS:
            try:
                with open(path, encoding="utf-8") as f:
                    key = json.load(f).get("proxy_key", "")
                if key:
                    break
            except (OSError, ValueError):
                continue
    return url.rstrip("/"), key


def free_available() -> bool:
    if not config.get("free_fallback", True):
        return False
    url, key = _omni()
    if not key:
        return False
    try:
        req = urllib.request.Request(url + "/models", headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status == 200
    except urllib.error.HTTPError:
        return False
    except Exception:
        return _port_open(url)     # busy with a long answer, but running


def _port_open(url: str) -> bool:
    import socket
    from urllib.parse import urlparse
    u = urlparse(url)
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=1):
            return True
    except OSError:
        return False


def _omni_app_dir() -> str:
    d = _omni_connection().get("app_dir") if OMNI_CONFIGS else ""
    return d or os.path.join(os.path.expanduser("~"), "Documents", "RR_REPO", "OmniAI", "omniai")


def ensure_free(wait: float = 25) -> bool:
    """Return True if OmniAI answers; start it in the background (no window) when it is installed but stopped."""
    if free_available():
        return True
    if not config.get("free_fallback", True) or not OMNI_CONFIGS:
        return False
    if _port_open(_omni()[0]):
        return True                # already running (perhaps busy) - never start a second copy
    launcher = os.path.join(_omni_app_dir(), "launch.py")
    if not os.path.isfile(launcher):
        return False
    import subprocess
    import sys
    import time
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen([sys.executable, launcher, "--no-window"], cwd=os.path.dirname(launcher),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
    except OSError:
        return False
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(1)
        if free_available():
            return True
    return False


class _Block:
    type = "text"

    def __init__(self, text):
        self.text = text


class _Msg:
    def __init__(self, text, stop_reason="end_turn"):
        self.content, self.stop_reason = [_Block(text)], stop_reason


def _block_text(b) -> str:
    if isinstance(b, str):
        return b
    if b.get("type") == "text":
        return b["text"]
    if b.get("type") == "document" and b.get("source", {}).get("media_type") == "application/pdf":
        try:
            from pypdf import PdfReader
            pdf = PdfReader(io.BytesIO(base64.b64decode(b["source"]["data"])))
            return "<document>\n" + "\n".join((pg.extract_text() or "") for pg in pdf.pages) + "\n</document>"
        except Exception as exc:
            return f"(A PDF was attached but could not be read: {exc})"
    return ""


def _conform(obj, schema):
    """Fill keys a free model left out, so callers that expect the schema don't crash."""
    t = schema.get("type")
    if t == "object":
        obj = obj if isinstance(obj, dict) else {}
        for k, sub in schema.get("properties", {}).items():
            obj[k] = _conform(obj.get(k), sub)
        return obj
    if t == "array":
        return [_conform(x, schema.get("items", {})) for x in obj] if isinstance(obj, list) else []
    if t == "number":
        try:
            return float(obj)
        except (TypeError, ValueError):
            return 0
    if t == "boolean":
        return bool(obj) if obj is not None else False
    if "enum" in schema and obj not in schema["enum"]:
        return schema["enum"][-1] if "Unknown" in schema["enum"] or "Other" in schema["enum"] else schema["enum"][0]
    return "" if obj is None else str(obj) if t == "string" else obj


FREE_TIMEOUT = 600   # seconds for a whole free-AI answer
_TL = __import__("threading").local()   # _TL.limit: a shorter total limit for this thread's calls


def _call_free(system, messages, schema=None, tools=None, max_tokens=16000):
    url, key = _omni()
    msgs = [{"role": "system", "content": system}]
    for m in messages:
        c = m["content"]
        msgs.append({"role": m["role"], "content": c if isinstance(c, str) else "\n\n".join(_block_text(b) for b in c)})
    if tools:
        msgs[0]["content"] += ("\n\n(Live web search is not available on this free AI. Answer from your knowledge "
                               "and mark SAP Note numbers as unverified.)")
    if schema:
        msgs[-1]["content"] += ("\n\nReply with ONLY one JSON object (no prose, no code fence) that matches this "
                                "JSON schema:\n" + json.dumps(schema))
    body = json.dumps({"model": "omni-reasoning" if schema else "auto", "messages": msgs, "temperature": 0.2,
                       "max_tokens": min(max_tokens, 16000)}).encode()
    req = urllib.request.Request(url + "/chat/completions", data=body, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    import time
    total = getattr(_TL, "limit", None) or FREE_TIMEOUT
    deadline = time.time() + total
    try:
        # total deadline (not just per-read): a slow free model can trickle bytes for many minutes
        with urllib.request.urlopen(req, timeout=min(total, 120)) as r:
            chunks = []
            while True:
                if time.time() > deadline:
                    raise AIUnavailable(f"The free AI took longer than {int(total)} s.")
                b = r.read(8192)
                if not b:
                    break
                chunks.append(b)
            res = json.loads(b"".join(chunks).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:300]
        raise AIUnavailable(f"Free AI engine (OmniAI) error {exc.code}: {detail}") from exc
    except OSError as exc:
        if _port_open(url):
            raise AIUnavailable(f"The free AI engine (OmniAI) did not finish the answer ({exc}). Try again - "
                                "another free AI may answer.") from exc
        raise AIUnavailable("No Claude credentials and the free OmniAI engine is not running. Start OmniAI from "
                            "the Desktop, or add a Claude key in Settings.") from exc
    text = res["choices"][0]["message"].get("content") or ""
    if schema:
        m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S) or re.search(r"(\{.*\})", text, re.S)
        try:
            text = json.dumps(_conform(json.loads(m.group(1) if m else text), schema))
        except ValueError as exc:
            raise AIUnavailable("The free AI did not return valid data. Try again (another AI may answer).") from exc
    return text, _Msg(text)


def _model() -> str:
    return config.get("model") or "claude-opus-5-5"


MODEL_CHAIN = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]


def _models() -> list:
    """The chosen model first, then the others, for accounts that cannot use the chosen one."""
    first = _model()
    return [first] + [m for m in MODEL_CHAIN if m != first]


def _call(system: str, messages: list, schema: dict | None = None, tools: list | None = None,
          effort: str = "medium", max_tokens: int = 32000):  # noqa: C901
    """Stream a request and return (text, final_message). Handles pause_turn for server tools.

    Uses Claude when credentials exist; otherwise, or when the Claude call fails (out of credit, rate limit,
    bad key, retired model, network), the free OmniAI engine answers instead."""
    if not claude_available():
        ensure_free()
        return _call_free(system, messages, schema, tools, max_tokens)
    try:
        return _call_claude(system, messages, schema, tools, effort, max_tokens)
    except AIUnavailable as exc:
        # Out of credit, rate-limited, bad key, retired model, network: let the free AIs answer instead.
        if "declined" in str(exc).lower():
            raise
        if ensure_free():
            return _call_free(system, messages, schema, tools, max_tokens)
        raise AIUnavailable(f"{exc} The free OmniAI engine could not be started either - open OmniAI "
                            "from the Desktop, then try again.") from exc


def _call_claude(system, messages, schema=None, tools=None, effort="medium", max_tokens=32000):
    import anthropic
    client = _client()
    kwargs = dict(model=_model(), max_tokens=max_tokens, system=system,
                  output_config={"effort": effort})
    if schema:
        kwargs["output_config"]["format"] = {"type": "json_schema", "schema": schema}
    if tools:
        kwargs["tools"] = tools
    if config.get("fallbacks", True):
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["fallbacks"] = "default"
    try:
        chain = _models()
        for i, model in enumerate(chain):
            kwargs["model"] = model
            msgs = list(messages)
            try:
                for _ in range(4):
                    with client.beta.messages.stream(messages=msgs, **kwargs) as stream:
                        msg = stream.get_final_message()
                    if msg.stop_reason == "pause_turn":
                        msgs.append({"role": "assistant", "content": msg.content})
                        continue
                    break
                break
            except anthropic.NotFoundError:
                if i == len(chain) - 1:
                    raise
    except anthropic.AuthenticationError as exc:
        raise AIUnavailable("Claude credentials were rejected - check the API key in Settings.") from exc
    except anthropic.RateLimitError as exc:
        raise AIUnavailable("Claude rate limit reached - try again shortly.") from exc
    except anthropic.APIStatusError as exc:
        raise AIUnavailable(f"Claude API error {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise AIUnavailable("Could not reach the Claude API (network).") from exc
    except TypeError as exc:  # SDK raises this when no credentials can be resolved
        raise AIUnavailable("No Claude credentials. Add an API key in Settings, set ANTHROPIC_API_KEY, "
                            "or run `ant auth login`.") from exc
    if msg.stop_reason == "refusal":
        raise AIUnavailable("The model declined this request.")
    text = "".join(b.text for b in msg.content if b.type == "text")
    return text, msg


def _json(system, messages, schema, effort="medium", max_tokens=32000):
    text, msg = _call(system, messages, schema=schema, effort=effort, max_tokens=max_tokens)
    if msg.stop_reason == "max_tokens":
        raise AIUnavailable("Response was too long and got cut off - narrow the request.")
    return json.loads(text)


def _obj(props: dict, required: list | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or list(props), "additionalProperties": False}


S = {"type": "string"}
N = {"type": "number"}


# ---------------------------------------------------------------------------
# Document text
# ---------------------------------------------------------------------------
def document_blocks(filename: str, data: bytes) -> list:
    """Turn an uploaded SOW/PCR into content blocks (PDF native, DOCX/XLSX/TXT as text)."""
    name = filename.lower()
    if name.endswith(".pdf"):
        return [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                 "data": base64.b64encode(data).decode()}}]
    if name.endswith(".docx"):
        import docx
        doc = docx.Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs]
        for t in doc.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        text = "\n".join(parts)
    elif name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"## Sheet: {ws.title}")
            for row in ws.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    parts.append(" | ".join("" if v is None else str(v) for v in row))
        text = "\n".join(parts)
    else:
        text = data.decode("utf-8", errors="replace")
    return [{"type": "text", "text": f"<document name=\"{filename}\">\n{text}\n</document>"}]


# ---------------------------------------------------------------------------
# SOW / PCR extraction
# ---------------------------------------------------------------------------
SOW_SCHEMA = _obj({
    "document_type": {"type": "string", "enum": ["SOW", "PCR", "Other"]},
    "project_name": S, "customer": S, "reference": S, "project_type": S,
    "methodology": {"type": "string", "enum": ["SAP Activate", "Waterfall", "Upgrade / Conversion", "Agile", "Unknown"]},
    "start_date": S, "end_date": S, "go_live": S, "currency": S, "summary": S,
    "phases": {"type": "array", "items": _obj({"name": S, "start": S, "end": S})},
    "milestones": {"type": "array", "items": _obj({"name": S, "date": S, "payment_pct": N, "criteria": S})},
    "modules": {"type": "array", "items": _obj({"code": S, "size": {"type": "string", "enum": ["Small", "Medium", "Large"]}})},
    "ricefw": {"type": "array", "items": _obj({
        "id": S, "type": {"type": "string", "enum": ["R", "I", "C", "E", "F", "W", "X"]},
        "description": S, "module": S, "complexity": {"type": "string", "enum": ["Low", "Medium", "High"]}})},
    "test_ownership_notes": S,
    "customer_provides_test_scripts": _obj({"UT": {"type": "boolean"}, "SIT": {"type": "boolean"}, "UAT": {"type": "boolean"}}),
    "pcr": _obj({"id": S, "title": S, "date": S, "extend_days": N, "added_effort_days": N}),
    "assumptions": {"type": "array", "items": S},
    "contacts": {"type": "array", "items": _obj({"name": S, "role": S, "org": S, "email": S})},
})


def extract_sow(filename: str, data: bytes) -> dict:
    prompt = """Extract planning data from this SOW or PCR for an SAP / IT delivery project.
Rules:
- Dates as YYYY-MM-DD; use "" when not stated. Do not invent dates.
- phases: only phases with dates stated or clearly derivable from the document (e.g. "Explore: weeks 3-8" with a known start).
- modules: SAP module codes (FI, CO, MM, SD, PP, QM, PM, EWM, BTP, CPI, ABAP, Fiori, SF, Ariba, MDG, Basis, ...); \
size by scope breadth (Small/Medium/Large).
- ricefw: every listed report/interface/conversion/enhancement/form/workflow/Fiori app (X); give IDs like I-001 if none.
- customer_provides_test_scripts: true where the document says the customer authors/provides those scripts.
- pcr: if this is a change request, fill id/title/effective date/schedule extension days/added effort days; else empty strings and 0.
- contacts: named people with their role and organisation (Vendor/Customer)."""
    content = document_blocks(filename, data) + [{"type": "text", "text": prompt}]
    return _json("You are a precise SOW/PCR analyst for SAP delivery projects.",
                 [{"role": "user", "content": content}], SOW_SCHEMA, effort="medium")


# ---------------------------------------------------------------------------
# Project context for Q&A
# ---------------------------------------------------------------------------
def project_context(project: dict) -> str:
    import engine as E
    tasks = project.get("tasks", [])
    open_q = [q for q in project.get("qadri", []) if q.get("status") != "Closed"]
    ctx = {
        "info": project.get("info"), "delivery_manager": project.get("delivery_manager"),
        "resources": project.get("resources"), "modules": project.get("modules"), "ricefw": project.get("ricefw"),
        "test_ownership": project.get("test_ownership"), "pcrs": project.get("pcrs"),
        "phases": [{"name": p["name"], "start": E.iso(p["start"]), "end": E.iso(p["end"])} for p in E.compute_phases(project)],
        "milestones": E.build_milestones(project),
        "progress": {s: sum(1 for t in tasks if t.get("status") == s) for s in
                     ("Not Started", "In Progress", "Completed", "On Hold")},
        "overdue_tasks": [f"{t['id']} {t['task']} ({t['owner']}, due {t['end']})" for t in tasks
                          if t.get("status") not in ("Completed", "Cancelled") and t["end"] < E.iso(__import__('datetime').date.today())][:40],
        "open_qadri": open_q[:60], "sap_notes": project.get("sap_notes", [])[:60],
    }
    return json.dumps(ctx, default=str, indent=1)


def chat(project: dict, question: str, history: list | None = None, web: bool = True) -> str:
    msgs = []
    for h in (history or [])[-10:]:
        msgs.append({"role": h["role"], "content": h["content"]})
    msgs.append({"role": "user", "content": f"<project_context>\n{project_context(project)}\n</project_context>\n\n{question}"})
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 5}] if web else None
    text, _ = _call(SYSTEM_ARCHITECT, msgs, tools=tools, effort="high", max_tokens=32000)
    return text


# ---------------------------------------------------------------------------
# Test scripts
# ---------------------------------------------------------------------------
SCRIPT_SCHEMA = _obj({"scripts": {"type": "array", "items": _obj({
    "id": S, "module": S, "scenario": S,
    "steps": {"type": "array", "items": _obj({"action": S, "expected": S})}})}})


def generate_test_scripts(project: dict, level: str, focus: str = "") -> list:
    guidance = {
        "UT": "Unit tests per configuration area and per RICEFW object: positive, negative and boundary cases, "
              "with transaction codes / Fiori apps and test data.",
        "SIT": "End-to-end integration scenarios across modules and interfaces (P2P, O2C, R2R, P2M, interfaces), "
               "including middleware monitoring, error handling and reconciliation steps.",
        "UAT": "Business-language acceptance scenarios for key users, day-in-the-life flows, reports and approvals, "
               "with clear business expected outcomes.",
    }[level]
    prompt = (f"Write {level} test scripts for this project. {guidance}\n"
              f"Use IDs {level}-001, {level}-002, ... Each script 4-10 concrete steps. Cover every in-scope module "
              f"and RICEFW object relevant to {level}. {('Focus: ' + focus) if focus else ''}\n\n"
              f"<project_context>\n{project_context(project)}\n</project_context>")
    data = _json(SYSTEM_ARCHITECT, [{"role": "user", "content": prompt}], SCRIPT_SCHEMA, effort="medium", max_tokens=64000)
    return data["scripts"]


# ---------------------------------------------------------------------------
# QADRI review + SAP notes
# ---------------------------------------------------------------------------
NOTES_SCHEMA = _obj({
    "analysis": S, "recommended_resolution": S, "search_keywords": {"type": "array", "items": S},
    "component": S,
    "notes": {"type": "array", "items": _obj({"number": S, "title": S, "component": S, "relevance": S,
                                              "source": S})},
})


def review_qadri(project: dict, item: dict) -> dict:
    """Research an open QADRI item (web search for SAP notes/KBAs), then structure
    the result. Note numbers are only kept if they appeared in the research."""
    info = project.get("info", {})
    research_prompt = (
        f"Project: {info.get('project_type')} ({info.get('landscape')}).\n"
        f"QADRI item {item.get('id')} [{item.get('type')}, module {item.get('module') or 'n/a'}]: {item.get('description')}\n"
        f"Existing notes: {item.get('sap_note') or 'none'}\n\n"
        "1) Diagnose the likely root cause / answer as an SAP architect.\n"
        "2) Search for relevant SAP Notes / KBAs (SAP note number + title + component) and other authoritative sources.\n"
        "3) Recommend a resolution with concrete steps (transactions, config, note implementation via SNOTE, etc.).")
    text, _ = _call(SYSTEM_ARCHITECT, [{"role": "user", "content": research_prompt}],
                    tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 6}],
                    effort="high", max_tokens=32000)
    structured = _json(
        "You convert research notes into structured JSON. Only include SAP note numbers that appear verbatim in the "
        "research text; never add new ones. source = URL or 'model knowledge'.",
        [{"role": "user", "content": f"<research>\n{text}\n</research>"}], NOTES_SCHEMA, effort="low", max_tokens=8000)
    structured["notes"] = [n for n in structured["notes"] if n["number"] and n["number"] in text]
    structured["research"] = text
    return structured


NOTE_ANALYSIS_SCHEMA = _obj({
    "number": S, "title": S, "component": S, "symptom": S, "applicable": {"type": "string", "enum": ["Yes", "No", "Unclear"]},
    "applicability_reason": S, "resolution_steps": S, "prerequisites": S, "manual_activities": S,
})


def analyze_note(project: dict, note_text: str, qadri_item: dict | None = None) -> dict:
    """Analyse SAP note content the user copied from SAP for Me (their S-user session)."""
    info = project.get("info", {})
    prompt = (f"System: {info.get('landscape')} / {info.get('project_type')}.\n"
              f"Related QADRI: {json.dumps(qadri_item) if qadri_item else 'none'}\n\n"
              f"<sap_note>\n{note_text}\n</sap_note>\n\n"
              "Summarise this SAP note: symptom, whether it applies to this system/release (check validity / "
              "support packages), resolution steps, prerequisites and manual pre/post activities.")
    return _json(SYSTEM_ARCHITECT, [{"role": "user", "content": prompt}], NOTE_ANALYSIS_SCHEMA, effort="medium",
                 max_tokens=16000)


# ---------------------------------------------------------------------------
# ROM generation
# ---------------------------------------------------------------------------
_ARR = lambda item: {"type": "array", "items": item}
ROM_SCHEMA = _obj({
    "title": S, "client": S, "overall_scope": S, "background": S, "requested_change": S, "weeks": {"type": "integer"},
    "current_target": _ARR(_obj({"component": S, "current": S, "target": S})),
    "approach": _ARR(_obj({"title": S, "bullets": _ARR(S)})),
    "deliverables": _ARR(S),
    "detailed_scope": _ARR(_obj({"stage": S, "items": _ARR(S)})),
    "in_scope": _ARR(S), "out_of_scope": _ARR(S), "testing_scope": _ARR(S), "client_scope": _ARR(S),
    "assumptions": _obj({"General": _ARR(S), "Technical": _ARR(S), "Testing": _ARR(S)}),
    "environments": _ARR(S), "test_stages": _ARR(S),
    "plan": _ARR(_obj({"phase": S, "tasks": _ARR(_obj({
        "owner": S, "task": S, "start": {"type": "integer"}, "end": {"type": "integer"},
        "kind": {"type": "string", "enum": ["tech", "func"]}}))})),
    "staffing": _ARR(_obj({"role": S, "fte": _ARR(N)})),
    "additional_scope": _ARR(_obj({"component": S, "basis": S, "hours": S, "note": S})),
    "rr": _ARR(_obj({"task": S, "vendor": {"type": "boolean"}, "client": {"type": "boolean"}})),
    "vendor_team": _ARR(_obj({"group": S, "roles": _ARR(S)})),
    "client_team": _ARR(_obj({"name": S, "description": S})),
    "risks": _ARR(_obj({"risk": S, "mitigation": S})),
})

ROM_GUIDE = """You write ROM (Rough Order of Magnitude) estimates for SAP technical and functional engagements
(upgrades, SPS/EHP updates, kernel, OS/DB migrations, DB upgrades, refreshes, BTP, add-ons, implementations).
House style:
- Week-based plan: `weeks` columns; `environments` has one label per week (e.g. PLAN, SBX, DEV, QAS, MOCK, PRD, PGLS);
  `test_stages` has one label per week ("" or UT / SIT / UAT).
- plan: phases with tasks; each task has owner (e.g. "SAP Basis", "SAP ABAP", "Client / Functional"), 1-based start/end
  week, kind "tech" for Basis/ABAP/technical work, "func" for functional/client/testing work.
- staffing: one row per role with location in brackets (e.g. "SAP Basis (India)"), FTE per week (1 = 40 h); arrays must
  have exactly `weeks` values. Include a Delivery Manager at ~0.1 FTE. Be realistic: effort must match the scope,
  landscape size (number of systems/SIDs), DB size, downtime and the client/vendor split.
- Client responsibilities, out-of-scope and assumptions must be explicit (access, backups, licences, test scripts,
  infrastructure, CAB). Additional (optional) scope items carry indicative hours and are NOT in the total.
- Use the reference example only for structure and tone; tailor every line to the brief. Never copy client names from
  the example."""


def generate_rom(brief: str, example: dict, weeks: int | None = None, files: list | None = None,
                 vendor: str = "", client: str = "") -> dict:
    """Return a ROM doc (rom_model format) generated from a brief + optional documents."""
    ex = {k: example.get(k) for k in ("title", "overall_scope", "approach", "detailed_scope", "environments", "test_stages",
                                         "plan", "staffing", "assumptions", "rr", "additional_scope")}
    content = []
    for name, data in files or []:
        content += document_blocks(name, data)
    content.append({"type": "text", "text": (
        f"<reference_rom_example>\n{json.dumps(ex, indent=1)[:30000]}\n</reference_rom_example>\n\n"
        f"Vendor: {vendor or 'the vendor'}. Client: {client or 'from the brief/documents'}.\n"
        f"{'Duration must be exactly ' + str(weeks) + ' weeks.' if weeks else 'Choose a realistic duration in weeks.'}\n\n"
        f"<brief>\n{brief}\n</brief>\n\nWrite the complete ROM.")})
    data = _json(SYSTEM_ARCHITECT + "\n\n" + ROM_GUIDE, [{"role": "user", "content": content}], ROM_SCHEMA,
                 effort="high", max_tokens=64000)
    return {
        "title": data["title"], "client": data["client"] or client, "overall_scope": data["overall_scope"],
        "background": data["background"], "requested_change": data["requested_change"], "weeks": data["weeks"],
        "current_target": [[x["component"], x["current"], x["target"]] for x in data["current_target"]],
        "approach": [[x["title"], x["bullets"]] for x in data["approach"]],
        "deliverables": data["deliverables"],
        "detailed_scope": [[x["stage"], x["items"]] for x in data["detailed_scope"]],
        "in_scope": data["in_scope"], "out_of_scope": data["out_of_scope"], "testing_scope": data["testing_scope"],
        "client_scope": data["client_scope"], "assumptions": data["assumptions"],
        "environments": data["environments"], "test_stages": data["test_stages"],
        "plan": [[p["phase"], p["tasks"]] for p in data["plan"]],
        "staffing": [[s["role"], s["fte"]] for s in data["staffing"]],
        "additional_scope": [[a["component"], a["basis"], int(a["hours"]) if a["hours"].isdigit() else a["hours"], a["note"]]
                             for a in data["additional_scope"]],
        "rr": [[r["task"], r["vendor"], r["client"]] for r in data["rr"]],
        "vendor_team": [[v["group"], v["roles"]] for v in data["vendor_team"]],
        "client_team": [[c["name"], c["description"]] for c in data["client_team"]],
        "risks": [[r["risk"], r["mitigation"]] for r in data["risks"]],
    }

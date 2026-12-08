"""Rule-based reading of typed ideas / pasted notes - used when no AI is available or it is too slow.

Each function returns rows in the same shape the table parser in ingest.py produces, so the same
normalisers (to_tasks, to_cutover, ...) apply. Plans are special: ideas become phases with durations
and the standard SAP task library fills each phase.
"""
import datetime as dt
import re

import engine as E
import knowledge as K

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "a": 1, "an": 1, "couple of": 2, "few": 3}

PHASE_WORDS = [  # (canonical name, regex) - order matters
    ("Prepare", r"\bprepar\w*|kick[\s-]?off|mobili[sz]\w*|initiat\w*|inception"),
    ("Explore", r"\bexplor\w*|fit[\s-]to[\s-]standard|fit[\s-]gap|blueprint\w*|design|workshops?"),
    ("Build", r"\bsprints?\b|\bbuild\b|\brealize\b|realis\w*|develop\w*|config\w*"),
    ("Data Migration", r"\bdata migration|\bmocks?\b"),
    ("SIT", r"\bsit\b|integration test\w*|system integration"),
    ("UAT", r"\buat\b|user acceptance"),
    ("Testing", r"\btest(ing)?\b"),
    ("Training", r"\btrain\w*"),
    ("Cutover", r"\bcut[\s-]?over|\bdeploy\w*|go[\s-]?live\b"),
    ("Hypercare", r"\bhyper[\s-]?care|post[\s-]go[\s-]live|support\b|stabili[sz]\w*"),
]
BUCKET = {"Prepare": "init", "Explore": "design", "Build": "build", "Data Migration": "build", "SIT": "test",
          "UAT": "test", "Testing": "test", "Training": "deploy", "Cutover": "deploy", "Hypercare": "run"}


def _n(tok: str) -> float:
    tok = tok.strip().lower()
    if tok in NUM_WORDS:
        return NUM_WORDS[tok]
    try:
        return float(tok)
    except ValueError:
        return 0


NUM = r"(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|an?|couple of|few)"


def _days(text: str) -> int:
    """Calendar days stated in a fragment: '3 weeks', '2 sprints of 3 weeks', '10 days', 'weekend', '1 month'."""
    t = text.lower()
    m = re.search(NUM + r"\s+sprints?\s+(?:of|x|\*|@)\s*" + NUM + r"\s*(weeks?|wks?|days?)", t)
    if m:
        unit = 7 if m.group(3).startswith("w") else 1
        return int(_n(m.group(1)) * _n(m.group(2)) * unit)
    m = re.search(NUM + r"[\s-]*(weeks?|wks?|w\b|days?|months?|mths?)", t)
    if m:
        n, u = _n(m.group(1)), m.group(2)
        return int(n * (7 if u.startswith("w") else 30 if u.startswith("m") else 1))
    if "weekend" in t:
        return 3
    return 0


ABBR = r"(?<!\bincl)(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)"


def _frags(text: str, commas: bool = False) -> list[str]:
    """Sentences / lines; with commas=True also every comma (outside brackets)."""
    rx = r"[\n;]+|" + ABBR + r"(?<=[a-z0-9)%])[.?!]\s+|\bthen\b|\bfollowed by\b"
    if commas:
        rx += r"|,\s*(?![^()]*\))"
    parts = re.split(rx, text, flags=re.I)
    return [p.strip(" .,-") for p in parts if p and p.strip(" .,-")]


# ---------------------------------------------------------------------------
def plan_phases(p: dict, text: str) -> list[dict]:
    """Ideas -> sequential phases with dates from the project start. [] if nothing recognisable."""
    found = []
    pieces = []
    for frag in _frags(text, commas=True):   # a piece without a phase word belongs to the previous phase
        if pieces and not any(re.search(rx, frag, re.I) for _, rx in PHASE_WORDS):
            pieces[-1] += ", " + frag
        else:
            pieces.append(frag)
    for frag in pieces:
        name = next((nm for nm, rx in PHASE_WORDS if re.search(rx, frag, re.I)), None)
        if not name:
            continue
        days = _days(frag)
        if name == "Build":
            m = re.search(NUM + r"\s+sprints?", frag.lower())
            if m and days:
                k = int(_n(m.group(1)))
                for i in range(k):
                    found.append((f"Sprint {i + 1}", days // k, frag))
                continue
        found.append((name, days, frag))
    if not found:
        return []
    # merge duplicates that carry no own duration (e.g. "fit-to-standard workshops for FI" after "Explore 4 weeks")
    merged = []
    for name, days, frag in found:
        if merged and merged[-1][0] == name:
            merged[-1] = (name, merged[-1][1] or days, merged[-1][2] + "; " + frag)
        elif any(m[0] == name for m in merged) and not days:
            continue
        else:
            merged.append((name, days, frag))
    start = E.d(p["info"].get("start_date")) or dt.date.today()
    end = E.d(p["info"].get("end_date"))
    known = sum(dd for _, dd, _ in merged)
    unknown = [m for m in merged if not m[1]]
    spare = max(0, ((end - start).days + 1 - known)) if end else 0
    out, cur = [], start
    for name, days, frag in merged:
        if not days:
            days = max(5, spare // max(1, len(unknown))) if spare else 14
        ph_end = cur + dt.timedelta(days=days - 1)
        out.append({"name": name, "start": E.iso(cur), "end": E.iso(ph_end), "note": frag})
        cur = ph_end + dt.timedelta(days=1)
    return out


def plan_from_ideas(p: dict, text: str):
    """Set phases from ideas and return the standard task library for them (or None)."""
    phases = plan_phases(p, text)
    if not phases:
        return None
    for ph in phases:   # teach the engine which task bucket each phase uses
        K.PHASE_BUCKET.setdefault(ph["name"], BUCKET.get(re.sub(r" \d+$", "", ph["name"]), "build"))
        if ph["name"].startswith("Sprint"):
            K.PHASE_BUCKET[ph["name"]] = "build"
    p["phases"] = [{"name": x["name"], "start": x["start"], "end": x["end"]} for x in phases]
    if E.d(phases[-1]["end"]) and E.d(phases[-1]["end"]) > (E.d(p["info"].get("end_date")) or dt.date.min):
        p["info"]["end_date"] = phases[-1]["end"]
    if any(x["name"] in ("Cutover", "Hypercare") for x in phases):
        p["info"]["go_live"] = ""      # go-live now follows the typed timeline (start of hypercare, after PCR shifts)
    tasks = E.build_tasks({**p, "tasks": []})
    # extra scope words from the ideas become tasks in the matching phase
    seen = set()
    for ph in phases:
        if ph["note"] in seen:
            continue
        seen.add(ph["note"])
        for item in re.findall(r"(?:incl\.?|including|plus)\s+([^;,.()]+)", ph["note"], re.I):
            item = item.strip()
            if len(item) > 3:
                tasks.append({"phase": ph["name"], "task": item[0].upper() + item[1:], "start": ph["start"],
                              "end": ph["end"], "owner": "", "role": "", "workstream": ""})
    return tasks, phases


# ---------------------------------------------------------------------------
def cutover_rows(p: dict, text: str):
    """Typed cutover steps, one per line/sentence, with day/time and owner hints; else None."""
    days = {"fri": 4, "friday": 4, "sat": 5, "saturday": 5, "sun": 6, "sunday": 6, "mon": 0, "monday": 0,
            "thu": 3, "thursday": 3}
    gl = E.go_live_date(p)
    friday = gl - dt.timedelta(days=(gl.weekday() - 4) % 7)      # cutover weekend: the Friday on/before go-live
    offset = {4: 0, 5: 1, 6: 2, 0: 3, 3: -1}
    rows = []
    for frag in _frags(text, commas=True):
        f = frag.lower()
        day = next((v for k, v in days.items() if re.search(rf"\b{k}\b", f)), None)
        tm = re.search(r"\b(\d{1,2})(?::(\d\d))?\s*(am|pm)\b|\b(\d{1,2}):(\d\d)\b|\b(noon|midnight|morning|evening|night|overnight)\b", f)
        when = ""
        if day is None and tm and rows and rows[-1]["start"]:   # same day as the previous step (or the next night)
            prev = dt.datetime.strptime(rows[-1]["start"], "%Y-%m-%d %H:%M")
            day = prev.weekday() if prev.weekday() in offset else None
        if day is not None:
            base = friday + dt.timedelta(days=offset[day])
            h = 8
            if tm:
                if tm.group(1):
                    h = int(tm.group(1)) % 12 + (12 if tm.group(3) == "pm" else 0)
                elif tm.group(4):
                    h = int(tm.group(4))
                else:
                    h = {"noon": 12, "midnight": 0, "morning": 8, "evening": 18, "night": 20, "overnight": 20}[tm.group(6)]
            when = f"{base:%Y-%m-%d} {h:02d}:00"
            if rows and rows[-1]["start"] and when < rows[-1]["start"]:
                when = f"{base + dt.timedelta(days=1):%Y-%m-%d} {h:02d}:00"
        rows.append({"activity": frag[0].upper() + frag[1:], "start": when, "duration_h": _days(frag) * 24 if "day" in f and _days(frag) else 1,
                     "owner": "", "stage": ""})
    return rows or None


def qadri_rows(text: str):
    rows = []
    for frag in _frags(text):
        if len(frag) < 8:
            continue
        m = re.match(r"(risk|issue|question|action|decision|q|a|d|r|i)\s*[:\-]\s*(.+)", frag, re.I)
        typ, desc = (m.group(1), m.group(2)) if m else ("", frag)
        if not typ and re.search(re.escape(frag) + r"\s*\?", text):
            typ = "Question"
        pr = "High" if re.search(r"\b(critical|urgent|blocker|high|asap|go[\s-]?live)\b", desc, re.I) else ""
        owner = ""
        om = re.search(r"\b(?:owner|by|assigned to)[:\s]+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)", desc)
        if om:
            owner = om.group(1)
        rows.append({"type": typ, "description": desc[0].upper() + desc[1:], "priority": pr, "owner": owner})
    return rows or None


def test_rows(text: str, level: str):
    rows = []
    for i, frag in enumerate(_frags(text), start=1):
        steps = [s.strip() for s in re.split(r"\s*(?:->|→|>|\bthen\b)\s*", frag) if s.strip()]
        scen = steps[0] if len(steps) == 1 else frag
        if len(steps) == 1:
            steps = [f"Prepare test data for: {scen}", f"Execute: {scen}", "Verify documents, postings and follow-on data",
                     "Capture evidence"]
        for s in steps:
            rows.append({"id": f"{level}-{i:03d}", "scenario": scen[0].upper() + scen[1:], "action": s,
                         "expected": "Completes as designed; result as per acceptance criteria"})
    return rows or None


RICEFW_WORDS = [("I", r"interfaces?|idocs?|apis?|integrations?"), ("C", r"conversions?|migrations?|data loads?"),
                ("F", r"forms?|layouts?|smartforms?"), ("W", r"workflows?"), ("X", r"fiori apps?|apps?|extensions?"),
                ("R", r"reports?"), ("E", r"enhancements?|user exits?|badis?")]


def ricefw_rows(text: str):
    rows = []
    for frag in re.split(r"[,;\n]+|\band\b", text):
        f = frag.strip()
        m = re.match(NUM + r"\s+(.*)", f, re.I)
        typ = next((t for t, rx in RICEFW_WORDS if re.search(rf"\b(?:{rx})\b", f, re.I)), None)
        if not typ:
            continue
        n = int(_n(m.group(1))) if m else 1
        desc = m.group(2) if m else f
        detail = re.search(r"\(([^)]+)\)", desc)
        names = [x.strip() for x in detail.group(1).split("/")] if detail else []
        mod = next((code for code in K.SAP_MODULES if re.search(rf"\b{re.escape(code)}\b", f)), "")
        for k in range(max(1, min(n, 200))):
            label = names[k] if k < len(names) else f"{re.sub(r'[(].*', '', desc).strip()} #{k + 1}" if n > 1 else desc
            rows.append({"type": typ, "description": label, "module": mod, "complexity": "Medium"})
    return rows or None


MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"


def milestone_rows(p, text: str):
    rows = []
    year = (E.d(p["info"].get("start_date")) or dt.date.today()).year
    for frag in _frags(text) if "\n" in text or ";" in text else re.split(r",\s*(?![^()]*\))", text):
        m = re.search(rf"(\d{{1,2}})\s*({MONTHS})\w*\.?\s*(\d{{4}})?|({MONTHS})\w*\.?\s+(\d{{1,2}})(?:,?\s*(\d{{4}}))?|(\d{{4}}-\d\d-\d\d)", frag, re.I)
        date = ""
        if m:
            if m.group(7):
                date = m.group(7)
            else:
                day, mon, yr = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(5), m.group(4), m.group(6))
                try:
                    date = dt.datetime.strptime(f"{int(day)} {mon[:3].title()} {yr or year}", "%d %b %Y").date().isoformat()
                except ValueError:
                    date = ""
        pay = re.search(r"(\d+(?:\.\d+)?)\s*%", frag)
        name = re.sub(rf"\(?\s*\d+(?:\.\d+)?\s*%\s*\)?|{m.group(0) if m else '$^'}|\bon\b|\bby\b", "", frag, flags=re.I).strip(" ,-()")
        if name:
            rows.append({"name": name[0].upper() + name[1:], "date": date, "payment_pct": pay.group(1) if pay else ""})
    return rows or None


def status_rows(p: dict, text: str):
    rows = []
    tasks = p.get("tasks", [])
    for frag in _frags(text):
        f = frag.lower()
        status = ("Completed" if re.search(r"\b(done|complete[d]?|finished|closed|signed off)\b", f) else
                  "In Progress" if re.search(r"\b(progress|started|ongoing|\d+\s*%)", f) else
                  "On Hold" if re.search(r"\b(hold|blocked)\b", f) else None)
        if not status:
            continue
        pct = re.search(r"(\d+)\s*%", f)
        hrs = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hrs?|hours)\b", f)
        words = set(re.findall(r"[a-z]{3,}", f)) - {"and", "the", "are", "done", "complete", "completed", "with",
                                                     "has", "been", "spent", "hours", "progress", "for"}
        best, score = None, 0
        for t in tasks:
            tw = set(re.findall(r"[a-z]{3,}", t["task"].lower()))
            s = len(words & tw) / max(1, len(tw))
            if s > score:
                best, score = t, s
        if best and score >= 0.34:
            rows.append({"id": best["id"], "status": status, "pct": pct.group(1) if pct else "",
                         "actual_hours": hrs.group(1) if hrs else ""})
    return rows or None

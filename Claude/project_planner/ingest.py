"""Turn a user's draft (Excel / CSV / Word / PDF / text) or free-text ideas into a tab's content.

Every tab of the UI posts here with a target:
  plan       -> project tasks (the plan becomes "custom": kept as given instead of regenerated)
  cutover    -> cutover runbook rows
  tests      -> UT / SIT / UAT scripts (level given)
  qadri      -> QADRI log
  sap_notes  -> SAP Notes register
  milestones -> phases + contractual / payment milestones
  ricefw     -> modules + RICEFW objects (drives the effort / ROM)
  status     -> task status / actual-hours updates (drives the timesheets)
  setup      -> SOW / PCR / ideas merged into the project inputs

A draft spreadsheet whose header row is recognisable is read directly (exact, no AI). Anything else -
documents, unrecognised sheets, typed ideas - goes to the AI architect with the project as context.
"""
import csv
import datetime as dt
import io
import json
import re

import ai
import engine as E
import knowledge as K

# ---------------------------------------------------------------------------
# Column synonyms per target (lower-case, punctuation stripped)
# ---------------------------------------------------------------------------
COLS = {
    "plan": {
        "id": ["id", "task id", "wbs", "task no", "no", "#", "s no", "sno", "sl no", "ref"],
        "phase": ["phase", "stage", "sprint", "wave", "summary task"],
        "workstream": ["workstream", "work stream", "stream", "track", "module", "area", "team"],
        "task": ["task", "task name", "activity", "name", "description", "task description", "deliverable task", "step"],
        "role": ["role", "resource role"],
        "owner": ["owner", "responsible", "assigned to", "resource", "resource name", "resources", "assignee", "who", "accountable"],
        "start": ["start", "start date", "planned start", "begin", "from", "baseline start"],
        "end": ["end", "end date", "finish", "finish date", "planned end", "planned finish", "due", "due date", "to", "baseline finish"],
        "effort_hours": ["effort", "effort hours", "hours", "effort hrs", "hrs", "work", "planned hours", "estimate", "effort h"],
        "effort_days": ["effort days", "days effort", "man days", "person days", "md", "pd"],
        "deliverable": ["deliverable", "deliverables", "output"],
        "milestone": ["milestone", "is milestone", "gate"],
        "status": ["status", "state"],
        "pct": ["pct", "% complete", "percent complete", "complete", "progress", "%"],
        "predecessor": ["predecessor", "predecessors", "depends on", "dependency"],
        "comments": ["comments", "comment", "notes", "remarks"],
    },
    "cutover": {
        "seq": ["seq", "#", "no", "id", "step", "step no", "s no", "sno", "sl no", "task id"],
        "stage": ["stage", "phase", "block", "category", "section"],
        "activity": ["activity", "task", "description", "task description", "activity description", "action", "name"],
        "system": ["system", "sys", "environment", "client", "landscape"],
        "owner": ["owner", "responsible", "performed by", "resource", "assigned to", "who"],
        "start": ["start", "planned start", "start time", "start date time", "start datetime", "begin"],
        "end": ["end", "planned end", "end time", "finish", "end date time", "end datetime"],
        "duration_h": ["duration", "duration h", "duration hrs", "hours", "hrs", "duration hours", "effort"],
        "dependency": ["dependency", "depends on", "predecessor", "predecessors"],
        "checkpoint": ["checkpoint", "go no go", "gate", "control", "sign off", "signoff"],
        "status": ["status", "state"],
        "comments": ["comments", "comment", "notes", "remarks"],
    },
    "tests": {
        "id": ["id", "script id", "test id", "test case id", "tc id", "test case", "case id", "scenario id"],
        "module": ["module", "area", "process area", "workstream", "stream"],
        "scenario": ["scenario", "test scenario", "test case name", "title", "description", "test description", "process", "test name"],
        "step": ["step", "step no", "step #", "#", "seq"],
        "action": ["action", "step description", "test step", "steps", "procedure", "step action", "instructions"],
        "expected": ["expected", "expected result", "expected results", "expected outcome", "result expected"],
        "author": ["author", "prepared by", "written by"],
        "executor": ["executor", "tester", "executed by", "test executor", "assigned to"],
        "data": ["test data", "data", "input data"],
    },
    "qadri": {
        "id": ["id", "ref", "#", "no", "qadri id", "raid id"],
        "type": ["type", "category", "qadri type", "raid type"],
        "description": ["description", "item", "title", "issue", "risk", "summary", "details"],
        "priority": ["priority", "prio", "severity", "impact", "rating"],
        "owner": ["owner", "assigned to", "responsible", "action owner"],
        "due": ["due", "due date", "target date", "target"],
        "status": ["status", "state"],
        "module": ["module", "area", "workstream"],
        "sap_note": ["sap note", "sap notes", "note", "notes", "kba"],
        "resolution": ["resolution", "mitigation", "response", "action plan", "comments", "update"],
    },
    "sap_notes": {
        "number": ["number", "note", "note #", "note number", "sap note", "kba", "note no"],
        "title": ["title", "description", "short text"],
        "component": ["component", "app component", "application component"],
        "qadri_id": ["qadri", "qadri id", "issue id", "linked item"],
        "relevance": ["relevance", "reason", "why"],
        "resolution": ["resolution", "solution", "action"],
        "system": ["system", "implemented in", "systems"],
        "status": ["status"],
    },
    "milestones": {
        "name": ["milestone", "name", "milestone name", "deliverable", "description", "phase", "gate"],
        "type": ["type", "category"],
        "date": ["date", "due", "due date", "planned date", "target date", "end", "end date", "finish"],
        "start": ["start", "start date"],
        "criteria": ["criteria", "acceptance criteria", "exit criteria", "acceptance"],
        "approver": ["approver", "approved by", "owner", "sign off by"],
        "payment_pct": ["payment", "payment %", "payment pct", "% payment", "billing %", "invoice %"],
        "amount": ["amount", "value", "fee", "payment amount"],
    },
    "ricefw": {
        "id": ["id", "object id", "ricefw id", "ref", "#"],
        "type": ["type", "object type", "ricefw type", "ricefw", "category"],
        "description": ["description", "object", "name", "title", "object name", "requirement"],
        "module": ["module", "area", "workstream"],
        "complexity": ["complexity", "size", "t shirt", "tshirt", "effort class"],
    },
    "status": {
        "id": ["id", "task id", "wbs"],
        "task": ["task", "task name", "activity", "description"],
        "owner": ["owner", "resource", "name"],
        "status": ["status"],
        "pct": ["pct", "% complete", "percent complete", "progress", "%"],
        "actual_hours": ["actual hours", "actual hrs", "actual", "hours spent", "spent", "hours"],
        "completed_on": ["completed on", "completion date", "actual end", "actual finish", "done on"],
    },
}
AI_WAIT = 90   # seconds to wait for a free AI before the rule-based builder answers
REQUIRED = {"plan": "task", "cutover": "activity", "tests": "scenario", "qadri": "description",
            "sap_notes": "number", "milestones": "name", "ricefw": "description", "status": "status"}


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9%#]+", " ", str(s or "").lower()).strip()


# ---------------------------------------------------------------------------
# Reading files into tables
# ---------------------------------------------------------------------------
def tables(filename: str, data: bytes) -> list[list[list]]:
    """Every sheet / CSV / Word table as a list of rows; [] when the file has no tables."""
    name = (filename or "").lower()
    out = []
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), data_only=True)
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            rows = [list(r) for r in ws.iter_rows(values_only=True) if any(v not in (None, "") for v in r)]
            if rows:
                out.append(rows)
    elif name.endswith((".csv", ".tsv")):
        text = data.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text), delimiter="\t" if name.endswith(".tsv") else ","))
        out.append([r for r in rows if any(c.strip() for c in r)])
    elif name.endswith(".docx"):
        import docx
        for t in docx.Document(io.BytesIO(data)).tables:
            out.append([[c.text for c in row.cells] for row in t.rows])
    return out


def _header(rows, target):
    """(header row index, {field: column}) for the best-matching header row in the first 20 rows."""
    syn = COLS[target]
    best = (-1, {}, 0)
    for i, row in enumerate(rows[:20]):
        cells = [_norm(c) for c in row]
        mapping = {}
        for field, names in syn.items():
            for j, c in enumerate(cells):
                if c and j not in mapping.values() and (c in names or c.rstrip(" s") in names):
                    mapping[field] = j
                    break
        # second pass: headers like "Object Description" / "Planned Start Date (DD/MM)" contain a known name
        for field, names in syn.items():
            if field in mapping:
                continue
            for j, c in enumerate(cells):
                if c and j not in mapping.values() and len(c) < 40 and \
                        any(len(n) >= 4 and re.search(rf"\b{re.escape(n)}\b", c) for n in names):
                    mapping[field] = j
                    break
        if len(mapping) > best[2]:
            best = (i, mapping, len(mapping))
    i, mapping, score = best
    return (i, mapping) if score >= 2 else (-1, {})


def parse_table(filename: str, data: bytes, target: str):
    """Rows as dicts with our field names, from the first sheet/table that looks like this target, else None."""
    for rows in tables(filename, data):
        i, mapping = _header(rows, target)
        if i < 0 or REQUIRED[target] not in mapping:
            continue
        recs = []
        for row in rows[i + 1:]:
            rec = {f: (row[j] if j < len(row) else None) for f, j in mapping.items()}
            if any(v not in (None, "") for v in rec.values()):
                recs.append(rec)
        if recs:
            return recs
    return None


# ---------------------------------------------------------------------------
# Value clean-up
# ---------------------------------------------------------------------------
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y", "%b %d %Y",
                "%d-%b-%y", "%d/%m/%y", "%m/%d/%y", "%Y/%m/%d", "%d %B %Y", "%B %d %Y")


def _date(v) -> str:
    if v in (None, ""):
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, (int, float)) and 20000 < v < 80000:   # Excel serial
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(v))).isoformat()
    s = re.sub(r"^[A-Za-z]{3},?\s+", "", str(v).strip()).replace(",", "")
    s = s.split("T")[0].split(" ")[0] if re.match(r"\d{4}-\d\d-\d\d", s) else s
    for f in DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f).date().isoformat()
        except ValueError:
            continue
    return ""


def _datetime(v) -> str:
    if v in (None, ""):
        return ""
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, dt.time):
        return v.strftime("%H:%M")
    s = str(v).strip()
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M", "%d-%m-%Y %H:%M",
              "%d-%b-%Y %H:%M", "%d.%m.%Y %H:%M"):
        try:
            return dt.datetime.strptime(s, f).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    d = _date(v)
    return d or s


def _num(v, default=0.0) -> float:
    if v in (None, ""):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dt.time):
        return v.hour + v.minute / 60
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", ""))
    if not m:
        return default
    n = float(m.group())
    s = str(v).lower()
    if "min" in s:
        n /= 60
    elif re.search(r"\bd(ay)?s?\b", s):
        n *= 8
    return n


def _pct(v) -> int:
    if v in (None, ""):
        return 0
    n = _num(v)
    return int(round(n * 100 if 0 < n <= 1 and not str(v).strip().endswith("%") and "." in str(v) else n))


def _status(v, pct=0) -> str:
    s = _norm(v)
    if not s:
        return "Completed" if pct >= 100 else ("In Progress" if pct > 0 else "Not Started")
    if s in ("not started", "new", "open", "planned", "todo", "to do", "pending", "yet to start", "not yet started"):
        return "Not Started"
    for opt, keys in (("Completed", ("complete", "done", "closed", "finished", "green")),
                      ("In Progress", ("progress", "wip", "ongoing", "started", "amber", "active")),
                      ("On Hold", ("hold", "blocked", "paused", "red")), ("Cancelled", ("cancel", "dropped", "n a"))):
        if any(k in s for k in keys):
            return opt
    return "Not Started"


def _txt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


ROLE_WORDS = [("CUST_SPONSOR", ("sponsor", "steering")), ("CUST_PM", ("customer pm", "client pm", "customer project")),
              ("CUST_KU", ("key user", "business", "process owner", "customer", "client")), ("CUST_IT", ("customer it", "client it")),
              ("DM", ("delivery manager", "engagement")), ("PM", ("project manager", "pmo", "pm")),
              ("SA", ("architect",)), ("BASIS", ("basis", "infra", "dba", "hana")), ("SEC", ("security", "grc", "role")),
              ("DATA", ("data", "migration", "load")), ("TEST", ("test", "qa")),
              ("TECH", ("abap", "developer", "technical", "integration", "cpi", "interface", "dev")),
              ("FUNC", ("functional", "consultant", "config", "fi", "co", "mm", "sd"))]


def role_code(text: str, task: str = "") -> str:
    t = f" {_norm(text)} "
    if _norm(text).upper() in K.ROLES:
        return _norm(text).upper()
    for code, name in K.ROLES.items():
        if _norm(name) and _norm(name) in t:
            return code
    for code, words in ROLE_WORDS:
        if any(f" {w} " in t for w in words):
            return code
    tt = f" {_norm(task)} "
    for code, words in ROLE_WORDS[5:]:
        if any(f" {w} " in tt for w in words):
            return code
    return "FUNC"


def _owner(p, owner, role_text, task="", module=None):
    """Keep a named owner; resolve from role (+module) when the draft gives only a role or nothing."""
    owner = _txt(owner)
    names = {r.get("name"): r for r in p.get("resources", [])}
    code = role_code(role_text or ("" if owner in names else owner), task)
    if owner and owner in names:
        return owner, names[owner].get("org", "Vendor"), K.ROLES.get(names[owner].get("role"), role_text or "")
    if owner and not role_text and owner.upper() not in K.ROLES and not any(w in _norm(owner) for _, ws in ROLE_WORDS for w in ws):
        return owner, "Customer" if "customer" in _norm(owner) else "Vendor", K.ROLES.get(code)
    o, org = E.resolve_owner(p, code, module)
    return o, org, K.ROLES.get(code)


# ---------------------------------------------------------------------------
# Normalising rows into the project's own shapes
# ---------------------------------------------------------------------------
def to_tasks(p, recs, start_index=1):
    info = p["info"]
    hpd = float(info.get("hours_per_day") or 8)
    pstart = E.d(info.get("start_date")) or dt.date.today()
    out, phase = [], ""
    for n, r in enumerate(recs, start=start_index):
        name = _txt(r.get("task"))
        if not name:
            continue
        has_dates = r.get("start") not in (None, "") or r.get("end") not in (None, "")
        if not has_dates and not _txt(r.get("owner")) and not r.get("effort_hours") and not r.get("phase"):
            phase = name          # a summary / heading row
            continue
        start = E.d(_date(r.get("start"))) or E.d(_date(r.get("end"))) or pstart
        end = E.d(_date(r.get("end"))) or start
        if end < start:
            end = start
        hours = _num(r.get("effort_hours")) or _num(r.get("effort_days")) * hpd
        days = len(E.workdays_between(start, end)) or 1
        if not hours:
            hours = days * hpd
        module = _txt(r.get("workstream"))
        mod = module if module in K.SAP_MODULES else None
        owner, org, role = _owner(p, r.get("owner"), _txt(r.get("role")), name, mod)
        pct = _pct(r.get("pct"))
        status = _status(r.get("status"), pct)
        ms = _norm(r.get("milestone")) in ("yes", "y", "true", "1", "x", "milestone") or \
            (start == end and any(k in name.lower() for k in ("gate", "go-live", "go live", "sign-off", "sign off", "milestone")))
        out.append({
            "id": _txt(r.get("id")) or f"T{n:03d}", "phase": _txt(r.get("phase")) or phase or "Plan",
            "workstream": module or role, "task": name, "role": role, "owner": owner, "org": org,
            "start": E.iso(start), "end": E.iso(end), "duration_days": days, "effort_hours": round(hours, 1),
            "deliverable": _txt(r.get("deliverable")), "milestone": "Yes" if ms else "",
            "status": status, "pct": 100 if status == "Completed" else pct, "actual_hours": "",
            "completed_on": E.iso(end) if status == "Completed" else "",
            "comments": " ".join(x for x in (_txt(r.get("comments")),
                                             f"Pred: {_txt(r.get('predecessor'))}" if _txt(r.get("predecessor")) else "") if x),
        })
    return out


def to_cutover(p, recs, start_seq=1):
    out, stage = [], ""
    t0 = dt.datetime.combine(E.go_live_date(p), dt.time(8, 0)) - dt.timedelta(days=3)
    clock = t0
    for r in recs:
        act = _txt(r.get("activity"))
        if not act:
            continue
        has_detail = any(_txt(r.get(k)) for k in ("owner", "start", "end", "duration_h", "system"))
        if not has_detail and not _txt(r.get("stage")) and len(recs) > 3:
            stage = act
            continue
        dur = _num(r.get("duration_h"))
        start = _datetime(r.get("start"))
        end = _datetime(r.get("end"))
        if start and len(start) == 5 and end and len(end) == 5:      # times only
            start, end = f"{clock:%Y-%m-%d} {start}", f"{clock:%Y-%m-%d} {end}"
        if not start:
            start = clock.strftime("%Y-%m-%d %H:%M")
        try:
            sdt = dt.datetime.strptime(start[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            sdt = clock
        if not end:
            end = (sdt + dt.timedelta(hours=dur or 1)).strftime("%Y-%m-%d %H:%M")
        try:
            edt = dt.datetime.strptime(end[:16], "%Y-%m-%d %H:%M")
            dur = dur or round((edt - sdt).total_seconds() / 3600, 2)
            clock = max(clock, edt)
        except ValueError:
            pass
        owner, org, _ = _owner(p, r.get("owner"), "", act)
        cp = _txt(r.get("checkpoint"))
        if not cp and re.search(r"go\s*/?\s*no[\s-]*go|sign[\s-]?off|checkpoint", act, re.I):
            cp = "GO/NO-GO"
        out.append({"seq": len(out) + start_seq, "stage": _txt(r.get("stage")) or stage or "Cutover",
                    "activity": act, "system": _txt(r.get("system")), "owner": owner, "org": org,
                    "start": start, "end": end, "duration_h": dur or 1, "dependency": _txt(r.get("dependency")),
                    "checkpoint": cp, "status": _status(r.get("status")), "comments": _txt(r.get("comments"))})
    return out


def to_scripts(p, recs, level, start_n=1):
    own = p.get("test_ownership", {}).get(level, {})
    src = "Customer draft" if own.get("author") == "Customer" else "Draft"
    scripts, cur = [], None
    for r in recs:
        sid, scen = _txt(r.get("id")), _txt(r.get("scenario"))
        action = _txt(r.get("action"))
        new = (sid and (not cur or sid != cur["id"])) or (scen and (not cur or scen != cur["scenario"]) and not sid)
        if new:
            cur = {"id": sid or f"{level}-{start_n + len(scripts):03d}", "module": _txt(r.get("module")),
                   "scenario": scen or action or sid, "author": _txt(r.get("author")) or own.get("author", ""),
                   "executor": _txt(r.get("executor")) or own.get("executor", ""), "source": src,
                   "status": "Not Run", "steps": []}
            scripts.append(cur)
        if cur is None:
            continue
        if action or _txt(r.get("expected")):
            # one cell holding several numbered steps -> split
            parts = [x.strip() for x in re.split(r"\n+|(?<=\.)\s+(?=\d+[.)]\s)", action) if x.strip()] or [action]
            exp = _txt(r.get("expected"))
            for k, a in enumerate(parts):
                cur["steps"].append({"step": len(cur["steps"]) + 1, "action": re.sub(r"^\d+[.)]\s*", "", a),
                                     "expected": exp if k == len(parts) - 1 else "", "actual": "", "result": "",
                                     **({"data": _txt(r.get("data"))} if _txt(r.get("data")) else {})})
    for s in scripts:
        if not s["steps"]:
            s["steps"] = [{"step": 1, "action": s["scenario"], "expected": "", "actual": "", "result": ""}]
    return scripts


def to_qadri(p, recs, start_n=1):
    pm = E.resolve_owner(p, "PM")[0]
    out = []
    for r in recs:
        desc = _txt(r.get("description"))
        if not desc:
            continue
        typ = _txt(r.get("type")).title()
        typ = next((t for t in K.QADRI_TYPES if t.lower().startswith(typ.lower()[:4])), "") if typ else ""
        if not typ:
            low = desc.lower()
            typ = ("Risk" if re.search(r"\b(risk|may|might|could)\b", low) else "Question" if "?" in desc
                   else "Decision" if re.search(r"\b(decide|decision|approve|agree)\b", low) else
                   "Action" if re.search(r"\b(share|provide|send|prepare|complete|setup|set up)\b", low) else "Issue")
        pr = _norm(r.get("priority"))
        pr = "High" if pr.startswith(("h", "crit", "1", "very")) else "Low" if pr.startswith(("l", "3", "minor")) else "Medium"
        owner = _txt(r.get("owner")) or pm
        st = _norm(r.get("status"))
        out.append({"id": _txt(r.get("id")) or f"Q-{start_n + len(out):03d}", "type": typ, "description": desc,
                    "priority": pr, "owner": owner, "raised_by": pm, "raised_on": E.iso(dt.date.today()),
                    "due": _date(r.get("due")), "status": "Closed" if st.startswith(("clos", "done", "resol", "complete"))
                    else "In Progress" if "progress" in st else "Open", "sap_note": _txt(r.get("sap_note")),
                    "resolution": _txt(r.get("resolution")), "module": _txt(r.get("module"))})
    return out


def to_notes(recs):
    out = []
    for r in recs:
        num = re.sub(r"\D", "", _txt(r.get("number")))
        if not num:
            continue
        st = _txt(r.get("status"))
        out.append({"number": num, "title": _txt(r.get("title")), "component": _txt(r.get("component")),
                    "qadri_id": _txt(r.get("qadri_id")), "relevance": _txt(r.get("relevance")),
                    "resolution": _txt(r.get("resolution")), "system": _txt(r.get("system")),
                    "status": st if st in ("To Review", "Applicable", "Not Applicable", "Implemented") else "To Review",
                    "verified": "No"})
    return out


def to_milestones(recs):
    phases, ms = [], []
    for r in recs:
        name = _txt(r.get("name"))
        if not name:
            continue
        start, date = _date(r.get("start")), _date(r.get("date"))
        typ = _txt(r.get("type"))
        if start and date and start != date and "milestone" not in typ.lower():
            phases.append({"name": name, "start": start, "end": date})
            continue
        pay = _txt(r.get("payment_pct")).rstrip("%")
        ms.append({"name": name, "type": typ or ("Payment Milestone" if pay else "SOW Milestone"), "date": date or start,
                   "criteria": _txt(r.get("criteria")), "approver": _txt(r.get("approver")),
                   "status": "Planned", "payment_pct": pay})
    return phases, ms


def to_ricefw(recs):
    out = []
    for r in recs:
        desc = _txt(r.get("description"))
        if not desc:
            continue
        t = _txt(r.get("type")).upper()
        if t not in K.RICEFW_TYPES:
            t = next((k for k, v in K.RICEFW_TYPES.items() if t and v.upper().startswith(t[:4])), "")
        if not t:
            low = desc.lower()
            t = ("I" if re.search(r"interface|idoc|api|integration|file to|inbound|outbound", low) else
                 "C" if re.search(r"conversion|migration|load|upload", low) else
                 "F" if re.search(r"form|print|invoice layout|smartform|adobe", low) else
                 "W" if "workflow" in low else "X" if re.search(r"fiori|app|ui5", low) else
                 "R" if re.search(r"report|alv|list", low) else "E")
        c = _norm(r.get("complexity"))
        c = ("High" if c in ("l", "xl", "large") or c.startswith(("h", "comp", "very")) else
             "Low" if c in ("s", "xs", "small") or c.startswith(("lo", "simple", "easy")) else "Medium")
        out.append({"id": _txt(r.get("id")) or f"{t}-{len(out) + 1:03d}", "type": t, "description": desc,
                    "module": _txt(r.get("module")) or "Other", "complexity": c})
    return out


def apply_status(p, recs):
    by_id = {t["id"]: t for t in p.get("tasks", [])}
    by_name = {t["task"].lower(): t for t in p.get("tasks", [])}
    n = 0
    for r in recs:
        t = by_id.get(_txt(r.get("id"))) or by_name.get(_txt(r.get("task")).lower())
        if not t:
            continue
        pct = _pct(r.get("pct")) if r.get("pct") not in (None, "") else t.get("pct", 0)
        t["status"] = _status(r.get("status"), pct) if r.get("status") not in (None, "") else t["status"]
        t["pct"] = 100 if t["status"] == "Completed" else pct
        if _num(r.get("actual_hours")):
            t["actual_hours"] = _num(r.get("actual_hours"))
        if t["status"] == "Completed":
            t["completed_on"] = _date(r.get("completed_on")) or t.get("completed_on") or t["end"]
        n += 1
    return n


# ---------------------------------------------------------------------------
# AI path
# ---------------------------------------------------------------------------
_A = lambda item: {"type": "array", "items": item}  # noqa: E731
S, N = ai.S, ai.N
AI_SCHEMAS = {
    "plan": ai._obj({"tasks": _A(ai._obj({"phase": S, "workstream": S, "task": S, "role": S, "owner": S, "start": S,
                                          "end": S, "effort_hours": N, "deliverable": S, "milestone": S,
                                          "predecessor": S}))}),
    "cutover": ai._obj({"rows": _A(ai._obj({"stage": S, "activity": S, "system": S, "owner": S, "start": S, "end": S,
                                            "duration_h": N, "dependency": S, "checkpoint": S}))}),
    "tests": ai._obj({"rows": _A(ai._obj({"id": S, "module": S, "scenario": S, "action": S, "expected": S}))}),
    "qadri": ai._obj({"rows": _A(ai._obj({"type": {"type": "string", "enum": list(K.QADRI_TYPES)}, "description": S,
                                          "priority": {"type": "string", "enum": ["High", "Medium", "Low"]},
                                          "owner": S, "due": S, "module": S, "resolution": S}))}),
    "sap_notes": ai._obj({"rows": _A(ai._obj({"number": S, "title": S, "component": S, "qadri_id": S,
                                              "relevance": S, "resolution": S}))}),
    "milestones": ai._obj({"phases": _A(ai._obj({"name": S, "start": S, "end": S})),
                           "rows": _A(ai._obj({"name": S, "type": S, "date": S, "criteria": S, "approver": S,
                                               "payment_pct": S}))}),
    "ricefw": ai._obj({"modules": _A(ai._obj({"code": S, "size": {"type": "string", "enum": ["Small", "Medium", "Large"]}})),
                       "rows": _A(ai._obj({"id": S, "type": {"type": "string", "enum": list(K.RICEFW_TYPES)},
                                           "description": S, "module": S,
                                           "complexity": {"type": "string", "enum": ["Low", "Medium", "High"]}}))}),
    "status": ai._obj({"rows": _A(ai._obj({"id": S, "status": {"type": "string", "enum": list(K.STATUS_VALUES)},
                                           "pct": N, "actual_hours": N, "completed_on": S}))}),
}

AI_ASK = {
    "plan": """Produce a detailed, realistic project plan (work breakdown) for this project.
- If a draft plan is given, keep its tasks, order, owners and dates; clean it up, fill missing dates/effort/owners, and \
add clearly missing standard activities (quality gates, testing, cutover, hypercare) only where the draft has gaps.
- If only ideas are given, build the plan from them plus SAP delivery best practice for the stated methodology.
- Dates YYYY-MM-DD inside the project window; owner = a named team member from the context when the role matches, \
otherwise leave owner "" and give the role; milestone "Yes" for gates/sign-offs/go-live. 30-120 tasks.""",
    "cutover": """Produce a cutover runbook (hour-by-hour) for go-live.
- If a draft cutover plan is given, keep its steps and sequence; normalise times, fill owners/systems/durations, and add \
missing controls (backups, reconciliations, GO/NO-GO checkpoints, rollback) where clearly absent.
- If only ideas are given, build it from them plus SAP cutover best practice (pre-cutover, system lock, technical \
cutover, data loads, reconciliation, business validation, go/no-go, unlock, hypercare, rollback).
- start/end as "YYYY-MM-DD HH:MM" around the go-live date; checkpoint "GO/NO-GO" on decision points.""",
    "tests": """Produce {level} test scripts. Return one row per STEP: repeat id/module/scenario on each step of the same script.
- If draft scripts are given (possibly customer-provided), keep them and their IDs; split long procedures into steps \
and add expected results where missing.
- If only ideas are given, write complete scripts from them for the project's modules and RICEFW. IDs like {level}-001.""",
    "qadri": """Produce QADRI log items (Questions, Actions, Decisions, Risks, Issues) from the input. Each with a clear \
description, priority, an owner from the team when obvious, due date YYYY-MM-DD if stated, and a suggested resolution / \
mitigation from an SAP architect's view.""",
    "sap_notes": """List the SAP Notes / KBAs referenced in the input (number, title, component, relevance, resolution). \
Only include numbers that appear in the input or that you are highly confident about; never invent numbers.""",
    "milestones": """Produce the phase timeline (name, start, end) and contractual / payment milestones (name, date, \
acceptance criteria, approver, payment %) from the input. Dates YYYY-MM-DD; do not invent dates the input does not \
support - derive from durations relative to the project start where stated.""",
    "ricefw": """Produce the scope inventory: SAP modules in scope (code like FI, CO, MM, SD, EWM, BTP, CPI, ABAP...) with \
scope size, and every RICEFW object (Report, Interface, Conversion, Enhancement, Form, Workflow, X=Fiori/extension) with \
type, module and complexity.""",
    "status": """Map the progress update to task status changes. Use the task ids from <tasks>. Only include tasks the \
update actually mentions. completed_on YYYY-MM-DD when a task is done; actual_hours when hours are stated.""",
}


def _ai(p, target, filename, data, ideas, level="UT"):
    content = []
    if data:
        content += ai.document_blocks(filename, data)
    if ai.claude_available():
        ctx = ai.project_context(p)
    else:   # free models have small prompt limits: send only what this job needs
        ctx = json.dumps({"info": p.get("info"), "team": [f"{r.get('name')} - {K.ROLES.get(r.get('role'), r.get('role'))}"
                                                           f" {r.get('module') or ''} ({r.get('org')})" for r in p.get("resources", [])],
                          "modules": [m.get("code") for m in p.get("modules", [])],
                          "phases": [{"name": x["name"], "start": E.iso(x["start"]), "end": E.iso(x["end"])}
                                     for x in E.compute_phases(p)]}, default=str)
    extra = ""
    if target == "status":
        extra = "\n<tasks>\n" + "\n".join(f"{t['id']} | {t['task']} | {t['owner']} | {t['status']}"
                                          for t in p.get("tasks", [])) + "\n</tasks>"
    ask = AI_ASK[target].format(level=level)
    content.append({"type": "text", "text": f"<project_context>\n{ctx}\n</project_context>{extra}\n\n"
                                            + (f"<ideas>\n{ideas}\n</ideas>\n\n" if ideas else "") + ask})
    res = ai._json(ai.SYSTEM_ARCHITECT, [{"role": "user", "content": content}], AI_SCHEMAS[target],
                   effort="medium", max_tokens=32000)
    return res


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def run(p: dict, target: str, filename: str = "", data: bytes = b"", ideas: str = "",
        mode: str = "replace", level: str = "UT", use_ai: bool = True) -> dict:
    """Apply the input to the project. Returns {"how": "table"|"ai", "count": n, "message": str}."""
    if target not in COLS and target != "setup":
        raise ValueError(f"unknown target {target}")
    if not data and not (ideas or "").strip():
        raise ValueError("Upload a file or type your ideas first.")
    if target == "setup":
        return _setup(p, filename, data, ideas)

    recs, how = None, "table"
    if data and not ideas.strip():
        recs = parse_table(filename, data, target)
    note = ""
    if recs is None:
        res = None
        if use_ai and (ai.claude_available() or ai.ensure_free(wait=20)):
            # Hard wall-clock limit: a slow free model can trickle bytes for many minutes, which a socket
            # timeout never catches. After the limit the rules below take over (the AI thread is abandoned).
            import concurrent.futures as cf
            limit = 300 if ai.claude_available() else AI_WAIT
            pool = cf.ThreadPoolExecutor(max_workers=1)
            def job():
                ai._TL.limit = limit + 5      # the worker gives up (and closes the connection) right after us
                return _ai(p, target, filename, data, ideas, level)
            fut = pool.submit(job)
            try:
                res = fut.result(timeout=limit)
            except cf.TimeoutError:
                note = f" (the AI took longer than {limit // 60} min)"
            except ai.AIUnavailable as exc:
                note = f" (AI not available: {str(exc)[:140]})"
            except ValueError:
                note = " (the AI returned unreadable data)"
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
        else:
            note = " (no AI available)"
        if res is not None and (res.get("rows") or res.get("tasks") or res.get("phases")):
            how = "ai"
            recs = res.get("rows") or res.get("tasks") or []
        else:
            how, res = "rules", {}
            text = ideas
            if data:
                blocks = ai.document_blocks(filename, data)
                text = "\n".join(ai._block_text(b) for b in blocks) + "\n" + ideas
                text = re.sub(r"</?document[^>]*>", "", text)
            recs = _rules(p, target, text, level)
            if recs is None:
                raise ValueError("Could not read this input without AI" + note + ". Use an Excel/CSV with a header "
                                 "row (e.g. Task, Owner, Start, End), or write one item per line.")
        if target == "milestones":
            if res.get("phases"):
                good = [x for x in res["phases"] if _date(x.get("start")) and _date(x.get("end"))]
                if good:
                    p["phases"] = [{"name": x["name"], "start": _date(x["start"]), "end": _date(x["end"])} for x in good]
        if target == "ricefw":
            have = {m.get("code") for m in p.get("modules", [])}
            for m in res.get("modules", []):
                code = m.get("code")
                if code and code not in have:
                    p["modules"].append({"code": code if code in K.SAP_MODULES else "Other", "size": m.get("size") or "Medium"})
                    have.add(code)

    merge = mode == "merge"
    if target == "plan":
        start = len(p.get("tasks", [])) + 1 if merge else 1
        rows = to_tasks(p, recs, start)
        if merge:
            ids = {t["id"] for t in p["tasks"]}
            for t in rows:
                while t["id"] in ids:
                    t["id"] += "a"
                ids.add(t["id"])
        p["tasks"] = (p["tasks"] if merge else []) + rows
        p["plan_mode"] = "custom"
        n = len(rows)
    elif target == "cutover":
        rows = to_cutover(p, recs, len(p.get("cutover", [])) + 1 if merge else 1)
        p["cutover"] = (p.get("cutover", []) if merge else []) + rows
        n = len(rows)
    elif target == "tests":
        cur = p.setdefault("test_scripts", {}).get(level, [])
        rows = to_scripts(p, recs, level, len(cur) + 1 if merge else 1)
        p["test_scripts"][level] = (cur if merge else []) + rows
        n = len(rows)
    elif target == "qadri":
        cur = p.get("qadri", [])
        rows = to_qadri(p, recs, len(cur) + 1 if merge else 1)
        if merge:
            ids = {q["id"] for q in cur}
            for i, q in enumerate(rows):
                if q["id"] in ids:
                    q["id"] = f"Q-{len(cur) + i + 1:03d}"
        p["qadri"] = (cur if merge else []) + rows
        n = len(rows)
    elif target == "sap_notes":
        rows = to_notes(recs)
        cur = p.get("sap_notes", []) if merge else []
        have = {x.get("number") for x in cur}
        p["sap_notes"] = cur + [r for r in rows if r["number"] not in have]
        n = len(rows)
    elif target == "milestones":
        phases, ms = to_milestones(recs)
        if phases:
            p["phases"] = phases
        p["milestones"] = (p.get("milestones", []) if merge else []) + ms
        n = len(phases) + len(ms)
    elif target == "ricefw":
        rows = to_ricefw(recs)
        p["ricefw"] = (p.get("ricefw", []) if merge else []) + rows
        have = {m.get("code") for m in p.get("modules", [])}
        for r in rows:
            if r["module"] in K.SAP_MODULES and r["module"] not in have and r["module"] != "Other":
                p["modules"].append({"code": r["module"], "size": "Medium"})
                have.add(r["module"])
        n = len(rows)
    elif target == "status":
        n = apply_status(p, recs)
    noun = {"plan": "tasks", "cutover": "cutover steps", "tests": f"{level} scripts", "qadri": "QADRI items",
            "sap_notes": "SAP notes", "milestones": "phases/milestones", "ricefw": "RICEFW objects",
            "status": "task status updates"}[target]
    src = {"table": "read directly from your sheet", "ai": "generated by the AI architect",
           "rules": "built from your input with the standard SAP library" + note}[how]
    return {"how": how, "count": n, "message": f"{n} {noun} {src}" + (" (added)" if merge else "")}


def _rules(p, target, text, level):
    import ideas as I
    if target == "plan":
        got = I.plan_from_ideas(p, text)
        return got[0] if got else None
    if target == "cutover":
        return I.cutover_rows(p, text)
    if target == "tests":
        return I.test_rows(text, level)
    if target == "qadri":
        return I.qadri_rows(text)
    if target == "sap_notes":
        nums = re.findall(r"\b(\d{6,7})\b", text)
        return [{"number": n, "title": "", "relevance": "Mentioned in your input"} for n in dict.fromkeys(nums)] or None
    if target == "milestones":
        return I.milestone_rows(p, text)
    if target == "ricefw":
        return I.ricefw_rows(text)
    if target == "status":
        return I.status_rows(p, text)
    return None


def _setup(p, filename, data, ideas):
    import app as A   # merge logic lives with the SOW route
    applied = []
    if data:
        applied += A.merge_extract(p, ai.extract_sow(filename, data))
    if (ideas or "").strip():
        applied += A.merge_extract(p, ai.extract_sow("ideas.txt", ideas.encode()))
    return {"how": "ai", "count": len(applied), "message": f"Applied {len(applied)} item(s): " + "; ".join(applied[:12]),
            "applied": applied}

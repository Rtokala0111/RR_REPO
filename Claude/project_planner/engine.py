"""Planning engine: turns project inputs into phases, an ownership-based task plan,
milestones/stage gates, ROM estimate, cutover plan, test scripts and timesheets."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

import knowledge as K

DATE_FMT = "%Y-%m-%d"


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------
def d(value) -> dt.date | None:
    if not value:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.datetime.strptime(str(value)[:10], DATE_FMT).date()


def iso(value) -> str:
    return value.strftime(DATE_FMT) if value else ""


def next_workday(day: dt.date) -> dt.date:
    while day.weekday() >= 5:
        day += dt.timedelta(days=1)
    return day


def prev_workday(day: dt.date) -> dt.date:
    while day.weekday() >= 5:
        day -= dt.timedelta(days=1)
    return day


def workdays_between(start: dt.date, end: dt.date) -> list[dt.date]:
    days, cur = [], start
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)
    return days


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
def empty_project() -> dict:
    today = dt.date.today()
    return {
        "info": {
            "name": "", "customer": "", "sow_ref": "", "project_type": "SAP S/4HANA Implementation",
            "methodology": "SAP Activate", "start_date": iso(today), "end_date": iso(today + dt.timedelta(days=180)),
            "go_live": "", "currency": "USD", "hours_per_day": 8, "is_sap": True, "s_user": "",
            "landscape": "DEV-QAS-PRD", "summary": "",
        },
        "delivery_manager": {"name": "", "email": "", "phone": ""},
        "resources": [],
        "modules": [],
        "ricefw": [],
        "test_ownership": {
            "UT": {"author": "Vendor", "executor": "Vendor"},
            "SIT": {"author": "Vendor", "executor": "Vendor"},
            "UAT": {"author": "Vendor", "executor": "Customer"},
        },
        "phases": [],
        "milestones": [],
        "pcrs": [],
        "rom": {"contingency_pct": 15, "buffer_pct": 10, "rates": dict(K.DEFAULT_RATES),
                "overheads": dict(K.ROM_OVERHEADS), "assumptions": []},
        "tasks": [], "qadri": [], "sap_notes": [], "cutover": [],
        "test_scripts": {"UT": [], "SIT": [], "UAT": []},
    }


# ---------------------------------------------------------------------------
# Ownership resolution
# ---------------------------------------------------------------------------
def resolve_owner(project: dict, role: str, module: str | None = None, _seen=None) -> tuple[str, str]:
    """Return (owner name, organisation) for a role, preferring a module match."""
    _seen = _seen or set()
    res = project.get("resources", [])
    dm = project.get("delivery_manager", {})
    if role == "DM" and dm.get("name"):
        return dm["name"], "Vendor"
    matches = [r for r in res if r.get("role") == role]
    if module:
        mod = [r for r in matches
               if module.lower() in {x.strip().lower() for x in str(r.get("module", "")).replace("/", ",").split(",")}]
        if mod:
            matches = mod
    if matches:
        # pick least-loaded later; for now first match
        r = matches[0]
        return r.get("name", "TBD"), r.get("org", "Vendor")
    _seen.add(role)
    for fb in K.ROLE_FALLBACK.get(role, []):
        if fb not in _seen:
            name, org = resolve_owner(project, fb, module, _seen)
            if name != "TBD":
                return name, org
    if role == "PM" and dm.get("name"):
        return dm["name"], "Vendor"
    return "TBD", "Customer" if role.startswith("CUST") else "Vendor"


def _author_role(project: dict, level: str) -> str:
    own = project.get("test_ownership", {}).get(level, {})
    if own.get("author") == "Customer":
        return "CUST_KU"
    return "FUNC" if level == "UT" else "TEST"


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------
def compute_phases(project: dict) -> list[dict]:
    info = project["info"]
    explicit = [p for p in project.get("phases", []) if p.get("name") and p.get("start") and p.get("end")]
    if explicit:
        phases = [{"name": p["name"], "start": d(p["start"]), "end": d(p["end"])} for p in explicit]
    else:
        start, end = d(info["start_date"]), d(info["end_date"])
        template = K.METHODOLOGIES.get(info.get("methodology"), K.METHODOLOGIES["SAP Activate"])
        total = max((end - start).days, len(template))
        phases, cur = [], start
        for i, (name, share) in enumerate(template):
            span = max(1, round(total * share))
            p_end = end if i == len(template) - 1 else cur + dt.timedelta(days=span - 1)
            phases.append({"name": name, "start": cur, "end": p_end})
            cur = p_end + dt.timedelta(days=1)

    # Apply PCR schedule extensions: phases at/after the PCR date shift right.
    for pcr in sorted(project.get("pcrs", []), key=lambda p: p.get("date") or ""):
        ext = int(pcr.get("extend_days") or 0)
        pdate = d(pcr.get("date"))
        if not ext or not pdate:
            continue
        for ph in phases:
            if ph["start"] > pdate:
                ph["start"] += dt.timedelta(days=ext)
                ph["end"] += dt.timedelta(days=ext)
            elif ph["start"] <= pdate <= ph["end"]:
                ph["end"] += dt.timedelta(days=ext)
    for ph in phases:
        ph["start"], ph["end"] = next_workday(ph["start"]), prev_workday(ph["end"])
        if ph["end"] < ph["start"]:
            ph["end"] = ph["start"]
        b = K.PHASE_BUCKET.get(ph["name"], _guess_bucket(ph["name"]))
        buckets = b if isinstance(b, list) else [b]
        ph["bucket"] = buckets[-1]
        # sub-windows: first bucket gets 60% of the phase when split in two
        ph["windows"] = []
        cur, span = ph["start"], (ph["end"] - ph["start"]).days
        for i, bk in enumerate(buckets):
            if i == len(buckets) - 1:
                w_end = ph["end"]
            else:
                w_end = prev_workday(cur + dt.timedelta(days=max(1, int(span * 0.6))))
            ph["windows"].append({"bucket": bk, "start": cur, "end": w_end})
            cur = next_workday(w_end + dt.timedelta(days=1))
    return phases


def _guess_bucket(name: str) -> str:
    n = name.lower()
    for key, bucket in [("prep", "init"), ("init", "init"), ("kick", "init"), ("explor", "design"),
                        ("design", "design"), ("blueprint", "design"), ("realiz", "build"), ("build", "build"),
                        ("sprint", "build"), ("test", "test"), ("uat", "test"), ("sit", "test"),
                        ("deploy", "deploy"), ("cutover", "deploy"), ("go", "deploy"), ("hyper", "run"),
                        ("support", "run"), ("closure", "run")]:
        if key in n:
            return bucket
    return "build"


# ---------------------------------------------------------------------------
# Task plan
# ---------------------------------------------------------------------------
SIZE_FACTOR = {"Small": 0.6, "Medium": 1.0, "Large": 1.7}


def ricefw_days(item: dict) -> tuple[float, float]:
    norms = K.RICEFW_EFFORT_DAYS.get(item.get("type", "E"), K.RICEFW_EFFORT_DAYS["E"])
    return norms.get(item.get("complexity", "Medium"), norms["Medium"])


def build_tasks(project: dict) -> list[dict]:
    phases = compute_phases(project)
    modules = project.get("modules") or [{"code": "Other", "size": "Medium"}]
    hpd = float(project["info"].get("hours_per_day") or 8)
    previous = {t["id"]: t for t in project.get("tasks", [])}
    tasks: list[dict] = []
    seen_buckets = set()

    for pi, ph in enumerate(phases, start=1):
        counter = 0
        for wi, win in enumerate(ph["windows"]):
            bucket = win["bucket"]
            # A bucket used by several phases (e.g. sprints) repeats only the module-level work.
            repeat = bucket in seen_buckets
            seen_buckets.add(bucket)
            rows = []
            for (name, role, deliverable, per_module, hours) in K.TASK_TEMPLATES[bucket]:
                if repeat and not per_module:
                    continue
                if role.startswith("@"):
                    level = role[1:].split("_")[0]
                    role = _author_role(project, level)
                    if project["test_ownership"].get(level, {}).get("author") == "Customer":
                        name = f"{name} (Customer-provided - receive & review)"
                if per_module:
                    for m in modules:
                        code = m.get("code", "Other")
                        rows.append((name.format(m=code), role, deliverable, code,
                                     hours * SIZE_FACTOR.get(m.get("size", "Medium"), 1.0)))
                elif name == "RICEFW development":
                    for r in project.get("ricefw", []):
                        rows.append((f"Build {K.RICEFW_TYPES.get(r.get('type'), r.get('type'))}: "
                                     f"{r.get('id', '')} {r.get('description', '')}".strip(),
                                     "TECH", "Developed object", r.get("module"), ricefw_days(r)[1] * hpd))
                else:
                    rows.append((name, role, deliverable, None, hours))

            # PCR tasks land in the window that contains the PCR date.
            for pcr in project.get("pcrs", []):
                pdate = d(pcr.get("date"))
                if pdate and win["start"] <= pdate <= win["end"] + dt.timedelta(days=2):
                    rows.append((f"{pcr.get('id', 'PCR')}: {pcr.get('title', 'Change request')} - impact & delivery",
                                 "PM", "PCR delivery", None, float(pcr.get("added_effort_days") or 0) * hpd))

            w_start, w_end = win["start"], win["end"]
            span = max(1, (w_end - w_start).days)
            n = len(rows)
            for i, (name, role, deliverable, module, hours) in enumerate(rows):
                low = name.lower()
                is_gate = "quality gate" in low or low.startswith("go-live") or "go / no-go" in low
                if is_gate:
                    start = end = w_end
                else:
                    start = w_start + dt.timedelta(days=int(span * 0.7 * i / max(1, n)))
                    end = min(start + dt.timedelta(days=max(1, int(span * 0.45))), w_end)
                start, end = next_workday(start), prev_workday(end)
                if end < start:
                    end = start
                owner, org = resolve_owner(project, role, module)
                counter += 1
                tid = f"P{pi}.{counter:02d}"
                prev = previous.get(tid, {}) if previous.get(tid, {}).get("task") == name else {}
                tasks.append({
                    "id": tid, "phase": ph["name"], "workstream": module or K.ROLES.get(role, role),
                    "task": name, "role": K.ROLES.get(role, role), "owner": owner, "org": org,
                    "start": iso(start), "end": iso(end), "duration_days": len(workdays_between(start, end)),
                    "effort_hours": round(hours, 1), "deliverable": deliverable,
                    "milestone": "Yes" if is_gate else "",
                    "status": prev.get("status", "Not Started"), "pct": prev.get("pct", 0),
                    "actual_hours": prev.get("actual_hours", ""), "completed_on": prev.get("completed_on", ""),
                    "comments": prev.get("comments", ""),
                })
    return tasks


def build_milestones(project: dict) -> list[dict]:
    phases = compute_phases(project)
    out = []
    for ph in phases:
        out.append({"name": f"{ph['name']} phase complete", "type": "Phase", "date": iso(ph["end"]),
                    "criteria": "", "approver": "", "status": "Planned", "payment_pct": ""})
    done_buckets = set()
    for gate, bucket, criteria, role in K.STAGE_GATES:
        wins = [w for p in phases for w in p["windows"] if w["bucket"] == bucket]
        if not wins or bucket in done_buckets:
            continue
        done_buckets.add(bucket)
        owner, _ = resolve_owner(project, role)
        out.append({"name": gate, "type": "Stage Gate", "date": iso(wins[-1]["end"]), "criteria": criteria,
                    "approver": owner, "status": "Planned", "payment_pct": ""})
    go_live = go_live_date(project, phases)
    out.append({"name": "Go-Live", "type": "Key Milestone", "date": iso(go_live), "criteria": "Go decision approved",
                "approver": resolve_owner(project, "CUST_SPONSOR")[0], "status": "Planned", "payment_pct": ""})
    for m in project.get("milestones", []):  # SOW payment / contractual milestones
        if m.get("name"):
            out.append({"name": m["name"], "type": m.get("type") or "SOW Milestone", "date": m.get("date", ""),
                        "criteria": m.get("criteria", ""), "approver": m.get("approver", ""),
                        "status": m.get("status", "Planned"), "payment_pct": m.get("payment_pct", "")})
    return sorted(out, key=lambda x: x["date"] or "9999")


def go_live_date(project: dict, phases=None) -> dt.date:
    if project["info"].get("go_live"):
        return d(project["info"]["go_live"])
    phases = phases or compute_phases(project)
    run = [w for p in phases for w in p["windows"] if w["bucket"] == "run"]
    if run:
        return next_workday(run[0]["start"])
    return phases[-1]["end"]


# ---------------------------------------------------------------------------
# ROM estimate
# ---------------------------------------------------------------------------
def build_rom(project: dict) -> dict:
    rom_cfg = project.get("rom", {})
    rates = {**K.DEFAULT_RATES, **(rom_cfg.get("rates") or {})}
    overheads = {**K.ROM_OVERHEADS, **(rom_cfg.get("overheads") or {})}
    lines = []
    for m in project.get("modules", []):
        days = K.MODULE_CONFIG_DAYS.get(m.get("size", "Medium"), 30)
        lines.append({"category": "Functional", "item": f"Configuration & design - {m.get('code')}",
                      "detail": f"{m.get('size', 'Medium')} scope", "days": days})
    for r in project.get("ricefw", []):
        f_days, t_days = ricefw_days(r)
        label = f"{K.RICEFW_TYPES.get(r.get('type'), r.get('type'))} {r.get('id', '')} {r.get('description', '')}".strip()
        lines.append({"category": "Functional", "item": f"FS & test - {label}", "detail": r.get("complexity", "Medium"),
                      "days": f_days})
        lines.append({"category": "Technical", "item": f"Build & UT - {label}", "detail": r.get("complexity", "Medium"),
                      "days": t_days})
    for pcr in project.get("pcrs", []):
        if pcr.get("added_effort_days"):
            lines.append({"category": "Functional", "item": f"{pcr.get('id')}: {pcr.get('title', '')}",
                          "detail": "PCR", "days": float(pcr["added_effort_days"])})
    base = sum(l["days"] for l in lines)
    for name, pct in overheads.items():
        if pct:
            lines.append({"category": name, "item": name, "detail": f"{pct * 100:.0f}% of build",
                          "days": round(base * pct, 1)})
    for l in lines:
        l["rate"] = rates.get(l["category"], rates.get("Functional", 0))
        l["cost"] = round(l["days"] * l["rate"], 2)
    effort = sum(l["days"] for l in lines)
    cost = sum(l["cost"] for l in lines)
    cont = float(rom_cfg.get("contingency_pct", 15)) / 100
    buf = float(rom_cfg.get("buffer_pct", 10)) / 100
    by_cat = defaultdict(lambda: {"days": 0.0, "cost": 0.0})
    for l in lines:
        by_cat[l["category"]]["days"] += l["days"]
        by_cat[l["category"]]["cost"] += l["cost"]
    # Phase distribution of total effort.
    phases = compute_phases(project)
    tmpl = dict(K.METHODOLOGIES.get(project["info"].get("methodology"), K.METHODOLOGIES["SAP Activate"]))
    total_days = sum((p["end"] - p["start"]).days + 1 for p in phases) or 1
    by_phase = []
    for p in phases:
        share = tmpl.get(p["name"], ((p["end"] - p["start"]).days + 1) / total_days)
        by_phase.append({"phase": p["name"], "share": share})
    s = sum(x["share"] for x in by_phase) or 1
    for x in by_phase:
        x["share"] /= s
        x["days"] = round(effort * x["share"], 1)
    return {
        "lines": lines, "by_category": dict(by_cat), "by_phase": by_phase,
        "effort_days": round(effort, 1), "cost": round(cost, 2),
        "contingency_pct": cont * 100, "contingency_days": round(effort * cont, 1), "contingency_cost": round(cost * cont, 2),
        "buffer_pct": buf * 100, "buffer_days": round(effort * buf, 1), "buffer_cost": round(cost * buf, 2),
        "total_days": round(effort * (1 + cont + buf), 1), "total_cost": round(cost * (1 + cont + buf), 2),
        "low_days": round(effort * 0.85, 1), "high_days": round(effort * (1 + cont + buf) * 1.15, 1),
        "assumptions": rom_cfg.get("assumptions") or DEFAULT_ROM_ASSUMPTIONS,
        "currency": project["info"].get("currency", "USD"),
    }


DEFAULT_ROM_ASSUMPTIONS = [
    "ROM accuracy -25% / +50%; to be refined after Explore / design phase.",
    "Effort based on RICEFW counts & complexity and module scope size provided.",
    "Customer provides timely key-user availability (min. 50% during test phases).",
    "Infrastructure, licenses and third-party systems are customer responsibility.",
    "Contingency covers estimation risk; management buffer covers schedule/scope risk and is released via PCR.",
    "Rates are blended day rates; travel & expenses excluded.",
]


# ---------------------------------------------------------------------------
# Cutover plan
# ---------------------------------------------------------------------------
def build_cutover(project: dict) -> list[dict]:
    t0 = dt.datetime.combine(go_live_date(project), dt.time(8, 0))
    rows = []
    for i, (stage, act, system, role, offset, dur, gate) in enumerate(K.CUTOVER_TEMPLATE, start=1):
        owner, org = resolve_owner(project, role)
        start = t0 + dt.timedelta(hours=offset)
        rows.append({"seq": i, "stage": stage, "activity": act, "system": system, "owner": owner, "org": org,
                     "start": start.strftime("%Y-%m-%d %H:%M"),
                     "end": (start + dt.timedelta(hours=dur)).strftime("%Y-%m-%d %H:%M"),
                     "duration_h": dur, "dependency": f"{i - 1}" if i > 1 and stage != "Rollback" else "",
                     "checkpoint": "GO/NO-GO" if gate else "", "status": "Not Started", "comments": ""})
    return rows


# ---------------------------------------------------------------------------
# Test scripts (rule-based library; AI can replace/enrich these)
# ---------------------------------------------------------------------------
def build_test_scripts(project: dict) -> dict:
    own = project.get("test_ownership", {})
    codes = [m.get("code") for m in project.get("modules", [])]
    out = {"UT": [], "SIT": [], "UAT": []}

    def owner_for(level):
        o = own.get(level, {})
        author = resolve_owner(project, _author_role(project, level))[0]
        exec_role = "CUST_KU" if o.get("executor") == "Customer" else ("FUNC" if level == "UT" else "TEST")
        return author, resolve_owner(project, exec_role)[0], o.get("author", "Vendor")

    # UT: per module scenario + per RICEFW object
    author, executor, src = owner_for("UT")
    n = 0
    for code in codes:
        for sc in K.UT_SCENARIOS.get(code, []):
            n += 1
            out["UT"].append(_script(f"UT-{n:03d}", code, sc, [
                ("Log on to DEV/QAS with test user", "Logon successful"),
                (f"Execute: {sc}", "Transaction completes without error"),
                ("Verify document/postings created", "Document number generated; values as per config"),
                ("Capture evidence (screenshots)", "Evidence attached"),
            ], author, executor, src))
    for r in project.get("ricefw", []):
        n += 1
        label = f"{K.RICEFW_TYPES.get(r.get('type'), r.get('type'))} {r.get('id', '')} - {r.get('description', '')}"
        out["UT"].append(_script(f"UT-{n:03d}", r.get("module", ""), f"Unit test {label}", [
            ("Prepare test data per FS", "Test data available"),
            ("Execute object with positive case", "Output matches FS"),
            ("Execute negative / error case", "Error handled with correct message"),
            ("Check performance & authorisation", "Within limits; auth check enforced"),
        ], author, executor, src))

    author, executor, src = owner_for("SIT")
    n = 0
    for code, name, mods, steps in K.SIT_SCENARIOS:
        if codes and not set(mods) & set(codes):
            continue
        n += 1
        out["SIT"].append(_script(f"SIT-{n:03d}", "/".join(mods), f"{code} - {name} end-to-end",
                                  [(s, "Step completes; data flows to next step") for s in steps],
                                  author, executor, src))

    author, executor, src = owner_for("UAT")
    n = 0
    for s in out["SIT"]:
        n += 1
        out["UAT"].append(_script(f"UAT-{n:03d}", s["module"], s["scenario"].replace("end-to-end", "business acceptance"),
                                  [(st["action"], "Business outcome accepted by key user") for st in s["steps"]],
                                  author, executor, src))
    if src == "Customer":  # customer will provide UAT; keep tracker rows only
        for s in out["UAT"]:
            s["steps"] = [{"step": 1, "action": "Script to be provided by customer", "expected": "", "actual": "",
                           "result": ""}]
    return out


def _script(sid, module, scenario, steps, author, executor, source):
    return {"id": sid, "module": module, "scenario": scenario, "author": author, "executor": executor,
            "source": source, "status": "Not Run", "steps": [
                {"step": i, "action": a, "expected": e, "actual": "", "result": ""}
                for i, (a, e) in enumerate(steps, start=1)]}


# ---------------------------------------------------------------------------
# QADRI starter
# ---------------------------------------------------------------------------
def seed_qadri(project: dict) -> list[dict]:
    if project.get("qadri"):
        return project["qadri"]
    pm = resolve_owner(project, "PM")[0]
    cpm = resolve_owner(project, "CUST_PM")[0]
    today = iso(dt.date.today())
    starters = [
        ("Risk", "Key-user availability during Explore/UAT may be insufficient", "High", cpm),
        ("Risk", "Legacy data quality may delay data migration mocks", "High", resolve_owner(project, "DATA")[0]),
        ("Question", "Confirm SAP release / FPS level and Fiori launchpad strategy", "Medium", resolve_owner(project, "BASIS")[0]),
        ("Action", "Share organisational structure & chart of accounts", "Medium", cpm),
        ("Decision", "Approve test strategy and defect severity definitions", "Medium", cpm),
    ]
    return [{"id": f"Q-{i:03d}", "type": t, "description": desc, "priority": pr, "owner": own, "raised_by": pm,
             "raised_on": today, "due": "", "status": "Open", "sap_note": "", "resolution": "", "module": ""}
            for i, (t, desc, pr, own) in enumerate(starters, start=1)]


# ---------------------------------------------------------------------------
# Generate everything
# ---------------------------------------------------------------------------
def generate(project: dict, regenerate_scripts: bool = False) -> dict:
    # A plan imported from the user's draft (or written by the AI from ideas) is kept as given;
    # "Reset to generated plan" switches back to the template-driven plan.
    if project.get("plan_mode") != "custom" or not project.get("tasks"):
        project["tasks"] = build_tasks(project)
    project["cutover"] = project.get("cutover") or build_cutover(project)
    project["qadri"] = seed_qadri(project)
    ts = project.get("test_scripts") or {}
    if regenerate_scripts or not any(ts.get(k) for k in ("UT", "SIT", "UAT")):
        project["test_scripts"] = build_test_scripts(project)
    return project


# ---------------------------------------------------------------------------
# Timesheets from completed tasks
# ---------------------------------------------------------------------------
def build_timesheet(project: dict, include_in_progress: bool = False) -> list[dict]:
    """Spread hours of completed tasks across that task's working days per owner.
    Uses actual hours when entered, otherwise planned effort. In-progress tasks
    can optionally be included pro-rata to % complete."""
    rows = []
    for t in project.get("tasks", []):
        status = t.get("status")
        if status == "Completed":
            factor = 1.0
        elif include_in_progress and status == "In Progress":
            factor = float(t.get("pct") or 0) / 100
        else:
            continue
        hours = float(t.get("actual_hours") or 0) or float(t.get("effort_hours") or 0) * factor
        if hours <= 0:
            continue
        start = d(t.get("start"))
        end = d(t.get("completed_on")) or d(t.get("end"))
        if end < start:
            end = start
        days = workdays_between(start, end) or [start]
        per_day = hours / len(days)
        for day in days:
            rows.append({"resource": t.get("owner", "TBD"), "org": t.get("org", ""), "date": iso(day),
                         "week": f"{day.isocalendar()[0]}-W{day.isocalendar()[1]:02d}",
                         "task_id": t["id"], "phase": t["phase"], "task": t["task"],
                         "hours": round(per_day, 2), "status": status})
    rows.sort(key=lambda r: (r["resource"], r["date"], r["task_id"]))
    return rows

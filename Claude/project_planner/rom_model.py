"""ROM document model: create from a template (rescaled to any duration), from an
existing project plan, normalise, and compute effort / contingency / buffer."""
from __future__ import annotations

import copy
import datetime as dt
import math

import rom_templates as RT

DEFAULTS = {
    "vendor": "RSI Consult", "client": "", "date": "", "engagement_type": "Fixed Price",
    "delivery_channel": "Offshore (India)", "hours_per_week": 40, "hours_per_day": 8, "rate": 0, "currency": "USD",
    "contingency_pct": 10, "buffer_pct": 5, "background": "", "requested_change": "",
}
LIST_KEYS = ("current_target", "approach", "deliverables", "detailed_scope", "in_scope", "out_of_scope", "testing_scope",
             "client_scope", "plan", "staffing", "additional_scope", "rr", "vendor_team", "client_team", "risks",
             "environments", "test_stages")


def _resample(arr, n, fill=""):
    if not arr:
        return [fill] * n
    w = len(arr)
    return [arr[min(w - 1, int(i * w / n))] for i in range(n)]


def _scale_week(x, old, new, end=False):
    if old <= 1 or new == old:
        return max(1, min(new, int(x)))
    f = (x - 1) / (old - 1) * (new - 1) + 1
    return max(1, min(new, math.ceil(f) if end else math.floor(f)))


def set_weeks(doc: dict, n: int) -> dict:
    """Change duration: rescale plan bars, environment/test rows and staffing."""
    n = max(1, int(n))
    old = int(doc.get("weeks") or n)
    if n == old:
        return doc
    for _, tasks in doc["plan"]:
        for t in tasks:
            t["start"] = _scale_week(t["start"], old, n)
            t["end"] = max(t["start"], _scale_week(t["end"], old, n, end=True))
    doc["environments"] = _resample(doc["environments"], n)
    doc["test_stages"] = _resample(doc["test_stages"], n)
    for row in doc["staffing"]:
        row[1] = _resample(row[1], n, 0)
    doc["weeks"] = n
    return doc


def from_template(key: str, **over) -> dict:
    t = copy.deepcopy(RT.TEMPLATES[key])
    doc = {**DEFAULTS, **{k: v for k, v in t.items() if k not in ("name",)}}
    doc["template"] = key
    doc["client_team"] = [list(x) for x in RT.COMMON_CLIENT_TEAM]
    doc["rr"] = [list(x) for x in doc["rr"]]
    doc["date"] = dt.date.today().strftime("%B %Y")
    weeks = over.pop("weeks", None)
    doc.update({k: v for k, v in over.items() if v not in (None, "")})
    doc = normalise(doc)
    if weeks:
        set_weeks(doc, int(weeks))
    return doc


def from_project(project: dict) -> dict:
    """Build a ROM from the planner's project: phases → week bars, resources → staffing."""
    import engine as E
    import knowledge as K
    info = project["info"]
    phases = E.compute_phases(project)
    start = phases[0]["start"]
    weeks = max(1, math.ceil(((phases[-1]["end"] - start).days + 1) / 7))
    wk = lambda d: min(weeks, (d - start).days // 7 + 1)
    plan = []
    for ph in phases:
        tasks = [t for t in project.get("tasks", []) if t["phase"] == ph["name"]]
        groups = {}
        for t in tasks:
            groups.setdefault(t["role"], []).append(t)
        rows = []
        for role, ts in groups.items():
            s = min(wk(E.d(t["start"])) for t in ts)
            e = max(wk(E.d(t["end"])) for t in ts)
            names = "; ".join(dict.fromkeys(t["task"].split(" - ")[0] for t in ts))
            rows.append({"owner": role, "task": names[:160], "start": s, "end": e,
                         "kind": "func" if ("Functional" in role or "Customer" in role or "Test" in role) else "tech"})
        plan.append([ph["name"], rows])
    staffing = []
    dm = project.get("delivery_manager", {})
    if dm.get("name"):
        staffing.append([f"Delivery Manager - {dm['name']}", [0.1] * weeks])
    for r in project.get("resources", []):
        if r.get("org") == "Customer":
            continue
        alloc = float(r.get("allocation") or 100) / 100
        role = K.ROLES.get(r.get("role"), r.get("role"))
        staffing.append([f"{role} - {r.get('name')}" + (f" ({r['module']})" if r.get("module") else ""), [alloc] * weeks])
    env, tst = [], []
    for i in range(weeks):
        d = start + dt.timedelta(days=7 * i)
        ph = next((p for p in phases if p["start"] <= d + dt.timedelta(days=6) and p["end"] >= d), phases[-1])
        env.append(ph["name"][:8].upper())
        tst.append("SIT" if ph.get("bucket") == "test" else "")
    rom = project.get("rom", {})
    doc = {**DEFAULTS, "template": "project", "title": info.get("name") or "Project", "client": info.get("customer", ""),
           "date": dt.date.today().strftime("%B %Y"), "weeks": weeks, "currency": info.get("currency", "USD"),
           "contingency_pct": rom.get("contingency_pct", 10), "buffer_pct": rom.get("buffer_pct", 5),
           "overall_scope": info.get("summary") or info.get("project_type", ""), "current_target": [],
           "approach": [[p["name"], [t["task"] for t in tasks][:3]] for p, (_, tasks) in zip(phases, plan)][:3],
           "deliverables": list(dict.fromkeys(t["deliverable"] for t in project.get("tasks", []) if t.get("deliverable")))[:12],
           "detailed_scope": [[n, [t["task"] for t in ts]] for n, ts in plan],
           "in_scope": [f"{m.get('code')} ({m.get('size')})" for m in project.get("modules", [])] +
                       [f"{r.get('id')} {r.get('description')}" for r in project.get("ricefw", [])],
           "out_of_scope": [], "testing_scope": [f"{lvl}: authored by {o.get('author')}, executed by {o.get('executor')}"
                                                 for lvl, o in project.get("test_ownership", {}).items()],
           "client_scope": RT.COMMON_CLIENT_SCOPE, "assumptions": {"General": RT.COMMON_GENERAL, "Technical": [], "Testing": RT.COMMON_TESTING},
           "environments": env, "test_stages": tst, "plan": plan, "staffing": staffing, "additional_scope": [],
           "rr": [list(x) for x in RT.COMMON_RR], "vendor_team": [], "client_team": [list(x) for x in RT.COMMON_CLIENT_TEAM], "risks": []}
    return normalise(doc)


def normalise(doc: dict) -> dict:
    for k, v in DEFAULTS.items():
        doc.setdefault(k, v)
    for k in LIST_KEYS:
        doc.setdefault(k, [])
    doc.setdefault("assumptions", {"General": [], "Technical": [], "Testing": []})
    n = int(doc.get("weeks") or max([len(r[1]) for r in doc["staffing"]] + [1]))
    doc["weeks"] = n
    doc["environments"] = (list(doc["environments"]) + [""] * n)[:n]
    doc["test_stages"] = (list(doc["test_stages"]) + [""] * n)[:n]
    for row in doc["staffing"]:
        row[1] = [float(x or 0) for x in (list(row[1]) + [0] * n)[:n]]
    for _, tasks in doc["plan"]:
        for t in tasks:
            t["start"] = max(1, min(n, int(t.get("start") or 1)))
            t["end"] = max(t["start"], min(n, int(t.get("end") or t["start"])))
            t.setdefault("kind", "tech")
            t.setdefault("owner", "")
    return doc


def compute(doc: dict) -> dict:
    hpw = float(doc.get("hours_per_week") or 40)
    hpd = float(doc.get("hours_per_day") or 8)
    roles = [{"role": r, "fte": f, "hours": round(sum(f) * hpw, 1)} for r, f in doc["staffing"]]
    base = sum(r["hours"] for r in roles)
    cont = base * float(doc.get("contingency_pct") or 0) / 100
    buf = base * float(doc.get("buffer_pct") or 0) / 100
    total = base + cont + buf
    weekly = [sum(r[1][i] for r in doc["staffing"]) * hpw for i in range(doc["weeks"])]
    # Work packages: spread each week's hours across the phases active that week.
    phase_weeks = {name: {w for t in tasks for w in range(t["start"], t["end"] + 1)} for name, tasks in doc["plan"]}
    wp = {name: 0.0 for name in phase_weeks}
    unassigned = 0.0
    for i, h in enumerate(weekly, start=1):
        active = [p for p, ws in phase_weeks.items() if i in ws]
        if not active:
            unassigned += h
            continue
        for p in active:
            wp[p] += h / len(active)
    packages = [{"package": p, "hours": round(h, 1), "days": round(h / hpd, 1)} for p, h in wp.items()]
    if unassigned:
        packages.append({"package": "Unscheduled weeks", "hours": round(unassigned, 1), "days": round(unassigned / hpd, 1)})
    add_hours = sum(float(a[2]) for a in doc.get("additional_scope", []) if str(a[2]).replace(".", "", 1).isdigit())
    rate = float(doc.get("rate") or 0)
    return {
        "roles": roles, "weekly_hours": weekly, "base_hours": round(base, 1), "contingency_hours": round(cont, 1),
        "buffer_hours": round(buf, 1), "total_hours": round(total, 1), "base_days": round(base / hpd, 1),
        "total_days": round(total / hpd, 1), "packages": packages, "additional_hours": round(add_hours, 1),
        "range_days": [round(base / hpd * 0.9, 1), round(total / hpd * 1.1, 1)],
        "base_cost": round(base * rate, 2) if rate else None, "total_cost": round(total * rate, 2) if rate else None,
    }

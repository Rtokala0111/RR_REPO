"""Project Planner - local web app.

Run:  python app.py   then open http://127.0.0.1:5050
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import uuid

from flask import Flask, jsonify, request, send_file, send_from_directory

import ai
import config
import engine as E
import excel_writer as X
import knowledge as K
import rom_docx
import rom_excel
import rom_model as RM
import rom_pptx
import rom_templates as RT

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECTS = os.path.join(config.DATA_DIR, "projects")
os.makedirs(PROJECTS, exist_ok=True)

app = Flask(__name__, static_folder=os.path.join(BASE, "static"))
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------
def _path(pid: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", pid or ""):
        raise ValueError("bad id")
    return os.path.join(PROJECTS, f"{pid}.json")


def load(pid: str) -> dict:
    with open(_path(pid), encoding="utf-8") as f:
        p = json.load(f)
    base = E.empty_project()
    for k, v in base.items():  # forward-compatible defaults
        p.setdefault(k, v)
    return p


def save(pid: str, project: dict) -> None:
    project["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    with open(_path(pid), "w", encoding="utf-8") as f:
        json.dump(project, f, indent=1, default=str)


def err(msg, code=400):
    return jsonify({"error": msg}), code


@app.errorhandler(ai.AIUnavailable)
def _ai_err(exc):
    return err(str(exc), 503)


@app.errorhandler(ValueError)
def _bad(exc):
    return err(str(exc) or "Bad request", 400)


@app.before_request
def _same_origin_only():
    """Block other websites open in your browser from changing projects or settings.

    The API accepts JSON sent as text/plain (get_json(force=True)), which browsers send cross-site without a CORS
    check, so writes must come from this app's own page."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("Origin") or request.headers.get("Referer") or ""
        if origin and not re.match(rf"^https?://(127\.0\.0\.1|localhost)(:{request.host.split(':')[-1]})?(/|$)", origin):
            return err("Cross-site request blocked", 403)


@app.errorhandler(FileNotFoundError)
def _nf(_):
    return err("Project not found", 404)


# ---------------------------------------------------------------------------
# pages / meta
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/meta")
def meta():
    return jsonify({
        "roles": K.ROLES, "modules": K.SAP_MODULES, "methodologies": list(K.METHODOLOGIES),
        "ricefw_types": K.RICEFW_TYPES, "statuses": K.STATUS_VALUES, "qadri_types": K.QADRI_TYPES,
        "ai": ai.available(), "model": (config.get("model") or "claude-opus-5-5") if ai.claude_available()
        else "free AIs via OmniAI",
    })


@app.route("/api/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        body = request.get_json(force=True)
        vals = {"model": body.get("model") or None, "fallbacks": bool(body.get("fallbacks", True))}
        if body.get("api_key"):
            vals["api_key"] = body["api_key"].strip()
        if body.get("clear_key"):
            cfg = config.load()
            cfg.pop("api_key", None)
            os.makedirs(config.DATA_DIR, exist_ok=True)
            with open(config.PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        config.save(vals)
    cfg = config.load()
    return jsonify({"model": cfg.get("model") or "claude-opus-5-5", "fallbacks": cfg.get("fallbacks", True),
                    "has_key": bool(cfg.get("api_key")), "ai": ai.available(),
                    "claude": ai.claude_available(), "free": ai.free_available()})


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------
@app.get("/api/projects")
def list_projects():
    out = []
    for fn in sorted(os.listdir(PROJECTS)):
        if fn.endswith(".json"):
            try:
                p = load(fn[:-5])
                out.append({"id": fn[:-5], "name": p["info"].get("name"), "customer": p["info"].get("customer"),
                            "updated": p.get("updated", "")})
            except (json.JSONDecodeError, KeyError):
                continue
    return jsonify(sorted(out, key=lambda x: x["updated"], reverse=True))


@app.post("/api/projects")
def create_project():
    body = request.get_json(silent=True) or {}
    p = E.empty_project()
    if body.get("sample"):
        with open(os.path.join(BASE, "samples", "sample_project.json"), encoding="utf-8") as f:
            p.update(json.load(f))
    pid = uuid.uuid4().hex[:10]
    p["info"]["name"] = body.get("name") or p["info"]["name"] or "New project"
    E.generate(p)
    save(pid, p)
    return jsonify({"id": pid})


@app.get("/api/projects/<pid>")
def get_project(pid):
    return jsonify(_view(load(pid)))


def _view(p):
    phases = E.compute_phases(p)
    return {**p, "computed": {
        "phases": [{"name": x["name"], "start": E.iso(x["start"]), "end": E.iso(x["end"])} for x in phases],
        "milestones": E.build_milestones(p), "rom": E.build_rom(p), "go_live": E.iso(E.go_live_date(p, phases)),
    }}


INPUT_KEYS = ("info", "delivery_manager", "resources", "modules", "ricefw", "test_ownership", "phases",
              "milestones", "pcrs", "rom")


@app.put("/api/projects/<pid>")
def update_project(pid):
    p = load(pid)
    body = request.get_json(force=True)
    old_own = json.dumps(p.get("test_ownership"))
    for k in INPUT_KEYS:
        if k in body:
            p[k] = body[k]
    regen_scripts = body.get("regenerate_scripts") or json.dumps(p.get("test_ownership")) != old_own
    if body.get("regenerate_cutover"):
        p["cutover"] = []
    E.generate(p, regenerate_scripts=bool(regen_scripts))
    save(pid, p)
    return jsonify(_view(p))


@app.delete("/api/projects/<pid>")
def delete_project(pid):
    os.remove(_path(pid))
    return jsonify({"ok": True})


@app.patch("/api/projects/<pid>/tasks")
def patch_tasks(pid):
    p = load(pid)
    by_id = {t["id"]: t for t in p["tasks"]}
    for upd in request.get_json(force=True):
        t = by_id.get(upd.get("id"))
        if not t:
            continue
        for k in ("status", "pct", "actual_hours", "completed_on", "comments", "owner"):
            if k in upd:
                t[k] = upd[k]
        if t.get("status") == "Completed":
            t["pct"] = 100
            t["completed_on"] = t.get("completed_on") or t["end"]
    save(pid, p)
    return jsonify({"ok": True})


@app.put("/api/projects/<pid>/<section>")
def put_section(pid, section):
    if section not in ("qadri", "sap_notes", "cutover", "test_scripts"):
        return err("unknown section")
    p = load(pid)
    p[section] = request.get_json(force=True)
    save(pid, p)
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# excel
# ---------------------------------------------------------------------------
def _fname(p, suffix):
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", p["info"].get("name") or "project").strip("_")
    return f"{base}_{suffix}_{dt.date.today():%Y%m%d}.xlsx"


@app.get("/api/projects/<pid>/export.xlsx")
def export(pid):
    p = load(pid)
    return send_file(io.BytesIO(X.build_workbook(p)), as_attachment=True, download_name=_fname(p, "ProjectPlan"),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/projects/<pid>/timesheet.xlsx")
def timesheet(pid):
    p = load(pid)
    inc = request.args.get("include_in_progress") == "1"
    return send_file(io.BytesIO(X.build_timesheet_workbook(p, inc)), as_attachment=True,
                     download_name=_fname(p, "Timesheet"),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/projects/<pid>/timesheet")
def timesheet_rows(pid):
    return jsonify(E.build_timesheet(load(pid), request.args.get("include_in_progress") == "1"))


@app.post("/api/projects/<pid>/import")
def import_xlsx(pid):
    f = request.files.get("file")
    if not f:
        return err("No file")
    p = load(pid)
    changed = X.import_updates(p, f.read())
    save(pid, p)
    return jsonify({"changed": changed})


# ---------------------------------------------------------------------------
# AI
# ---------------------------------------------------------------------------
@app.post("/api/projects/<pid>/extract")
def extract(pid):
    """Read a SOW or PCR and merge it into the project inputs."""
    f = request.files.get("file")
    if not f:
        return err("No file")
    p = load(pid)
    ex = ai.extract_sow(f.filename, f.read())
    summary = merge_extract(p, ex)
    E.generate(p, regenerate_scripts=True)
    save(pid, p)
    return jsonify({"extracted": ex, "applied": summary, "project": _view(p)})


def merge_extract(p: dict, ex: dict) -> list[str]:
    applied = []
    info = p["info"]
    if ex.get("document_type") == "PCR" and ex.get("pcr", {}).get("id"):
        pcr = ex["pcr"]
        p["pcrs"] = [x for x in p["pcrs"] if x.get("id") != pcr["id"]] + [pcr]
        applied.append(f"PCR {pcr['id']} added (+{pcr.get('extend_days', 0)} days, +{pcr.get('added_effort_days', 0)} effort days)")
    else:
        for src, dst in (("project_name", "name"), ("customer", "customer"), ("reference", "sow_ref"),
                         ("project_type", "project_type"), ("start_date", "start_date"), ("end_date", "end_date"),
                         ("go_live", "go_live"), ("currency", "currency"), ("summary", "summary")):
            if ex.get(src):
                info[dst] = ex[src]
                applied.append(f"{dst} = {ex[src]}")
        if ex.get("methodology") in K.METHODOLOGIES:
            info["methodology"] = ex["methodology"]
    if ex.get("phases"):
        valid = [x for x in ex["phases"] if x.get("start") and x.get("end")]
        if valid and ex.get("document_type") != "PCR":
            p["phases"] = valid
            applied.append(f"{len(valid)} phases with SOW dates")
    for m in ex.get("milestones", []):
        if m.get("name") and m["name"] not in {x.get("name") for x in p["milestones"]}:
            p["milestones"].append({**m, "type": "SOW Milestone"})
            applied.append(f"milestone {m['name']}")
    have = {m.get("code") for m in p["modules"]}
    for m in ex.get("modules", []):
        if m.get("code") and m["code"] not in have:
            p["modules"].append(m)
            applied.append(f"module {m['code']}")
    have = {(r.get("description") or "").lower() for r in p["ricefw"]}
    for r in ex.get("ricefw", []):
        if r.get("description") and r["description"].lower() not in have:
            p["ricefw"].append(r)
    if ex.get("ricefw"):
        applied.append(f"{len(ex['ricefw'])} RICEFW objects")
    cps = ex.get("customer_provides_test_scripts") or {}
    for lvl in ("UT", "SIT", "UAT"):
        if cps.get(lvl):
            p["test_ownership"][lvl]["author"] = "Customer"
            applied.append(f"{lvl} scripts provided by customer")
    names = {r.get("name") for r in p["resources"]}
    for c in ex.get("contacts", []):
        if c.get("name") and c["name"] not in names:
            p["resources"].append({"name": c["name"], "role": _guess_role(c.get("role", ""), c.get("org", "")),
                                   "org": c.get("org") or "Vendor", "email": c.get("email", ""), "module": "",
                                   "allocation": 100, "title": c.get("role", "")})
            applied.append(f"contact {c['name']}")
    if ex.get("assumptions"):
        p["rom"]["assumptions"] = ex["assumptions"]
    return applied


def _guess_role(title: str, org: str) -> str:
    t = title.lower()
    cust = org.lower().startswith("cust")
    if cust:
        if "sponsor" in t or "director" in t or "cio" in t or "vp" in t:
            return "CUST_SPONSOR"
        if "manager" in t or "pm" in t:
            return "CUST_PM"
        if "it" in t.split() or "basis" in t:
            return "CUST_IT"
        return "CUST_KU"
    for key, role in (("delivery", "DM"), ("project manager", "PM"), ("architect", "SA"), ("abap", "TECH"),
                      ("technical", "TECH"), ("developer", "TECH"), ("basis", "BASIS"), ("security", "SEC"),
                      ("data", "DATA"), ("test", "TEST"), ("pm", "PM")):
        if key in t:
            return role
    return "FUNC"


@app.post("/api/projects/<pid>/chat")
def chat(pid):
    if request.files or request.form:       # question with an attached document
        body = {"question": request.form.get("question", ""), "history": json.loads(request.form.get("history") or "[]"),
                "web": request.form.get("web", "1") == "1"}
        f = request.files.get("file")
        if f:
            doc = ai.document_blocks(f.filename, f.read())
            text = "".join(b.get("text", "") for b in doc) if doc and doc[0]["type"] == "text" else ai._block_text(doc[0])
            body["question"] = text[:150000] + "\n\n" + (body["question"] or "Review this document for the project.")
    else:
        body = request.get_json(force=True)
    p = load(pid)
    answer = ai.chat(p, body.get("question", ""), body.get("history"), web=body.get("web", True))
    return jsonify({"answer": answer})


@app.post("/api/projects/<pid>/ingest/<target>")
def ingest_input(pid, target):
    """Upload a draft (plan, cutover, scripts, QADRI, SOW, PCR ...) and/or type ideas; the tab's content is built."""
    import ingest
    p = load(pid)
    f = request.files.get("file")
    try:
        res = ingest.run(p, target, filename=f.filename if f else "", data=f.read() if f else b"",
                         ideas=request.form.get("ideas", ""), mode=request.form.get("mode", "replace"),
                         level=request.form.get("level", "UT"))
    except ValueError as exc:
        return err(str(exc))
    E.generate(p, regenerate_scripts=False)
    save(pid, p)
    return jsonify({**res, "project": _view(p)})


@app.post("/api/projects/<pid>/plan/reset")
def reset_plan(pid):
    p = load(pid)
    p.pop("plan_mode", None)
    p["tasks"] = []
    E.generate(p)
    save(pid, p)
    return jsonify(_view(p))


@app.post("/api/projects/<pid>/testscripts/<level>")
def gen_scripts(pid, level):
    if level not in ("UT", "SIT", "UAT"):
        return err("bad level")
    p = load(pid)
    body = request.get_json(silent=True) or {}
    if body.get("mode") == "library":
        p["test_scripts"][level] = E.build_test_scripts(p)[level]
    else:
        raw = ai.generate_test_scripts(p, level, body.get("focus", ""))
        own = p["test_ownership"].get(level, {})
        author = E.resolve_owner(p, E._author_role(p, level))[0]
        exec_role = "CUST_KU" if own.get("executor") == "Customer" else ("FUNC" if level == "UT" else "TEST")
        executor = E.resolve_owner(p, exec_role)[0]
        p["test_scripts"][level] = [E._script(s["id"], s["module"], s["scenario"],
                                              [(st["action"], st["expected"]) for st in s["steps"]],
                                              author, executor, own.get("author", "Vendor") + " (AI draft)")
                                    for s in raw]
    save(pid, p)
    return jsonify(p["test_scripts"][level])


@app.post("/api/projects/<pid>/qadri/<qid>/review")
def review(pid, qid):
    p = load(pid)
    item = next((q for q in p["qadri"] if q.get("id") == qid), None)
    if not item:
        return err("QADRI item not found", 404)
    res = ai.review_qadri(p, item)
    existing = {(n.get("number"), n.get("qadri_id")) for n in p["sap_notes"]}
    for n in res["notes"]:
        if (n["number"], qid) not in existing:
            p["sap_notes"].append({"number": n["number"], "title": n["title"], "component": n["component"] or res["component"],
                                   "qadri_id": qid, "relevance": n["relevance"], "resolution": "", "system": "",
                                   "status": "To Review", "verified": "No", "source": n.get("source", "")})
    if res["notes"]:
        item["sap_note"] = ", ".join(sorted({*filter(None, str(item.get("sap_note", "")).split(", ")),
                                             *[n["number"] for n in res["notes"]]}))
    item["ai_suggestion"] = res["recommended_resolution"]
    save(pid, p)
    return jsonify({"review": res, "qadri": p["qadri"], "sap_notes": p["sap_notes"]})


@app.post("/api/projects/<pid>/notes/analyze")
def analyze_note(pid):
    body = request.get_json(force=True)
    p = load(pid)
    q = next((x for x in p["qadri"] if x.get("id") == body.get("qadri_id")), None)
    res = ai.analyze_note(p, body.get("note_text", ""), q)
    num = res.get("number") or body.get("number", "")
    note = next((n for n in p["sap_notes"] if n.get("number") == num), None)
    if not note:
        note = {"number": num, "qadri_id": body.get("qadri_id", ""), "system": "", "status": "To Review", "verified": "No"}
        p["sap_notes"].append(note)
    note.update({"title": res["title"], "component": res["component"], "relevance": res["symptom"],
                 "resolution": res["resolution_steps"] + (f"\nPrereq: {res['prerequisites']}" if res["prerequisites"] else "")
                 + (f"\nManual: {res['manual_activities']}" if res["manual_activities"] else ""),
                 "status": "Applicable" if res["applicable"] == "Yes" else ("Not Applicable" if res["applicable"] == "No" else "To Review"),
                 "verified": "Yes", "applicability": res["applicability_reason"]})
    if q is not None and res["applicable"] == "Yes":
        q["resolution"] = (q.get("resolution") or "") + f"\nSAP Note {num}: {res['resolution_steps']}"
        q["sap_note"] = ", ".join(sorted({*filter(None, str(q.get("sap_note", "")).split(", ")), num}))
    save(pid, p)
    return jsonify({"analysis": res, "sap_notes": p["sap_notes"], "qadri": p["qadri"]})


# ---------------------------------------------------------------------------
# ROM builder (house-format ROM: Excel / PowerPoint / Word)
# ---------------------------------------------------------------------------
def _rom_resp(p):
    doc = p.get("rom_doc")
    return jsonify({"doc": doc, "calc": RM.compute(doc) if doc else None})


@app.get("/api/rom/templates")
def rom_templates():
    return jsonify(RT.template_list())


@app.get("/api/projects/<pid>/romdoc")
def get_romdoc(pid):
    return _rom_resp(load(pid))


@app.post("/api/projects/<pid>/romdoc/new")
def new_romdoc(pid):
    p = load(pid)
    b = request.get_json(force=True)
    if b.get("from_project"):
        p["rom_doc"] = RM.from_project(p)
    else:
        key = b.get("template") or "sps_upgrade"
        if key not in RT.TEMPLATES:
            return err("unknown template")
        p["rom_doc"] = RM.from_template(key, client=b.get("client") or p["info"].get("customer"),
                                        title=b.get("title") or None, weeks=b.get("weeks") or None,
                                        vendor=b.get("vendor") or None)
    save(pid, p)
    return _rom_resp(p)


@app.put("/api/projects/<pid>/romdoc")
def put_romdoc(pid):
    p = load(pid)
    doc = request.get_json(force=True)
    weeks = int(doc.pop("_set_weeks", 0) or 0)
    doc = RM.normalise(doc)
    if weeks and weeks != doc["weeks"]:
        RM.set_weeks(doc, weeks)
    p["rom_doc"] = doc
    save(pid, p)
    return _rom_resp(p)


@app.post("/api/projects/<pid>/romdoc/ai")
def ai_romdoc(pid):
    p = load(pid)
    key = request.form.get("template") or "sps_upgrade"
    example = RM.from_template(key if key in RT.TEMPLATES else "sps_upgrade")
    weeks = int(request.form.get("weeks") or 0) or None
    files = [(f.filename, f.read()) for f in request.files.getlist("files") if f and f.filename]
    vendor = request.form.get("vendor") or (p.get("rom_doc") or {}).get("vendor") or RM.DEFAULTS["vendor"]
    client = request.form.get("client") or p["info"].get("customer", "")
    gen = ai.generate_rom(request.form.get("brief", ""), example, weeks, files, vendor, client)
    keep = {k: (p.get("rom_doc") or {}).get(k, RM.DEFAULTS[k]) for k in
            ("engagement_type", "delivery_channel", "hours_per_week", "hours_per_day", "rate", "currency",
             "contingency_pct", "buffer_pct")}
    p["rom_doc"] = RM.normalise({**RM.DEFAULTS, **keep, **gen, "vendor": vendor, "template": f"ai:{key}",
                                 "date": dt.date.today().strftime("%B %Y")})
    save(pid, p)
    return _rom_resp(p)


ROM_MIME = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


@app.get("/api/projects/<pid>/romdoc/export.<fmt>")
def export_romdoc(pid, fmt):
    p = load(pid)
    doc = p.get("rom_doc")
    if not doc or fmt not in ROM_MIME:
        return err("No ROM yet - create one in the ROM Builder", 404)
    data = {"xlsx": rom_excel.build, "pptx": rom_pptx.build, "docx": rom_docx.build}[fmt](doc)
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", f"ROM_{doc.get('client', '')}_{doc.get('title', '')}").strip("_")[:90]
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"{name}_{dt.date.today():%d%m%Y}.{fmt}",
                     mimetype=ROM_MIME[fmt])


@app.post("/api/rom/master")
def upload_master():
    """Replace the PowerPoint master used for ROM decks (slides are stripped, layouts kept)."""
    from pptx import Presentation
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".pptx"):
        return err("Upload a .pptx file")
    prs = Presentation(io.BytesIO(f.read()))
    lst = prs.slides._sldIdLst
    for sld in list(lst):
        prs.part.drop_rel(sld.rId)
        lst.remove(sld)
    prs.save(rom_pptx.MASTER)
    return jsonify({"ok": True, "layouts": [l.name for l in prs.slide_layouts]})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    print(f"Project Planner running on http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False)

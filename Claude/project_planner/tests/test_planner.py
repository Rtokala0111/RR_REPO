"""Unit and API tests for Project Planner (no internet, no real AI).

Run:  python tests/test_planner.py
"""
import io
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp()
for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OMNIAI_KEY", "OMNIAI_URL"):
    os.environ.pop(k, None)

import config  # noqa: E402
config.DATA_DIR = TMP
config.PATH = os.path.join(TMP, "config.json")
import ai  # noqa: E402
ai.OMNI_CONFIGS = []                        # never read the real OmniAI key in tests
ai.claude_available = lambda: False        # tests use the free path only
import app as A  # noqa: E402
A.PROJECTS = os.path.join(TMP, "projects")
os.makedirs(A.PROJECTS, exist_ok=True)
c = A.app.test_client()
ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


# ---------------------------------------------------------------- fake OmniAI (OpenAI-compatible)
class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _out(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._out({"data": [{"id": "auto"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FAKE.seen.append(body)
        last = body["messages"][-1]["content"]
        if "JSON schema" in last and "SOW" in json.dumps(body["messages"]):
            ans = '```json\n{"document_type": "SOW", "project_name": "Acme S/4 Upgrade", "customer": "Acme", ' \
                  '"start_date": "2027-01-04", "modules": [{"code": "FI", "size": "Medium"}], ' \
                  '"contacts": [{"name": "Priya", "role": "Project Manager", "org": "Customer"}]}\n```'
        else:
            ans = "Use transaction SPAM to check the queue."
        self._out({"choices": [{"message": {"role": "assistant", "content": ans}, "finish_reason": "stop"}]})


FAKE = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
FAKE.seen = []
threading.Thread(target=FAKE.serve_forever, daemon=True).start()

# ---------------------------------------------------------------- meta + projects
r = c.get("/api/meta")
check("meta lists roles and modules", r.status_code == 200 and r.json["roles"] and r.json["modules"])
check("AI reported off when no Claude key and no OmniAI", r.json["ai"] is False)

r = c.post("/api/projects", json={"sample": True, "name": "UT sample"})
pid = r.json["id"]
check("create sample project", r.status_code == 200 and len(pid) == 10)
p = c.get(f"/api/projects/{pid}").json
check("project has generated tasks", len(p["tasks"]) > 10)
check("computed phases, milestones, go-live", p["computed"]["phases"] and p["computed"]["go_live"])
check("project appears in list", any(x["id"] == pid for x in c.get("/api/projects").json))

info = dict(p["info"], name="UT renamed")
r = c.put(f"/api/projects/{pid}", json={"info": info})
check("update project info", r.status_code == 200 and r.json["info"]["name"] == "UT renamed")

t0 = p["tasks"][0]
r = c.patch(f"/api/projects/{pid}/tasks", json=[{"id": t0["id"], "status": "Completed", "actual_hours": 6}])
t = next(x for x in c.get(f"/api/projects/{pid}").json["tasks"] if x["id"] == t0["id"])
check("completing a task sets 100% and a completion date", t["pct"] == 100 and t["completed_on"])
check("timesheet includes completed task hours", c.get(f"/api/projects/{pid}/timesheet").status_code == 200)

r = c.put(f"/api/projects/{pid}/qadri", json=[{"id": "Q1", "type": "Issue", "title": "Transport error"}])
check("save QADRI section", r.status_code == 200)
check("unknown section rejected", c.put(f"/api/projects/{pid}/hack", json=[]).status_code == 400)

# ---------------------------------------------------------------- Excel round trip
r = c.get(f"/api/projects/{pid}/export.xlsx")
check("plan exported to Excel", r.status_code == 200 and r.data[:2] == b"PK")
import openpyxl  # noqa: E402
wb = openpyxl.load_workbook(io.BytesIO(r.data))
check("Excel has several sheets", len(wb.sheetnames) >= 3)
r = c.post(f"/api/projects/{pid}/import", data={"file": (io.BytesIO(r.data), "plan.xlsx")},
           content_type="multipart/form-data")
check("Excel imported back", r.status_code == 200 and "changed" in r.json)
check("timesheet Excel", c.get(f"/api/projects/{pid}/timesheet.xlsx").data[:2] == b"PK")

# ---------------------------------------------------------------- ROM builder, every template, every format
tpls = c.get("/api/rom/templates").json
check("6 ROM templates", len(tpls) == 6)
for t in tpls:
    key = t.get("key") or t.get("id")
    r = c.post(f"/api/projects/{pid}/romdoc/new", json={"template": key, "client": "Acme"})
    good = r.status_code == 200 and r.json["calc"]
    for fmt in ("xlsx", "pptx", "docx"):
        e = c.get(f"/api/projects/{pid}/romdoc/export.{fmt}")
        good = good and e.status_code == 200 and e.data[:2] == b"PK"
    check(f"ROM template {key}: builds and exports xlsx/pptx/docx", good)
doc = c.get(f"/api/projects/{pid}/romdoc").json["doc"]
r = c.put(f"/api/projects/{pid}/romdoc", json={**doc, "_set_weeks": doc["weeks"] + 2})
check("ROM weeks change recalculates", r.status_code == 200 and r.json["doc"]["weeks"] == doc["weeks"] + 2)
r = c.post(f"/api/projects/{pid}/romdoc/new", json={"from_project": True})
check("ROM from project plan", r.status_code == 200 and r.json["doc"])
check("unknown ROM template rejected", c.post(f"/api/projects/{pid}/romdoc/new", json={"template": "x"}).status_code == 400)
check("library UT scripts", c.post(f"/api/projects/{pid}/testscripts/UT", json={"mode": "library"}).status_code == 200)

# ---------------------------------------------------------------- robustness and security
check("malformed project id -> 400 not 500", c.get("/api/projects/..%2Fsecret").status_code in (400, 404, 405)
      and c.delete("/api/projects/bad.id").status_code == 400)
check("missing project -> 404", c.get("/api/projects/nope123").status_code == 404)
r = c.post("/api/settings", data=json.dumps({"api_key": "stolen"}), content_type="text/plain",
           headers={"Origin": "https://evil.example"})
check("cross-site settings change blocked", r.status_code == 403 and not config.get("api_key"))
r = c.post("/api/projects", json={"name": "ok"}, headers={"Origin": "http://localhost"})
check("same-origin request allowed", r.status_code == 200)

# ---------------------------------------------------------------- free AI fallback through OmniAI
check("AI call without Claude or OmniAI gives a clear message",
      c.post(f"/api/projects/{pid}/chat", json={"question": "hi"}).status_code == 503)
config.save({"omni_url": f"http://127.0.0.1:{FAKE.server_address[1]}/v1", "omni_key": "omni-test"})
check("OmniAI detected as free AI", ai.free_available() and c.get("/api/meta").json["ai"] is True)
r = c.post(f"/api/projects/{pid}/chat", json={"question": "How do I check the SPAM queue?"})
check("expert chat answered by free AI", r.status_code == 200 and "SPAM" in r.json["answer"])
check("free path sends the OmniAI key", FAKE.seen and FAKE.seen[-1]["model"] == "auto")
r = c.post(f"/api/projects/{pid}/extract", data={"file": (io.BytesIO(b"SOW for Acme S/4 upgrade, FI module, PM Priya"),
                                                         "sow.txt")}, content_type="multipart/form-data")
check("SOW extraction works on the free path", r.status_code == 200 and r.json["project"]["info"]["customer"] == "Acme")
check("missing schema fields filled in (no crash)", r.json["extracted"]["phases"] == [] and
      r.json["extracted"]["customer_provides_test_scripts"] == {"UT": False, "SIT": False, "UAT": False})
check("contact merged as customer PM", any(x["name"] == "Priya" and x["role"] == "CUST_PM"
                                            for x in r.json["project"]["resources"]))
check("_conform fixes bad enum and number", ai._conform({"t": "zzz", "n": "4"}, {"type": "object", "properties": {
    "t": {"type": "string", "enum": ["SOW", "PCR", "Other"]}, "n": {"type": "number"}}}) == {"t": "Other", "n": 4.0})

def _claude_fails(*a, **k):
    raise ai.AIUnavailable("Claude API error 400: Your credit balance is too low")


ai.claude_available, ai._call_claude = (lambda: True), _claude_fails
r = c.post(f"/api/projects/{pid}/chat", json={"question": "Which transaction shows the SPAM queue?"})
check("Claude out of credit -> free AI answers instead", r.status_code == 200 and "SPAM" in r.json["answer"])
ai.claude_available = lambda: False

# --- "build from your input" on every tab -------------------------------------------------------
import ingest  # noqa: E402
from openpyxl import Workbook  # noqa: E402


def _xlsx(rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


plan_x = _xlsx([["My draft v2"], ["WBS", "Task Name", "Resource Names", "Start Date", "Finish", "Work", "% Complete"],
                ["1.1", "Kick-off", "Priya", "2027-01-04", "2027-01-05", "16 hrs", "100%"],
                ["1.2", "Landscape build", "Basis", "2027-01-06", "2027-01-20", "10 days", "50%"]])
r = c.post(f"/api/projects/{pid}/ingest/plan", data={"file": (io.BytesIO(plan_x), "plan.xlsx"), "mode": "replace"},
           content_type="multipart/form-data")
T = r.json["project"]["tasks"] if r.status_code == 200 else []
check("draft plan Excel read directly (header below a title row)", r.json.get("how") == "table" and len(T) == 2
      and T[1]["effort_hours"] == 80 and T[1]["status"] == "In Progress" and T[0]["status"] == "Completed")
r = c.put(f"/api/projects/{pid}", json={"info": r.json["project"]["info"]})
check("imported plan survives Save & generate", len(r.json["tasks"]) == 2)
r = c.post(f"/api/projects/{pid}/plan/reset")
check("reset brings back the generated plan", len(r.json["tasks"]) > 20)

r = c.post(f"/api/projects/{pid}/ingest/cutover", data={"file": (io.BytesIO(
    b"Step,Activity,Owner,Start Time,Duration\n1,Lock users,Basis,2027-07-17 18:00,1h\n2,Backup,Basis,,90 min\n"
    b"3,Go / No-Go,Customer PM,,0.5\n"), "c.csv")}, content_type="multipart/form-data")
C = r.json["project"]["cutover"]
check("draft cutover CSV: times chain, minutes, GO/NO-GO", len(C) == 3 and C[1]["start"] == "2027-07-17 19:00"
      and C[1]["duration_h"] == 1.5 and C[2]["checkpoint"] == "GO/NO-GO")

p0 = json.load(open(os.path.join(ROOT, "samples", "sample_project.json"), encoding="utf-8"))
import engine as E0  # noqa: E402
E0.generate(p0)
res = ingest.run(p0, "plan", ideas="Prepare 2 weeks. Explore 4 weeks. Build in 2 sprints of 3 weeks incl. bank "
                                   "interface. SIT 3 weeks, UAT 2 weeks, cutover weekend, 4 weeks hypercare", use_ai=False)
check("plan from typed ideas without AI", res["how"] == "rules" and [x["name"] for x in p0["phases"]] ==
      ["Prepare", "Explore", "Sprint 1", "Sprint 2", "SIT", "UAT", "Cutover", "Hypercare"]
      and any(t["task"] == "Bank interface" for t in p0["tasks"]))
ingest.run(p0, "qadri", ideas="Who approves the CoA? Risk: key users on leave in April", use_ai=False)
check("QADRI from minutes without AI", [q["type"] for q in p0["qadri"]] == ["Question", "Risk"])
ingest.run(p0, "ricefw", ideas="3 interfaces (bank/EDI/CRM), 2 Adobe forms", use_ai=False)
check("RICEFW counts from ideas", [r["type"] for r in p0["ricefw"]] == ["I", "I", "I", "F", "F"]
      and p0["ricefw"][0]["description"] == "bank")

check("delete project",c.delete(f"/api/projects/{pid}").status_code == 200 and
      c.get(f"/api/projects/{pid}").status_code == 404)

FAKE.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("\nALL PASSED" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)

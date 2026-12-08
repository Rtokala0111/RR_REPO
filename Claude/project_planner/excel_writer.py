"""Writes the project workbook (plan, ROM, QADRI, SAP notes, cutover, test scripts,
timesheet) with consistent styling, and reads status updates back from it."""
from __future__ import annotations

import datetime as dt
import io
from collections import defaultdict

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

import engine as E
import knowledge as K

NAVY = "1F3864"
TEAL = "2E75B6"
LIGHT = "DDEBF7"
GREY = "F2F2F2"
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FONT = Font(bold=True, color="FFFFFF")
TITLE_FONT = Font(bold=True, size=16, color=NAVY)
WRAP = Alignment(wrap_text=True, vertical="top")
STATUS_COLORS = {"Completed": "C6EFCE", "In Progress": "FFEB9C", "On Hold": "F8CBAD",
                 "Cancelled": "D9D9D9", "Open": "FFEB9C", "Closed": "C6EFCE", "Pass": "C6EFCE", "Fail": "FFC7CE"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _title(ws, text, sub=""):
    ws["A1"] = text
    ws["A1"].font = TITLE_FONT
    if sub:
        ws["A2"] = sub
        ws["A2"].font = Font(italic=True, color="595959")


def _table(ws, start_row, headers, rows, widths=None, status_col=None, validations=None, fill_head=NAVY):
    for c, h in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=c, value=h)
        cell.font = HEAD_FONT
        cell.fill = PatternFill("solid", fgColor=fill_head)
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        cell.border = BORDER
    for r, row in enumerate(rows, start=start_row + 1):
        for c, val in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.border = BORDER
            cell.alignment = WRAP
            if (r - start_row) % 2 == 0:
                cell.fill = PatternFill("solid", fgColor=GREY)
    last = start_row + max(len(rows), 1)
    for i, w in enumerate(widths or [], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
    ws.auto_filter.ref = f"A{start_row}:{get_column_letter(len(headers))}{last}"
    if status_col:
        col = get_column_letter(status_col)
        rng = f"{col}{start_row + 1}:{col}{max(last, start_row + 200)}"
        for status, color in STATUS_COLORS.items():
            ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=[f'"{status}"'],
                                                          fill=PatternFill("solid", fgColor=color)))
    for col_idx, values in (validations or {}).items():
        dv = DataValidation(type="list", formula1='"' + ",".join(values) + '"', allow_blank=True)
        col = get_column_letter(col_idx)
        dv.add(f"{col}{start_row + 1}:{col}{max(last, start_row + 200)}")
        ws.add_data_validation(dv)
    return last


def _kv(ws, row, pairs, key_width=28, val_width=60):
    ws.column_dimensions["A"].width = key_width
    ws.column_dimensions["B"].width = val_width
    for k, v in pairs:
        a = ws.cell(row=row, column=1, value=k)
        a.font = Font(bold=True)
        a.fill = PatternFill("solid", fgColor=LIGHT)
        a.border = BORDER
        b = ws.cell(row=row, column=2, value=v)
        b.border = BORDER
        b.alignment = WRAP
        row += 1
    return row


def _section(ws, row, text, cols=6):
    cell = ws.cell(row=row, column=1, value=text)
    cell.font = Font(bold=True, color="FFFFFF", size=12)
    for c in range(1, cols + 1):
        ws.cell(row=row, column=c).fill = PatternFill("solid", fgColor=TEAL)
    return row + 1


def _date(v):
    try:
        return E.d(v) if v else None
    except ValueError:
        return v


# ---------------------------------------------------------------------------
# workbook
# ---------------------------------------------------------------------------
def build_workbook(project: dict) -> bytes:
    wb = Workbook()
    info = project["info"]
    phases = E.compute_phases(project)
    milestones = E.build_milestones(project)
    rom = E.build_rom(project)
    tasks = project.get("tasks", [])

    # ---- Cover / summary --------------------------------------------------
    ws = wb.active
    ws.title = "Summary"
    _title(ws, f"{info.get('name') or 'Project'} - Project Plan",
           f"Generated {dt.datetime.now():%d-%b-%Y %H:%M} | {info.get('customer', '')}")
    row = _section(ws, 4, "Project", 2)
    dm = project.get("delivery_manager", {})
    row = _kv(ws, row, [
        ("Project name", info.get("name")), ("Customer", info.get("customer")),
        ("SOW reference", info.get("sow_ref")), ("Project type", info.get("project_type")),
        ("Methodology", info.get("methodology")), ("Start date", _date(info.get("start_date"))),
        ("End date (incl. PCRs)", phases[-1]["end"] if phases else _date(info.get("end_date"))),
        ("Go-live", E.go_live_date(project, phases)),
        ("Delivery Manager", f"{dm.get('name', '')}  {dm.get('email', '')}  {dm.get('phone', '')}".strip()),
        ("SAP landscape", info.get("landscape") if info.get("is_sap") else "n/a"),
        ("In-scope modules", ", ".join(f"{m.get('code')} ({m.get('size')})" for m in project.get("modules", []))),
        ("RICEFW objects", len(project.get("ricefw", []))),
        ("PCRs applied", ", ".join(p.get("id", "") for p in project.get("pcrs", [])) or "None"),
        ("Scope summary", info.get("summary")),
    ])
    row = _section(ws, row + 1, "Test script ownership", 2)
    own = project.get("test_ownership", {})
    row = _kv(ws, row, [(f"{lvl} scripts", f"Authored by {own.get(lvl, {}).get('author', 'Vendor')}; "
                                           f"executed by {own.get(lvl, {}).get('executor', 'Vendor')}")
                        for lvl in ("UT", "SIT", "UAT")])
    row = _section(ws, row + 1, "Progress", 2)
    total = len(tasks) or 1
    done = sum(1 for t in tasks if t.get("status") == "Completed")
    effort = sum(float(t.get("effort_hours") or 0) for t in tasks) or 1
    earned = sum(float(t.get("effort_hours") or 0) * (1 if t.get("status") == "Completed" else float(t.get("pct") or 0) / 100)
                 for t in tasks)
    _kv(ws, row, [("Tasks completed", f"{done} / {len(tasks)} ({done / total:.0%})"),
                  ("Effort-weighted progress", f"{earned / effort:.0%}"),
                  ("ROM total (incl. contingency & buffer)", f"{rom['total_days']} days | "
                                                             f"{rom['currency']} {rom['total_cost']:,.0f}")])

    # ---- Contacts ---------------------------------------------------------
    ws = wb.create_sheet("Contacts & RACI")
    _title(ws, "Contacts, Roles & Escalation")
    people = []
    if dm.get("name"):
        people.append(["Vendor", dm["name"], "Delivery Manager", "All", dm.get("email"), dm.get("phone"), "100%", "L2 escalation"])
    for r in project.get("resources", []):
        people.append([r.get("org", "Vendor"), r.get("name"), K.ROLES.get(r.get("role"), r.get("role")),
                       r.get("module", ""), r.get("email", ""), r.get("phone", ""),
                       f"{r.get('allocation', 100)}%", r.get("escalation", "")])
    _table(ws, 3, ["Organisation", "Name", "Role", "Module / Workstream", "Email", "Phone", "Allocation", "Escalation level"],
           people, [14, 24, 32, 20, 30, 16, 11, 16])
    # RACI matrix by phase deliverable
    start = len(people) + 7
    ws.cell(row=start - 1, column=1, value="RACI by deliverable (R = owner, A = accountable)").font = Font(bold=True, size=12, color=NAVY)
    raci_rows = []
    pm_name = E.resolve_owner(project, "PM")[0]
    sponsor = E.resolve_owner(project, "CUST_SPONSOR")[0]
    for t in tasks:
        if t.get("milestone") or t["deliverable"] in ("Configured system",):
            continue
        raci_rows.append([t["phase"], t["deliverable"], t["owner"], pm_name, sponsor if t["org"] == "Customer" else E.resolve_owner(project, "CUST_PM")[0], dm.get("name", "")])
    seen, uniq = set(), []
    for r in raci_rows:
        if (r[0], r[1]) not in seen:
            seen.add((r[0], r[1]))
            uniq.append(r)
    _table(ws, start, ["Phase", "Deliverable", "Responsible", "Accountable", "Consulted", "Informed"],
           uniq, None, fill_head=TEAL)
    ws.freeze_panes = "A4"

    # ---- Milestones & stage gates ----------------------------------------
    ws = wb.create_sheet("Milestones & Gates")
    _title(ws, "Phases, Milestones & Stage Gates")
    _table(ws, 3, ["Phase", "Start", "End", "Working days"],
           [[p["name"], p["start"], p["end"], len(E.workdays_between(p["start"], p["end"]))] for p in phases],
           [26, 14, 14, 14], fill_head=TEAL)
    r0 = len(phases) + 6
    _table(ws, r0, ["Milestone / Gate", "Type", "Planned date", "Entry / exit criteria", "Approver", "Payment %", "Status", "Actual date"],
           [[m["name"], m["type"], _date(m["date"]), m["criteria"], m["approver"], m["payment_pct"], m["status"], ""]
            for m in milestones], [34, 16, 14, 70, 22, 11, 14, 14], status_col=7,
           validations={7: ["Planned", "At Risk", "Completed", "Missed"]})
    ws.freeze_panes = "A4"

    # ---- Project plan -----------------------------------------------------
    ws = wb.create_sheet("Project Plan")
    _title(ws, "Ownership-based Project Plan", "Update Status / % / Actual hours / Completed on, then re-upload to generate timesheets")
    headers = ["Task ID", "Phase", "Workstream", "Task", "Owner", "Org", "Role", "Start", "End", "Dur (d)",
               "Plan hrs", "Deliverable", "Milestone", "Status", "% Complete", "Actual hrs", "Completed on", "Comments"]
    rows = [[t["id"], t["phase"], t["workstream"], t["task"], t["owner"], t["org"], t["role"], _date(t["start"]),
             _date(t["end"]), t["duration_days"], t["effort_hours"], t["deliverable"], t["milestone"], t["status"],
             (float(t.get("pct") or 0) / 100), t.get("actual_hours") or None, _date(t.get("completed_on")), t.get("comments")]
            for t in tasks]
    last = _table(ws, 3, headers, rows, [9, 14, 16, 48, 20, 10, 24, 12, 12, 8, 9, 20, 10, 13, 11, 10, 13, 30],
                  status_col=14, validations={14: K.STATUS_VALUES})
    for r in range(4, last + 1):
        ws.cell(row=r, column=15).number_format = "0%"
        for c in (8, 9, 17):
            ws.cell(row=r, column=c).number_format = "dd-mmm-yy"
    ws.conditional_formatting.add(f"A4:R{last}", FormulaRule(formula=['$M4="Yes"'], font=Font(bold=True, color=NAVY)))
    _gantt(wb, project, phases)

    # ---- ROM --------------------------------------------------------------
    ws = wb.create_sheet("ROM Estimate")
    cur = rom["currency"]
    _title(ws, "Rough Order of Magnitude (ROM) Estimate", f"Range: {rom['low_days']} - {rom['high_days']} person-days")
    row = _section(ws, 4, "Summary", 4)
    row = _kv(ws, row, [
        ("Base effort (person-days)", rom["effort_days"]), (f"Base cost ({cur})", rom["cost"]),
        (f"Contingency {rom['contingency_pct']:.0f}% (days / cost)", f"{rom['contingency_days']} / {rom['contingency_cost']:,.0f}"),
        (f"Mgmt buffer {rom['buffer_pct']:.0f}% (days / cost)", f"{rom['buffer_days']} / {rom['buffer_cost']:,.0f}"),
        ("TOTAL effort (person-days)", rom["total_days"]), (f"TOTAL cost ({cur})", rom["total_cost"]),
    ], 40, 30)
    ws.cell(row=row - 1, column=2).number_format = "#,##0"
    ws.cell(row=row - 1, column=1).font = Font(bold=True, color="C00000")
    ws.cell(row=row - 2, column=1).font = Font(bold=True, color="C00000")
    row = _section(ws, row + 1, "By category", 4)
    cat_rows = [[c, round(v["days"], 1), round(v["cost"], 2)] for c, v in rom["by_category"].items()]
    end = _table(ws, row, ["Category", "Days", f"Cost ({cur})"], cat_rows, fill_head=TEAL)
    row = _section(ws, end + 2, "By phase", 4)
    end = _table(ws, row, ["Phase", "Share", "Days"], [[p["phase"], p["share"], p["days"]] for p in rom["by_phase"]], fill_head=TEAL)
    for r in range(row + 1, end + 1):
        ws.cell(row=r, column=2).number_format = "0%"
    row = _section(ws, end + 2, "Effort detail", 6)
    end = _table(ws, row, ["Category", "Item", "Complexity / basis", "Days", f"Day rate ({cur})", f"Cost ({cur})"],
                 [[l["category"], l["item"], l["detail"], l["days"], l["rate"], l["cost"]] for l in rom["lines"]],
                 [40, 50, 20, 10, 14, 14], fill_head=TEAL)
    # Formula totals so edits in the sheet recalculate
    ws.cell(row=end + 1, column=3, value="Base total").font = Font(bold=True)
    ws.cell(row=end + 1, column=4, value=f"=SUM(D{row + 1}:D{end})").font = Font(bold=True)
    ws.cell(row=end + 1, column=6, value=f"=SUM(F{row + 1}:F{end})").font = Font(bold=True)
    for r in range(row + 1, end + 2):
        ws.cell(row=r, column=6).number_format = "#,##0"
    row = _section(ws, end + 3, "Assumptions", 6)
    for a in rom["assumptions"]:
        ws.cell(row=row, column=1, value=f"• {a}")
        row += 1
    ws.freeze_panes = None

    # ---- QADRI ------------------------------------------------------------
    ws = wb.create_sheet("QADRI Log")
    _title(ws, "QADRI - Questions, Actions, Decisions, Risks, Issues")
    _table(ws, 3, ["ID", "Type", "Module", "Description", "Priority", "Owner", "Raised by", "Raised on", "Due",
                   "Status", "SAP Note(s)", "Resolution / Decision"],
           [[q.get("id"), q.get("type"), q.get("module", ""), q.get("description") or q.get("title", ""), q.get("priority"), q.get("owner"),
             q.get("raised_by"), _date(q.get("raised_on")), _date(q.get("due")), q.get("status"),
             q.get("sap_note"), q.get("resolution")] for q in project.get("qadri", [])],
           [8, 11, 10, 50, 10, 20, 18, 12, 12, 11, 16, 50], status_col=10,
           validations={2: K.QADRI_TYPES, 5: ["High", "Medium", "Low"], 10: ["Open", "In Progress", "Closed"]})

    # ---- SAP Notes --------------------------------------------------------
    ws = wb.create_sheet("SAP Notes")
    _title(ws, "SAP Notes Register", f"S-user: {info.get('s_user') or '-'} | Verify every note on SAP for Me before applying")
    notes = project.get("sap_notes", [])
    last = _table(ws, 3, ["Note #", "Title", "Component", "Linked QADRI", "Relevance / Symptom", "Resolution applied",
                          "Implemented in", "Status", "Verified on SAP for Me", "Link"],
                  [[n.get("number"), n.get("title"), n.get("component"), n.get("qadri_id"), n.get("relevance"),
                    n.get("resolution"), n.get("system"), n.get("status", "To Review"), n.get("verified", "No"),
                    f"https://me.sap.com/notes/{n.get('number')}" if str(n.get("number", "")).isdigit() else ""]
                   for n in notes],
                  [10, 40, 16, 12, 45, 45, 14, 13, 12, 34], status_col=8,
                  validations={8: ["To Review", "Applicable", "Not Applicable", "Implemented"], 9: ["Yes", "No"]})
    for r in range(4, last + 1):
        c = ws.cell(row=r, column=10)
        if c.value:
            c.hyperlink = c.value
            c.font = Font(color="0563C1", underline="single")

    # ---- Cutover ----------------------------------------------------------
    ws = wb.create_sheet("Cutover Plan")
    _title(ws, "Cutover Runbook", f"T0 (go-live) = {E.go_live_date(project, phases):%d-%b-%Y} 08:00")
    _table(ws, 3, ["Seq", "Stage", "Activity", "System", "Owner", "Org", "Planned start", "Planned end", "Dur (h)",
                   "Depends on", "Checkpoint", "Status", "Actual start", "Actual end", "Comments"],
           [[c["seq"], c["stage"], c["activity"], c["system"], c["owner"], c["org"], c["start"], c["end"],
             c["duration_h"], c["dependency"], c["checkpoint"], c["status"], "", "", c.get("comments", "")]
            for c in project.get("cutover", [])],
           [6, 16, 48, 10, 20, 10, 17, 17, 8, 10, 12, 13, 15, 15, 30], status_col=12,
           validations={12: K.STATUS_VALUES})

    # ---- Test scripts -----------------------------------------------------
    for level, label in (("UT", "Unit Test"), ("SIT", "System Integration Test"), ("UAT", "User Acceptance Test")):
        ws = wb.create_sheet(f"{level} Scripts")
        scripts = project.get("test_scripts", {}).get(level, [])
        o = own.get(level, {})
        _title(ws, f"{label} Scripts", f"Authored by: {o.get('author', 'Vendor')} | Executed by: {o.get('executor', 'Vendor')}")
        rows = []
        for s in scripts:
            for st in s["steps"]:
                rows.append([s["id"], s["module"], s["scenario"] if st["step"] == 1 else "", st["step"], st["action"],
                             st["expected"], st.get("actual", ""), st.get("result", ""), s["author"] if st["step"] == 1 else "",
                             s["executor"] if st["step"] == 1 else "", s.get("status", "Not Run") if st["step"] == 1 else ""])
        _table(ws, 3, ["Script ID", "Module", "Scenario", "Step", "Action / Test step", "Expected result", "Actual result",
                       "Pass/Fail", "Author", "Tester", "Script status"],
               rows, [10, 10, 36, 6, 44, 40, 30, 10, 18, 18, 13], status_col=8,
               validations={8: ["Pass", "Fail", "Blocked", "N/A"], 11: ["Not Run", "In Progress", "Passed", "Failed"]})

    # ---- Timesheet --------------------------------------------------------
    ts = E.build_timesheet(project)
    _timesheet_sheets(wb, ts)

    # ---- Lists ------------------------------------------------------------
    ws = wb.create_sheet("Lists")
    for i, (name, vals) in enumerate([("Status", K.STATUS_VALUES), ("QADRI", K.QADRI_TYPES),
                                      ("Roles", list(K.ROLES.values()))], start=1):
        ws.cell(row=1, column=i, value=name).font = Font(bold=True)
        for j, v in enumerate(vals, start=2):
            ws.cell(row=j, column=i, value=v)
    ws.sheet_state = "hidden"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _gantt(wb, project, phases):
    """Weekly Gantt view with filled cells per task."""
    tasks = project.get("tasks", [])
    if not tasks or not phases:
        return
    ws = wb.create_sheet("Gantt")
    _title(ws, "Gantt (weekly)")
    start = phases[0]["start"] - dt.timedelta(days=phases[0]["start"].weekday())
    end = phases[-1]["end"]
    weeks = []
    cur = start
    while cur <= end:
        weeks.append(cur)
        cur += dt.timedelta(days=7)
    heads = ["ID", "Task", "Owner"] + [w.strftime("%d-%b") for w in weeks]
    for c, h in enumerate(heads, start=1):
        cell = ws.cell(row=3, column=c, value=h)
        cell.font = HEAD_FONT
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(text_rotation=90 if c > 3 else 0, horizontal="center")
    ws.column_dimensions["A"].width = 8
    ws.column_dimensions["B"].width = 46
    ws.column_dimensions["C"].width = 18
    colors = ["5B9BD5", "70AD47", "FFC000", "ED7D31", "A5A5A5", "4472C4", "9E480E"]
    phase_color = {p["name"]: colors[i % len(colors)] for i, p in enumerate(phases)}
    for r, t in enumerate(tasks, start=4):
        ws.cell(row=r, column=1, value=t["id"])
        ws.cell(row=r, column=2, value=t["task"])
        ws.cell(row=r, column=3, value=t["owner"])
        ts, te = E.d(t["start"]), E.d(t["end"])
        for c, w in enumerate(weeks, start=4):
            if ts <= w + dt.timedelta(days=6) and te >= w:
                color = "00B050" if t.get("status") == "Completed" else phase_color.get(t["phase"], TEAL)
                if t.get("milestone"):
                    color = "C00000"
                ws.cell(row=r, column=c).fill = PatternFill("solid", fgColor=color)
    for c in range(4, len(heads) + 1):
        ws.column_dimensions[get_column_letter(c)].width = 3.2
    ws.freeze_panes = "D4"


def _timesheet_sheets(wb, ts_rows):
    ws = wb.create_sheet("Timesheet")
    _title(ws, "Timesheet - from Completed tasks", "Hours spread evenly across each task's working days (actual hrs if entered)")
    if not ts_rows:
        ws["A4"] = "No tasks are marked Completed yet. Mark tasks Completed in the plan (or app) to generate timesheets."
        return
    # weekly summary per resource
    weeks = sorted({r["week"] for r in ts_rows})
    people = sorted({r["resource"] for r in ts_rows})
    agg = defaultdict(float)
    for r in ts_rows:
        agg[(r["resource"], r["week"])] += r["hours"]
    rows = [[p, *[round(agg[(p, w)], 1) or None for w in weeks], round(sum(agg[(p, w)] for w in weeks), 1)] for p in people]
    last = _table(ws, 3, ["Resource", *weeks, "Total hrs"], rows, [24] + [10] * len(weeks) + [11])
    row = last + 3
    ws.cell(row=row - 1, column=1, value="Daily detail").font = Font(bold=True, size=12, color=NAVY)
    _table(ws, row, ["Resource", "Org", "Date", "Week", "Task ID", "Phase", "Task", "Hours"],
           [[r["resource"], r["org"], E.d(r["date"]), r["week"], r["task_id"], r["phase"], r["task"], r["hours"]] for r in ts_rows],
           None, fill_head=TEAL)
    ws.freeze_panes = "B4"


def build_timesheet_workbook(project: dict, include_in_progress=False) -> bytes:
    """Separate workbook: summary + one sheet per resource (for submission)."""
    rows = E.build_timesheet(project, include_in_progress)
    wb = Workbook()
    wb.remove(wb.active)
    _timesheet_sheets(wb, rows)
    by_person = defaultdict(list)
    for r in rows:
        by_person[r["resource"]].append(r)
    for person, items in by_person.items():
        ws = wb.create_sheet((person or "TBD")[:28].replace("/", "-"))
        _title(ws, f"Timesheet - {person}", f"Project: {project['info'].get('name', '')} | Org: {items[0]['org']}")
        last = _table(ws, 3, ["Date", "Week", "Task ID", "Phase", "Task", "Hours", "Approved by", "Remarks"],
                      [[E.d(r["date"]), r["week"], r["task_id"], r["phase"], r["task"], r["hours"], "", ""] for r in items],
                      [12, 10, 9, 14, 50, 8, 18, 24])
        ws.cell(row=last + 1, column=5, value="Total").font = Font(bold=True)
        ws.cell(row=last + 1, column=6, value=f"=SUM(F4:F{last})").font = Font(bold=True)
        for r in range(4, last + 1):
            ws.cell(row=r, column=1).number_format = "dd-mmm-yy"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# read back status updates
# ---------------------------------------------------------------------------
def _cell_date(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return E.iso(E.d(v))
    return str(v)[:10] if v else ""


def import_updates(project: dict, data: bytes) -> dict:
    """Apply Status/%/Actual hrs/Completed on/Comments from an edited workbook,
    plus QADRI and SAP Notes rows. Returns counts of what changed."""
    wb = load_workbook(io.BytesIO(data), data_only=True)
    changed = {"tasks": 0, "qadri": 0, "sap_notes": 0}
    if "Project Plan" in wb.sheetnames:
        ws = wb["Project Plan"]
        by_id = {t["id"]: t for t in project.get("tasks", [])}
        for row in ws.iter_rows(min_row=4, values_only=True):
            if not row or not row[0] or row[0] not in by_id:
                continue
            t = by_id[row[0]]
            new = {"status": row[13] or "Not Started",
                   "pct": round(float(row[14] or 0) * (100 if (row[14] or 0) <= 1 else 1)),
                   "actual_hours": row[15] or "", "completed_on": _cell_date(row[16]), "comments": row[17] or "",
                   "owner": row[4] or t["owner"]}
            if new["status"] == "Completed":
                new["pct"] = 100
                new["completed_on"] = new["completed_on"] or t["end"]
            if any(str(t.get(k, "")) != str(v) for k, v in new.items()):
                t.update(new)
                changed["tasks"] += 1
    if "QADRI Log" in wb.sheetnames:
        ws = wb["QADRI Log"]
        items = []
        for row in ws.iter_rows(min_row=4, values_only=True):
            if not row or not row[0] or not row[3]:
                continue
            items.append({"id": row[0], "type": row[1] or "Issue", "module": row[2] or "", "description": row[3],
                          "priority": row[4] or "Medium", "owner": row[5] or "", "raised_by": row[6] or "",
                          "raised_on": _cell_date(row[7]), "due": _cell_date(row[8]), "status": row[9] or "Open",
                          "sap_note": row[10] or "", "resolution": row[11] or ""})
        if items:
            changed["qadri"] = len(items)
            project["qadri"] = items
    if "SAP Notes" in wb.sheetnames:
        ws = wb["SAP Notes"]
        notes = []
        for row in ws.iter_rows(min_row=4, values_only=True):
            if not row or not row[0]:
                continue
            notes.append({"number": str(row[0]), "title": row[1] or "", "component": row[2] or "", "qadri_id": row[3] or "",
                          "relevance": row[4] or "", "resolution": row[5] or "", "system": row[6] or "",
                          "status": row[7] or "To Review", "verified": row[8] or "No"})
        if notes:
            changed["sap_notes"] = len(notes)
            project["sap_notes"] = notes
    return changed

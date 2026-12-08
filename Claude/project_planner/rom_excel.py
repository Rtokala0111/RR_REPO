"""ROM workbook in the house format: Scope | Project Plan | ROM | Assumptions."""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as L

import rom_model as M

CYAN, GREY, ORANGE, GREEN, DARK, LIGHT, PHASE, DGREY = "00B0F0", "D9D9D9", "C55A11", "92D050", "2F5597", "9DC3E6", "5B9BD5", "808080"
THIN = Side(style="thin", color="A6A6A6")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _fill(c):
    return PatternFill("solid", fgColor=c)


def _head(cell, text, color=CYAN, size=10):
    cell.value = text
    cell.font = Font(name="Arial", size=size, bold=True, color="FFFFFF")
    cell.fill = _fill(color)
    cell.alignment = CENTER
    cell.border = BOX


def _txt(cell, text, bold=False, color=None, size=10):
    cell.value = text
    cell.font = Font(name="Arial", size=size, bold=bold, color=color)
    cell.alignment = WRAP
    return cell


def build(doc: dict) -> bytes:
    doc = M.normalise(doc)
    calc = M.compute(doc)
    n = doc["weeks"]
    hpw = doc.get("hours_per_week", 40)
    wb = Workbook()

    # ------------------------------------------------------------- Scope
    ws = wb.active
    ws.title = "Scope"
    ws.column_dimensions["A"].width = 4
    ws.column_dimensions["B"].width = 35
    ws.column_dimensions["C"].width = 108
    ws.sheet_view.showGridLines = False
    r = 2

    def block(label, items, numbered=False):
        nonlocal r
        if not items:
            return
        _head(ws.cell(r, 2), label)
        ws.cell(r, 2).alignment = Alignment(vertical="top", wrap_text=True)
        start = r
        for i, it in enumerate(items, 1):
            _txt(ws.cell(r, 3), f"{i}. {it}" if numbered else it).border = BOX
            r += 1
        if r - start > 1:
            ws.merge_cells(start_row=start, start_column=2, end_row=r - 1, end_column=2)
        r += 1

    _head(ws.cell(r, 2), "Overall Scope:")
    _txt(ws.cell(r, 3), f"{doc.get('client') + ' – ' if doc.get('client') else ''}{doc.get('overall_scope', '')}", bold=True).border = BOX
    r += 2
    if doc.get("current_target"):
        _head(ws.cell(r, 2), "Current → Target")
        rows = [f"{c}: {cur}  →  {tgt}" for c, cur, tgt in doc["current_target"]]
        start = r
        for x in rows:
            _txt(ws.cell(r, 3), x).border = BOX
            r += 1
        ws.merge_cells(start_row=start, start_column=2, end_row=r - 1, end_column=2)
        r += 1
    block("Deliverables", doc.get("deliverables"))
    if doc.get("detailed_scope"):
        _head(ws.cell(r, 2), "Scope")
        start = r
        for stage, items in doc["detailed_scope"]:
            c = _txt(ws.cell(r, 3), stage, bold=True)
            c.fill = _fill(GREY)
            c.border = BOX
            r += 1
            for it in items:
                _txt(ws.cell(r, 3), f"    {it}").border = BOX
                r += 1
        ws.merge_cells(start_row=start, start_column=2, end_row=r - 1, end_column=2)
        r += 1
    block("In Scope", doc.get("in_scope"))
    block("Out of Scope", doc.get("out_of_scope"))
    block("Testing Scope", doc.get("testing_scope"))
    block(f"Client Scope ({doc.get('client') or 'Client'} responsibilities)", doc.get("client_scope"))

    # ------------------------------------------------------- Project Plan
    ws = wb.create_sheet("Project Plan")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 4
    ws.column_dimensions["B"].width = 26
    ws.column_dimensions["C"].width = 70
    for i in range(n):
        ws.column_dimensions[L(4 + i)].width = 6.2
    ws.column_dimensions[L(4 + n)].width = 12
    _txt(ws["B2"], f"{doc.get('client') + ' – ' if doc.get('client') else ''}{doc.get('title', '')} – High-Level Project Plan ({n} weeks)",
         bold=True, size=12)
    ws["B2"].alignment = Alignment(wrap_text=False, vertical="center")
    _head(ws.cell(4, 2), "Weeks →", GREY)
    ws.cell(4, 2).font = Font(name="Arial", size=10, bold=True)
    for i in range(n):
        c = ws.cell(4, 4 + i)
        _head(c, f"W{i + 1}", GREY)
        c.font = Font(name="Arial", size=9, bold=True)
    _txt(ws.cell(5, 2), "Phases  ↓", bold=True)
    _txt(ws.cell(5, 3), "Tasks ↓", bold=True)
    _head(ws.cell(6, 2), "Environment →", PHASE)
    # environment row with merged runs
    i = 0
    while i < n:
        j = i
        while j + 1 < n and doc["environments"][j + 1] == doc["environments"][i]:
            j += 1
        val = doc["environments"][i]
        for k in range(i, j + 1):
            c = ws.cell(6, 4 + k)
            c.fill = _fill(DGREY if val.upper().startswith("PGLS") else ORANGE)
            c.border = BOX
        _head(ws.cell(6, 4 + i), val, DGREY if val.upper().startswith("PGLS") else ORANGE, 8)
        if j > i:
            ws.merge_cells(start_row=6, start_column=4 + i, end_row=6, end_column=4 + j)
        i = j + 1
    for k, s in enumerate(doc["test_stages"]):
        c = ws.cell(7, 4 + k)
        c.border = BOX
        if s:
            _head(c, s, GREEN, 8)
            c.font = Font(name="Arial", size=8, bold=True, color="000000")
    r = 8
    for phase, tasks in doc["plan"]:
        c = _txt(ws.cell(r, 2), phase, bold=True)
        for col in range(2, 4 + n):
            ws.cell(r, col).fill = _fill(GREY)
        r += 1
        for t in tasks:
            _txt(ws.cell(r, 2), t.get("owner", ""), size=9)
            _txt(ws.cell(r, 3), t.get("task", ""), size=9)
            for k in range(n):
                cell = ws.cell(r, 4 + k)
                cell.border = BOX
                if t["start"] <= k + 1 <= t["end"]:
                    cell.fill = _fill(LIGHT if t.get("kind") == "func" else DARK)
            r += 1
    r += 1
    _txt(ws.cell(r, 3), "Legend:  dark blue = SAP Basis / ABAP / technical   ·   light blue = Functional / client / testing   ·   "
                        "orange = environment   ·   green = test stage", size=9, color="595959")
    r += 2
    _txt(ws.cell(r, 3), f"Staffing Plan (FTE per week; 1 = {hpw:g} hours)", bold=True)
    r += 2
    staff_head = r
    _head(ws.cell(r, 3), "Roles ↓ / Week # →")
    for k in range(n):
        _head(ws.cell(r, 4 + k), f"W{k + 1}")
    _head(ws.cell(r, 4 + n), "Total Effort (Hours)")
    r += 1
    first = r
    for role, fte in doc["staffing"]:
        _txt(ws.cell(r, 3), role).border = BOX
        for k, v in enumerate(fte):
            c = ws.cell(r, 4 + k, v)
            c.font = Font(name="Arial", size=10, color="0000FF")
            c.alignment = CENTER
            c.border = BOX
        c = ws.cell(r, 4 + n, f"=SUM({L(4)}{r}:{L(3 + n)}{r})*{hpw:g}")
        c.font = Font(name="Arial", size=10, bold=True)
        c.border = BOX
        r += 1
    last = r - 1
    tot_col = L(4 + n)
    _summary_rows(ws, r, 3, tot_col, first, last, doc)
    plan_first, plan_last = first, last

    # ---------------------------------------------------------------- ROM
    ws = wb.create_sheet("ROM")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 44
    for k in range(n):
        ws.column_dimensions[L(3 + k)].width = 7
    ws.column_dimensions[L(3 + n)].width = 13
    _txt(ws["B3"], "Staffing Plan", bold=True, size=12)
    _head(ws.cell(5, 2), "Roles ↓ / Week # →")
    for k in range(n):
        _head(ws.cell(5, 3 + k), f"W{k + 1}")
    _head(ws.cell(5, 3 + n), "Total Effort (Hours)")
    r = 6
    for idx in range(len(doc["staffing"])):
        src = plan_first + idx
        c = ws.cell(r, 2, f"='Project Plan'!C{src}")
        c.font = Font(name="Arial", size=10, color="008000")
        c.border = BOX
        for k in range(n):
            c = ws.cell(r, 3 + k, f"='Project Plan'!{L(4 + k)}{src}")
            c.font = Font(name="Arial", size=10, color="008000")
            c.alignment = CENTER
            c.border = BOX
        c = ws.cell(r, 3 + n, f"=SUM({L(3)}{r}:{L(2 + n)}{r})*{hpw:g}")
        c.font = Font(name="Arial", size=10, bold=True)
        c.border = BOX
        r += 1
    rom_first, rom_last = 6, r - 1
    r = _summary_rows(ws, r, 2, L(3 + n), rom_first, rom_last, doc)
    # commercial summary
    r += 2
    _txt(ws.cell(r, 2), "ROM Summary", bold=True, size=12)
    r += 1
    total_ref = f"{L(3 + n)}{r - 3}"  # grand total row from _summary_rows
    summ = [("Project Duration", f"{n} weeks"), ("Engagement Type", doc.get("engagement_type")),
            ("Delivery Channel", doc.get("delivery_channel")),
            ("Base Effort (hours)", calc["base_hours"]),
            (f"Contingency ({doc.get('contingency_pct', 0):g}%) (hours)", calc["contingency_hours"]),
            (f"Management Buffer ({doc.get('buffer_pct', 0):g}%) (hours)", calc["buffer_hours"]),
            ("Total Effort (hours)", calc["total_hours"]),
            ("Total Effort (person-days)", calc["total_days"]),
            ("Cost", f"{doc.get('currency')} {calc['total_cost']:,.0f}" if calc["total_cost"] else "TBC (effort × agreed rate)")]
    for k, v in summ:
        _head(ws.cell(r, 2), k, CYAN)
        ws.cell(r, 2).alignment = Alignment(horizontal="left", vertical="center")
        c = _txt(ws.cell(r, 3), v, bold=k.startswith("Total"))
        c.border = BOX
        if isinstance(v, (int, float)):
            c.number_format = "#,##0"
            c.alignment = Alignment(horizontal="left")
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=min(3 + n, 8))
        r += 1
    if doc.get("additional_scope"):
        r += 2
        _txt(ws.cell(r, 2), "Additional scope – NOT included in the total above (indicative, to be confirmed after assessment)", bold=True)
        r += 1
        for col, h in zip((2, 3, 4, 5), ("Additional component", "Basis", "High (h)", "Reason / note")):
            _head(ws.cell(r, col), h)
        ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=min(5 + 8, 3 + n + 6))
        r += 1
        a_first = r
        for comp, basis, hours, note in doc["additional_scope"]:
            _txt(ws.cell(r, 2), comp).border = BOX
            _txt(ws.cell(r, 3), basis).border = BOX
            c = ws.cell(r, 4, hours)
            c.font = Font(name="Arial", size=10, color="0000FF")
            c.border = BOX
            _txt(ws.cell(r, 5), note).border = BOX
            ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=min(5 + 8, 3 + n + 6))
            r += 1
        _txt(ws.cell(r, 2), "Indicative additional range", bold=True)
        ws.cell(r, 4, f"=SUM(D{a_first}:D{r - 1})").font = Font(name="Arial", size=10, bold=True)
        r += 1
    r += 1
    _txt(ws.cell(r, 2), "Blue numbers = estimate inputs (FTE per week / indicative hours); green = linked from Project Plan; "
                        "black = formulas.", size=9, color="595959")

    # -------------------------------------------------------- Assumptions
    ws = wb.create_sheet("Assumptions")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 140
    r = 2
    for group, items in doc.get("assumptions", {}).items():
        if not items:
            continue
        _head(ws.cell(r, 2), group)
        ws.cell(r, 2).alignment = Alignment(horizontal="left")
        r += 1
        for it in items:
            _txt(ws.cell(r, 2), it).border = BOX
            r += 1
        r += 1
    if doc.get("out_of_scope"):
        _head(ws.cell(r, 2), "Out of Scope")
        ws.cell(r, 2).alignment = Alignment(horizontal="left")
        r += 1
        for it in doc["out_of_scope"]:
            _txt(ws.cell(r, 2), it).border = BOX
            r += 1

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _summary_rows(ws, r, label_col, tot_col, first, last, doc):
    """Total / contingency / buffer / grand-total rows (formulas). Returns next row."""
    rows = [("Total", f"=SUM({tot_col}{first}:{tot_col}{last})")]
    cp, bp = float(doc.get("contingency_pct") or 0), float(doc.get("buffer_pct") or 0)
    base_ref = f"{tot_col}{r}"
    if cp:
        rows.append((f"Contingency ({cp:g}%)", f"={base_ref}*{cp / 100:g}"))
    if bp:
        rows.append((f"Management Buffer ({bp:g}%)", f"={base_ref}*{bp / 100:g}"))
    if cp or bp:
        rows.append(("Grand Total incl. Contingency & Buffer", f"=SUM({tot_col}{r}:{tot_col}{r + len(rows) - 1})"))
    for i, (label, f) in enumerate(rows):
        c = ws.cell(r, label_col, label)
        c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF" if i in (0, len(rows) - 1) else "000000")
        c.fill = _fill(CYAN if i in (0, len(rows) - 1) else GREY)
        c.border = BOX
        c = ws[f"{tot_col}{r}"]
        c.value = f
        c.font = Font(name="Arial", size=10, bold=True)
        c.number_format = "#,##0"
        c.fill = _fill(CYAN if i in (0, len(rows) - 1) else GREY)
        c.border = BOX
        r += 1
    return r

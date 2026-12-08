"""ROM / services proposal as a Word document (house format)."""
from __future__ import annotations

import io

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

import rom_model as M

HEAD_HEX = "1F3864"


def _shade(cell, hex_):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_)
    tcPr.append(shd)


def _table(d, rows, widths=None, bold_last=False):
    t = d.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            cell = t.cell(r, c)
            cell.text = str(val)
            for p in cell.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(10)
                    if r == 0:
                        run.font.bold = True
                        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                    if bold_last and r == len(rows) - 1:
                        run.font.bold = True
            if r == 0:
                _shade(cell, HEAD_HEX)
            elif r % 2 == 0:
                _shade(cell, "F2F2F2")
    d.add_paragraph()
    return t


def _bullets(d, items):
    for it in items:
        d.add_paragraph(str(it), style="List Bullet")


def build(doc: dict) -> bytes:
    doc = M.normalise(doc)
    calc = M.compute(doc)
    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(11)
    vendor, client = doc.get("vendor") or "Vendor", doc.get("client") or "Client"

    p = d.add_paragraph()
    r = p.add_run(f"{client} – {doc.get('title', '')}")
    r.bold = True
    r.font.size = Pt(20)
    r.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
    p = d.add_paragraph()
    r = p.add_run(f"ROM / Services Proposal  |  {vendor}  |  {doc.get('date', '')}")
    r.font.size = Pt(12)
    r.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
    if doc.get("current_target"):
        d.add_paragraph("  |  ".join(f"{c}: {a} → {b}" for c, a, b in doc["current_target"][:3])).runs[0].italic = True

    sec = iter(range(1, 50))
    d.add_heading(f"{next(sec)}. Executive Summary", 1)
    d.add_paragraph(doc.get("background") or f"{vendor} proposes to deliver the following for {client}: {doc.get('overall_scope', '')}")
    d.add_paragraph(f"The estimated duration is {doc['weeks']} weeks with a total effort of {calc['total_hours']:,.0f} hours "
                    f"(≈{calc['total_days']:,.0f} person-days) including {doc.get('contingency_pct', 0):g}% contingency and "
                    f"{doc.get('buffer_pct', 0):g}% management buffer. Engagement type: {doc.get('engagement_type')}; "
                    f"delivery: {doc.get('delivery_channel')}.")

    if doc.get("current_target"):
        d.add_heading(f"{next(sec)}. Current & Target Environment", 1)
        _table(d, [["Component", "Current", "Target"]] + [list(x) for x in doc["current_target"]])

    if doc.get("approach"):
        d.add_heading(f"{next(sec)}. Approach", 1)
        for i, (title, bullets) in enumerate(doc["approach"], 1):
            d.add_heading(f"Phase {i} – {title}", 2)
            _bullets(d, bullets)

    d.add_heading(f"{next(sec)}. Activities in Scope", 1)
    _bullets(d, doc.get("in_scope", []))
    for stage, items in doc.get("detailed_scope", []):
        d.add_heading(stage, 2)
        _bullets(d, items)
    if doc.get("testing_scope"):
        d.add_heading("Testing Scope", 2)
        _bullets(d, doc["testing_scope"])

    d.add_heading(f"{next(sec)}. Project Plan & Timeline", 1)
    rows = [["Phase", "Activity", "Owner", "Weeks"]]
    for phase, tasks in doc["plan"]:
        for i, t in enumerate(tasks):
            rows.append([phase if i == 0 else "", t["task"], t.get("owner", ""),
                         f"W{t['start']}" + (f"–W{t['end']}" if t["end"] != t["start"] else "")])
    _table(d, rows)
    envs = []
    for i, e in enumerate(doc["environments"], 1):
        if e and (not envs or envs[-1][0] != e):
            envs.append([e, i, i])
        elif envs and envs[-1][0] == e:
            envs[-1][2] = i
    if envs:
        d.add_paragraph("Environment sequence: " + "  →  ".join(f"{e} (W{a}" + (f"–W{b})" if b != a else ")") for e, a, b in envs))

    if doc.get("rr"):
        d.add_heading(f"{next(sec)}. Roles & Responsibilities", 1)
        _table(d, [["Task / Responsibility", vendor, client]] + [[t, "X" if v else "", "X" if c else ""] for t, v, c in doc["rr"]])

    d.add_heading(f"{next(sec)}. ROM Effort Estimate", 1)
    _table(d, [["Work Package", "Hours", "Person-Days"]] + [[w["package"], f"{w['hours']:,.0f}", f"{w['days']:,.1f}"] for w in calc["packages"]]
           + [["Base total", f"{calc['base_hours']:,.0f}", f"{calc['base_days']:,.1f}"]], bold_last=True)
    _table(d, [["Role", "FTE profile", "Hours"]] + [[r["role"], f"{sum(r['fte']):g} FTE-weeks", f"{r['hours']:,.0f}"] for r in calc["roles"]])
    hpd = float(doc.get("hours_per_day") or 8)
    _table(d, [["Summary", "Hours", "Person-Days"],
               ["Base effort", f"{calc['base_hours']:,.0f}", f"{calc['base_days']:,.1f}"],
               [f"Contingency ({doc.get('contingency_pct', 0):g}%)", f"{calc['contingency_hours']:,.0f}", f"{calc['contingency_hours'] / hpd:,.1f}"],
               [f"Management buffer ({doc.get('buffer_pct', 0):g}%)", f"{calc['buffer_hours']:,.0f}", f"{calc['buffer_hours'] / hpd:,.1f}"],
               ["TOTAL ROM", f"{calc['total_hours']:,.0f}", f"{calc['total_days']:,.1f}"]], bold_last=True)
    d.add_paragraph(f"Recommended commercial ROM range: {calc['range_days'][0]:,.0f}–{calc['range_days'][1]:,.0f} person-days. "
                    "Final fixed price should be confirmed after assessment."
                    + (f" Indicative cost: {doc.get('currency')} {calc['total_cost']:,.0f}." if calc["total_cost"] else ""))
    if doc.get("additional_scope"):
        d.add_heading("Additional scope (not included)", 2)
        _table(d, [["Component", "Basis", "High (h)", "Note"]] + [list(map(str, a)) for a in doc["additional_scope"]])

    d.add_heading(f"{next(sec)}. Assumptions & Exclusions", 1)
    for g, items in doc.get("assumptions", {}).items():
        if items:
            d.add_heading(g, 2)
            _bullets(d, items)
    if doc.get("out_of_scope"):
        d.add_heading("Out of Scope", 2)
        _bullets(d, doc["out_of_scope"])
    if doc.get("client_scope"):
        d.add_heading(f"{client} Responsibilities", 2)
        _bullets(d, doc["client_scope"])

    if doc.get("risks"):
        d.add_heading(f"{next(sec)}. Key Risks & Mitigations", 1)
        _table(d, [["Risk", "Mitigation"]] + [list(r) for r in doc["risks"]])

    if doc.get("deliverables"):
        d.add_heading(f"{next(sec)}. Deliverables", 1)
        _bullets(d, doc["deliverables"])

    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()

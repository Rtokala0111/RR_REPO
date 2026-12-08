"""ROM deck in the house format, built on the corporate master in
templates/rom_master.pptx (falls back to a plain 16:9 deck if it is missing)."""
from __future__ import annotations

import io
import os

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt

import rom_model as M

MASTER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "rom_master.pptx")
YELLOW, DARK, GREY, CARD_BG, ICON_BG = "FFD100", "2E3338", "5A6169", "FFFFFF", "FFF6CC"
TECH, FUNC, LINE = "2F5597", "9DC3E6", "D9D9D9"
SW, SH = 12192000, 6858000
LEFT, TOP, WIDTH = 700000, 1250000, 10800000


def rgb(h):
    return RGBColor.from_string(h)


class Deck:
    def __init__(self):
        if os.path.exists(MASTER):
            self.prs = Presentation(MASTER)
            self.layouts = {l.name: l for l in self.prs.slide_layouts}
        else:
            self.prs = Presentation()
            self.prs.slide_width, self.prs.slide_height = SW, SH
            self.layouts = {}
        self.n = 0

    def _layout(self, *names, fallback=6):
        for nm in names:
            if nm in self.layouts:
                return self.layouts[nm]
        return self.prs.slide_layouts[min(fallback, len(self.prs.slide_layouts) - 1)]

    def slide(self, title, layout=("2023 2-line H1, H2, and body-01", "2023 H1 only")):
        s = self.prs.slides.add_slide(self._layout(*layout))
        self.n += 1
        placed = False
        for ph in list(s.placeholders):
            t = ph.placeholder_format.type
            if ph.placeholder_format.idx == 0 and not placed:
                ph.text = title
                ph.left, ph.top, ph.width, ph.height = Emu(LEFT), Emu(420000), Emu(WIDTH), Emu(560000)
                tf = ph.text_frame
                tf.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf.word_wrap = False
                for p in tf.paragraphs:
                    for r in p.runs:
                        r.font.size = Pt(28 if len(title) <= 48 else 22)
                        r.font.bold = True
                placed = True
            elif "SLIDE_NUMBER" not in str(t):
                ph._element.getparent().remove(ph._element)
        if not placed:
            self.text(title, LEFT, 420000, WIDTH, 560000, 28 if len(title) <= 48 else 22, bold=True, color=DARK)
        self.text(str(self.n), SW - 600000, SH - 450000, 400000, 300000, 10, color=GREY, align=PP_ALIGN.RIGHT)
        return s

    # -- primitives -----------------------------------------------------
    def box(self, s, x, y, w, h, fill, line=None, shape=MSO_SHAPE.RECTANGLE):
        sh = s.shapes.add_shape(shape, Emu(x), Emu(y), Emu(w), Emu(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb = rgb(fill)
        if line:
            sh.line.color.rgb = rgb(line)
            sh.line.width = Pt(0.75)
        else:
            sh.line.fill.background()
        sh.shadow.inherit = False
        return sh

    def text(self, txt, x, y, w, h, size=14, bold=False, color=DARK, align=PP_ALIGN.LEFT, s=None, bullets=None,
             anchor=MSO_ANCHOR.TOP):
        s = s or self.prs.slides[-1]
        tb = s.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        lines = bullets if bullets is not None else [txt]
        for i, line in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            r = p.add_run()
            r.text = (f"•  {line}" if bullets is not None else str(line))
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.name = "Arial"
            r.font.color.rgb = rgb(color)
            if bullets is not None:
                p.space_after = Pt(4)
        return tb

    def table(self, s, rows, x, y, w, col_w=None, size=11, head=True, row_h=330000):
        t = s.shapes.add_table(len(rows), len(rows[0]), Emu(x), Emu(y), Emu(w), Emu(row_h * len(rows))).table
        if col_w:
            for i, cw in enumerate(col_w):
                t.columns[i].width = Emu(int(w * cw))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                cell = t.cell(r, c)
                cell.text = str(val)
                cell.margin_left = cell.margin_right = Emu(70000)
                cell.fill.solid()
                is_head = head and r == 0
                cell.fill.fore_color.rgb = rgb(DARK if is_head else ("F2F2F2" if r % 2 == 0 else "FFFFFF"))
                for p in cell.text_frame.paragraphs:
                    if c > 0 and str(val) in ("X", "✓"):
                        p.alignment = PP_ALIGN.CENTER
                    for run in p.runs:
                        run.font.size = Pt(size)
                        run.font.name = "Arial"
                        run.font.bold = is_head or (r == len(rows) - 1 and str(row[0]).startswith("Total"))
                        run.font.color.rgb = rgb("FFFFFF" if is_head else DARK)
        return t

    def cards(self, s, items, y=1350000, h=4600000, numbered=True, size=12):
        n = max(1, len(items))
        gap = 250000
        w = (WIDTH - gap * (n - 1)) // n
        for i, (head, bullets) in enumerate(items):
            x = LEFT + i * (w + gap)
            self.box(s, x, y, w, h, CARD_BG, line=LINE)
            self.box(s, x, y, w, 70000, YELLOW)
            if numbered:
                circ = self.box(s, x + 250000, y + 250000, 520000, 520000, ICON_BG, shape=MSO_SHAPE.OVAL)
                self.text(str(i + 1), x + 250000, y + 300000, 520000, 420000, 18, True, DARK, PP_ALIGN.CENTER, s)
            hy = y + (900000 if numbered else 250000)
            self.text(head, x + 250000, hy, w - 500000, 450000, 16, True, DARK, s=s)
            self.text("", x + 250000, hy + 500000, w - 500000, h - (hy - y) - 600000, size, False, GREY, s=s, bullets=bullets)

    def save(self):
        buf = io.BytesIO()
        self.prs.save(buf)
        return buf.getvalue()


def build(doc: dict) -> bytes:
    doc = M.normalise(doc)
    calc = M.compute(doc)
    d = Deck()
    vendor, client = doc.get("vendor") or "Vendor", doc.get("client") or "Client"

    # 1 cover
    s = d.prs.slides.add_slide(d._layout("2023 cover slide w/defaut photo #1 Black", fallback=0))
    d.n += 1
    for ph in s.placeholders:
        if ph.placeholder_format.idx == 0:
            ph.text = doc.get("title", "ROM")
        elif ph.placeholder_format.type is not None and "BODY" in str(ph.placeholder_format.type):
            ph.text = f"{vendor}\n{doc.get('date', '')}"
    if not any(ph.placeholder_format.idx == 0 for ph in s.placeholders):
        d.text(doc.get("title", "ROM"), LEFT, 1800000, 8000000, 1500000, 36, True, DARK, s=s)
        d.text(f"{vendor}\n{doc.get('date', '')}", LEFT, 3600000, 8000000, 800000, 16, False, GREY, s=s)

    agenda = ["Background and Overview", "Proposed Project Approach", "Scope of Work", "Timeline",
              "Roles and Responsibilities", "Project Team", "Key Assumptions", "ROM Estimate"]
    # 2 agenda
    s = d.prs.slides.add_slide(d._layout("2023 Agenda Black", fallback=1))
    d.n += 1
    body = next((ph for ph in s.placeholders if ph.placeholder_format.idx == 14), None)
    if body is not None:
        body.text_frame.text = agenda[0]
        for a in agenda[1:]:
            body.text_frame.add_paragraph().text = a
    else:
        d.text("Agenda", LEFT, 400000, WIDTH, 600000, 30, True, s=s)
        d.text("", LEFT, 1300000, WIDTH, 4500000, 18, s=s, bullets=agenda)

    # 3 background & overview
    s = d.slide("Project Background & Overview")
    intro = doc.get("background") or f"{vendor} has been engaged by {client} for: {doc.get('overall_scope', '')}"
    d.text(intro, LEFT, 1050000, WIDTH, 650000, 14, color=GREY, s=s)
    y = 1800000
    if doc.get("current_target"):
        rows = [["Component", "Current", "Target"]] + [list(r) for r in doc["current_target"]]
        d.table(s, rows, LEFT, y, WIDTH, [0.22, 0.39, 0.39], size=12)
        y += 330000 * len(rows) + 250000
    d.cards(s, [["Engagement Context", [doc.get("overall_scope", "")]],
                ["Requested Change", [doc.get("requested_change") or "; ".join(doc.get("deliverables", [])[:4])]]],
            y=y, h=max(1200000, 6100000 - y), numbered=False, size=12)

    # 4 approach
    s = d.slide("Proposed Project Approach")
    d.cards(s, [(a[0], a[1]) for a in doc.get("approach", [])[:4]], y=1200000, h=4800000, size=12)

    # 5 detailed steps (if detailed scope exists)
    if doc.get("detailed_scope"):
        s = d.slide("Detailed Steps")
        stages = doc["detailed_scope"][:3]
        d.cards(s, [(st, items[:8]) for st, items in stages], y=1200000, h=4800000, size=11)

    # 6 scope of work
    s = d.slide(f"{vendor} Scope of Work")
    d.text(doc.get("overall_scope", ""), LEFT, 1050000, WIDTH, 500000, 14, True, DARK, s=s)
    half = WIDTH // 2 - 150000
    d.text("In scope", LEFT, 1650000, half, 350000, 15, True, DARK, s=s)
    d.text("", LEFT, 2000000, half, 4000000, 12, False, GREY, s=s, bullets=doc.get("in_scope", [])[:9])
    d.text("Documentation & Deliverables", LEFT + half + 300000, 1650000, half, 350000, 15, True, DARK, s=s)
    d.text("", LEFT + half + 300000, 2000000, half, 4000000, 12, False, GREY, s=s, bullets=doc.get("deliverables", [])[:9])

    # 7 timeline
    s = d.slide("Proposed High Level Timeline")
    _timeline(d, s, doc)

    # 8 roles & responsibilities
    if doc.get("rr"):
        s = d.slide("Roles and Responsibilities")
        rr = doc["rr"][:14]
        rows = [["Task / Responsibility", vendor, client]] + [[t, "X" if v else "", "X" if c else ""] for t, v, c in rr]
        d.table(s, rows, LEFT, 1100000, WIDTH, [0.66, 0.17, 0.17], size=10, row_h=max(250000, min(330000, 4900000 // len(rows))))

    # 9 vendor team / 10 client team
    if doc.get("vendor_team"):
        s = d.slide(f"Proposed Project Resources – {vendor}")
        d.cards(s, [(g, roles) for g, roles in doc["vendor_team"][:4]], y=1300000, h=3200000, numbered=False, size=13)
    if doc.get("client_team"):
        s = d.slide(f"Proposed Project Resources – {client}")
        d.cards(s, [(nm, [desc]) for nm, desc in doc["client_team"][:4]], y=1300000, h=3400000, numbered=False, size=12)

    # 11 assumptions
    s = d.slide("Key Assumptions")
    groups = [(g, items) for g, items in doc.get("assumptions", {}).items() if items]
    d.cards(s, [(g, items[:7]) for g, items in groups[:3]], y=1150000, h=5000000, numbered=False, size=10)

    # 12 ROM
    s = d.slide("High-Level Project ROM")
    cost = f"{doc.get('currency')} {calc['total_cost']:,.0f}" if calc["total_cost"] else "TBC (effort × agreed rate)"
    left = [["Project Duration", f"{doc['weeks']} weeks"], ["Engagement Type", doc.get("engagement_type", "")],
            ["Delivery Channel", doc.get("delivery_channel", "")],
            ["Base Effort", f"{calc['base_hours']:,.0f} hours"],
            [f"Contingency ({doc.get('contingency_pct', 0):g}%)", f"{calc['contingency_hours']:,.0f} hours"],
            [f"Mgmt Buffer ({doc.get('buffer_pct', 0):g}%)", f"{calc['buffer_hours']:,.0f} hours"],
            ["Total Effort", f"{calc['total_hours']:,.0f} hours (≈{calc['total_days']:,.0f} person-days)"],
            ["Cost", cost]]
    if calc["additional_hours"]:
        left.append(["Additional Scope", f"Not included – up to {calc['additional_hours']:,.0f} h (indicative)"])
    d.table(s, left, LEFT, 1150000, 5700000, [0.4, 0.6], size=12, head=False, row_h=420000)
    rows = [["Effort by Role", "Hours"]] + [[r["role"], f"{r['hours']:,.0f}"] for r in calc["roles"]] + \
           [["Total (base)", f"{calc['base_hours']:,.0f}"]]
    d.table(s, rows, LEFT + 6000000, 1150000, WIDTH - 6000000, [0.72, 0.28], size=11, row_h=min(400000, 4800000 // len(rows)))

    # closing
    if "Custom Layout" in d.layouts:
        d.prs.slides.add_slide(d.layouts["Custom Layout"])
    return d.save()


def _timeline(d, s, doc):
    n = doc["weeks"]
    label_w = 3000000
    grid_x = LEFT + label_w
    grid_w = WIDTH - label_w
    cw = grid_w / n
    y = 1100000
    d.box(s, grid_x, y, grid_w, 330000, DARK)
    step = 1 if n <= 16 else 2
    for i in range(0, n, step):
        d.text(f"W{i + 1}", int(grid_x + i * cw), y + 20000, int(cw * step), 300000, 9 if n > 12 else 10, True, "FFFFFF",
               PP_ALIGN.CENTER, s)
    # environment band
    y += 360000
    i = 0
    while i < n:
        j = i
        while j + 1 < n and doc["environments"][j + 1] == doc["environments"][i]:
            j += 1
        if doc["environments"][i]:
            b = d.box(s, int(grid_x + i * cw) + 10000, y, int(cw * (j - i + 1)) - 20000, 260000, "C55A11")
            d.text(doc["environments"][i], int(grid_x + i * cw), y, int(cw * (j - i + 1)), 260000, 9, True, "FFFFFF", PP_ALIGN.CENTER, s,
                   anchor=MSO_ANCHOR.MIDDLE)
        i = j + 1
    d.text("Environment", LEFT, y, label_w, 260000, 10, True, GREY, s=s)
    y += 330000
    rows = []
    for name, tasks in doc["plan"]:
        rows.append(("phase", name, None))
        rows += [("task", t["task"], t) for t in tasks]
    per_task = len(rows) <= 26
    if not per_task:  # too many rows: one bar per phase
        rows = []
        for name, tasks in doc["plan"]:
            if tasks:
                kind = "tech" if sum(t.get("kind") == "tech" for t in tasks) >= len(tasks) / 2 else "func"
                rows.append(("task", name, {"start": min(t["start"] for t in tasks), "end": max(t["end"] for t in tasks), "kind": kind}))
    avail = 6250000 - y
    row_h = min(380000, avail // max(1, len(rows)))
    fs = 9 if row_h >= 280000 else 7
    for kind_row, label, t in rows:
        if kind_row == "phase":
            d.box(s, LEFT, y + 20000, WIDTH, row_h - 40000, "F2F2F2")
            d.text(label, LEFT + 50000, y, WIDTH, row_h, fs + 1, True, DARK, s=s, anchor=MSO_ANCHOR.MIDDLE)
        else:
            d.text(label[:95], LEFT + (150000 if per_task else 50000), y, label_w - 200000, row_h, fs, False, DARK, s=s,
                   anchor=MSO_ANCHOR.MIDDLE)
            bx = int(grid_x + (t["start"] - 1) * cw) + 15000
            bw = int(cw * (t["end"] - t["start"] + 1)) - 30000
            d.box(s, bx, y + 50000, bw, row_h - 100000, TECH if t.get("kind") != "func" else FUNC, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
            if t.get("owner") and bw >= 1000000:
                d.text(t["owner"][:40], bx, y, bw, row_h, 7, False, "FFFFFF" if t.get("kind") != "func" else DARK, PP_ALIGN.CENTER, s,
                       anchor=MSO_ANCHOR.MIDDLE)
        d.box(s, LEFT, y + row_h - 4000, WIDTH, 4000, LINE)
        y += row_h

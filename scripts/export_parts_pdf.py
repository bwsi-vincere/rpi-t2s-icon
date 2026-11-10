"""Export docs/parts-procurement.md to PDF and DOCX."""

import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(BASE, "docs", "parts-procurement.md")
DOCX = os.path.join(BASE, "docs", "parts-procurement.docx")
PDF = os.path.join(BASE, "docs", "parts-procurement.pdf")
FONT = r"C:\Windows\Fonts\arial.ttf"
FONT_B = r"C:\Windows\Fonts\arialbd.ttf"


def parse_inline(text):
    parts = []
    pattern = re.compile(r"\*\*(.+?)\*\*")
    pos = 0
    for match in pattern.finditer(text):
        if match.start() > pos:
            parts.append(("", text[pos:match.start()]))
        parts.append(("b", match.group(1)))
        pos = match.end()
    if pos < len(text):
        parts.append(("", text[pos:]))
    return parts or [("", text)]


def blocks(markdown):
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.strip() == "---":
            i += 1
            yield ("hr",)
            continue
        if line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|\s*-+", lines[i + 1]):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not re.match(r"^-+$", cells[0].replace(" ", "")):
                    rows.append(cells)
                i += 1
            yield ("table", rows)
            continue
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            yield ("heading", level, line[level:].strip())
            i += 1
            continue
        if line.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(lines[i][2:].strip())
                i += 1
            yield ("list", items)
            continue
        para = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "|", "-", "---")):
            para.append(lines[i].strip())
            i += 1
        yield ("para", " ".join(para))


def write_docx(items):
    from docx import Document
    from docx.shared import Inches, Pt

    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.85)
        section.bottom_margin = Inches(0.85)
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)

    for item in items:
        kind = item[0]
        if kind == "heading":
            doc.add_heading(item[2], level=min(item[1], 3))
        elif kind == "para":
            p = doc.add_paragraph()
            for kind_run, chunk in parse_inline(item[1]):
                run = p.add_run(chunk)
                if kind_run == "b":
                    run.bold = True
        elif kind == "list":
            for entry in item[1]:
                p = doc.add_paragraph(style="List Bullet")
                for kind_run, chunk in parse_inline(entry):
                    run = p.add_run(chunk)
                    if kind_run == "b":
                        run.bold = True
        elif kind == "hr":
            doc.add_paragraph()
        elif kind == "table":
            rows = item[1]
            cols = max(len(r) for r in rows)
            table = doc.add_table(rows=len(rows), cols=cols)
            table.style = "Table Grid"
            for r, row in enumerate(rows):
                for c in range(cols):
                    cell = table.cell(r, c)
                    cell.text = row[c] if c < len(row) else ""
                    if r == 0:
                        for p in cell.paragraphs:
                            for run in p.runs:
                                run.bold = True
            doc.add_paragraph()
    doc.save(DOCX)


def write_pdf(items):
    from fpdf import FPDF

    class Doc(FPDF):
        def footer(self):
            self.set_y(-12)
            self.set_font("Arial", size=9)
            self.set_text_color(100, 100, 100)
            self.cell(0, 8, f"Page {self.page_no()}", align="C")

    pdf = Doc()
    pdf.set_auto_page_break(auto=True, margin=14)
    if os.path.isfile(FONT):
        pdf.add_font("Arial", "", FONT)
        pdf.add_font("Arial", "B", FONT_B)
    pdf.add_page()
    pdf.set_text_color(20, 20, 20)

    def plain(text):
        return re.sub(r"\*\*(.+?)\*\*", r"\1", text)

    for item in items:
        pdf.set_x(pdf.l_margin)
        kind = item[0]
        if kind == "heading":
            level, text = item[1], plain(item[2])
            size = {1: 16, 2: 13, 3: 11}.get(level, 11)
            pdf.ln(2 if level > 1 else 0)
            pdf.set_font("Arial", "B", size)
            pdf.multi_cell(0, size * 0.5, text)
            pdf.ln(1)
        elif kind == "para":
            pdf.set_font("Arial", "", 10)
            pdf.multi_cell(0, 5, plain(item[1]))
            pdf.ln(1)
        elif kind == "list":
            pdf.set_font("Arial", "", 10)
            for entry in item[1]:
                pdf.set_x(pdf.l_margin)
                pdf.multi_cell(0, 5, "- " + plain(entry))
            pdf.ln(1)
        elif kind == "hr":
            pdf.ln(2)
        elif kind == "table":
            rows = item[1]
            cols = max(len(r) for r in rows)
            width = (pdf.w - pdf.l_margin - pdf.r_margin) / cols
            font_size = 8 if cols > 4 else 9
            for r, row in enumerate(rows):
                pdf.set_font("Arial", "B" if r == 0 else "", font_size)
                pdf.set_fill_color(235, 238, 242 if r == 0 else 255)
                y0 = pdf.get_y()
                if y0 > pdf.h - 20:
                    pdf.add_page()
                    y0 = pdf.get_y()
                x = pdf.l_margin
                max_h = 0
                for c in range(cols):
                    text = plain(row[c] if c < len(row) else "")
                    pdf.set_xy(x, y0)
                    pdf.multi_cell(width, 4, text, border=1, fill=True)
                    max_h = max(max_h, pdf.get_y() - y0)
                    x += width
                pdf.set_y(y0 + max_h)
            pdf.ln(2)
    pdf.output(PDF)


def main():
    text = open(SRC, encoding="utf-8").read()
    items = list(blocks(text))
    write_docx(items)
    write_pdf(items)
    print(DOCX)
    print(PDF)


if __name__ == "__main__":
    main()

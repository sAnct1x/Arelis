"""Markdown/table parsing and PDF, DOCX, and CSV renderers for DocumentTool."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from arelis.mathtext import display_math_plain, flatten_latex

_SANS = "Zen Kaku Gothic New"
_MONO = "Space Mono"
_PDF_FACE = "Desk"
_FONT_DIR = Path(__file__).resolve().parents[1] / "ui" / "fonts"
_MAX_ROWS = 5_000
_MAX_COLS = 40
_MD_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_MD_BULLET = re.compile(r"^[-*+]\s+(.*)$")
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
_TABLE_RULE = re.compile(r"^:?-{3,}:?$")


def _plain(text: str) -> str:
    return _MD_BOLD.sub(r"\1", (text or "").replace("\r\n", "\n"))


def _clean(text: str) -> str:
    return flatten_latex(_plain(text)).strip()


def _markdown_table(body: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in (body or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if cells and all(_TABLE_RULE.fullmatch(c or "") for c in cells):
            continue
        if cells:
            rows.append([_clean(c) for c in cells[:_MAX_COLS]])
        if len(rows) >= _MAX_ROWS:
            break
    return rows


def _table_chunk(lines: list[str]) -> list[list[str]] | None:
    if not lines or not all(ln.lstrip().startswith("|") for ln in lines):
        return None
    rows = _markdown_table("\n".join(lines))
    return rows or None


def _blocks(body: str) -> list[tuple[str, Any]]:
    """Split markdown-ish body into (kind, payload) blocks."""
    text = _plain(body).strip()
    if not text:
        return []
    out: list[tuple[str, Any]] = []
    for chunk in re.split(r"\n{2,}", text):
        lines = [ln.rstrip() for ln in chunk.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        math = display_math_plain("\n".join(lines))
        if math:
            out.append(("math", math))
            continue
        table = _table_chunk(lines)
        if table:
            out.append(("table", table))
            continue
        first = _MD_HEADING.match(lines[0])
        if first and len(lines) == 1:
            level = min(len(first.group(1)), 3)
            out.append((f"h{level}", _clean(first.group(2))))
            continue
        bullets = [_MD_BULLET.match(ln) for ln in lines]
        if all(bullets):
            for match in bullets:
                assert match is not None
                out.append(("li", _clean(match.group(1))))
            continue
        out.append(("p", _clean("\n".join(lines))))
    return out


def _parse_rows(raw: str, *, body: str) -> list[list[str]]:
    text = (raw or "").strip()
    if text:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list) and parsed:
            rows: list[list[str]] = []
            for item in parsed[:_MAX_ROWS]:
                if isinstance(item, list):
                    rows.append([_clean(str(c)) for c in item[:_MAX_COLS]])
                else:
                    rows.append([_clean(str(item))])
            return rows
        reader = csv.reader(io.StringIO(text))
        return [
            [_clean(c) for c in row[:_MAX_COLS]]
            for row in reader
            if any(c.strip() for c in row)
        ][:_MAX_ROWS]
    table = _markdown_table(body)
    if table:
        return table
    lines = [ln.strip() for ln in (body or "").splitlines() if ln.strip()]
    if not lines:
        return []
    if any("," in ln or "\t" in ln for ln in lines[:3]):
        reader = csv.reader(io.StringIO("\n".join(lines)))
        return [
            [_clean(c) for c in row[:_MAX_COLS]]
            for row in reader
            if any(c.strip() for c in row)
        ][:_MAX_ROWS]
    return [[_clean(ln)] for ln in lines[:_MAX_ROWS]]


def _bundled_pair(regular_name: str, bold_name: str) -> tuple[str, str] | None:
    regular = _FONT_DIR / regular_name
    if not regular.is_file():
        return None
    bold = _FONT_DIR / bold_name
    return str(regular), str(bold if bold.is_file() else regular)


def _pdf_font_files() -> tuple[str, str, str | None]:
    """Desk face, then IBM Plex, then matplotlib's DejaVu."""
    for regular_name, bold_name in (
        ("ZenKakuGothicNew-Regular.ttf", "ZenKakuGothicNew-Bold.ttf"),
        ("IBMPlexSans-Regular.ttf", "IBMPlexSans-SemiBold.ttf"),
    ):
        pair = _bundled_pair(regular_name, bold_name)
        if pair is not None:
            return pair[0], pair[1], None
    return _dejavu_paths()


def _dejavu_paths() -> tuple[str, str, str | None]:
    from matplotlib import font_manager

    regular = Path(
        font_manager.findfont(
            font_manager.FontProperties(family="DejaVu Sans", weight="normal")
        )
    )
    bold = Path(
        font_manager.findfont(
            font_manager.FontProperties(family="DejaVu Sans", weight="bold")
        )
    )
    italic = Path(
        font_manager.findfont(
            font_manager.FontProperties(family="DejaVu Sans", style="italic")
        )
    )
    sibling = regular.with_name("DejaVuSans-Bold.ttf")
    if sibling.is_file():
        bold = sibling
    oblique = regular.with_name("DejaVuSans-Oblique.ttf")
    if oblique.is_file():
        italic = oblique
    if not regular.is_file():
        raise FileNotFoundError("DejaVu Sans is required to write a PDF.")
    if not bold.is_file():
        bold = regular
    italic_path = str(italic) if italic.is_file() else None
    return str(regular), str(bold), italic_path


def _pdf_table(pdf: Any, rows: list[list[str]]) -> None:
    if not rows:
        return
    width = max(len(row) for row in rows)
    padded = [list(row) + [""] * (width - len(row)) for row in rows]
    try:
        with pdf.table(text_align="LEFT") as table:
            for data_row in padded:
                row = table.row()
                for cell in data_row:
                    row.cell(str(cell))
        pdf.ln(2)
        return
    except Exception:
        pass
    usable = pdf.w - pdf.l_margin - pdf.r_margin
    col_w = usable / max(width, 1)
    pdf.set_font(_PDF_FACE, "", 10)
    for data_row in padded:
        y0 = pdf.get_y()
        if y0 > pdf.h - 28:
            pdf.add_page()
            y0 = pdf.get_y()
        x = pdf.l_margin
        bottom = y0
        for cell in data_row:
            pdf.set_xy(x, y0)
            pdf.multi_cell(
                col_w, 5, str(cell), border=1, new_x="RIGHT", new_y="TOP"
            )
            bottom = max(bottom, pdf.get_y())
            x += col_w
        pdf.set_xy(pdf.l_margin, max(bottom, y0 + 5))
    pdf.ln(2)


def _write_pdf(dest: Path, title: str, body: str) -> None:
    from fpdf import FPDF

    regular, bold, italic = _pdf_font_files()
    pdf = FPDF(format="letter", unit="mm")
    pdf.set_auto_page_break(auto=True, margin=22)
    pdf.add_font(_PDF_FACE, fname=regular)
    pdf.add_font(_PDF_FACE, style="B", fname=bold)
    if italic:
        pdf.add_font(_PDF_FACE, style="I", fname=italic)
    pdf.add_page()
    heading = _clean(title) or dest.stem.replace("-", " ")
    pdf.set_font(_PDF_FACE, "B", 18)
    pdf.multi_cell(0, 9, heading, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    blocks = _blocks(body) or [("p", _clean(body) or heading)]
    for kind, payload in blocks:
        if kind == "table":
            pdf.set_font(_PDF_FACE, "", 10)
            _pdf_table(pdf, payload)
            continue
        text = str(payload or "")
        if not text:
            continue
        if kind == "math":
            pdf.ln(2)
            pdf.set_font(_PDF_FACE, "I" if italic else "", 12)
            pdf.multi_cell(0, 7, text, align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
            continue
        if kind == "h1":
            pdf.set_font(_PDF_FACE, "B", 14)
            pdf.ln(3)
            pdf.multi_cell(0, 8, text, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        elif kind == "h2":
            pdf.set_font(_PDF_FACE, "B", 12)
            pdf.ln(2)
            pdf.multi_cell(0, 7, text, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        elif kind == "h3":
            pdf.set_font(_PDF_FACE, "B", 11)
            pdf.ln(2)
            pdf.multi_cell(0, 6.5, text, new_x="LMARGIN", new_y="NEXT")
        elif kind == "li":
            pdf.set_font(_PDF_FACE, "", 11)
            pdf.multi_cell(0, 6, f"  •  {text}", new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font(_PDF_FACE, "", 11)
            pdf.multi_cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
    pdf.output(str(dest))


def _face_run(run: Any, name: str, size: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    run.font.name = name
    run.font.size = Pt(size)
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.append(r_fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        r_fonts.set(qn(attr), name)


def _paint_runs(paragraph: Any, *, size: int, mono: bool = False) -> None:
    name = _MONO if mono else _SANS
    for run in paragraph.runs:
        _face_run(run, name, size)


def _write_docx(dest: Path, title: str, body: str) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = _SANS
    heading = _clean(title) or dest.stem.replace("-", " ")
    _paint_runs(doc.add_heading(heading, level=0), size=18)
    blocks = _blocks(body) or [("p", _clean(body) or heading)]
    for kind, payload in blocks:
        if kind == "table":
            rows = payload
            if not rows:
                continue
            width = max(len(row) for row in rows)
            table = doc.add_table(rows=len(rows), cols=width)
            table.style = "Table Grid"
            for r_i, row in enumerate(rows):
                for c_i in range(width):
                    cell = table.cell(r_i, c_i)
                    cell.text = str(row[c_i]) if c_i < len(row) else ""
                    for para in cell.paragraphs:
                        _paint_runs(para, size=10)
            doc.add_paragraph("")
            continue
        text = str(payload or "")
        if not text:
            continue
        if kind == "math":
            para = doc.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = para.add_run(text)
            run.italic = True
            _paint_runs(para, size=13, mono=True)
            continue
        if kind == "h1":
            _paint_runs(doc.add_heading(text, level=1), size=14)
        elif kind == "h2":
            _paint_runs(doc.add_heading(text, level=2), size=12)
        elif kind == "h3":
            _paint_runs(doc.add_heading(text, level=3), size=11)
        elif kind == "li":
            _paint_runs(doc.add_paragraph(text, style="List Bullet"), size=11)
        else:
            para = doc.add_paragraph(text)
            _paint_runs(para, size=11)
    doc.save(str(dest))


def _write_csv(dest: Path, rows: list[list[str]]) -> None:
    with dest.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerows(rows)

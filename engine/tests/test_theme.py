"""Tests for theme extraction across PPTX, DOCX, XLSX, PDF, HTML/CSS and THEME.md round-trip."""

from __future__ import annotations

import io
from pathlib import Path

from blueprint_studio.model import default_theme
from blueprint_studio.render.pdfwriter import PDFWriter
from blueprint_studio.theme.extract import extract_theme
from blueprint_studio.theme.markdown import parse_theme_markdown, render_theme_markdown


def _make_sample_pptx() -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shp = slide.shapes.add_shape(1, Inches(1), Inches(1), Inches(4), Inches(1))
    shp.fill.solid()
    shp.fill.fore_color.rgb = RGBColor(0x0B, 0x53, 0x94)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _make_sample_docx() -> bytes:
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    doc.sections[0].page_width = Inches(8.5)
    doc.sections[0].page_height = Inches(11.0)
    doc.styles["Normal"].font.name = "Georgia"
    doc.styles["Normal"].font.size = Pt(11)
    doc.styles["Heading 1"].font.name = "Trebuchet MS"
    doc.styles["Heading 1"].font.size = Pt(22)
    doc.styles["Heading 1"].font.color.rgb = RGBColor(0x0B, 0x53, 0x94)
    doc.add_heading("Sample Heading", level=1)
    doc.add_paragraph("Body paragraph text.")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_sample_xlsx() -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Header"
    ws["A1"].fill = PatternFill("solid", fgColor="1B4F72")
    ws["A1"].font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_sample_pdf() -> bytes:
    w = PDFWriter(title="Sample Brand")
    p = w.add_page(612, 792)
    p.rect(36, 36, 540, 48, fill="#1F3A93")
    p.text_box(48, 48, 400, 30, "Corporate Header", font_family="Times", size_pt=18, bold=True, color="#FFFFFF")
    return w.to_bytes()


def _make_sample_html() -> bytes:
    html = """<!doctype html>
    <html><head><style>
    :root { --primary: #2C3E50; --secondary: #18BC9C; --background: #FFFFFF; --text: #222222; }
    body { font-family: 'Inter', sans-serif; font-size: 16px; color: #222222; }
    h1 { font-family: 'Merriweather', serif; font-size: 32px; color: #2C3E50; }
    </style></head><body><h1>Hello</h1></body></html>"""
    return html.encode("utf-8")


def test_extract_each_file_type_and_merge():
    # Individual extractors
    t_pptx, r_pptx = extract_theme([("deck.pptx", _make_sample_pptx())], name="Deck Theme")
    assert t_pptx["slide"]["w"] in range(1275, 1285)
    assert len(r_pptx) >= 2

    t_docx, _ = extract_theme([("doc.docx", _make_sample_docx())], name="Doc Theme")
    assert t_docx["fonts"]["body"] == "Georgia"
    assert t_docx["fonts"]["heading"] == "Trebuchet MS"
    assert t_docx["typeScale"]["h1"]["size"] == 22.0

    t_xlsx, _ = extract_theme([("sheet.xlsx", _make_sample_xlsx())], name="Sheet Theme")
    assert t_xlsx["tables"]["headerFill"] == "#1B4F72"

    t_pdf, _ = extract_theme([("brief.pdf", _make_sample_pdf())], name="PDF Theme")
    assert t_pdf["colors"]["primary"] == "#1F3A93"
    assert abs(t_pdf["page"]["w"] - 816) <= 2

    t_html, _ = extract_theme([("brand.html", _make_sample_html())], name="Web Theme")
    assert t_html["colors"]["primary"] == "#2C3E50"
    assert t_html["fonts"]["heading"] == "Merriweather"
    assert t_html["fonts"]["body"] == "Inter"
    assert t_html["typeScale"]["h1"]["size"] == 24.0

    # Multi-file merge provenance
    merged, rep = extract_theme(
        [
            ("deck.pptx", _make_sample_pptx()),
            ("doc.docx", _make_sample_docx()),
            ("sheet.xlsx", _make_sample_xlsx()),
            ("brand.html", _make_sample_html()),
        ],
        name="Merged Brand",
    )
    assert len(merged["sources"]) == 4
    assert len(rep) >= 5


def test_theme_markdown_roundtrip():
    orig = default_theme()
    orig["name"] = "Northstar Brand"
    orig["id"] = "northstar_brand"
    orig["colors"]["primary"] = "#0A3D62"
    md = render_theme_markdown(orig)
    assert "## Machine-Readable Tokens" in md
    assert "python-pptx" in md
    assert "python-docx" in md
    assert "openpyxl" in md

    parsed = parse_theme_markdown(md)
    assert parsed["id"] == orig["id"]
    assert parsed["name"] == orig["name"]
    assert parsed["colors"]["primary"] == "#0A3D62"
    assert parsed["typeScale"] == orig["typeScale"]

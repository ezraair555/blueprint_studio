"""Tests for all 6 renderers (PDF, PPTX, DOCX, XLSX, HTML, Markdown) and bundle."""

from __future__ import annotations

import io
import base64
import re
import zipfile
from pathlib import Path

import pytest

from blueprint_studio.bind import apply_bindings
from blueprint_studio.bundle import build_bundle_zip
from blueprint_studio.model import ALL_FORMATS, load_blueprint
from blueprint_studio.pipeline.runner import run_pipeline
from blueprint_studio.render import render_format
from blueprint_studio.render.markdown import render_markdown

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def test_pdf_embeds_century_new_gothic(tmp_path: Path):
    from blueprint_studio.fonts import custom_font_available
    from blueprint_studio.model import normalize_blueprint
    from blueprint_studio.render.pdf import render_pdf

    if not custom_font_available("CenturyNewGothic-Book"):
        pytest.skip("Century New Gothic / URW Gothic font is not available")

    bp = normalize_blueprint(
        {
            "meta": {"name": "Font Test", "slug": "font_test"},
            "pages": [
                {
                    "id": "p1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Page 1",
                            "x": 0,
                            "y": 0,
                            "w": 816,
                            "h": 1056,
                            "role": "page",
                            "children": [
                                {
                                    "id": "t1",
                                    "type": "text",
                                    "name": "Title",
                                    "x": 60,
                                    "y": 60,
                                    "w": 600,
                                    "h": 80,
                                    "text": "Century New Gothic test",
                                    "fontFamily": "Century New Gothic",
                                    "fontSize": 32,
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )
    out = render_pdf(bp, tmp_path / "font.pdf")
    data = out.read_bytes()
    assert b"/FontFile2" in data
    assert b"/Subtype /TrueType" in data
    assert b"CenturyNewGothic-Book" in data


def test_render_all_formats_and_reopen(tmp_path: Path):
    bp = load_blueprint(EXAMPLE_BP)
    pipe_res = run_pipeline(bp, base_dir=tmp_path)
    bound_bp = apply_bindings(bp, datasets=pipe_res.datasets)

    outputs: dict[str, Path] = {}
    for fmt in ALL_FORMATS:
        outputs[fmt] = render_format(fmt, bound_bp, tmp_path / "out", datasets=pipe_res.datasets)
        assert outputs[fmt].exists()
        assert outputs[fmt].stat().st_size > 200

    # PDF check: starts with %PDF and has 5 pages (3 slides + 2 letter pages; sheet has export.pdf=false)
    pdf_bytes = outputs["pdf"].read_bytes()
    assert pdf_bytes.startswith(b"%PDF-1.4")
    page_objs = re.findall(rb"/Type\s*/Page\b", pdf_bytes)
    assert len(page_objs) == 5

    # PPTX check: reopen with python-pptx, verify 3 slides, native chart, table, speaker notes
    from pptx import Presentation

    prs = Presentation(str(outputs["pptx"]))
    assert len(prs.slides) == 3
    assert "2026-11" in prs.slides[0].notes_slide.notes_text_frame.text
    slide2 = prs.slides[1]
    assert any(s.has_chart for s in slide2.shapes)
    assert any(s.has_table for s in slide2.shapes)

    # DOCX check: reopen with python-docx, verify headings, tables, embedded chart image
    from docx import Document

    doc = Document(str(outputs["docx"]))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Workforce Executive Brief" in all_text
    assert len(doc.tables) >= 2  # KPI row + callout + scorecard table
    assert len(doc.inline_shapes) >= 1  # matplotlib chart PNG

    # XLSX check: reopen with openpyxl, verify Summary, tables, chart sheets, dataset sheets
    import openpyxl

    wb = openpyxl.load_workbook(str(outputs["xlsx"]))
    assert "Summary" in wb.sheetnames
    assert any(n.startswith("Dataset_") for n in wb.sheetnames)
    assert any(len(wb[n]._charts) > 0 for n in wb.sheetnames)

    # HTML check: CSS custom properties + inline SVG + real tables + print CSS
    html_text = outputs["html"].read_text(encoding="utf-8")
    assert "--color-primary:" in html_text
    assert "<svg" in html_text
    assert "<table" in html_text
    assert "@media print" in html_text

    # Markdown check: mermaid diagram, designer notes (including note node), layers
    md_text = outputs["markdown"].read_text(encoding="utf-8")
    assert "```mermaid" in md_text
    assert "Confirm Q1 budget figures" in md_text
    assert "division_scorecard" in md_text


def test_bundle_zip_layout():
    bp = load_blueprint(EXAMPLE_BP)
    zbytes = build_bundle_zip(bp)
    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        names = set(zf.namelist())
        slug = bp["meta"]["slug"]
        for req in (
            f"{slug}/BLUEPRINT.md",
            f"{slug}/spec.md",
            f"{slug}/constitution.md",
            f"{slug}/tasks.md",
            f"{slug}/checklist.md",
            f"{slug}/canvas.json",
            f"{slug}/bundle-manifest.json",
            f"{slug}/THEME.md",
            f"{slug}/blueprint.json",
            f"{slug}/theme.json",
            f"{slug}/pipeline.py",
            f"{slug}/build_all.py",
            f"{slug}/requirements.txt",
            f"{slug}/README.md",
            f"{slug}/blueprint_studio/__init__.py",
        ):
            assert req in names


def test_markdown_includes_ai_text_prompts():
    bp = load_blueprint(EXAMPLE_BP)
    text_node = next(
        n
        for frame in bp["pages"][0]["nodes"]
        if frame.get("type") == "frame"
        for n in (frame.get("children") or [])
        if n.get("type") == "text"
    )
    text_node["aiText"] = {
        "enabled": True,
        "prompt": "Write a board-read summary of the reserve position.",
        "context": "Review monthly_table and budget_table.",
        "target": "Two sentences naming the reserve fund and net income.",
        "criteria": "Use pipeline values only; do not invent numbers.",
    }
    md = render_markdown(bp)
    assert "### AI Text Generation Prompts" in md
    assert "Write a board-read summary of the reserve position." in md
    assert "Review monthly_table and budget_table." in md
    assert "Use pipeline values only" in md


def test_underline_survives_text_renderers(tmp_path: Path):
    bp = load_blueprint(EXAMPLE_BP)
    text_nodes = [
        n
        for page in bp["pages"]
        for frame in page.get("nodes", [])
        if frame.get("type") == "frame"
        for n in (frame.get("children") or [])
        if n.get("type") == "text"
    ]
    text_node = text_nodes[0]
    text_node["text"] = "Underline check"
    for n in text_nodes:
        n["underline"] = True

    pipe_res = run_pipeline(bp, base_dir=tmp_path)
    bound_bp = apply_bindings(bp, datasets=pipe_res.datasets)

    html_path = render_format("html", bound_bp, tmp_path / "underline", datasets=pipe_res.datasets)
    assert "text-decoration:underline" in html_path.read_text(encoding="utf-8")

    pdf_path = render_format("pdf", bound_bp, tmp_path / "underline", datasets=pipe_res.datasets)
    assert pdf_path.read_bytes().startswith(b"%PDF")

    pptx_path = render_format("pptx", bound_bp, tmp_path / "underline", datasets=pipe_res.datasets)
    from pptx import Presentation

    prs = Presentation(str(pptx_path))
    assert any(
        run.font.underline
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_text_frame
        for paragraph in shape.text_frame.paragraphs
        for run in paragraph.runs
        if run.font.underline
    )

    docx_path = render_format("docx", bound_bp, tmp_path / "underline", datasets=pipe_res.datasets)
    from docx import Document

    doc = Document(str(docx_path))
    assert any(
        run.font.underline
        for paragraph in doc.paragraphs
        for run in paragraph.runs
        if run.font.underline
    )

    md = render_markdown(bound_bp)
    assert "underline" in md


def test_icon_layer_renders_as_image(tmp_path: Path):
    from PIL import Image

    bp = load_blueprint(EXAMPLE_BP)
    frame = next(
        frame
        for frame in bp["pages"][0]["nodes"]
        if frame.get("type") == "frame"
    )
    buf = io.BytesIO()
    Image.new("RGBA", (64, 64), (23, 59, 87, 255)).save(buf, format="PNG")
    src = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    frame["children"].append({
        "id": "icon-test",
        "type": "icon",
        "name": "Shield icon",
        "x": 20,
        "y": 20,
        "w": 48,
        "h": 48,
        "src": src,
        "icon": "shield",
        "fill": "transparent",
        "stroke": "transparent",
        "strokeWidth": 0,
    })

    pipe_res = run_pipeline(bp, base_dir=tmp_path)
    bound_bp = apply_bindings(bp, datasets=pipe_res.datasets)
    out_dir = tmp_path / "icon"
    for fmt in ("html", "pdf", "pptx", "docx"):
        path = render_format(fmt, bound_bp, out_dir, datasets=pipe_res.datasets)
        assert path.exists() and path.stat().st_size > 200

    assert src in (out_dir / "workforce_brief.html").read_text(encoding="utf-8")


def test_waterfall_and_combo_charts_render_across_formats(tmp_path: Path):
    from blueprint_studio.model import normalize_blueprint

    bp = normalize_blueprint(
        {
            "meta": {"name": "Chart Types", "slug": "chart_types"},
            "pages": [
                {
                    "id": "p1",
                    "name": "Charts",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "preset": "slide-16x9",
                            "children": [
                                {
                                    "id": "wf1",
                                    "type": "chart",
                                    "name": "Bridge",
                                    "x": 40,
                                    "y": 60,
                                    "w": 560,
                                    "h": 340,
                                    "text": "Cash Bridge",
                                    "chartType": "waterfall",
                                    "showLegend": True,
                                    "showValues": True,
                                    "data": {
                                        "categories": ["Start", "Sales", "Costs", "Total"],
                                        "series": [{"name": "Bridge", "values": [100, 40, -25, 115]}],
                                    },
                                },
                                {
                                    "id": "cb1",
                                    "type": "chart",
                                    "name": "Combo",
                                    "x": 640,
                                    "y": 60,
                                    "w": 560,
                                    "h": 340,
                                    "text": "Revenue vs Margin",
                                    "chartType": "combo",
                                    "showLegend": True,
                                    "showValues": True,
                                    "data": {
                                        "categories": ["Q1", "Q2", "Q3", "Q4"],
                                        "series": [
                                            {"name": "Revenue", "values": [120, 145, 160, 190]},
                                            {"name": "Target", "values": [110, 140, 155, 180]},
                                        ],
                                    },
                                },
                            ],
                        }
                    ],
                }
            ],
        }
    )
    out_dir = tmp_path / "charts"
    for fmt in ("html", "pdf", "pptx", "docx", "xlsx"):
        path = render_format(fmt, bp, out_dir)
        assert path.exists() and path.stat().st_size > 200
    html_text = (out_dir / "chart_types.html").read_text(encoding="utf-8")
    assert "Cash Bridge" in html_text
    assert "Revenue vs Margin" in html_text
    assert "Increase" in html_text
    assert "Decrease" in html_text
    assert "<polyline" in html_text

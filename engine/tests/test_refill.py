"""Acceptance tests for Phase 1: in-place OOXML refill (PPTX, XLSX, DOCX)."""
from __future__ import annotations

import io
from pathlib import Path

import openpyxl
from docx import Document
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt

from blueprint_studio.refill import refill_template
from blueprint_studio import workbench as wb


def _make_sample_pptx(path: Path) -> Path:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    # KPI text shape with distinct font
    tb = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(3.0), Inches(1.0))
    tb.name = "KPI_Revenue"
    p = tb.text_frame.paragraphs[0]
    run = p.add_run()
    run.text = "$1,000,000"
    run.font.size = Pt(28)
    run.font.bold = True

    # Native chart
    cd = CategoryChartData()
    cd.categories = ["Q1", "Q2"]
    cd.add_series("Sales", (100.0, 150.0))
    ch_shape = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.5), Inches(1.8), Inches(4.5), Inches(3.0), cd
    )
    ch_shape.name = "Sales_Chart"

    # Table
    tbl_shape = slide.shapes.add_table(3, 2, Inches(5.3), Inches(1.8), Inches(4.0), Inches(2.0))
    tbl_shape.name = "Region_Table"
    tbl = tbl_shape.table
    tbl.cell(0, 0).text = "Region"
    tbl.cell(0, 1).text = "Rev"
    tbl.cell(1, 0).text = "North"
    tbl.cell(1, 1).text = "500"
    tbl.cell(2, 0).text = "South"
    tbl.cell(2, 1).text = "500"

    # Untouched custom decorative shape (must remain untouched verbatim)
    star = slide.shapes.add_shape(MSO_SHAPE.STAR_5_POINT, Inches(8.5), Inches(0.4), Inches(1.0), Inches(1.0))
    star.name = "Untouched_Star_Badge"
    star.text = "BRAND"

    prs.save(str(path))
    return path


def _make_sample_xlsx(path: Path) -> Path:
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Summary"
    ws["A1"] = "Metric"
    ws["B1"] = "Value"
    ws["A2"] = "Revenue"
    ws["B2"] = 1000000
    ws["B2"].number_format = "$#,##0"
    ws["A3"] = "Double"
    ws["B3"] = "=B2*2"  # untouched formula must remain a formula!
    book.save(str(path))
    return path


def _make_sample_docx(path: Path) -> Path:
    doc = Document()
    sec = doc.sections[0]
    sec.header.paragraphs[0].text = "CONFIDENTIAL BOARD HEADER"
    p_title = doc.add_paragraph()
    r = p_title.add_run("Monthly Executive Brief")
    r.bold = True
    p_kpi = doc.add_paragraph()
    rk = p_kpi.add_run("$1,000,000")
    rk.bold = True
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Dept"
    tbl.cell(0, 1).text = "HC"
    tbl.cell(1, 0).text = "Eng"
    tbl.cell(1, 1).text = "100"
    doc.save(str(path))
    return path


def test_refill_pptx_preserves_untouched_shapes_and_updates_chart_table_kpi(tmp_path):
    tpl = _make_sample_pptx(tmp_path / "template_master.pptx")
    orig_bytes = tpl.read_bytes()
    out = tmp_path / "out.pptx"

    slots = [
        {"id": "s1_kpi", "kind": "metric", "page": 1, "status": "linked", "legacy_value": "$1,000,000", "meta": {"shape_name": "KPI_Revenue"}},
        {"id": "s1_chart", "kind": "visual", "page": 1, "status": "linked", "legacy_value": "chart", "meta": {"shape_name": "Sales_Chart", "chart": True}},
        {"id": "s1_table", "kind": "table", "page": 1, "status": "linked", "legacy_value": "3x2 table", "meta": {"shape_name": "Region_Table"}},
    ]
    values = {
        "s1_kpi": {"ok": True, "value": 2450000, "display": "$2,450,000"},
        "s1_chart": {
            "ok": True,
            "chart": {
                "categories": ["Q1", "Q2", "Q3"],
                "series": [{"name": "Sales", "values": [200.0, 310.0, 420.0]}],
            },
        },
        "s1_table": {
            "ok": True,
            "columns": ["Region", "Rev"],
            "rows": [["North", "1200"], ["South", "1250"]],
        },
    }

    rep = refill_template(tpl, out, slots, values, strict=True)
    assert rep["ok"] is True
    assert set(rep["updated_slots"]) == {"s1_kpi", "s1_chart", "s1_table"}
    # Original template_master never mutated
    assert tpl.read_bytes() == orig_bytes

    prs = Presentation(str(out))
    shapes = {s.name: s for s in prs.slides[0].shapes}
    assert shapes["KPI_Revenue"].text_frame.text == "$2,450,000"
    assert shapes["KPI_Revenue"].text_frame.paragraphs[0].runs[0].font.bold is True
    assert shapes["Region_Table"].table.cell(1, 1).text == "1200"
    assert shapes["Region_Table"].table.cell(2, 1).text == "1250"
    # Native chart preserved & updated
    assert shapes["Sales_Chart"].has_chart is True
    chart = shapes["Sales_Chart"].chart
    assert list(chart.series[0].values) == [200.0, 310.0, 420.0]
    # Untouched shape preserved verbatim
    assert "Untouched_Star_Badge" in shapes
    assert shapes["Untouched_Star_Badge"].text == "BRAND"


def test_refill_xlsx_preserves_formulas_and_number_format(tmp_path):
    tpl = _make_sample_xlsx(tmp_path / "template_master.xlsx")
    out = tmp_path / "out.xlsx"
    slots = [
        {"id": "x_rev", "kind": "metric", "page": 1, "status": "linked", "meta": {"sheet": "Summary", "cell": "B2"}},
    ]
    values = {"x_rev": {"ok": True, "value": 3500000, "display": "$3,500,000"}}

    rep = refill_template(tpl, out, slots, values, strict=True)
    assert rep["ok"] is True
    book = openpyxl.load_workbook(str(out), data_only=False)
    ws = book["Summary"]
    assert ws["B2"].value == 3500000
    assert ws["B2"].number_format == "$#,##0"
    assert ws["B3"].value == "=B2*2"


def test_refill_docx_preserves_header_and_updates_paragraph_and_table(tmp_path):
    tpl = _make_sample_docx(tmp_path / "template_master.docx")
    out = tmp_path / "out.docx"
    slots = [
        {"id": "d_kpi", "kind": "metric", "page": 1, "status": "linked", "legacy_value": "$1,000,000", "meta": {"paragraph_index": 1}},
        {"id": "d_tbl", "kind": "table", "page": 1, "status": "linked", "meta": {"table_index": 0}},
    ]
    values = {
        "d_kpi": {"ok": True, "value": 4200000, "display": "$4,200,000"},
        "d_tbl": {"ok": True, "columns": ["Dept", "HC"], "rows": [["Eng", "142"]]},
    }
    rep = refill_template(tpl, out, slots, values, strict=True)
    assert rep["ok"] is True
    doc = Document(str(out))
    assert doc.sections[0].header.paragraphs[0].text == "CONFIDENTIAL BOARD HEADER"
    assert doc.paragraphs[0].text == "Monthly Executive Brief"
    assert doc.paragraphs[1].text == "$4,200,000"
    assert doc.paragraphs[1].runs[0].bold is True
    assert doc.tables[0].cell(1, 1).text == "142"


def test_refill_strict_fails_loudly_on_unmatched_or_missing_linked_slot(tmp_path):
    tpl = _make_sample_pptx(tmp_path / "template_master.pptx")
    out = tmp_path / "out.pptx"
    slots = [
        {"id": "ghost_slot", "kind": "metric", "page": 9, "status": "linked", "meta": {"shape_name": "Missing"}},
    ]
    values = {"ghost_slot": {"ok": True, "value": 99, "display": "99"}}
    rep = refill_template(tpl, out, slots, values, strict=True)
    assert rep["ok"] is False
    assert "ghost_slot" in rep["unmatched_slots"]
    assert rep["errors"]


def test_workbench_build_project_uses_in_place_refill_for_native_pptx(tmp_path):
    ws = tmp_path / "ws"
    tpl = _make_sample_pptx(tmp_path / "board_deck.pptx")
    ing = wb.ingest_template(ws, "board_deck.pptx", tpl.read_bytes())
    slug = ing["project_id"]
    csv_bytes = b"region,rev\nNorth,1200\nSouth,1250\n"
    wb.attach_data_source(ws, slug, "sales.csv", csv_bytes)
    wb.generate_wiring(ws, slug)
    res = wb.build_project(ws, slug, formats=["pptx"])
    assert res["ok"] is True
    assert "refill" in res and "pptx" in res["refill"]
    assert res["refill"]["pptx"]["mode"] == "in_place_refill"
    assert (ws / "blueprints" / slug / "DATA_RULES.md").exists()
    out_pptx = ws / "blueprints" / slug / "output" / f"{slug}.pptx"
    assert out_pptx.exists()
    prs = Presentation(str(out_pptx))
    names = {s.name for s in prs.slides[0].shapes}
    assert "Untouched_Star_Badge" in names

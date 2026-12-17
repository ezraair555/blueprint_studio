"""Missing values must render as visible gaps, never as measured zeros.

A report tool cannot get this wrong: a missing number is not a zero. Each
renderer is exercised with a series containing a gap in the middle, and the
output is checked for the absence of a fabricated value and for a visible gap
marker.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from blueprint_studio.model import normalize_blueprint
from blueprint_studio.render import render_format
from blueprint_studio.render.gaps import GAP_LABEL, as_number, axis_bounds, fmt_delta, is_gap, segments


def _chart_bp(chart_type: str, values: list[object], node_id: str = "c1"):
    return normalize_blueprint(
        {
            "meta": {"name": "Gap Test", "slug": "gap_test"},
            "pages": [
                {
                    "id": "p1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "preset": "slide-16x9",
                            "children": [
                                {
                                    "id": node_id,
                                    "type": "chart",
                                    "name": "Gap Chart",
                                    "x": 40,
                                    "y": 60,
                                    "w": 560,
                                    "h": 340,
                                    "text": "Gap Chart",
                                    "chartType": chart_type,
                                    "showLegend": True,
                                    "showValues": True,
                                    "data": {
                                        "categories": ["Jan", "Feb", "Mar"],
                                        "series": [{"name": "Revenue", "values": values}],
                                    },
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )


def _chart_bp_line(values: list[object]):
    """Five categories, so a mid-series gap leaves two multi-point runs."""
    return normalize_blueprint(
        {
            "meta": {"name": "Gap Line", "slug": "gap_line"},
            "pages": [
                {
                    "id": "p1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "preset": "slide-16x9",
                            "children": [
                                {
                                    "id": "c1",
                                    "type": "chart",
                                    "name": "Gap Line",
                                    "x": 40,
                                    "y": 60,
                                    "w": 560,
                                    "h": 340,
                                    "text": "Gap Line",
                                    "chartType": "line",
                                    "showLegend": True,
                                    "showValues": True,
                                    "data": {
                                        "categories": ["Jan", "Feb", "Mar", "Apr", "May"],
                                        "series": [{"name": "Revenue", "values": values}],
                                    },
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )


# ---------------------------------------------------------------------------
# unit level
# ---------------------------------------------------------------------------


def test_is_gap_classifies_missing_values():
    assert is_gap(None)
    assert is_gap(float("nan"))
    assert is_gap(float("inf"))
    assert is_gap("")
    assert not is_gap(0)
    assert not is_gap(0.0)
    assert not is_gap(-1)


def test_as_number_rejects_gaps_and_booleans():
    # A boolean is present but is not a measurement: it must not chart as 0/1.
    assert as_number(True) is None
    assert as_number(False) is None
    assert as_number(0) == 0.0
    assert as_number("12.5") == 12.5
    assert as_number(None) is None
    assert as_number(float("nan")) is None
    assert as_number(float("inf")) is None


def test_axis_bounds_ignores_gaps_and_always_includes_zero():
    assert axis_bounds([None, None]) == (0.0, 1.0)
    lo, hi = axis_bounds([5.0, None, -3.0])
    assert lo == -3.0
    assert hi == 5.0


def test_segments_split_a_series_at_gaps():
    assert segments([1.0, None, 3.0]) == [[(0, 1.0)], [(2, 3.0)]]
    assert segments([1.0, 2.0]) == [[(0, 1.0), (1, 2.0)]]
    assert segments([None, None]) == []


# ---------------------------------------------------------------------------
# renderer level
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("chart_type", ["column", "bar", "line", "area", "combo"])
def test_html_chart_shows_gap_label(tmp_path: Path, chart_type: str):
    bp = _chart_bp(chart_type, [120.0, None, 160.0])
    path = render_format("html", bp, tmp_path / "out")
    html = Path(path).read_text(encoding="utf-8")
    assert GAP_LABEL in html, f"{chart_type}: gap was not marked visibly"


def test_html_line_chart_breaks_the_stroke_at_a_gap(tmp_path: Path):
    """A gap mid-series must split the stroke, not bridge it through zero."""
    bp = _chart_bp_line([120.0, 130.0, None, 160.0, 170.0])
    path = render_format("html", bp, tmp_path / "out")
    html = Path(path).read_text(encoding="utf-8")
    # Two runs of two points each -> two polylines. A bridged line would be one.
    assert html.count("<polyline") == 2, (
        f"expected 2 separate strokes, got {html.count('<polyline')}"
    )
    assert GAP_LABEL in html


def test_html_line_chart_with_isolated_points_still_marks_them(tmp_path: Path):
    """Single points either side of a gap draw markers, not a fake line."""
    bp = _chart_bp("line", [120.0, None, 160.0])
    path = render_format("html", bp, tmp_path / "out")
    html = Path(path).read_text(encoding="utf-8")
    assert html.count("<circle") >= 2, "present points were not marked"
    assert html.count("<polyline") == 0, "a line was drawn across a gap"
    assert GAP_LABEL in html


def test_xlsx_leaves_the_gap_cell_blank(tmp_path: Path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    bp = _chart_bp("column", [120.0, None, 160.0])
    path = render_format("xlsx", bp, tmp_path / "out")
    wb = load_workbook(Path(path))
    ws = wb.active
    numeric = [
        ws.cell(row=r, column=c).value
        for r in range(1, ws.max_row + 1)
        for c in range(1, ws.max_column + 1)
    ]
    numeric = [v for v in numeric if isinstance(v, (int, float))]
    # 120 and 160 are real; the gap must not appear as a measured 0.
    assert 0 not in numeric, f"a zero was fabricated for the gap: {numeric}"


def test_pptx_preserves_none_gap_in_chart_series(tmp_path: Path):
    pytest.importorskip("pptx")
    from pptx import Presentation

    bp = _chart_bp("column", [120.0, None, 160.0])
    path = render_format("pptx", bp, tmp_path / "out")
    prs = Presentation(str(Path(path)))
    assert len(prs.slides) >= 1
    chart_shapes = [sh for sh in prs.slides[0].shapes if sh.has_chart]
    assert chart_shapes, "expected chart shape on PPTX slide"
    vals = list(chart_shapes[0].chart.plots[0].series[0].values)
    assert vals == [120.0, None, 160.0], f"gap coerced to non-None in PPTX: {vals}"


def test_pdf_and_markdown_do_not_crash_on_a_gap(tmp_path: Path):
    bp = _chart_bp("column", [120.0, float("nan"), 160.0])
    for fmt in ("markdown", "pdf"):
        path = render_format(fmt, bp, tmp_path / f"out-{fmt}")
        assert Path(path).exists()
        assert Path(path).stat().st_size > 0


def test_docx_renders_without_crashing_on_a_gap(tmp_path: Path):
    pytest.importorskip("docx")
    bp = _chart_bp("column", [120.0, None, 160.0])
    path = render_format("docx", bp, tmp_path / "out")
    assert Path(path).exists()
    assert Path(path).stat().st_size > 0


def test_render_does_not_crash_when_every_value_is_missing(tmp_path: Path):
    bp = _chart_bp("column", [None, None, None])
    path = render_format("html", bp, tmp_path / "out")
    assert Path(path).exists()


def test_legitimate_zero_still_renders_as_a_real_value(tmp_path: Path):
    """A measured zero must not be confused with a gap."""
    bp = _chart_bp("column", [120.0, 0.0, 160.0])
    path = render_format("html", bp, tmp_path / "out")
    html = Path(path).read_text(encoding="utf-8")
    assert "<rect" in html
    assert GAP_LABEL not in html, "a real zero was wrongly marked as a gap"


def test_nan_in_a_series_is_treated_as_a_gap(tmp_path: Path):
    bp = _chart_bp("column", [120.0, float("nan"), 160.0])
    path = render_format("html", bp, tmp_path / "out")
    html = Path(path).read_text(encoding="utf-8")
    assert GAP_LABEL in html


def test_fmt_delta_handles_nan_inf_and_normal_values():
    assert fmt_delta(None) == ""
    assert fmt_delta("") == ""
    assert fmt_delta(False) == ""
    assert fmt_delta(float("nan")) == GAP_LABEL
    assert fmt_delta(float("inf")) == GAP_LABEL
    assert fmt_delta("NaN") == GAP_LABEL
    assert fmt_delta("+4.2%") == "+4.2%"
    assert fmt_delta(3.5) == "3.5"


def test_kpi_nan_delta_never_leaks_literal_nan_across_renderers(tmp_path: Path):
    bp = normalize_blueprint(
        {
            "meta": {"name": "KPI Gap Test", "slug": "kpi_gap_test"},
            "pages": [
                {
                    "id": "p1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "preset": "slide-16x9",
                            "children": [
                                {
                                    "id": "k1",
                                    "type": "kpi",
                                    "name": "KPI Missing",
                                    "x": 40,
                                    "y": 40,
                                    "w": 220,
                                    "h": 120,
                                    "text": "Missing KPI",
                                    "value": None,
                                    "delta": float("nan"),
                                    "trend": "up",
                                },
                                {
                                    "id": "k2",
                                    "type": "kpi",
                                    "name": "KPI Real",
                                    "x": 280,
                                    "y": 40,
                                    "w": 220,
                                    "h": 120,
                                    "text": "$1.2M",
                                    "value": 1200000,
                                    "delta": "+4.2%",
                                    "trend": "up",
                                },
                            ],
                        }
                    ],
                }
            ],
        }
    )

    html = Path(render_format("html", bp, tmp_path / "out-html")).read_text(encoding="utf-8")
    assert "nan" not in html.lower()
    assert GAP_LABEL in html
    assert "+4.2%" in html

    pdf_bytes = Path(render_format("pdf", bp, tmp_path / "out-pdf")).read_bytes()
    assert b"(nan)" not in pdf_bytes.lower()
    assert len(pdf_bytes) > 0

    pptx_mod = pytest.importorskip("pptx")
    prs = pptx_mod.Presentation(str(render_format("pptx", bp, tmp_path / "out-pptx")))
    pptx_text = "\n".join(sh.text for sh in prs.slides[0].shapes if sh.has_text_frame)
    assert "nan" not in pptx_text.lower()
    assert GAP_LABEL in pptx_text
    assert "+4.2%" in pptx_text

    docx_mod = pytest.importorskip("docx")
    doc = docx_mod.Document(str(render_format("docx", bp, tmp_path / "out-docx")))
    docx_text = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert "nan" not in docx_text.lower()
    assert GAP_LABEL in docx_text
    assert "+4.2%" in docx_text

    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.load_workbook(Path(render_format("xlsx", bp, tmp_path / "out-xlsx")))
    ws = wb["Summary"]
    deltas = [ws.cell(row=r, column=3).value for r in range(5, ws.max_row + 1)]
    assert GAP_LABEL in deltas
    assert "+4.2%" in deltas
    assert all(str(d or "").lower() != "nan" for d in deltas)

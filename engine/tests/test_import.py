"""Tests for importing PPTX, DOCX, XLSX, CSV, HTML, and PDF files into editable Blueprints."""

from __future__ import annotations

import base64
import io
import json
import threading
import urllib.request
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from blueprint_studio.importer import import_document
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.render.pdf import render_pdf
from blueprint_studio.server import create_server


def _sample_pptx_bytes() -> bytes:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    tb = s1.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(6), Inches(1))
    tb.text_frame.text = "Quarterly Review"
    tbl = s1.shapes.add_table(2, 2, Inches(0.8), Inches(2.0), Inches(5), Inches(1.5)).table
    tbl.cell(0, 0).text, tbl.cell(0, 1).text = "Region", "Sales"
    tbl.cell(1, 0).text, tbl.cell(1, 1).text = "North", "120"
    cd = CategoryChartData()
    cd.categories = ["Q1", "Q2"]
    cd.add_series("Rev", (10, 25))
    s1.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(6.5), Inches(2.0), Inches(5.5), Inches(3.5), cd)
    s1.notes_slide.notes_text_frame.text = "Highlight Q2 growth."
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _sample_docx_bytes() -> bytes:
    doc = Document()
    doc.add_heading("Annual Report", level=0)
    doc.add_heading("Executive Summary", level=1)
    doc.add_paragraph("Revenue grew 14% year over year.")
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Metric", "Value"
    t.cell(1, 0).text, t.cell(1, 1).text = "NPS", "68"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _sample_xlsx_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Metrics"
    ws.append(["Division", "Headcount"])
    ws.append(["Ops", 420])
    ws.append(["Eng", 310])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _sample_pdf_bytes(tmp_path: Path) -> bytes:
    bp = normalize_blueprint(
        {
            "meta": {"name": "PDF Sample", "slug": "pdf_sample"},
            "pages": [
                {
                    "id": "pg1",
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
                                {"id": "t1", "type": "text", "name": "Heading", "x": 60, "y": 60, "w": 600, "h": 48, "text": "Board Deck Summary", "fontSize": 28, "fontWeight": 700},
                                {"id": "t2", "type": "text", "name": "Body", "x": 60, "y": 130, "w": 600, "h": 40, "text": "Prepared for leadership review.", "fontSize": 14},
                            ],
                        }
                    ],
                }
            ],
        }
    )
    out_pdf = render_pdf(bp, tmp_path / "sample.pdf")
    return out_pdf.read_bytes()


def test_import_all_five_formats(tmp_path: Path) -> None:
    # PPTX
    bp, rep = import_document("deck.pptx", _sample_pptx_bytes())
    frame = bp["pages"][0]["nodes"][0]
    types = {n["type"] for n in frame["children"]}
    assert "table" in types and "chart" in types and "text" in types
    assert "Highlight Q2" in frame["notes"]
    assert rep

    # DOCX
    bp_d, _ = import_document("report.docx", _sample_docx_bytes())
    d_children = bp_d["pages"][0]["nodes"][0]["children"]
    assert any(n["type"] == "table" for n in d_children)
    assert any("Annual Report" in n.get("text", "") for n in d_children)

    # XLSX
    bp_x, _ = import_document("data.xlsx", _sample_xlsx_bytes())
    x_children = bp_x["pages"][0]["nodes"][0]["children"]
    assert any(n["type"] == "table" and n["columns"] == ["Division", "Headcount"] for n in x_children)
    assert any(n["op"] == "dataset" for n in bp_x["pipeline"]["nodes"])

    # HTML
    html = b"<html><head><title>Web Brief</title></head><body><h1>Hello</h1><p>World</p><table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table></body></html>"
    bp_h, _ = import_document("brief.html", html)
    h_children = bp_h["pages"][0]["nodes"][0]["children"]
    assert any(n["type"] == "table" for n in h_children)
    assert any(n.get("text") == "Hello" for n in h_children)

    # PDF
    bp_p, _ = import_document("summary.pdf", _sample_pdf_bytes(tmp_path))
    p_children = bp_p["pages"][0]["nodes"][0]["children"]
    assert any("Board Deck Summary" in n.get("text", "") for n in p_children)


def test_import_api_endpoint(tmp_path: Path) -> None:
    srv = create_server("127.0.0.1", 0, workspace_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        payload = {
            "name": "sample.pptx",
            "data": base64.b64encode(_sample_pptx_bytes()).decode("ascii"),
            "extractTheme": True,
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/import",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {srv.auth_token}",
            },
            method="POST",
        )
        with opener.open(req) as resp:
            assert resp.status == 200
            out = json.loads(resp.read().decode("utf-8"))
        assert out["blueprint"]["pages"][0]["nodes"][0]["role"] == "slide"
        assert len(out["report"]) >= 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_pdf_form_xobject_text_uses_pypdfium2_extraction() -> None:
    pytest.importorskip("pypdfium2")

    def _form_pdf_bytes() -> bytes:
        objects = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /XObject << /Fm0 5 0 R >> >> /Contents 4 0 R >>"
            ),
            4: b"<< /Length 16 >>\nstream\nq /Fm0 Do Q\nendstream",
            5: (
                b"<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] "
                b"/Resources << /Font << /F1 6 0 R >> >> /Length 60 >>\nstream\n"
                b"BT /F1 24 Tf 72 700 Td (Hello Form XObject) Tj ET\nendstream"
            ),
            6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        }
        out = bytearray(b"%PDF-1.4\n")
        offsets: dict[int, int] = {}
        for number in sorted(objects):
            offsets[number] = len(out)
            out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {max(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
        for number in sorted(objects):
            out += f"{offsets[number]:010d} 00000 n \n".encode()
        out += (
            f"trailer\n<< /Size {max(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode()
        return bytes(out)

    bp, report = import_document("form-xobject.pdf", _form_pdf_bytes())
    texts = [n.get("text", "") for pg in bp["pages"] for frame in pg["nodes"] for n in frame.get("children", [])]
    assert "Hello Form XObject" in texts
    assert any("using pypdfium2" in line for line in report)
    assert any("pypdfium2" in line for line in report)


def test_pdf_text_matrix_scale_sets_font_size() -> None:
    pytest.importorskip("pypdfium2")

    def _matrix_pdf_bytes() -> bytes:
        stream = b"BT /F1 1 Tf 11 0 0 11 72 700 Tm (Scaled Text) Tj ET"
        objects = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
            ),
            4: b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        }
        out = bytearray(b"%PDF-1.4\n")
        offsets: dict[int, int] = {}
        for number in sorted(objects):
            offsets[number] = len(out)
            out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {max(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
        for number in sorted(objects):
            out += f"{offsets[number]:010d} 00000 n \n".encode()
        out += (
            f"trailer\n<< /Size {max(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode()
        return bytes(out)

    bp, _ = import_document("matrix.pdf", _matrix_pdf_bytes())
    text_node = next(
        node
        for frame in bp["pages"][0]["nodes"]
        for node in frame.get("children", [])
        if node["type"] == "text"
    )
    assert text_node["text"] == "Scaled Text"
    assert text_node["fontSize"] == 15


def test_pdf_form_xobject_paths_become_chart_image() -> None:
    pytest.importorskip("pypdfium2")

    def _form_path_pdf_bytes() -> bytes:
        objects = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /XObject << /Fm0 5 0 R >> >> /Contents 4 0 R >>"
            ),
            4: b"<< /Length 16 >>\nstream\nq /Fm0 Do Q\nendstream",
            5: (
                b"<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] "
                b"/Resources << >> /Length 80 >>\nstream\n"
                b"0.5 0.5 0.5 RG 2 w 100 500 300 200 re S 100 500 m 400 700 l S\nendstream"
            ),
        }
        out = bytearray(b"%PDF-1.4\n")
        offsets: dict[int, int] = {}
        for number in sorted(objects):
            offsets[number] = len(out)
            out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {max(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
        for number in sorted(objects):
            out += f"{offsets[number]:010d} 00000 n \n".encode()
        out += (
            f"trailer\n<< /Size {max(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode()
        return bytes(out)

    bp, _ = import_document("form-path.pdf", _form_path_pdf_bytes())
    images = [n for pg in bp["pages"] for frame in pg["nodes"] for n in frame.get("children", []) if n["type"] == "image"]
    assert len(images) == 1
    assert images[0]["name"].startswith("Chart")


def test_pdf_tables_and_vector_charts_become_objects() -> None:
    pytest.importorskip("pypdfium2")
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    buf = io.BytesIO()
    with PdfPages(buf) as pdf:
        fig = plt.figure(figsize=(8.5, 11))
        ax = fig.add_axes([0.1, 0.55, 0.8, 0.35])
        ax.plot([1, 2, 3], [2, 5, 3])
        ax.set_title("Revenue Chart")
        ax2 = fig.add_axes([0.1, 0.1, 0.8, 0.3])
        ax2.axis("off")
        ax2.table(cellText=[["A", "B"], ["1", "2"]], colLabels=["Name", "Value"], loc="center")
        pdf.savefig(fig)
        plt.close(fig)

    bp, report = import_document("chart-table.pdf", buf.getvalue())
    nodes = [n for pg in bp["pages"] for frame in pg["nodes"] for n in frame.get("children", [])]
    tables = [n for n in nodes if n["type"] == "table"]
    images = [n for n in nodes if n["type"] == "image"]
    assert len(tables) == 1
    assert tables[0]["columns"] == ["Name", "Value"]
    assert tables[0]["rows"] == [["A", "B"], ["1", "2"]]
    assert len(images) == 1
    assert images[0]["name"].startswith("Chart")
    assert any("table(s)" in line and "chart/image object(s)" in line for line in report)


def test_scanned_pdf_and_truncation_warnings_are_truthful(tmp_path: Path) -> None:
    from blueprint_studio.importer import _patch_ooxml_template, save_import_source

    # Scanned / image-only PDF with a /Page object and no BT..ET text streams
    scanned_pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
        b"3 0 obj<</Type/Page/MediaBox[0 0 612 792]>>endobj\n"
        b"trailer<</Root 1 0 R>>\n%%EOF"
    )
    bp_pdf, rep_pdf = import_document("scanned.pdf", scanned_pdf)
    assert bp_pdf["pages"][0]["nodes"][0]["children"] == []
    assert any("no extractable text streams" in line.lower() for line in rep_pdf)
    assert not any("0 unsupported/approximated item(s)" in line for line in rep_pdf)

    # DOCX table > 30 body rows reports truncation explicitly
    doc = Document()
    t = doc.add_table(rows=33, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Key", "Val"
    for r in range(1, 33):
        t.cell(r, 0).text, t.cell(r, 1).text = f"R{r}", str(r)
    buf_d = io.BytesIO()
    doc.save(buf_d)
    _, rep_docx = import_document("long.docx", buf_d.getvalue())
    assert any("truncated to 30" in line for line in rep_docx)

    # XLSX > 30 body rows and > 3 sheets reports both truncation and dataset cap
    wb = Workbook()
    for i in range(4):
        ws = wb.active if i == 0 else wb.create_sheet(f"Sheet{i+1}")
        if i == 0:
            ws.title = "Sheet1"
        ws.append(["A", "B"])
        for r in range(34):
            ws.append([f"x{r}", r])
    buf_x = io.BytesIO()
    wb.save(buf_x)
    _, rep_xlsx = import_document("wide.xlsx", buf_x.getvalue())
    assert any("preview truncated to 30 body rows" in line for line in rep_xlsx)
    assert any("starter ELT dataset" in line for line in rep_xlsx)

    # HTML external image and > 30 row table warn explicitly
    rows_html = "".join(f"<tr><td>{i}</td></tr>" for i in range(34))
    html = f"<html><body><img src='https://example.com/a.png'/><table><tr><th>N</th></tr>{rows_html}</table></body></html>".encode()
    _, rep_html = import_document("ext.html", html)
    assert any("External/non-inline HTML image" in line for line in rep_html)
    assert any("HTML table truncated to 30" in line for line in rep_html)

    # save_import_source handles .xltx template content-type cleanly
    xltx_bytes = _patch_ooxml_template(
        buf_x.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
    )
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()
    saved = save_import_source(imports_dir, "tmpl", "template.xltx", xltx_bytes)
    assert saved["kind"] == "excel"
    assert saved["rows"] == 34

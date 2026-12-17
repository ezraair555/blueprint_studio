"""Security and hardening regression tests for Blueprint Studio."""

from __future__ import annotations

import ast
import base64
import http.client
import io
import json
import threading
import zipfile
from pathlib import Path
from unittest import mock

import openpyxl
import pandas as pd
import pytest
from blueprint_studio.importer import import_document
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.pipeline.codegen import generate_pipeline_code
from blueprint_studio.pipeline.runner import run_pipeline
from blueprint_studio.render import load_image_bytes
from blueprint_studio.render.html import render_html
from blueprint_studio.render.xlsx import render_xlsx
from blueprint_studio.server import (
    AUTH_COOKIE_NAME,
    MAX_BODY_BYTES,
    _decode_upload_b64,
    _PayloadTooLargeError,
    create_server,
    run_server,
)


def _raw_http(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, data
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1. HTTP boundary hardening (token auth, cookie login, Origin/CORS, logging)
# ---------------------------------------------------------------------------


def test_http_token_auth_cookie_and_static_ui(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "ws")
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        assert len(srv.auth_token) >= 32

        # Static UI remains loadable without auth
        st, hdrs, body = _raw_http(port, "GET", "/")
        assert st == 200
        assert b"<!DOCTYPE html>" in body or b"<html" in body.lower()
        assert "set-cookie" not in hdrs

        # Unauthenticated /api/* returns 401 (including /api/health)
        st, _, _ = _raw_http(port, "GET", "/api/health")
        assert st == 401

        st, _, _ = _raw_http(port, "GET", "/api/health", headers={"Authorization": "Bearer wrong"})
        assert st == 401

        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/projects",
            body=b"{}",
            headers={"Content-Type": "application/json"},
        )
        assert st == 401

        # Invalid ?token= on GET / does not set auth cookie
        st, hdrs, _ = _raw_http(port, "GET", "/?token=not-valid")
        assert st == 200
        assert "set-cookie" not in hdrs

        # Valid ?token= on GET / sets HttpOnly, SameSite=Strict, Path=/ cookie and 302-redirects to /
        st, hdrs, _ = _raw_http(port, "GET", f"/?token={srv.auth_token}")
        assert st == 302
        assert hdrs.get("location") == "/"
        cookie_hdr = hdrs.get("set-cookie", "")
        assert f"{AUTH_COOKIE_NAME}={srv.auth_token}" in cookie_hdr
        assert "HttpOnly" in cookie_hdr
        assert "SameSite=Strict" in cookie_hdr
        assert "Path=/" in cookie_hdr

        # Cookie authenticates /api/health
        st, hdrs, body = _raw_http(
            port,
            "GET",
            "/api/health",
            headers={"Cookie": f"{AUTH_COOKIE_NAME}={srv.auth_token}"},
        )
        assert st == 200
        assert json.loads(body)["ok"] is True
        assert hdrs.get("vary") == "Origin"
        assert "access-control-allow-origin" not in hdrs

        # Bearer token authenticates /api/health with no Origin
        st, _, body = _raw_http(
            port,
            "GET",
            "/api/health",
            headers={"Authorization": f"Bearer {srv.auth_token}"},
        )
        assert st == 200
        assert json.loads(body)["ok"] is True

        # Concise request logging goes to stderr and redacts token query param
        captured = capsys.readouterr()
        assert "/api/health" in captured.err
        assert srv.auth_token not in captured.err
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_cross_origin_and_cors(tmp_path: Path) -> None:
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "ws")
    port = srv.server_address[1]
    same_origin = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # Cross-origin GET rejected with 403 even with valid token; no ACAO
        st, hdrs, _ = _raw_http(
            port,
            "GET",
            "/api/health",
            headers={
                "Origin": "https://evil.example",
                "Authorization": f"Bearer {srv.auth_token}",
            },
        )
        assert st == 403
        assert "access-control-allow-origin" not in hdrs
        assert hdrs.get("vary") == "Origin"

        # Different port on same host rejected with 403
        st, hdrs, _ = _raw_http(
            port,
            "GET",
            "/api/health",
            headers={
                "Origin": f"http://127.0.0.1:{port + 1}",
                "Authorization": f"Bearer {srv.auth_token}",
            },
        )
        assert st == 403
        assert "access-control-allow-origin" not in hdrs

        # Cross-origin preflight OPTIONS rejected with 403 and no ACAO
        st, hdrs, _ = _raw_http(
            port,
            "OPTIONS",
            "/api/render",
            headers={"Origin": "https://evil.example"},
        )
        assert st == 403
        assert "access-control-allow-origin" not in hdrs
        assert hdrs.get("vary") == "Origin"

        # Same-origin preflight OPTIONS succeeds and reflects exact origin
        st, hdrs, _ = _raw_http(
            port,
            "OPTIONS",
            "/api/render",
            headers={"Origin": same_origin},
        )
        assert st == 204
        assert hdrs.get("access-control-allow-origin") == same_origin
        assert hdrs.get("vary") == "Origin"
    finally:
        srv.shutdown()
        srv.server_close()


def test_run_server_prints_and_opens_tokenized_url(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    opened_urls: list[str] = []

    def _fake_open(url: str) -> bool:
        opened_urls.append(url)
        return True

    with (
        mock.patch("blueprint_studio.server.webbrowser.open", side_effect=_fake_open),
        mock.patch("blueprint_studio.server.BlueprintStudioServer.serve_forever", side_effect=KeyboardInterrupt),
    ):
        run_server(host="127.0.0.1", port=0, open_browser=True, workspace_dir=tmp_path / "ws")

    out = capsys.readouterr().out
    assert "?token=" in out
    assert len(opened_urls) == 1
    assert "?token=" in opened_urls[0]
    assert opened_urls[0] in out


# ---------------------------------------------------------------------------
# 2. Request/work limits & overwrite conflict handling
# ---------------------------------------------------------------------------


def test_http_limits_and_conflict(tmp_path: Path) -> None:
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "ws")
    port = srv.server_address[1]
    auth = {"Authorization": f"Bearer {srv.auth_token}", "Content-Type": "application/json"}
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # 413 when Content-Length exceeds 25 MiB (send headers only on raw socket to avoid allocating 25 MiB)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            conn.putrequest("POST", "/api/generate")
            conn.putheader("Host", f"127.0.0.1:{port}")
            conn.putheader("Authorization", f"Bearer {srv.auth_token}")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(MAX_BODY_BYTES + 1))
            conn.endheaders()
            resp = conn.getresponse()
            assert resp.status == 413
            resp.read()
        finally:
            conn.close()

        # Invalid base64 rejected cleanly with 400
        st, _, body = _raw_http(
            port,
            "POST",
            "/api/import",
            body=json.dumps({"name": "bad.csv", "data": "!!!not-base64!!!"}).encode("utf-8"),
            headers=auth,
        )
        assert st == 400
        assert "base64" in json.loads(body)["error"].lower()

        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/theme/extract",
            body=json.dumps({"name": "Bad", "files": [{"name": "a.css", "data": "%%%bad%%%"}]}).encode("utf-8"),
            headers=auth,
        )
        assert st == 400

        # Direct decoded upload cap check
        oversized_b64 = base64.b64encode(b"x" * 128).decode("ascii")
        with pytest.raises(_PayloadTooLargeError):
            _decode_upload_b64(oversized_b64, max_bytes=64)

        # previewRows clamped to 0..200
        big_rows = [[i, f"row-{i}"] for i in range(250)]
        bp = normalize_blueprint(
            {
                "meta": {"name": "Limit Test", "slug": "limit_test"},
                "pages": [
                    {
                        "id": "p1",
                        "name": "P1",
                        "nodes": [
                            {
                                "id": "f1",
                                "type": "frame",
                                "name": "Slide 1",
                                "role": "slide",
                                "preset": "slide-16x9",
                                "children": [],
                            }
                        ],
                    }
                ],
                "pipeline": {
                    "nodes": [
                        {
                            "id": "n1",
                            "kind": "extract",
                            "op": "inline",
                            "name": "src",
                            "config": {"columns": ["id", "label"], "rows": big_rows},
                        },
                        {"id": "n2", "kind": "publish", "op": "dataset", "name": "out", "config": {}},
                    ],
                    "edges": [{"id": "e1", "from": "n1", "to": "n2"}],
                },
            }
        )
        st, _, body = _raw_http(
            port,
            "POST",
            "/api/pipeline/run",
            body=json.dumps({"blueprint": bp, "previewRows": 5000}).encode("utf-8"),
            headers=auth,
        )
        assert st == 200
        ds = json.loads(body)["datasets"]["out"]
        assert ds["rowCount"] == 250
        assert len(ds["rows"]) == 200

        st, _, body = _raw_http(
            port,
            "POST",
            "/api/pipeline/run",
            body=json.dumps({"blueprint": bp, "previewRows": -10}).encode("utf-8"),
            headers=auth,
        )
        assert st == 200
        assert len(json.loads(body)["datasets"]["out"]["rows"]) == 0

        # Render formats deduped and capped
        st, _, body = _raw_http(
            port,
            "POST",
            "/api/render",
            body=json.dumps(
                {
                    "blueprint": bp,
                    "formats": ["html", "html", "markdown", "HTML", "markdown"],
                    "runPipeline": False,
                }
            ).encode("utf-8"),
            headers=auth,
        )
        assert st == 200
        outs = json.loads(body)["outputs"]
        assert [o["format"] for o in outs] == ["html", "markdown"]

        # 409 on existing project/theme unless overwrite=True
        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/projects",
            body=json.dumps({"blueprint": bp}).encode("utf-8"),
            headers=auth,
        )
        assert st == 200
        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/projects",
            body=json.dumps({"blueprint": bp}).encode("utf-8"),
            headers=auth,
        )
        assert st == 409
        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/projects",
            body=json.dumps({"blueprint": bp, "overwrite": True}).encode("utf-8"),
            headers=auth,
        )
        assert st == 200

        theme_payload = {"id": "conflict_theme", "name": "Conflict Theme"}
        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/themes",
            body=json.dumps({"theme": theme_payload}).encode("utf-8"),
            headers=auth,
        )
        assert st == 200
        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/themes",
            body=json.dumps({"theme": theme_payload}).encode("utf-8"),
            headers=auth,
        )
        assert st == 409
        st, _, _ = _raw_http(
            port,
            "POST",
            "/api/themes",
            body=json.dumps({"theme": theme_payload, "overwrite": True}).encode("utf-8"),
            headers=auth,
        )
        assert st == 200
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------------------
# 3. Filesystem containment (pipeline codegen & load_image_bytes)
# ---------------------------------------------------------------------------


def _csv_pipeline_bp(in_path: str, out_path: str | None = None) -> dict:
    nodes = [
        {"id": "n1", "kind": "extract", "op": "csv", "name": "src", "config": {"path": in_path}},
        {"id": "n2", "kind": "publish", "op": "dataset", "name": "ds", "config": {}},
    ]
    edges = [{"id": "e1", "from": "n1", "to": "n2"}]
    if out_path is not None:
        nodes.append({"id": "n3", "kind": "load", "op": "write_csv", "name": "out", "config": {"path": out_path}})
        edges.append({"id": "e2", "from": "n1", "to": "n3"})
    return normalize_blueprint({"meta": {"name": "Path Test"}, "pipeline": {"nodes": nodes, "edges": edges}})


def test_pipeline_path_containment(tmp_path: Path) -> None:
    base = tmp_path / "workspace"
    (base / "data").mkdir(parents=True)
    good_csv = base / "data" / "items.csv"
    good_csv.write_text("a,b\n1,2\n", encoding="utf-8")

    # Outside file for escape attempts
    outside_csv = tmp_path / "secret.csv"
    outside_csv.write_text("a,b\n9,9\n", encoding="utf-8")

    # Normal relative path works
    res = run_pipeline(_csv_pipeline_bp("data/items.csv", "out/copy.csv"), base_dir=base)
    assert len(res.datasets["ds"]) == 1
    assert (base / "out" / "copy.csv").exists()

    # Absolute path inside base_dir works
    res_abs = run_pipeline(_csv_pipeline_bp(str(good_csv)), base_dir=base)
    assert len(res_abs.datasets["ds"]) == 1

    # Symlink inside base_dir keeps working via lexical containment (workspace/data style)
    linked_target = tmp_path / "external_data_dir"
    linked_target.mkdir()
    (linked_target / "linked.csv").write_text("x,y\n3,4\n", encoding="utf-8")
    (base / "linked_data").symlink_to(linked_target)
    res_link = run_pipeline(_csv_pipeline_bp("linked_data/linked.csv"), base_dir=base)
    assert len(res_link.datasets["ds"]) == 1

    # /etc/passwd rejected
    with pytest.raises(ValueError, match="escapes base directory"):
        run_pipeline(_csv_pipeline_bp("/etc/passwd"), base_dir=base)

    # ../ traversal rejected for input
    with pytest.raises(ValueError, match="escapes base directory"):
        run_pipeline(_csv_pipeline_bp("../secret.csv"), base_dir=base)

    # ../ traversal rejected for output
    with pytest.raises(ValueError, match="escapes base directory"):
        run_pipeline(_csv_pipeline_bp("data/items.csv", "../escape.csv"), base_dir=base)


def test_load_image_bytes_containment(tmp_path: Path) -> None:
    base = tmp_path / "workspace"
    (base / "assets").mkdir(parents=True)
    png_stub = b"\x89PNG\r\n\x1a\nfake"
    good_img = base / "assets" / "logo.png"
    good_img.write_bytes(png_stub)

    outside_img = tmp_path / "outside.png"
    outside_img.write_bytes(png_stub)

    # Relative path inside base_dir works
    raw, mime = load_image_bytes("assets/logo.png", base_dir=base)
    assert raw == png_stub
    assert mime == "image/png"

    # Absolute path inside base_dir works
    raw, _ = load_image_bytes(str(good_img), base_dir=base)
    assert raw == png_stub

    # /etc/passwd rejected
    raw, mime = load_image_bytes("/etc/passwd", base_dir=base)
    assert raw is None and mime == ""

    # ../ traversal rejected
    raw, mime = load_image_bytes("../outside.png", base_dir=base)
    assert raw is None and mime == ""

    # Without base_dir, non-data-URL paths are rejected
    raw, mime = load_image_bytes("/etc/passwd", base_dir=None)
    assert raw is None and mime == ""

    # Data URLs still work without base_dir
    data_url = "data:image/png;base64," + base64.b64encode(png_stub).decode("ascii")
    raw, mime = load_image_bytes(data_url, base_dir=None)
    assert raw == png_stub and mime == "image/png"


# ---------------------------------------------------------------------------
# 4. HTML/CSS injection & CSP
# ---------------------------------------------------------------------------


def test_html_css_escaping_and_csp(tmp_path: Path) -> None:
    evil_font = "EvilFont';}</style><script>alert(1)</script>"
    bp = normalize_blueprint(
        {
            "meta": {"name": "CSS Test"},
            "theme": {
                "colors": {
                    "primary": "#112233",
                    "bad; } body { display: none": "#FF0000",
                },
                "fonts": {
                    "heading": evil_font,
                    "body": evil_font,
                    "mono": evil_font,
                },
            },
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
                                    "id": "t1",
                                    "type": "text",
                                    "name": "Title",
                                    "x": 20,
                                    "y": 20,
                                    "w": 300,
                                    "h": 40,
                                    "text": "Hello",
                                    "fontFamily": evil_font,
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )
    out = render_html(bp, tmp_path / "out.html", base_dir=tmp_path)
    html_text = out.read_text(encoding="utf-8")

    # Cannot break out of <style>
    assert html_text.lower().count("</style>") == 1
    assert "<script>alert(1)</script>" not in html_text
    assert "</style><script>" not in html_text

    # Malicious color key dropped while valid color key remains
    assert "--color-primary: #112233;" in html_text
    assert "display: none" not in html_text

    # Restrictive CSP meta tag present
    assert 'http-equiv="Content-Security-Policy"' in html_text
    assert "default-src 'none'" in html_text
    assert "img-src data:" in html_text
    assert "connect-src 'none'" in html_text
    assert "form-action 'none'" in html_text
    assert "object-src 'none'" in html_text


# ---------------------------------------------------------------------------
# 5. Generated-source injection (pipeline/codegen.py)
# ---------------------------------------------------------------------------


def test_codegen_metadata_triple_quote_injection() -> None:
    payload = 'Report """\nimport os\nINJECTED = True\n"""'
    desc = 'Desc """\nraise RuntimeError("pwned")\n"""'
    bp = normalize_blueprint(
        {
            "meta": {"name": payload, "description": desc},
            "pipeline": {"nodes": [], "edges": []},
        }
    )
    code = generate_pipeline_code(bp)

    # Must compile cleanly
    compile(code, "<pipeline.py>", "exec")

    # Module docstring matches the full metadata verbatim and no code was injected
    tree = ast.parse(code)
    expected_doc = f"Generated ELT pipeline for {payload}.\n\n{desc}"
    assert ast.get_docstring(tree, clean=False) == expected_doc
    assert isinstance(tree.body[0], ast.Expr)
    assert isinstance(tree.body[1], ast.ImportFrom)
    assert tree.body[1].module == "__future__"


# ---------------------------------------------------------------------------
# 6. Importer chart fallback & XLSX formula injection
# ---------------------------------------------------------------------------


def test_importer_unreadable_chart_leaves_empty_and_warns() -> None:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    cd = CategoryChartData()
    cd.categories = ["Q1", "Q2"]
    cd.add_series("Rev", (10, 25))
    s1.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1), Inches(4), Inches(3), cd)
    buf = io.BytesIO()
    prs.save(buf)

    # Simulate chart data extraction failure inside python-pptx
    with mock.patch("pptx.chart.plot._BasePlot.categories", new_callable=mock.PropertyMock, side_effect=RuntimeError("corrupt chart")):
        bp, report = import_document("broken_chart.pptx", buf.getvalue(), extract_corporate_theme=False)

    charts = [n for n in bp["pages"][0]["nodes"][0]["children"] if n["type"] == "chart"]
    assert len(charts) == 1
    assert charts[0]["data"] == {"categories": [], "series": []}
    assert any("Warning:" in line and "empty" in line.lower() for line in report)


def test_xlsx_prevents_formula_injection(tmp_path: Path) -> None:
    bp = normalize_blueprint(
        {
            "meta": {"name": '=HYPERLINK("http://evil","Click")', "description": "+1+1"},
            "pages": [
                {
                    "id": "p1",
                    "name": "P1",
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
                                    "name": "KPI",
                                    "text": "=1+1",
                                    "sub": "@SUM(A1:A2)",
                                    "delta": "+4.2%",
                                    "trend": "up",
                                },
                                {
                                    "id": "t1",
                                    "type": "table",
                                    "name": "FormulaTable",
                                    "columns": ["Name", "Payload", "Number"],
                                    "rows": [
                                        ["eq", "=CMD|' /C calc'!A0", -42],
                                        ["plus", "+2+2", 10],
                                        ["minus", "-3+3", 0],
                                        ["at", "@SUM(1+1)", 5],
                                    ],
                                },
                            ],
                        }
                    ],
                }
            ],
        }
    )
    ds = {"raw": pd.DataFrame({"col": ["=SUM(A1:A9)", "-1+2", "safe"], "num": [-5, 1, 2]})}
    out_xlsx = render_xlsx(bp, tmp_path / "safe.xlsx", datasets=ds)

    wb = openpyxl.load_workbook(str(out_xlsx))

    # Summary sheet checks
    ws_sum = wb["Summary"]
    assert ws_sum["A1"].data_type == "s"
    assert ws_sum["A1"].quotePrefix is True
    assert ws_sum["A2"].data_type == "s"
    assert ws_sum["A2"].quotePrefix is True
    assert ws_sum["A5"].data_type == "s" and ws_sum["A5"].quotePrefix is True
    assert ws_sum["B5"].data_type == "s" and ws_sum["B5"].quotePrefix is True
    assert ws_sum["C5"].data_type == "s" and ws_sum["C5"].quotePrefix is True

    # Table sheet checks
    ws_tbl = wb["FormulaTable"]
    for row_idx in range(4, 8):
        c = ws_tbl.cell(row=row_idx, column=2)
        assert c.data_type == "s"
        assert c.quotePrefix is True
    # Numeric negative value remains numeric
    assert ws_tbl.cell(row=4, column=3).data_type == "n"
    assert ws_tbl.cell(row=4, column=3).value == -42

    # Dataset sheet checks
    ws_ds = wb["Dataset_raw"]
    assert ws_ds["A4"].data_type == "s" and ws_ds["A4"].quotePrefix is True
    assert ws_ds["A5"].data_type == "s" and ws_ds["A5"].quotePrefix is True
    assert ws_ds["A6"].data_type == "s" and ws_ds["A6"].quotePrefix is False
    assert ws_ds["B4"].data_type == "n" and ws_ds["B4"].value == -5

    # Verify zero <f> formula tags anywhere in workbook worksheet XML
    with zipfile.ZipFile(out_xlsx, "r") as zf:
        for name in zf.namelist():
            if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                xml_text = zf.read(name).decode("utf-8")
                assert "<f>" not in xml_text and "<f " not in xml_text


def test_studio_ui_csp_allows_app_while_files_stay_sandboxed(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    out_dir = ws / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.html").write_text("<html><body>hello</body></html>", encoding="utf-8")

    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    token = srv.auth_token
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        st_ui, hdrs_ui, _ = _raw_http(port, "GET", "/")
        assert st_ui == 200
        csp_ui = hdrs_ui.get("content-security-policy", "")
        assert "script-src 'self'" in csp_ui
        assert "connect-src 'self'" in csp_ui
        assert "sandbox" not in csp_ui

        st_file, hdrs_file, _ = _raw_http(
            port,
            "GET",
            "/files/report.html",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert st_file == 200
        csp_file = hdrs_file.get("content-security-policy", "")
        assert "sandbox allow-downloads" in csp_file
        assert "default-src 'none'" in csp_file
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize(
    "code",
    [
        "import pandas as pd\ndef transform(df, params):\n    return pd.read_csv('/etc/hostname', header=None)\n",
        "import pandas as pd\ndef transform(df, params):\n    df.to_csv('/tmp/bps_sec_test.csv')\n    return df\n",
        "import numpy as np\ndef transform(df, params):\n    np.savetxt('/tmp/bps_sec_test.txt', [1])\n    return df\n",
        "from pandas import read_csv\ndef transform(df, params):\n    return read_csv('/etc/hostname', header=None)\n",
        "import pandas as pd\ndef transform(df, params):\n    return pd.read_pickle('/tmp/x.pkl')\n",
        "import pandas as pd\ndef transform(df, params):\n    return pd.DataFrame({'x': ['{0.__class__.__mro__}'.format(df)]})\n",
        "import pandas as pd\ndef transform(df, params):\n    tpl = '{0.__class__}'\n    return pd.DataFrame({'x': [tpl.format(df)]})\n",
        "import pandas as pd\ndef transform(df, params):\n    return pd.DataFrame({'x': ['{a}'.format_map({'a': 1})]})\n",
    ],
)
def test_python_transform_blocks_library_io_and_format_escapes(code: str, tmp_path: Path) -> None:
    bp = normalize_blueprint(
        {
            "meta": {"name": "Sandbox Test"},
            "pipeline": {
                "nodes": [
                    {"id": "e", "kind": "extract", "op": "inline", "name": "s", "config": {"columns": ["a"], "rows": [[1]]}},
                    {"id": "t", "kind": "transform", "op": "python", "name": "q", "config": {"code": code}},
                    {"id": "p", "kind": "publish", "op": "dataset", "name": "o", "config": {}},
                ],
                "edges": [{"from": "e", "to": "t"}, {"from": "t", "to": "p"}],
            },
        }
    )
    with pytest.raises((ValueError, RuntimeError)):
        run_pipeline(bp, params={}, base_dir=tmp_path)


def test_external_sql_source_is_duckdb_hardened(tmp_path: Path) -> None:
    from blueprint_studio.external_sources import run_all_external_sources

    sql_file = tmp_path / "bad.sql"
    sql_file.write_text("SELECT * FROM read_text('/etc/hostname')", encoding="utf-8")
    bp = {
        "external_sources": [
            {"id": "ext1", "type": "sql", "path": "bad.sql", "outputs": [{"name": "out"}]}
        ]
    }
    with pytest.raises(Exception):
        run_all_external_sources(bp, base_dir=tmp_path, params={})


def test_airflow_ssrf_and_safe_dag_branch_eval() -> None:
    from blueprint_studio.airflow import _build_session, generate_dag_code, validate_base_url

    for blocked in (
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/",
        "http://2852039166/",
        "http://0xa9fea9fe/",
        "http://0.0.0.0:8080/",
        "http://10.0.0.1:8080/",
        "http://172.16.0.1:8080/",
        "http://192.168.1.1:8080/",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            validate_base_url(blocked)

    assert validate_base_url("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    assert validate_base_url("http://localhost:8080/") == "http://localhost:8080"

    sess, _ = _build_session({"base_url": "http://127.0.0.1:8080", "auth_type": "none"})
    assert type(sess).__name__ == "_NoRedirectSession"

    bp = normalize_blueprint({"meta": {"name": "Branch Safety", "slug": "branch_safety"}})
    dag_res = generate_dag_code(bp, {"id": "p1", "name": "Local", "base_url": "http://127.0.0.1:8080"})
    assert dag_res["ast_valid"] is True
    dag_code = dag_res["code"]
    assert "_safe_eval_expr" in dag_code
    assert "eval(compile(cond" not in dag_code


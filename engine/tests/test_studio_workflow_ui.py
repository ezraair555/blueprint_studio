"""Tests for Local Document Studio UI hooks, /api/import saveSource, /api/validate,
/api/theme/tokenize, /workflow-files/ serving, importer summaries, and map_colors_to_tokens.
"""

from __future__ import annotations

import base64
import copy
import http.client
import io
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from blueprint_studio.importer import import_document
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.pipeline.runner import run_pipeline
from blueprint_studio.render.pdf import render_pdf
from blueprint_studio.server import create_server
from blueprint_studio.workflow import map_colors_to_tokens

REPO_ROOT = Path(__file__).resolve().parents[2]
STUDIO_DIR = REPO_ROOT / "studio"


def _raw_post(
    port: int,
    path: str,
    payload: dict,
    *,
    token: str | None = None,
    origin: str | None = None,
) -> tuple[int, dict[str, str], dict]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if origin is not None:
        headers["Origin"] = origin
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request("POST", path, body=json.dumps(payload).encode("utf-8"), headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, json.loads(raw.decode("utf-8"))
    finally:
        conn.close()


def _raw_get(
    port: int,
    path: str,
    *,
    token: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, raw
    finally:
        conn.close()


def _sample_bp_with_colors(slug: str = "tokenize_demo") -> dict:
    return normalize_blueprint(
        {
            "meta": {"name": "Tokenize Demo", "slug": slug},
            "theme": {
                "colors": {
                    "primary": "#1F3A93",
                    "secondary": "#2E86DE",
                    "text": "#1E272E",
                    "background": "#FFFFFF",
                    "accent1": "#1F3A93",
                    "accent2": "#2E86DE",
                    "accent3": "#10AC84",
                }
            },
            "outputs": {
                "pdf": {"enabled": False},
                "pptx": {"enabled": False},
                "docx": {"enabled": False},
                "xlsx": {"enabled": False},
                "html": {"enabled": True},
                "markdown": {"enabled": True},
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
                            "fill": "#ffffff",
                            "stroke": "#123456",
                            "children": [
                                {
                                    "id": "r1",
                                    "type": "rect",
                                    "name": "Header",
                                    "fill": "#1f3a93",
                                    "stroke": "#2E86DE",
                                    "color": "#ffffff",
                                },
                                {
                                    "id": "t1",
                                    "type": "text",
                                    "name": "Body",
                                    "text": "Hello",
                                    "color": "#1E272E",
                                },
                                {
                                    "id": "tbl1",
                                    "type": "table",
                                    "name": "Metrics Table",
                                    "headerFill": "#1F3A93",
                                    "headerColor": "#FFFFFF",
                                    "stroke": "#999999",
                                    "columns": ["A"],
                                    "rows": [["1"]],
                                },
                                {
                                    "id": "ch1",
                                    "type": "chart",
                                    "name": "Trend Chart",
                                    "fill": "token:surface",
                                    "data": {
                                        "categories": ["Q1", "Q2"],
                                        "series": [
                                            {"name": "Actual", "values": [10, 20], "color": "#10ac84"},
                                            {"name": "Custom", "values": [8, 18], "color": "#abcdef"},
                                        ],
                                    },
                                },
                            ],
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
                        "config": {"columns": ["region", "val"], "rows": [["North", 10], ["South", 20]]},
                    },
                    {"id": "n2", "kind": "publish", "op": "dataset", "name": "kpis", "config": {}},
                ],
                "edges": [{"id": "e1", "from": "n1", "to": "n2"}],
            },
        }
    )


def test_map_colors_to_tokens_replaces_exact_matches_and_preserves_others():
    bp = _sample_bp_with_colors()
    before = copy.deepcopy(bp)

    updated, report = map_colors_to_tokens(bp)

    # Input dict is never mutated
    assert bp == before

    frame = updated["pages"][0]["nodes"][0]
    rect, txt, tbl, chart = frame["children"]

    assert frame["fill"] == "token:background"
    assert frame["stroke"] == "#123456"  # non-palette hex untouched

    assert rect["fill"] == "token:primary"
    assert rect["stroke"] == "token:secondary"
    assert rect["color"] == "token:background"

    assert txt["color"] == "token:text"

    assert tbl["headerFill"] == "token:primary"
    assert tbl["headerColor"] == "token:background"
    assert tbl["stroke"] == "#999999"  # non-palette hex untouched

    assert chart["fill"] == "token:surface"  # already tokenized
    assert chart["data"]["series"][0]["color"] == "token:accent3"
    assert chart["data"]["series"][1]["color"] == "#abcdef"  # non-palette untouched

    assert report["replaced"] == 8
    assert report["byToken"]["primary"] == 2
    assert report["byToken"]["secondary"] == 1
    assert report["byToken"]["background"] == 3
    assert report["byToken"]["text"] == 1
    assert report["byToken"]["accent3"] == 1
    assert report["nodesTouched"] == 5


def test_api_import_save_source_writes_under_imports_and_extract_reads_it(tmp_path: Path):
    ws = tmp_path / "ws"
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        csv_bytes = (
            b"region,revenue,headcount\n"
            b"North,1200,14\n"
            b"South,950,11\n"
            b"West,1500,19\n"
        )
        b64 = base64.b64encode(csv_bytes).decode("ascii")

        # Caller-supplied output path must be rejected
        st_bad, _, _ = _raw_post(
            port,
            "/api/import",
            {"name": "sales.csv", "data": b64, "saveSource": True, "savePath": "../escape.csv"},
            token=srv.auth_token,
        )
        assert st_bad == 400

        # Valid saveSource import writes strictly under workspace/imports
        st, _, out = _raw_post(
            port,
            "/api/import",
            {"name": "../Quarterly Sales.csv", "data": b64, "extractTheme": False, "saveSource": True},
            token=srv.auth_token,
        )
        assert st == 200
        assert "source" in out
        src = out["source"]
        assert src["kind"] == "csv"
        assert src["rows"] == 3
        assert src["path"].startswith("imports/")
        saved_file = (ws / src["path"]).resolve()
        assert saved_file.is_file()
        assert (ws / "imports").resolve() in saved_file.parents

        # Second upload with same name gets a unique suffix and doesn't overwrite the first
        st2, _, out2 = _raw_post(
            port,
            "/api/import",
            {"name": "Quarterly Sales.csv", "data": b64, "extractTheme": False, "saveSource": True},
            token=srv.auth_token,
        )
        assert st2 == 200
        assert out2["source"]["path"] != src["path"]
        assert (ws / out2["source"]["path"]).resolve().is_file()

        # Generated extract + publish node can read the saved CSV via run_pipeline
        bp = out["blueprint"]
        bp["pipeline"]["nodes"].extend(
            [
                {
                    "id": "p_ext_saved",
                    "kind": "extract",
                    "op": "csv",
                    "name": "saved_sales_src",
                    "config": {"path": src["path"], "delimiter": ",", "header": True},
                },
                {
                    "id": "p_pub_saved",
                    "kind": "publish",
                    "op": "dataset",
                    "name": "saved_sales_ds",
                    "config": {},
                },
            ]
        )
        bp["pipeline"]["edges"].append({"id": "e_saved", "from": "p_ext_saved", "to": "p_pub_saved"})
        pipe_res = run_pipeline(bp, base_dir=ws)
        assert "saved_sales_ds" in pipe_res.datasets
        df = pipe_res.datasets["saved_sales_ds"]
        assert len(df) == 3
        assert list(df.columns) == ["region", "revenue", "headcount"]

        # Verify Excel saveSource works and extract excel node reads it too
        import openpyxl

        wb = openpyxl.Workbook()
        sheet = wb.active
        sheet.title = "Metrics"
        sheet.append(["dept", "budget"])
        sheet.append(["Ops", 500])
        sheet.append(["R&D", 800])
        buf = io.BytesIO()
        wb.save(buf)
        xlsx_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        st_x, _, out_x = _raw_post(
            port,
            "/api/import",
            {"name": "budget.xlsx", "data": xlsx_b64, "extractTheme": False, "saveSource": True},
            token=srv.auth_token,
        )
        assert st_x == 200
        xsrc = out_x["source"]
        assert xsrc["kind"] == "excel"
        assert xsrc["rows"] == 2
        assert (ws / "imports").resolve() in (ws / xsrc["path"]).resolve().parents

        xbp = normalize_blueprint(
            {
                "pipeline": {
                    "nodes": [
                        {
                            "id": "x1",
                            "kind": "extract",
                            "op": "excel",
                            "name": "x_src",
                            "config": {"path": xsrc["path"], "sheet": 0},
                        },
                        {"id": "x2", "kind": "publish", "op": "dataset", "name": "x_ds", "config": {}},
                    ],
                    "edges": [{"id": "xe1", "from": "x1", "to": "x2"}],
                }
            }
        )
        x_res = run_pipeline(xbp, base_dir=ws)
        assert len(x_res.datasets["x_ds"]) == 2
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_validate_and_theme_tokenize_require_auth_and_work(tmp_path: Path):
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "ws")
    port = srv.server_address[1]
    bp = _sample_bp_with_colors()
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # Both require auth
        for ep in ("/api/validate", "/api/theme/tokenize"):
            st_unauth, _, _ = _raw_post(port, ep, {"blueprint": bp})
            assert st_unauth == 401
            st_origin, _, _ = _raw_post(port, ep, {"blueprint": bp}, token=srv.auth_token, origin="https://evil.test")
            assert st_origin == 403

        # /api/validate returns agent.validate structure
        st_v, _, v_out = _raw_post(port, "/api/validate", {"blueprint": bp}, token=srv.auth_token)
        assert st_v == 200
        assert v_out["ok"] is True
        assert v_out["action"] == "validate"
        assert "checked" in v_out and "errors" in v_out and "warnings" in v_out
        assert v_out["checked"]["pages"] == 1
        assert v_out["checked"]["pipelineNodes"] == 2

        # /api/theme/tokenize maps palette hexes to tokens
        st_t, _, t_out = _raw_post(port, "/api/theme/tokenize", {"blueprint": bp}, token=srv.auth_token)
        assert st_t == 200
        assert t_out["ok"] is True
        assert t_out["report"]["replaced"] == 8
        assert t_out["blueprint"]["pages"][0]["nodes"][0]["fill"] == "token:background"
    finally:
        srv.shutdown()
        srv.server_close()


def test_workflow_files_serving_auth_and_containment(tmp_path: Path):
    ws = tmp_path / "ws"
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    bp = _sample_bp_with_colors("wf_serve_demo")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # Prepare & run workflow so outputs exist under workspace/workflows/wf_serve_demo/output/
        st_run, _, run_out = _raw_post(
            port,
            "/api/workflow/run",
            {"blueprint": bp, "formats": ["html"]},
            token=srv.auth_token,
        )
        assert st_run == 200
        assert run_out["ok"] is True
        assert len(run_out["outputs"]) == 1
        url = run_out["outputs"][0]["url"]
        assert url.startswith("/workflow-files/wf_serve_demo/")

        # Unauthenticated GET must fail with 401
        st_no_auth, _, _ = _raw_get(port, url)
        assert st_no_auth == 401

        # Authenticated GET serves the workflow output
        st_ok, _, body = _raw_get(port, url, token=srv.auth_token)
        assert st_ok == 200
        assert b"<html" in body.lower()

        # Create a secret file outside workflow dir and confirm traversal cannot read it
        secret = ws / "secret_note.txt"
        secret.write_text("TOP_SECRET", encoding="utf-8")

        for bad_path in (
            "/workflow-files/wf_serve_demo/../../secret_note.txt",
            "/workflow-files/wf_serve_demo/..%2F..%2Fsecret_note.txt",
            "/workflow-files/..%2F/secret_note.txt",
            r"/workflow-files/wf_serve_demo/..\..\secret_note.txt",
        ):
            st_bad, _, bad_body = _raw_get(port, bad_path, token=srv.auth_token)
            assert st_bad in (400, 403, 404), f"Unexpected {st_bad} for {bad_path}"
            assert b"TOP_SECRET" not in bad_body
    finally:
        srv.shutdown()
        srv.server_close()


def test_importer_appends_summary_and_fidelity_warnings(tmp_path: Path):
    # DOCX warning + summary
    from docx import Document

    doc = Document()
    doc.add_heading("Quarterly Review", level=1)
    doc.add_paragraph("Summary body text.")
    buf = io.BytesIO()
    doc.save(buf)
    _, docx_report = import_document("review.docx", buf.getvalue(), extract_corporate_theme=False)
    assert any("DOCX fidelity" in line for line in docx_report)
    assert docx_report[-1].startswith("Summary:")
    assert "page(s)" in docx_report[-1] and "frame(s)" in docx_report[-1]

    # PDF warning + summary
    pdf_path = render_pdf(_sample_bp_with_colors(), tmp_path / "sample.pdf", log=[])
    _, pdf_report = import_document("report.pdf", pdf_path.read_bytes(), extract_corporate_theme=False)
    assert any("PDF fidelity" in line for line in pdf_report)
    assert pdf_report[-1].startswith("Summary:")
    assert "unsupported/approximated" in pdf_report[-1]


def test_studio_font_library_includes_century_new_gothic():
    textbar_js = (STUDIO_DIR / "js" / "textbar.js").read_text(encoding="utf-8")
    panels_js = (STUDIO_DIR / "js" / "panels.js").read_text(encoding="utf-8")
    core_js = (STUDIO_DIR / "js" / "core.js").read_text(encoding="utf-8")
    studio_css = (STUDIO_DIR / "css" / "studio.css").read_text(encoding="utf-8")
    assert "Century New Gothic" in textbar_js
    assert "Century New Gothic" in panels_js
    assert "@font-face" in studio_css
    assert "local('URWGothic-Book')" in studio_css
    assert "local('URWGothic-Demi')" in studio_css
    assert "URW Gothic" in core_js
    assert "Century Gothic" in core_js

    from blueprint_studio.render.html import _font_css_stack

    stack = _font_css_stack("Century New Gothic")
    assert "'Century New Gothic'" in stack
    assert "'URW Gothic'" in stack
    assert "'Century Gothic'" in stack


def test_studio_hard_refresh_shortcut_and_cache_busting():
    app_js = (STUDIO_DIR / "js" / "app.js").read_text(encoding="utf-8")
    assert "A.hardReload" in app_js
    assert "Ctrl+Shift+B" in app_js
    assert "_bp_reload" in app_js
    assert "caches.delete" in app_js
    assert "e.ctrlKey || e.metaKey" in app_js
    assert "e.shiftKey" in app_js


def test_studio_ui_contains_workflow_import_flow_and_theme_token_hooks():
    bp_js = (STUDIO_DIR / "js" / "blueprint.js").read_text(encoding="utf-8")
    app_js = (STUDIO_DIR / "js" / "app.js").read_text(encoding="utf-8")
    flow_js = (STUDIO_DIR / "js" / "flow.js").read_text(encoding="utf-8")
    themes_js = (STUDIO_DIR / "js" / "themes.js").read_text(encoding="utf-8")
    index_html = (STUDIO_DIR / "index.html").read_text(encoding="utf-8")

    # 1. Blueprint & Build Agent Workflow UI
    for needle in (
        "Agent Workflow",
        "Prepare Agent Workflow",
        "Run Workflow",
        "Export AI Prompts",
        "Import AI Answers",
        "/api/workflow/prepare",
        "/api/workflow/run",
        "/api/ai/prompts",
        "/api/ai/apply",
        "AGENT_RUNBOOK.md",
        "ai_prompts.json",
        "ai_answers.template.json",
        "workflow.json",
        "pipeline.py",
        "build_all.py",
        "verify_workflow.py",
    ):
        assert needle in bp_js, f"Missing {needle!r} in studio/js/blueprint.js"

    # 2. Import modal saveSource + report modal
    for needle in (
        "Also save as a Data Flow source",
        "saveSource",
        "/api/import",
        "openImportReportModal",
        "appendImportedSourceNodes",
    ):
        assert needle in app_js, f"Missing {needle!r} in studio/js/app.js"

    # 3. Data Flow rich tools
    for needle in ("/api/validate", "/api/pipeline/profile", "/api/generate", "pipeline.py"):
        assert needle in flow_js, f"Missing {needle!r} in studio/js/flow.js"
    for needle in ("btn-flow-validate", "btn-flow-profile", "btn-flow-export", "Export pipeline.py"):
        assert needle in index_html, f"Missing {needle!r} in studio/index.html"

    # 4. Theme token action
    for needle in ("Apply theme tokens to canvas", "/api/theme/tokenize"):
        assert needle in themes_js, f"Missing {needle!r} in studio/js/themes.js"


def test_studio_js_files_pass_node_syntax_check(tmp_path: Path):
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node is not available on PATH")

    js_files = sorted((STUDIO_DIR / "js").glob("*.js"))
    assert js_files, "Expected Studio JS files under studio/js/"

    failures: list[str] = []
    for js_file in js_files:
        proc = subprocess.run(
            [node_bin, "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            failures.append(f"{js_file.name}: {(proc.stderr or proc.stdout).strip()}")
    assert not failures, "Studio JS syntax check failed:\n" + "\n".join(failures)

    # Confirm node --check catches the duplicated-tail class of syntax error
    dup_tail = tmp_path / "duplicated_tail.js"
    dup_tail.write_text(
        "function demo() { return 1; }\nconst x = 1;\n}\nconst x = 1;\n",
        encoding="utf-8",
    )
    bad_proc = subprocess.run(
        [node_bin, "--check", str(dup_tail)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_proc.returncode != 0

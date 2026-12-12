"""Smoke tests for the Blueprint Studio HTTP API server on a random port."""

from __future__ import annotations

import base64
import json
import threading
import urllib.request
from pathlib import Path

from blueprint_studio.model import load_blueprint
from blueprint_studio.server import create_server

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def _req(
    base_url: str,
    path: str,
    payload: dict | None = None,
    *,
    token: str | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = base_url + path
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is None:
        req = urllib.request.Request(url, headers=headers, method="GET")
    else:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            url,
            data=data,
            headers=headers,
            method="POST",
        )
    with opener.open(req, timeout=30) as resp:
        return resp.status, resp.read(), dict(resp.headers)


def test_server_endpoints_smoke(tmp_path: Path):
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    token = srv.auth_token
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        # 1. /api/health
        st, raw, headers = _req(base_url, "/api/health", token=token)
        assert st == 200
        assert headers.get("Access-Control-Allow-Origin") is None
        assert headers.get("Vary") == "Origin"
        health = json.loads(raw)
        assert health["ok"] is True
        assert health["capabilities"]["pdf"] is True
        assert health["capabilities"]["duckdb"] is True

        # Static Studio assets must never be served from a stale browser cache.
        st, raw, headers = _req(base_url, "/js/app.js", token=token)
        assert st == 200
        assert headers.get("Cache-Control") == "no-store"
        assert b"A.hardReload" in raw
        assert b"BP.buildProgress" in raw

        st, idx_raw, _ = _req(base_url, "/", token=token)
        assert st == 200
        assert b'id="engine-status-wrap"' in idx_raw
        assert b'id="build-progress"' in idx_raw

        st, css_raw, _ = _req(base_url, "/css/studio.css", token=token)
        assert st == 200
        assert b".build-progress" in css_raw

        bp = load_blueprint(EXAMPLE_BP)

        # 2. /api/generate
        st, raw, _ = _req(base_url, "/api/generate", {"blueprint": bp}, token=token)
        assert st == 200
        gen = json.loads(raw)
        assert set(gen["files"].keys()) == {"BLUEPRINT.md", "THEME.md", "pipeline.py", "build_all.py", "README.md"}

        # 2b. /api/intents/apply replaces supported visual intents in the canvas blueprint
        visual_bp = json.loads(json.dumps(bp))
        frame = next(n for n in visual_bp["pages"][0]["nodes"] if n.get("type") == "frame")
        frame.setdefault("children", []).append(
            {
                "id": "visual_intent_test",
                "type": "image",
                "name": "Chart 1",
                "x": 20,
                "y": 20,
                "w": 400,
                "h": 240,
                "intent": "Replace chart with a Chart of CPI for Philadelphia from 2022-2026",
            }
        )
        st, raw, _ = _req(base_url, "/api/intents/apply", {"blueprint": visual_bp}, token=token)
        assert st == 200
        visual_out = json.loads(raw)
        assert visual_out["appliedCount"] == 1
        out_frame = next(
            n for n in visual_out["blueprint"]["pages"][0]["nodes"]
            if n.get("type") == "frame"
        )
        visual_node = next(
            n for n in out_frame["children"] if n["id"] == "visual_intent_test"
        )
        assert visual_node["type"] == "chart"
        assert visual_node["intentStatus"] == "applied"

        # 3. /api/pipeline/run
        st, raw, _ = _req(base_url, "/api/pipeline/run", {"blueprint": bp, "previewRows": 10}, token=token)
        assert st == 200
        pr = json.loads(raw)
        assert "division_scorecard" in pr["datasets"]
        assert pr["datasets"]["division_scorecard"]["rowCount"] == 5

        # 3b. /api/pipeline/preview — only the selected extract and its dependencies
        st, raw, _ = _req(
            base_url,
            "/api/pipeline/preview",
            {"blueprint": bp, "nodeId": "p1", "previewRows": 3},
            token=token,
        )
        assert st == 200
        pv = json.loads(raw)
        assert pv["node"]["id"] == "p1"
        assert pv["node"]["kind"] == "extract"
        assert pv["preview"]["rowCount"] == 20
        assert len(pv["preview"]["rows"]) == 3

        # 4. /api/render + download /files/...
        st, raw, _ = _req(
            base_url,
            "/api/render",
            {"blueprint": bp, "formats": ["pdf", "html", "markdown"], "runPipeline": True, "params": {}},
            token=token,
        )
        assert st == 200
        rr = json.loads(raw)
        assert len(rr["outputs"]) == 3
        pdf_out = next(o for o in rr["outputs"] if o["format"] == "pdf")
        st_f, pdf_bytes, _ = _req(base_url, pdf_out["url"], token=token)
        assert st_f == 200
        assert pdf_bytes.startswith(b"%PDF-1.4")

        # 5. /api/theme/extract + /api/themes save & get
        sample_css = b":root { --primary: #004488; --secondary: #00AA88; } body { font-family: Arial; font-size: 14px; }"
        st, raw, _ = _req(
            base_url,
            "/api/theme/extract",
            {
                "name": "API Brand",
                "files": [{"name": "brand.css", "data": base64.b64encode(sample_css).decode("ascii")}],
            },
            token=token,
        )
        assert st == 200
        ext = json.loads(raw)
        assert ext["theme"]["colors"]["primary"] == "#004488"
        assert "## Machine-Readable Tokens" in ext["markdown"]

        st, raw, _ = _req(base_url, "/api/themes", {"theme": ext["theme"]}, token=token)
        assert st == 200
        st, raw, _ = _req(base_url, "/api/themes", token=token)
        assert any(t["id"] == "api_brand" for t in json.loads(raw)["themes"])
        st, raw, _ = _req(base_url, "/api/themes/api_brand", token=token)
        assert json.loads(raw)["theme"]["name"] == "API Brand"

        # 6. /api/projects save, list, get
        st, raw, _ = _req(base_url, "/api/projects", {"blueprint": bp}, token=token)
        assert st == 200
        st, raw, _ = _req(base_url, "/api/projects", token=token)
        assert any(p["slug"] == "workforce_brief" for p in json.loads(raw)["projects"])
        st, raw, _ = _req(base_url, "/api/projects/workforce_brief", token=token)
        assert json.loads(raw)["blueprint"]["meta"]["name"] == "Workforce Executive Brief"

        # 7. /api/bundle
        st, zraw, headers = _req(base_url, "/api/bundle", {"blueprint": bp}, token=token)
        assert st == 200
        assert zraw[:2] == b"PK"

        # 8. Project folder static assets & data/ sync endpoints
        st, fld_js, headers = _req(base_url, "/js/folders.js", token=token)
        assert st == 200
        assert headers.get("Cache-Control") == "no-store"
        assert b"BP.folders" in fld_js
        assert b"id=\"project-folder-pill\"" in idx_raw
        assert b"id=\"flow-data-section\"" in idx_raw

        csv_b64 = base64.b64encode(b"region,sales\nEast,420\nWest,580\n").decode("ascii")
        st, raw, _ = _req(
            base_url,
            "/api/project-folder/sync-data",
            {"files": [{"path": "data/sales.csv", "data": csv_b64}]},
            token=token,
        )
        assert st == 200
        sync_out = json.loads(raw)
        assert "data/sales.csv" in sync_out["synced"]
        assert "data/sales.csv" in sync_out["dataFiles"]

        st, raw, _ = _req(base_url, "/api/project-folder/data-files", token=token)
        assert st == 200
        assert "data/sales.csv" in json.loads(raw)["dataFiles"]

        # Path traversal in sync-data must be rejected
        try:
            _req(
                base_url,
                "/api/project-folder/sync-data",
                {"files": [{"path": "../escape.csv", "data": csv_b64}]},
                token=token,
            )
            raise AssertionError("Expected traversal rejection")
        except Exception as exc:
            assert "400" in str(exc) or "403" in str(exc)
    finally:
        srv.shutdown()
        srv.server_close()

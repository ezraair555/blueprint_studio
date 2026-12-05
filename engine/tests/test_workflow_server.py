"""HTTP server tests for workflow, AI prompt/apply, and pipeline profile endpoints."""

from __future__ import annotations

import http.client
import io
import json
import threading
import zipfile
from pathlib import Path

from blueprint_studio.model import normalize_blueprint
from blueprint_studio.server import create_server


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


def _sample_blueprint(slug: str = "server_wf_demo") -> dict:
    rows = [[i, f"div_{i % 3}", None if i % 4 == 0 else float(i * 10)] for i in range(12)]
    return normalize_blueprint(
        {
            "meta": {"name": "Server Workflow Demo", "slug": slug},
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
                    "name": "Summary",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "preset": "slide-16x9",
                            "children": [
                                {
                                    "id": "t_summary",
                                    "type": "text",
                                    "name": "Narrative",
                                    "x": 30,
                                    "y": 30,
                                    "w": 500,
                                    "h": 60,
                                    "text": "Default narrative",
                                    "aiText": {
                                        "enabled": True,
                                        "prompt": "Write the summary.",
                                        "context": "Use metrics dataset.",
                                        "target": "One sentence.",
                                        "criteria": "No invented numbers.",
                                    },
                                }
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
                        "config": {"columns": ["id", "division", "amount"], "rows": rows},
                    },
                    {"id": "n2", "kind": "publish", "op": "dataset", "name": "metrics", "config": {}},
                ],
                "edges": [{"id": "e1", "from": "n1", "to": "n2"}],
            },
        }
    )


def test_workflow_endpoints_require_auth_and_reject_cross_origin(tmp_path: Path):
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "ws")
    port = srv.server_address[1]
    bp = _sample_blueprint()
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        endpoints = [
            ("/api/workflow/prepare", {"blueprint": bp}),
            ("/api/workflow/run", {"blueprint": bp, "formats": ["html"]}),
            ("/api/ai/prompts", {"blueprint": bp}),
            ("/api/ai/apply", {"blueprint": bp, "answers": {"t_summary": "Hi"}}),
            ("/api/pipeline/profile", {"blueprint": bp}),
        ]
        for ep, payload in endpoints:
            st, _, _ = _raw_post(port, ep, payload)
            assert st == 401, f"Expected 401 without auth for {ep}"

            st, _, _ = _raw_post(port, ep, payload, token=srv.auth_token, origin="https://evil.example")
            assert st == 403, f"Expected 403 for cross-origin on {ep}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_workflow_ai_and_profile_endpoints_with_auth(tmp_path: Path):
    ws = tmp_path / "ws"
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    token = srv.auth_token
    bp = _sample_blueprint()
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # 1. /api/ai/prompts
        st, _, data = _raw_post(port, "/api/ai/prompts", {"blueprint": bp}, token=token)
        assert st == 200
        assert data["ok"] is True
        assert data["count"] == 1
        assert data["prompts"][0]["node_id"] == "t_summary"

        # 2. /api/ai/apply
        st, _, data = _raw_post(
            port,
            "/api/ai/apply",
            {"blueprint": bp, "answers": {"t_summary": "Server Applied Narrative", "ghost": "nope"}},
            token=token,
        )
        assert st == 200
        assert data["ok"] is True
        assert data["report"]["applied"] == ["t_summary"]
        assert data["report"]["unknown_ids"] == ["ghost"]
        assert data["blueprint"]["pages"][0]["nodes"][0]["children"][0]["text"] == "Server Applied Narrative"

        # 3. /api/pipeline/profile
        st, _, data = _raw_post(port, "/api/pipeline/profile", {"blueprint": bp}, token=token)
        assert st == 200
        assert data["ok"] is True
        ds = data["datasets"]["metrics"]
        assert ds["rowCount"] == 12
        assert ds["columnCount"] == 3
        assert len(ds["sampleRows"]) == 5
        cols = {c["name"]: c for c in ds["columns"]}
        assert set(cols.keys()) == {"id", "division", "amount"}
        assert cols["division"]["distinctCount"] == 3
        assert cols["division"]["nullCount"] == 0
        assert cols["amount"]["nullCount"] == 3
        assert cols["amount"]["dtype"]

        # 4. /api/workflow/prepare
        st, _, data = _raw_post(port, "/api/workflow/prepare", {"blueprint": bp}, token=token)
        assert st == 200
        assert data["ok"] is True
        assert data["slug"] == "server_wf_demo"
        assert "AGENT_RUNBOOK.md" in data["files"]
        assert "workflow.json" in data["files"]
        assert "workflow_manifest.json" in data["files"]
        assert len(data["prompts"]) == 1
        assert (ws / "workflows" / "server_wf_demo" / "workflow_manifest.json").is_file()

        # 5. /api/workflow/run with aiAnswers
        st, _, data = _raw_post(
            port,
            "/api/workflow/run",
            {
                "blueprint": bp,
                "formats": ["html"],
                "aiAnswers": {"t_summary": "Rendered Server AI Text"},
            },
            token=token,
        )
        assert st == 200
        assert data["ok"] is True
        assert len(data["outputs"]) == 1
        assert data["manifest"]["ok"] is True
        out_html = ws / "workflows" / "server_wf_demo" / "output" / "server_wf_demo.html"
        assert out_html.is_file()
        assert "Rendered Server AI Text" in out_html.read_text(encoding="utf-8")
        assert (ws / "workflows" / "server_wf_demo" / "output" / "run_manifest.json").is_file()
        assert (ws / "workflows" / "server_wf_demo" / "output" / "resolved_blueprint.json").is_file()
        assert "resolved_blueprint.json" in data["manifest"]["files"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_server_prepare_and_bundle_include_workspace_sources(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "imports" / "demo").mkdir(parents=True)
    (ws / "imports" / "demo" / "metrics.csv").write_text("k,v\na,10\nb,20\n", encoding="utf-8")

    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    token = srv.auth_token
    bp = _sample_blueprint("server_sources_demo")
    bp["pipeline"] = {
        "nodes": [
            {
                "id": "e1",
                "kind": "extract",
                "op": "csv",
                "name": "metrics_src",
                "config": {"path": "imports/demo/metrics.csv", "delimiter": ",", "header": True},
            },
            {"id": "p1", "kind": "publish", "op": "dataset", "name": "metrics", "config": {}},
        ],
        "edges": [{"id": "ed1", "from": "e1", "to": "p1"}],
    }
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        st, _, data = _raw_post(port, "/api/workflow/prepare", {"blueprint": bp}, token=token)
        assert st == 200
        assert data["ok"] is True
        assert [s["path"] for s in data["sources"]] == ["imports/demo/metrics.csv"]
        assert (ws / "workflows" / "server_sources_demo" / "imports" / "demo" / "metrics.csv").is_file()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request(
                "POST",
                "/api/bundle",
                body=json.dumps({"blueprint": bp}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            )
            resp = conn.getresponse()
            raw = resp.read()
            assert resp.status == 200
        finally:
            conn.close()

        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            assert "server_sources_demo/imports/demo/metrics.csv" in zf.namelist()
    finally:
        srv.shutdown()
        srv.server_close()


def test_workflow_endpoints_block_path_traversal_and_custom_paths(tmp_path: Path):
    ws = tmp_path / "ws"
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    token = srv.auth_token
    bp = _sample_blueprint()
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # Custom output path attempts are rejected with 400
        for bad_key in ("out", "outDir", "out_dir", "path", "baseDir"):
            st, _, _ = _raw_post(
                port,
                "/api/workflow/prepare",
                {"blueprint": bp, bad_key: str(tmp_path / "escaped")},
                token=token,
            )
            assert st == 400

            st, _, _ = _raw_post(
                port,
                "/api/workflow/run",
                {"blueprint": bp, "formats": ["html"], bad_key: str(tmp_path / "escaped")},
                token=token,
            )
            assert st == 400

        assert not (tmp_path / "escaped").exists()

        # String path for aiAnswers/answers is rejected (server must never read arbitrary files)
        st, _, _ = _raw_post(
            port,
            "/api/ai/apply",
            {"blueprint": bp, "answers": "/etc/passwd"},
            token=token,
        )
        assert st == 400

        st, _, _ = _raw_post(
            port,
            "/api/workflow/run",
            {"blueprint": bp, "formats": ["html"], "aiAnswers": "/etc/passwd"},
            token=token,
        )
        assert st == 400

        # Traversal slug is safely confined inside workspace/workflows/
        evil_bp = _sample_blueprint()
        evil_bp["meta"]["slug"] = "../../outside_escape"
        st, _, data = _raw_post(port, "/api/workflow/prepare", {"blueprint": evil_bp}, token=token)
        assert st == 200
        wf_path = (ws / "workflows" / data["slug"]).resolve()
        assert (ws / "workflows").resolve() in wf_path.parents
        assert not (tmp_path / "outside_escape").exists()
        assert not (ws / "outside_escape").exists()
    finally:
        srv.shutdown()
        srv.server_close()

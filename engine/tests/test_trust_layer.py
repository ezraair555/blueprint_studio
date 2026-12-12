"""Tests for certified metrics, document QA, evidence-bound AI, and review history."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

from blueprint_studio.bind import apply_bindings
from blueprint_studio.metrics import compute_metrics, validate_metrics
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.qa import run_document_qa
from blueprint_studio.review import list_versions, restore_version, set_review_status, snapshot_blueprint
from blueprint_studio.server import create_server
from blueprint_studio.workflow import apply_ai_answers, collect_ai_prompts, prepare_workflow


def _metric_blueprint() -> dict:
    return normalize_blueprint(
        {
            "meta": {"name": "Trust", "slug": "trust"},
            "metrics": [
                {
                    "id": "revenue",
                    "label": "Revenue",
                    "dataset": "kpis",
                    "column": "revenue",
                    "agg": "sum",
                    "format": "${:,.0f}",
                    "owner": "Finance",
                    "formula": "sum(revenue)",
                    "source": "inline",
                    "refresh": "monthly",
                    "target": 300,
                }
            ],
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "preset": "letter",
                            "role": "page",
                            "children": [
                                {
                                    "id": "k1",
                                    "type": "kpi",
                                    "name": "Revenue KPI",
                                    "x": 48,
                                    "y": 48,
                                    "w": 200,
                                    "h": 100,
                                    "text": "$0",
                                    "bind": {"metric": "revenue"},
                                },
                                {
                                    "id": "t1",
                                    "type": "text",
                                    "name": "Narrative",
                                    "x": 48,
                                    "y": 200,
                                    "w": 300,
                                    "h": 80,
                                    "text": "Revenue was $300.",
                                    "aiText": {
                                        "enabled": True,
                                        "prompt": "Summarize revenue",
                                        "citationsRequired": True,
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
                        "id": "i1",
                        "kind": "extract",
                        "op": "inline",
                        "name": "kpis",
                        "config": {"columns": ["revenue"], "rows": [[100], [200]]},
                    },
                    {"id": "p1", "kind": "publish", "op": "dataset", "name": "kpis", "config": {}},
                ],
                "edges": [{"from": "i1", "to": "p1"}],
            },
        }
    )


def test_metric_validation_compute_and_kpi_binding():
    bp = _metric_blueprint()
    datasets = {"kpis": pd.DataFrame({"revenue": [100, 200]})}
    validation = validate_metrics(bp, datasets)
    assert validation["ok"] is True
    computed = compute_metrics(bp, datasets)
    assert computed["revenue"]["value"] == 300
    assert computed["revenue"]["formatted"] == "$300"
    assert computed["revenue"]["lineage"]["pipelineNode"]["name"] == "kpis"
    bound = apply_bindings(bp, datasets)
    kpi = bound["pages"][0]["nodes"][0]["children"][0]
    assert kpi["text"] == "$300"


def test_qa_flags_layout_data_and_narrative_issues():
    bp = _metric_blueprint()
    frame = bp["pages"][0]["nodes"][0]
    frame["children"].extend(
        [
            {
                "id": "bad-rect",
                "type": "rect",
                "name": "Outside",
                "x": 900,
                "y": 1100,
                "w": 100,
                "h": 100,
                "fill": "#FFFFFF",
            },
            {
                "id": "bad-table",
                "type": "table",
                "name": "Clipped",
                "x": 48,
                "y": 320,
                "w": 300,
                "h": 40,
                "columns": ["A"],
                "rows": [[i] for i in range(30)],
            },
            {
                "id": "bad-text",
                "type": "text",
                "name": "Low contrast",
                "x": 48,
                "y": 400,
                "w": 300,
                "h": 40,
                "text": "Revenue was $999.",
                "color": "#FFFFFF",
                "fill": "#FFFFFF",
                "aiText": {"enabled": True, "citationsRequired": True},
            },
            {
                "id": "bad-kpi",
                "type": "kpi",
                "name": "Missing data",
                "x": 48,
                "y": 480,
                "w": 200,
                "h": 80,
                "text": "?",
                "bind": {"dataset": "absent"},
            },
        ]
    )
    datasets = {"kpis": pd.DataFrame({"revenue": [100, 200]})}
    report = run_document_qa(bp, datasets=datasets)
    ids = {c["id"] for c in report["checks"]}
    assert report["ok"] is False
    assert "missing_dataset" in ids
    assert "node_outside_frame" in ids
    assert "table_clipping_risk" in ids
    assert "low_contrast" in ids
    assert "missing_citations" in ids
    assert "unsupported_numeric_claim" in ids


def test_ai_prompts_include_metrics_and_answers_store_citations():
    bp = _metric_blueprint()
    datasets = {"kpis": pd.DataFrame({"revenue": [100, 200]})}
    prompts = collect_ai_prompts(bp, datasets)
    assert prompts[0]["citationsRequired"] is True
    assert prompts[0]["metrics"][0]["computed"]["value"] == 300
    assert 300 in prompts[0]["allowedValues"]

    updated, report = apply_ai_answers(
        bp,
        {"answers": [{"node_id": "t1", "text": "Revenue was $300.", "citations": ["revenue"]}]},
    )
    node = updated["pages"][0]["nodes"][0]["children"][1]
    assert node["aiText"]["citations"] == ["revenue"]
    assert report["missing_citations"] == []


def test_snapshot_restore_and_review_status(tmp_path: Path):
    bp = _metric_blueprint()
    record = snapshot_blueprint(bp, tmp_path, message="first", author="John")
    versions = list_versions(tmp_path, "trust")
    assert versions[0]["id"] == record["id"]
    restored = restore_version(tmp_path, "trust", record["id"])
    assert restored["meta"]["slug"] == "trust"

    reviewed = set_review_status(bp, "approved", reviewer="John", note="Looks good")
    assert reviewed["meta"]["review"]["status"] == "approved"
    assert reviewed["meta"]["review"]["history"][-1]["note"] == "Looks good"


def test_workflow_contains_metrics_and_qa(tmp_path: Path):
    bp = _metric_blueprint()
    res = prepare_workflow(bp, tmp_path / "wf")
    assert res["ok"] is True
    assert (tmp_path / "wf" / "metrics.json").is_file()
    assert (tmp_path / "wf" / "qa_report.json").is_file()
    assert "metrics.json" in res["manifest"]["files"]
    assert "qa_report.json" in res["manifest"]["files"]


def _req(base_url: str, path: str, payload: dict | None = None, token: str | None = None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(base_url + path, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with opener.open(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_server_trust_endpoints_require_auth(tmp_path: Path):
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    bp = _metric_blueprint()
    try:
        for path, payload in (
            ("/api/metrics/compute", {"blueprint": bp}),
            ("/api/qa", {"blueprint": bp}),
            ("/api/versions", {"blueprint": bp, "message": "one"}),
        ):
            status, _ = _req(base, path, payload)
            assert status == 401
        status, body = _req(base, "/api/metrics/compute", {"blueprint": bp}, token=srv.auth_token)
        assert status == 200 and body["metrics"]["revenue"]["formatted"] == "$300"
        status, body = _req(base, "/api/qa", {"blueprint": bp}, token=srv.auth_token)
        assert status == 200 and "score" in body
        status, body = _req(base, "/api/versions", {"blueprint": bp, "message": "one"}, token=srv.auth_token)
        assert status == 200
        version_id = body["version"]["id"]
        status, body = _req(base, "/api/versions?slug=trust", token=srv.auth_token)
        assert status == 200 and body["versions"]
        status, body = _req(
            base,
            "/api/versions/restore",
            {"slug": "trust", "versionId": version_id},
            token=srv.auth_token,
        )
        assert status == 200 and body["blueprint"]["meta"]["slug"] == "trust"
        status, body = _req(
            base,
            "/api/review/status",
            {"blueprint": bp, "status": "approved", "reviewer": "John"},
            token=srv.auth_token,
        )
        assert status == 200 and body["blueprint"]["meta"]["review"]["status"] == "approved"
    finally:
        srv.shutdown()
        srv.server_close()


def test_ui_has_trust_controls_and_js_syntax():
    root = Path(__file__).resolve().parents[2]
    js = (root / "studio" / "js" / "blueprint.js").read_text(encoding="utf-8")
    for needle in ("Quality &amp; Metrics", "Review &amp; Versions", "/api/qa", "/api/metrics/compute", "/api/versions"):
        assert needle in js
    node = shutil.which("node")
    if not node:
        return
    for path in sorted((root / "studio" / "js").glob("*.js")):
        proc = subprocess.run([node, "--check", str(path)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"{path.name}: {proc.stderr}"

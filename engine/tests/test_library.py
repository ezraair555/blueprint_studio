"""Scenario comparison and reusable template library tests."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

from blueprint_studio import agent
from blueprint_studio.library import (
    capture_scenario,
    compare_scenarios,
    list_scenarios,
    list_templates,
    load_template,
    save_template,
)
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.server import create_server


def _bp() -> dict:
    return normalize_blueprint(
        {
            "meta": {"name": "Library", "slug": "library"},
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
                            "name": "Frame A",
                            "x": 0,
                            "y": 0,
                            "w": 800,
                            "h": 600,
                            "children": [],
                        }
                    ],
                }
            ],
            "pipeline": {"nodes": [], "edges": []},
        }
    )


def test_scenario_capture_and_compare(tmp_path: Path):
    bp = _bp()
    ds1 = {"kpis": pd.DataFrame({"revenue": [100, 200]})}
    ds2 = {"kpis": pd.DataFrame({"revenue": [100, 300]})}
    a = capture_scenario(bp, ds1, workspace_dir=tmp_path, name="Base", params={"period": "Q1"})
    b = capture_scenario(bp, ds2, workspace_dir=tmp_path, name="Upside", params={"period": "Q2"})
    assert len(list_scenarios(tmp_path, "library")) == 2
    diff = compare_scenarios(tmp_path, "library", a["id"], b["id"])
    assert diff["metrics"]["revenue"]["left"] == 300
    assert diff["metrics"]["revenue"]["right"] == 400
    assert diff["metrics"]["revenue"]["delta"] == 100
    assert diff["params"]["period"] == {"left": "Q1", "right": "Q2"}


def test_template_save_list_load(tmp_path: Path):
    bp = _bp()
    frame = bp["pages"][0]["nodes"][0]
    rec = save_template(tmp_path, "Board frame", frame, description="Reusable")
    assert rec["id"] == "board_frame"
    assert list_templates(tmp_path)[0]["name"] == "Board frame"
    loaded = load_template(tmp_path, "board_frame")
    assert loaded["frame"]["id"] == "f1"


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


def test_server_scenario_and_template_endpoints(tmp_path: Path):
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    bp = _bp()
    frame = bp["pages"][0]["nodes"][0]
    try:
        assert _req(base, "/api/scenarios", {"blueprint": bp, "name": "Base"})[0] == 401
        assert _req(base, "/api/templates", {"name": "Frame", "frame": frame})[0] == 401
        status, body = _req(base, "/api/scenarios", {"blueprint": bp, "name": "Base"}, token=srv.auth_token)
        assert status == 200 and body["scenario"]["name"] == "Base"
        status, body = _req(base, "/api/scenarios?slug=library", token=srv.auth_token)
        assert status == 200 and len(body["scenarios"]) == 1
        status, body = _req(base, "/api/templates", {"name": "Frame", "frame": frame}, token=srv.auth_token)
        assert status == 200
        status, body = _req(base, "/api/templates", token=srv.auth_token)
        assert status == 200 and body["templates"]
        status, body = _req(base, "/api/templates/frame", token=srv.auth_token)
        assert status == 200 and body["template"]["frame"]["id"] == "f1"
    finally:
        srv.shutdown()
        srv.server_close()


def test_agent_actions_and_ui_hooks():
    for action in ("scenario_capture", "scenario_compare", "template_save", "template_list", "template_load"):
        assert action in agent.describe()["actions"]
        assert action in agent.manifest()["input_schema"]["properties"]["action"]["enum"]
    root = Path(__file__).resolve().parents[2]
    js = (root / "studio" / "js" / "blueprint.js").read_text(encoding="utf-8")
    for needle in ("Capture scenario", "Compare scenarios", "Save frame template", "Insert template", "/api/scenarios", "/api/templates"):
        assert needle in js
    node = shutil.which("node")
    if node:
        proc = subprocess.run([node, "--check", str(root / "studio" / "js" / "blueprint.js")], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr

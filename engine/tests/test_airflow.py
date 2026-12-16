"""Tests for portable Apache Airflow integration (server profiles, DAG codegen, bundles, live REST v1/v2)."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import threading
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from blueprint_studio import airflow as af
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.server import create_server


def _sample_blueprint(name: str = "Q4 Executive Brief") -> dict:
    bp = normalize_blueprint({"name": name})
    bp["params"] = [
        {"name": "report_period", "type": "text", "default": "2026-12"},
        {"name": "as_of_date", "type": "date", "default": "2026-12-16"},
        {"name": "region", "type": "text", "default": "North"},
    ]
    return bp


def _start_mock_airflow(api_ver: str = "v1"):
    """Spin up a lightweight mock Airflow 2.x (v1) or 3.x (v2) HTTP server."""
    state = {
        "is_paused": False,
        "runs": [
            {
                "dag_run_id": "scheduled__2026-12-01T06:00:00+00:00",
                "state": "success",
                "logical_date": "2026-12-01T06:00:00Z",
                "start_date": "2026-12-01T06:00:02Z",
                "end_date": "2026-12-01T06:00:18Z",
                "conf": {"params": {"report_period": "2026-12"}},
            }
        ],
        "last_auth": "",
        "triggered": [],
    }
    prefix = f"/api/{api_ver}"
    health_path = "/api/v2/monitor/health" if api_ver == "v2" else "/api/v1/health"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, obj: dict):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            state["last_auth"] = self.headers.get("Authorization", "")
            path = self.path.split("?", 1)[0]
            if path == health_path:
                self._send(200, {"metadatabase": {"status": "healthy"}, "scheduler": {"status": "healthy"}})
                return
            if path == f"{prefix}/version":
                self._send(200, {"version": "3.0.2" if api_ver == "v2" else "2.10.4"})
                return
            if path.startswith(f"{prefix}/dags/") and path.endswith("/dagRuns"):
                self._send(200, {"dag_runs": state["runs"], "total_entries": len(state["runs"])})
                return
            if path.startswith(f"{prefix}/dags/"):
                dag_id = path.split("/")[-1]
                if dag_id == "missing_dag":
                    self._send(404, {"detail": "DAG not found"})
                    return
                self._send(200, {"dag_id": dag_id, "is_paused": state["is_paused"], "is_active": True})
                return
            self._send(404, {"detail": "Not found"})

        def do_POST(self):
            state["last_auth"] = self.headers.get("Authorization", "")
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            path = self.path.split("?", 1)[0]
            if path.startswith(f"{prefix}/dags/") and path.endswith("/dagRuns"):
                run = {
                    "dag_run_id": f"manual__run_{len(state['runs']) + 1}",
                    "state": "queued",
                    "logical_date": body.get("logical_date", "2026-12-16T00:00:00Z"),
                    "start_date": "2026-12-16T00:00:01Z",
                    "conf": body.get("conf") or {},
                }
                state["runs"].insert(0, run)
                state["triggered"].append(body)
                self._send(200, run)
                return
            self._send(404, {"detail": "Not found"})

        def do_PATCH(self):
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if "is_paused" in body:
                state["is_paused"] = bool(body["is_paused"])
            self._send(200, {"is_paused": state["is_paused"]})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}", state


def test_01_profile_crud_swap_and_secret_free_export_import(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()

    initial = af.list_profiles(ws)
    assert initial["ok"] is True
    assert len(initial["profiles"]) == 1
    assert initial["active_profile_id"] == "local_airflow"

    added = af.upsert_profile(
        ws,
        {
            "name": "Prod AWS MWAA",
            "provider": "mwaa",
            "base_url": "https://env123.airflow.amazonaws.com",
            "api_version": "v1",
            "auth_type": "bearer",
            "token_env": "MWAA_WEB_TOKEN",
            "token": "SUPER_SECRET_DO_NOT_EXPORT",
            "deploy_mode": "bundle_zip",
        },
        set_active=True,
    )
    assert added["ok"] is True
    assert added["active_profile_id"] == "prod_aws_mwaa"
    assert added["profile"]["token"] == ""
    assert added["profile"]["has_token"] is True

    exported = af.export_profiles_portable(ws)
    assert exported["portable"] is True
    assert exported["secrets_stripped"] is True
    raw_dump = json.dumps(exported)
    assert "SUPER_SECRET_DO_NOT_EXPORT" not in raw_dump
    assert "MWAA_WEB_TOKEN" in raw_dump

    swapped = af.set_active_profile(ws, "local_airflow")
    assert swapped["active_profile_id"] == "local_airflow"

    ws2 = tmp_path / "other_machine_ws"
    ws2.mkdir()
    imp = af.import_profiles_portable(ws2, exported, replace=True)
    assert imp["ok"] is True
    assert imp["imported"] == 2
    assert any(p["id"] == "prod_aws_mwaa" for p in imp["profiles"])

    af.delete_profile(ws2, "prod_aws_mwaa")
    with pytest.raises(ValueError):
        af.delete_profile(ws2, "local_airflow")


def test_02_generate_portable_dag_all_execution_modes_zero_hardcoded_paths(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    bp = _sample_blueprint()
    prof = af.get_profile(ws)

    for mode in ("python_bundle", "docker", "http_studio"):
        gen = af.generate_dag_code(
            bp,
            prof,
            {
                "dag_id": f"bp_exec_{mode}",
                "schedule": "0 6 1 * *",
                "execution_mode": mode,
                "formats": ["pdf", "html"],
            },
        )
        assert gen["ok"] is True
        assert gen["ast_valid"] is True
        assert gen["execution_mode"] == mode
        ast.parse(gen["code"])
        assert str(tmp_path) not in gen["code"]
        assert "/home/lucas" not in gen["code"]
        assert "resolve_bundle_dir" in gen["code"]
        assert "{{ ds[:7] }}" in gen["code"]
        assert "from airflow.sdk import DAG" in gen["code"]
        assert "from airflow import DAG" in gen["code"]


def test_03_portable_bundle_zip_and_local_python_execution_without_airflow(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    bp = _sample_blueprint("Monthly Ops Deck")

    bundle = af.build_airflow_bundle(
        ws,
        bp,
        config_patch={"dag_id": "bp_monthly_ops", "formats": ["html"]},
    )
    assert bundle["ok"] is True
    zpath = Path(bundle["zip_path"])
    assert zpath.exists()
    with zipfile.ZipFile(zpath, "r") as zf:
        names = set(zf.namelist())
        assert "dags/bp_monthly_ops.py" in names
        assert "airflow_variables.json" in names
        assert "requirements-airflow.txt" in names
        assert "docker-compose.airflow.override.yml" in names
        assert "README_AIRFLOW.md" in names
        assert any(n.endswith("/blueprint.json") for n in names)
        assert any(n.endswith("/build_all.py") for n in names)

        other_server = tmp_path / "swapped_airflow_server"
        zf.extractall(other_server)

    dag_file = other_server / "dags" / "bp_monthly_ops.py"
    spec = importlib.util.spec_from_file_location("bp_monthly_ops_mod", str(dag_file))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    out_pub = tmp_path / "published_outputs"
    old_env = os.environ.get("BLUEPRINT_STUDIO_OUTPUT_DIR")
    os.environ["BLUEPRINT_STUDIO_OUTPUT_DIR"] = str(out_pub)
    try:
        res = mod.run_locally(params={"report_period": "2026-09"}, formats=["html"], ds="2026-09-30")
    finally:
        if old_env is None:
            os.environ.pop("BLUEPRINT_STUDIO_OUTPUT_DIR", None)
        else:
            os.environ["BLUEPRINT_STUDIO_OUTPUT_DIR"] = old_env

    assert res["ok"] is True
    assert res["resolved"]["params"]["report_period"] == "2026-09"
    assert res["resolved"]["params"]["as_of_date"] == "2026-09-30"
    assert any(a.endswith(".html") for a in res["publish"]["artifacts"])
    assert any("2026-09-30" in p and p.endswith(".html") for p in res["publish"]["published_to"])


def test_04_deploy_and_swap_between_two_airflow_dags_dirs(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    dags_a = tmp_path / "airflow_server_a" / "dags"
    dags_b = tmp_path / "airflow_server_b" / "dags"

    af.upsert_profile(ws, {"id": "server_a", "name": "Airflow A", "deploy_mode": "local_dags_dir", "dags_dir": str(dags_a)}, set_active=True)
    af.upsert_profile(ws, {"id": "server_b", "name": "Airflow B", "deploy_mode": "git_sync", "dags_dir": str(dags_b)}, set_active=False)

    bp = _sample_blueprint("Swap Test Brief")
    dep_a = af.deploy_to_profile(ws, bp, config_patch={"dag_id": "bp_swap_test", "formats": ["html"]})
    assert dep_a["deployed"] is True
    assert (dags_a / "bp_swap_test.py").exists()

    af.set_active_profile(ws, "server_b")
    dep_b = af.deploy_to_profile(ws, bp, config_patch={"dag_id": "bp_swap_test", "formats": ["html"]})
    assert dep_b["deployed"] is True
    assert (dags_b / "bp_swap_test.py").exists()


@pytest.mark.parametrize("api_ver", ["v1", "v2"])
def test_05_live_rest_api_client_airflow_v1_and_v2(tmp_path, api_ver):
    srv, base_url, mock_state = _start_mock_airflow(api_ver=api_ver)
    ws = tmp_path / f"ws_{api_ver}"
    ws.mkdir()
    try:
        af.upsert_profile(
            ws,
            {
                "id": f"mock_{api_ver}",
                "name": f"Mock Airflow {api_ver}",
                "base_url": base_url,
                "api_version": "auto",
                "auth_type": "bearer",
                "token": "tok_test_123",
            },
            set_active=True,
        )

        tc = af.test_connection(ws)
        assert tc["ok"] is True
        assert tc["api_version"] == api_ver
        assert mock_state["last_auth"] == "Bearer tok_test_123"

        runs = af.get_dag_status_and_runs(ws, "bp_board_report")
        assert runs["ok"] is True and runs["exists"] is True and len(runs["runs"]) == 1

        trig = af.trigger_dag_run(ws, "bp_board_report", params={"report_period": "2026-10"}, formats=["pdf"])
        assert trig["ok"] is True
        assert trig["conf"]["params"]["report_period"] == "2026-10"
        assert mock_state["triggered"][0]["conf"]["formats"] == ["pdf"]

        paused = af.toggle_dag_pause(ws, "bp_board_report", is_paused=True)
        assert paused["ok"] is True and paused["is_paused"] is True

        missing = af.get_dag_status_and_runs(ws, "missing_dag")
        assert missing["ok"] is True and missing["exists"] is False
    finally:
        srv.shutdown()


def test_06_http_server_airflow_routes_and_zip_download(tmp_path):
    mock_srv, mock_url, _ = _start_mock_airflow(api_ver="v2")
    ws = tmp_path / "http_af_ws"
    ws.mkdir()
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    token = srv.auth_token

    def call(path, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            base + path,
            data=data,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST" if data is not None else "GET",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        lst = call("/api/airflow/profiles")
        assert lst["ok"] is True and len(lst["profiles"]) == 1

        up = call("/api/airflow/profiles", {
            "action": "upsert",
            "setActive": True,
            "profile": {"name": "Live Mock AF3", "base_url": mock_url, "api_version": "auto", "auth_type": "none"},
        })
        assert up["ok"] is True and up["active_profile_id"] == "live_mock_af3"

        tst = call("/api/airflow/test", {"profileId": "live_mock_af3"})
        assert tst["ok"] is True and tst["api_version"] == "v2"

        bp = _sample_blueprint("HTTP Airflow Deck")
        gen = call("/api/airflow/generate", {"blueprint": bp, "config": {"dag_id": "bp_http_deck", "formats": ["html"]}})
        assert gen["ok"] is True and gen["ast_valid"] is True

        bun = call("/api/airflow/bundle", {"blueprint": bp, "config": {"dag_id": "bp_http_deck", "formats": ["html"]}})
        assert bun["ok"] is True and bun["download_url"].startswith("/airflow-files/")

        dl_req = urllib.request.Request(base + bun["download_url"], headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(dl_req, timeout=30) as resp:
            zbytes = resp.read()
        assert len(zbytes) > 500 and zbytes[:2] == b"PK"

        tr = call("/api/airflow/trigger", {"dagId": "bp_http_deck", "params": {"report_period": "2026-11"}})
        assert tr["ok"] is True and tr["conf"]["params"]["report_period"] == "2026-11"
    finally:
        srv.shutdown()
        mock_srv.shutdown()


def test_07_mermaid_two_way_parse_parallel_fanout_and_shapes():
    from blueprint_studio import airflow_graph as ag

    mermaid_in = """flowchart LR
        wait_data[[Wait for Source CSV]] -->|ready| resolve_params([Resolve Params])
        resolve_params --> run_pipeline[(DuckDB Pipeline)]
        run_pipeline --> qa_check{QA Gate}
        qa_check -->|pass| build_pdf[Build PDF] & build_html[Build HTML]
        build_pdf & build_html --> verify_and_publish([Verify & Publish]) --> notify_exec([Notify Exec Team])
    """
    parsed = ag.parse_mermaid_to_graph(mermaid_in)
    assert parsed["ok"] is True
    assert parsed["stats"]["nodes"] == 8
    assert parsed["stats"]["edges"] == 8

    by_id = {n["id"]: n for n in parsed["graph"]["nodes"]}
    assert by_id["wait_data"]["kind"] == "sensor"
    assert by_id["run_pipeline"]["kind"] == "pipeline"
    assert by_id["qa_check"]["kind"] == "branch"
    assert by_id["build_pdf"]["kind"] == "build" and by_id["build_pdf"]["config"]["formats"] == ["pdf"]
    assert by_id["build_html"]["kind"] == "build" and by_id["build_html"]["config"]["formats"] == ["html"]
    assert by_id["notify_exec"]["kind"] == "notify"

    # Roundtrip export -> parse preserves node/edge counts and direction
    exported = ag.graph_to_mermaid(parsed["graph"])
    reparsed = ag.parse_mermaid_to_graph(exported, parsed["graph"])
    assert reparsed["stats"] == parsed["stats"]


def test_08_mermaid_bracket_fanout_and_cycle_rejection():
    from blueprint_studio import airflow_graph as ag

    # Bracket fan-out syntax a --> [b, c] --> d
    res = ag.parse_mermaid_to_graph("flowchart TD\n  prep[Prep] --> [build_pdf, build_pptx] --> ship([Ship])")
    assert res["graph"]["direction"] == "TD"
    assert res["stats"]["nodes"] == 4 and res["stats"]["edges"] == 4

    # Cyclic Mermaid must raise ValueError clearly
    with pytest.raises(ValueError, match="cycle"):
        ag.parse_mermaid_to_graph("flowchart LR\n  a[Step A] --> b[Step B] --> a")


def test_09_parallel_graph_compiles_to_airflow_dag_and_runs_locally(tmp_path):
    from blueprint_studio import airflow_graph as ag

    ws = tmp_path / "ws"
    ws.mkdir()
    bp = _sample_blueprint("Parallel Multi-Format Deck")

    mermaid = """flowchart LR
        resolve_params([Resolve Params]) --> run_data_pipeline[(Run Data Pipeline)]
        run_data_pipeline --> build_html[Build HTML] & build_md[Build Markdown]
        build_html & build_md --> verify_and_publish([Verify & Publish]) --> notify_team([Notify Team])
    """
    parsed = ag.parse_mermaid_to_graph(mermaid)
    bundle = af.build_airflow_bundle(
        ws,
        bp,
        config_patch={"dag_id": "bp_parallel_test", "graph": parsed["graph"], "formats": ["html", "md"]},
    )
    assert bundle["ok"] is True

    zpath = Path(bundle["zip_path"])
    with zipfile.ZipFile(zpath, "r") as zf:
        dag_src = zf.read("dags/bp_parallel_test.py").decode("utf-8")
        readme_src = zf.read("README_AIRFLOW.md").decode("utf-8")
        ast.parse(dag_src)
        assert 'tasks["run_data_pipeline"] >> tasks["build_html"]' in dag_src
        assert 'tasks["run_data_pipeline"] >> tasks["build_md"]' in dag_src
        assert 'tasks["build_html"] >> tasks["verify_and_publish"]' in dag_src
        assert 'tasks["verify_and_publish"] >> tasks["notify_team"]' in dag_src
        assert "flowchart LR" in readme_src

        extract_dir = tmp_path / "parallel_server"
        zf.extractall(extract_dir)

    dag_file = extract_dir / "dags" / "bp_parallel_test.py"
    spec = importlib.util.spec_from_file_location("bp_parallel_test_mod", str(dag_file))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    res = mod.run_locally(params={"report_period": "2026-10"}, ds="2026-10-31")
    assert res["ok"] is True
    assert "notify_team" in res["tasks"] and res["tasks"]["notify_team"]["kind"] == "notify"
    artifacts = res["publish"]["artifacts"]
    assert any(a.endswith(".html") for a in artifacts)
    assert any(a.endswith(".md") for a in artifacts)


def test_10_http_mermaid_parse_and_export_routes(tmp_path):
    ws = tmp_path / "http_m_ws"
    ws.mkdir()
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    token = srv.auth_token

    def call(path, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            base + path,
            data=data,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST" if data is not None else "GET",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        parsed = call("/api/airflow/mermaid/parse", {
            "mermaid": "flowchart LR\n  start([Params]) --> pipe[(ELT)] --> build_pdf[PDF] & build_pptx[PPTX] --> pub([Publish])"
        })
        assert parsed["ok"] is True
        assert parsed["stats"]["nodes"] == 5 and parsed["stats"]["edges"] == 5

        exported = call("/api/airflow/mermaid/export", {"graph": parsed["graph"]})
        assert exported["ok"] is True
        assert "flowchart LR" in exported["mermaid"]
        assert "build_pdf & build_pptx" in exported["mermaid"]

        # Cycle returns HTTP 400 cleanly
        with pytest.raises(urllib.error.HTTPError) as exc:
            call("/api/airflow/mermaid/parse", {"mermaid": "flowchart LR\n  x --> y --> x"})
        assert exc.value.code == 400
    finally:
        srv.shutdown()

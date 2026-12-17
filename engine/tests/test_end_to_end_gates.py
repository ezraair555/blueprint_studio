"""Acceptance tests for Phases 4, 5, and 6: Airflow manifest integrity, workforce filter, fail-loudly, security, and agent CLI."""
from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from blueprint_studio import airflow as af
from blueprint_studio.agent import run as agent_run
from blueprint_studio.bind import apply_bindings
from blueprint_studio.pipeline.runner import run_pipeline
from blueprint_studio.server import create_server
from blueprint_studio.workflow import redact_secrets, verify_workflow

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_dag_module(dag_path: Path, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, str(dag_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_phase4_airflow_bundle_verifies_workflow_manifest_and_preserves_run_manifest(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    bp = {
        "meta": {"name": "Manifest Check", "slug": "manifest-check"},
        "params": [{"name": "report_period", "type": "month", "default": "2026-12"}],
        "pages": [{"id": "p1", "name": "Slide 1", "nodes": [{"id": "f1", "type": "frame", "name": "Cover", "role": "slide", "x": 0, "y": 0, "w": 960, "h": 540, "children": [{"id": "t1", "type": "text", "name": "Title", "x": 40, "y": 40, "w": 600, "h": 48, "text": "Period {{report_period}}"}]}]}],
        "outputs": {"markdown": {"enabled": True}, "html": {"enabled": False}, "pdf": {"enabled": False}, "pptx": {"enabled": False}, "docx": {"enabled": False}, "xlsx": {"enabled": False}},
    }
    bundle = af.build_airflow_bundle(ws, bp, config_patch={"formats": ["markdown"]})
    extract_dir = tmp_path / "extracted"
    with zipfile.ZipFile(bundle["zip_path"]) as zf:
        zf.extractall(extract_dir)

    bundle_dir = next(extract_dir.glob("dags/blueprint_bundles/*"))
    ver = verify_workflow(bundle_dir)
    assert ver["ok"] is True, f"workflow_manifest.json mismatch after Airflow bundle prep: {ver}"

    dag_file = next((extract_dir / "dags").glob("*.py"))
    mod = _load_dag_module(dag_file, "dag_phase4_check")
    res = mod.run_locally(params={"report_period": "2026-10"}, formats=["markdown"], ds="2026-10-31")
    assert res["ok"] is True
    # Canonical build_all.py wrote run_manifest.json and substituted report_period
    assert (bundle_dir / "output" / "run_manifest.json").exists()
    md_files = list((bundle_dir / "output").glob("*.md"))
    assert md_files and "2026-10" in md_files[0].read_text(encoding="utf-8")


def test_phase5_workforce_example_month_parameter_changes_numeric_kpis():
    wf_bp = json.loads((REPO_ROOT / "examples" / "workforce.blueprint.json").read_text(encoding="utf-8"))
    r_sep = run_pipeline(wf_bp, params={"report_month": "2026-09", "min_tenure": 0})
    r_nov = run_pipeline(wf_bp, params={"report_month": "2026-11", "min_tenure": 0})
    sep_total = int(r_sep.datasets["division_scorecard"]["headcount"].sum())
    nov_total = int(r_nov.datasets["division_scorecard"]["headcount"].sum())
    assert sep_total < nov_total, f"Expected 2026-09 headcount ({sep_total}) < 2026-11 ({nov_total})"
    b_sep = apply_bindings(wf_bp, r_sep.datasets, param_overrides={"report_month": "2026-09"})
    b_nov = apply_bindings(wf_bp, r_nov.datasets, param_overrides={"report_month": "2026-11"})
    assert json.dumps(b_sep) != json.dumps(b_nov)


def test_phase5_airflow_macros_timezone_cron_validation_and_fail_loudly_stubs(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    bp = {"meta": {"name": "Macro Test", "slug": "macro-test"}, "pages": [{"id": "p1", "nodes": []}]}

    prof = af.get_profile(ws)
    # Invalid cron fails loudly at DAG generation time
    with pytest.raises(ValueError, match="Invalid Airflow cron"):
        af.generate_dag_code(bp, prof, config_patch={"schedule": "not a cron"})

    # Valid DAG with prev_month / month_end / timezone / branch / sensor / unconfigured python
    gen = af.generate_dag_code(
        bp,
        prof,
        config_patch={
            "schedule": "0 6 1 * *",
            "timezone": "America/New_York",
            "param_mappings": {"prev": "{{ prev_month }}", "me": "{{ month_end }}"},
            "graph": {
                "nodes": [
                    {"id": "resolve_params", "kind": "params", "label": "Params"},
                    {"id": "bad_branch", "kind": "branch", "label": "Branch", "config": {"condition": "params.get('prev') == '1999-01'"}},
                    {"id": "good_branch", "kind": "branch", "label": "GoodBranch", "config": {"condition": "params.get('prev') == '2026-11'"}},
                    {"id": "empty_py", "kind": "python", "label": "EmptyPy", "config": {}},
                    {"id": "missing_sensor", "kind": "sensor", "label": "Sensor", "config": {"path": "never_here.csv", "timeout_seconds": 0}},
                ],
                "edges": [{"from": "resolve_params", "to": "good_branch"}],
            },
        },
    )
    (tmp_path / "blueprint.json").write_text(json.dumps(bp), encoding="utf-8")
    dag_path = tmp_path / "test_dag.py"
    dag_path.write_text(gen["code"], encoding="utf-8")
    mod = _load_dag_module(dag_path, "dag_phase5_macros")

    # Macros + context["params"] + raw UI macro string expansion
    resolved = mod.task_resolve_params(
        ds="2026-12-01",
        params={"params": {"from_ctx": "yes", "ui_macro": "{{ prev_month }}"}},
    )
    assert resolved["params"]["prev"] == "2026-11"
    assert resolved["params"]["me"] == "2026-12-31"
    assert resolved["params"]["from_ctx"] == "yes"
    assert resolved["params"]["ui_macro"] == "2026-11"

    # Timezone applied to start_date
    sd = mod._tz_start_date(2026, 1, 1, "America/New_York")
    assert sd.tzinfo is not None

    # Branch evaluates real condition; false fails loudly, true passes
    assert mod.execute_graph_task("good_branch", ds="2026-12-01")["passed"] is True
    with pytest.raises(RuntimeError, match="Branch condition failed"):
        mod.execute_graph_task("bad_branch", ds="2026-12-01")

    # Unconfigured python task fails loudly instead of silent ok:True
    with pytest.raises(ValueError, match="neither config.script nor config.code"):
        mod.execute_graph_task("empty_py", ds="2026-12-01")

    # Missing sensor fails loudly
    with pytest.raises(FileNotFoundError, match="timed out"):
        mod.execute_graph_task("missing_sensor", ds="2026-12-01")


def test_phase6_airflow_files_requires_auth_and_secrets_redacted(tmp_path):
    ws = tmp_path / "sec_ws"
    ws.mkdir()
    bp = {"meta": {"name": "Sec Test", "slug": "sec-test"}, "pages": [{"id": "p1", "nodes": []}]}
    bundle = af.build_airflow_bundle(ws, bp, config_patch={"formats": ["markdown"]})
    rel_zip = Path(bundle["zip_path"]).relative_to(ws / af.BUNDLES_DIRNAME).as_posix()

    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{port}/airflow-files/{rel_zip}"
        # Unauthenticated request MUST fail with 401
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(url, timeout=5)
        assert exc_info.value.code == 401

        # Authenticated request succeeds with 200
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {srv.auth_token}"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            assert len(resp.read()) > 100
    finally:
        srv.shutdown()

    # Secret redaction strips raw credentials & DSN passwords
    red = redact_secrets({"api_key": "sk-secret", "dsn": "postgresql://admin:hunter2@db.local:5432/app", "safe": "env:MY_KEY"})
    assert red["api_key"] == "***REDACTED***"
    assert "hunter2" not in red["dsn"]
    assert red["safe"] == "env:MY_KEY"


def test_phase6_agent_airflow_subcommands(tmp_path):
    ws = tmp_path / "agent_ws"
    ws.mkdir()
    bp_path = tmp_path / "demo.blueprint.json"
    bp_path.write_text(json.dumps({"meta": {"name": "Agent AF", "slug": "agent-af"}, "pages": [{"id": "p1", "nodes": []}]}), encoding="utf-8")
    p_res = agent_run("airflow_profiles", workspace_dir=str(ws))
    assert p_res["ok"] is True
    v_res = agent_run("airflow_validate", blueprint=str(bp_path), workspace_dir=str(ws))
    assert v_res["ok"] is True and v_res["ast_ok"] is True
    b_res = agent_run("airflow_bundle", blueprint=str(bp_path), workspace_dir=str(ws))
    assert b_res["ok"] is True and Path(b_res["zip_path"]).exists()

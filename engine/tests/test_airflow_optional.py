"""Tests for optional Apache Airflow installation and runtime toggle."""

from __future__ import annotations

import json
import sys
import tarfile
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from blueprint_studio import server as server_mod
from blueprint_studio import studio_config

REPO_ROOT = Path(__file__).resolve().parents[2]


def _start_test_server(tmp_path: Path, *, airflow_enabled: bool | None = None):
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    srv = server_mod.create_server(
        host="127.0.0.1",
        port=0,
        workspace_dir=ws,
        auth_token="test-token-airflow-opt",
        airflow_enabled=airflow_enabled,
    )
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    port = srv.server_address[1]
    return srv, thread, f"http://127.0.0.1:{port}", "test-token-airflow-opt"


def _http_json(url: str, token: str, *, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_studio_config_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    monkeypatch.delenv(studio_config.AIRFLOW_ENV_VAR, raising=False)

    # Default when no config file or env var exists
    assert studio_config.resolve_airflow_enabled(ws) is True
    assert studio_config.resolve_airflow_enabled(ws, default=False) is False

    # Persisted config file disables Airflow
    studio_config.write_studio_config(ws, airflow_enabled=False)
    assert studio_config.resolve_airflow_enabled(ws) is False

    # Env var overrides config file
    monkeypatch.setenv(studio_config.AIRFLOW_ENV_VAR, "1")
    assert studio_config.resolve_airflow_enabled(ws) is True

    # CLI override beats env var and config file
    assert studio_config.resolve_airflow_enabled(ws, cli_override=False) is False

    # Re-enabling in config preserves unrelated keys
    studio_config.write_studio_config(ws, extra={"custom_key": "keep"})
    studio_config.write_studio_config(ws, airflow_enabled=True)
    cfg = studio_config.read_studio_config(ws)
    assert cfg == {"airflow_enabled": True, "custom_key": "keep"}


def test_server_with_airflow_disabled_gates_routes_and_reports_health(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(studio_config.AIRFLOW_ENV_VAR, raising=False)
    srv, thread, base_url, token = _start_test_server(tmp_path, airflow_enabled=False)
    try:
        status, health = _http_json(f"{base_url}/api/health", token)
        assert status == 200
        assert health["ok"] is True
        assert health["airflow_enabled"] is False
        assert health["capabilities"]["airflow"] is False

        # GET /api/airflow/profiles returns 503
        st_prof, body_prof = _http_json(f"{base_url}/api/airflow/profiles", token)
        assert st_prof == 503
        assert body_prof["ok"] is False
        assert body_prof["airflow_enabled"] is False

        # POST /api/airflow/test returns 503
        st_post, body_post = _http_json(f"{base_url}/api/airflow/test", token, method="POST", payload={})
        assert st_post == 503
        assert body_post["ok"] is False
        assert body_post["airflow_enabled"] is False

        # GET /airflow-files/* returns 503
        st_files, body_files = _http_json(f"{base_url}/airflow-files/sample.zip", token)
        assert st_files == 503
        assert body_files["airflow_enabled"] is False

        # Core non-Airflow routes still work normally
        st_themes, body_themes = _http_json(f"{base_url}/api/themes", token)
        assert st_themes == 200
        assert "themes" in body_themes
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=3)


def test_server_reads_airflow_disabled_from_workspace_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(studio_config.AIRFLOW_ENV_VAR, raising=False)
    ws = tmp_path / "workspace"
    studio_config.write_studio_config(ws, airflow_enabled=False)
    srv, thread, base_url, token = _start_test_server(tmp_path, airflow_enabled=None)
    try:
        status, health = _http_json(f"{base_url}/api/health", token)
        assert status == 200
        assert health["airflow_enabled"] is False
        st_prof, _ = _http_json(f"{base_url}/api/airflow/profiles", token)
        assert st_prof == 503
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=3)


def test_server_with_airflow_enabled_serves_profiles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(studio_config.AIRFLOW_ENV_VAR, raising=False)
    srv, thread, base_url, token = _start_test_server(tmp_path, airflow_enabled=True)
    try:
        status, health = _http_json(f"{base_url}/api/health", token)
        assert status == 200
        assert health["airflow_enabled"] is True
        assert health["capabilities"]["airflow"] is True

        st_prof, body_prof = _http_json(f"{base_url}/api/airflow/profiles", token)
        assert st_prof == 200
        assert body_prof["ok"] is True
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=3)


def test_export_ubuntu_without_airflow_omits_docker_and_seeds_config(tmp_path: Path) -> None:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import export_ubuntu

    tar_out = tmp_path / "no-airflow.tar.gz"
    export_ubuntu.export_ubuntu_tar(tar_out, include_airflow=False)
    with tarfile.open(tar_out, "r:gz") as tf:
        names = tf.getnames()
        assert not any(n.startswith("BluePrintStudio/airflow/") for n in names)
        assert "BluePrintStudio/scripts/setup_airflow_docker.sh" not in names
        assert "BluePrintStudio/scripts/Setup-AirflowDocker.ps1" not in names
        assert "BluePrintStudio/workspace/studio_config.json" in names
        cfg = json.loads(tf.extractfile("BluePrintStudio/workspace/studio_config.json").read().decode("utf-8"))
        assert cfg == {"airflow_enabled": False}

    zip_out = tmp_path / "no-airflow.zip"
    export_ubuntu.export_ubuntu_zip(zip_out, include_airflow=False)
    with zipfile.ZipFile(zip_out, "r") as zf:
        znames = zf.namelist()
        assert not any(n.startswith("BluePrintStudio/airflow/") for n in znames)
        assert "BluePrintStudio/scripts/setup_airflow_docker.sh" not in znames
        assert "BluePrintStudio/scripts/Setup-AirflowDocker.ps1" not in znames
        zcfg = json.loads(zf.read("BluePrintStudio/workspace/studio_config.json").decode("utf-8"))
        assert zcfg == {"airflow_enabled": False}

    # Default export includes optional Airflow Docker template
    tar_with = tmp_path / "with-airflow.tar.gz"
    export_ubuntu.export_ubuntu_tar(tar_with, include_airflow=True)
    with tarfile.open(tar_with, "r:gz") as tf:
        names_with = tf.getnames()
        assert "BluePrintStudio/airflow/Dockerfile" in names_with
        assert "BluePrintStudio/scripts/setup_airflow_docker.sh" in names_with
        assert "BluePrintStudio/scripts/Setup-AirflowDocker.ps1" in names_with
        assert "BluePrintStudio/workspace/studio_config.json" not in names_with


def test_windows_optional_airflow_scripts_wired_and_balanced() -> None:
    ps_setup = (REPO_ROOT / "scripts/Setup-AirflowDocker.ps1").read_text(encoding="utf-8")
    ps_start = (REPO_ROOT / "launchers/Start-BlueprintStudio.ps1").read_text(encoding="utf-8")
    assert ps_setup.count("{") == ps_setup.count("}")
    assert ps_start.count("{") == ps_start.count("}")
    assert "blueprint-airflow:2.10.5" in ps_setup
    assert "[switch]$Stop" in ps_setup and "[switch]$Status" in ps_setup
    assert "[switch]$NoAirflow" in ps_start
    assert "[switch]$WithAirflow" in ps_start
    assert "[switch]$InstallAirflowDocker" in ps_start
    assert "Setup-AirflowDocker.ps1" in ps_start

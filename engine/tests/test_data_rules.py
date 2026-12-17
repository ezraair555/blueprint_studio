"""Tests for global data rules: storage, HTTP API, and agent exposure."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from blueprint_studio import agent
from blueprint_studio.data_rules import (
    DATA_RULES_BACKUP_DIR,
    DATA_RULES_FILENAME,
    DEFAULT_DATA_RULES,
    MAX_DATA_RULES_BYTES,
    read_data_rules,
    save_data_rules,
)
from blueprint_studio.server import create_server

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def _request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    token: str | None = None,
) -> tuple[int, bytes]:
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_data_rules_seed_roundtrip_and_backup(tmp_path: Path):
    seeded = read_data_rules(tmp_path)
    assert seeded["ok"] is True
    assert seeded["file"] == DATA_RULES_FILENAME
    assert "Global Data Rules" in seeded["markdown"]
    assert (tmp_path / DATA_RULES_FILENAME).is_file()
    assert seeded["bytes"] == len(seeded["markdown"].encode("utf-8"))
    assert len(seeded["sha256"]) == 64

    replacement = "# My Rules\n\n## Rule: deterministic sort\n\nAlways sort by id.\n"
    saved = save_data_rules(replacement, tmp_path)
    assert saved["markdown"] == replacement
    assert (tmp_path / DATA_RULES_FILENAME).read_text(encoding="utf-8") == replacement

    backups = list((tmp_path / DATA_RULES_BACKUP_DIR).glob("DATA_RULES-*.md"))
    assert len(backups) == 1
    assert "Global Data Rules" in backups[0].read_text(encoding="utf-8")

    with pytest.raises(ValueError):
        save_data_rules("", tmp_path)
    with pytest.raises(ValueError):
        save_data_rules("x" * (MAX_DATA_RULES_BYTES + 1), tmp_path)


def test_data_rules_api_auth_roundtrip(tmp_path: Path):
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        status, _ = _request(base, "/api/data-rules")
        assert status == 401

        status, raw = _request(base, "/api/data-rules", token=srv.auth_token)
        assert status == 200
        seeded = json.loads(raw)
        assert seeded["markdown"] == DEFAULT_DATA_RULES

        new_md = "# Team Rules\n\n## Rule: keep periods explicit\n"
        status, raw = _request(
            base,
            "/api/data-rules",
            method="PUT",
            payload={"markdown": new_md},
            token=srv.auth_token,
        )
        assert status == 200
        saved = json.loads(raw)
        assert saved["markdown"] == new_md
        assert saved["sha256"] != seeded["sha256"]

        status, raw = _request(base, "/api/data-rules", token=srv.auth_token)
        assert status == 200
        assert json.loads(raw)["markdown"] == new_md
        backups = list(
            (tmp_path / "workspace" / DATA_RULES_BACKUP_DIR).glob("DATA_RULES-*.md")
        )
        assert len(backups) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_agent_describe_inspect_and_runbook_include_rules(tmp_path: Path):
    desc = agent.describe(workspace_dir=tmp_path)
    assert desc["ok"] is True
    assert desc["dataRules"]["file"] == DATA_RULES_FILENAME
    assert desc["dataRules"]["exists"] is False
    assert "Global Data Rules" in desc["dataRules"]["markdown"]
    # Read-only agent actions must not create workspace files.
    assert not (tmp_path / DATA_RULES_FILENAME).exists()

    inspected = agent.inspect(EXAMPLE_BP, workspace_dir=tmp_path)
    assert inspected["ok"] is True
    assert inspected["dataRules"]["sha256"] == desc["dataRules"]["sha256"]

    profiled = agent.pipeline_profile(EXAMPLE_BP, workspace_dir=tmp_path)
    assert profiled["ok"] is True
    assert profiled["dataRules"]["sha256"] == desc["dataRules"]["sha256"]

    custom = "# Global Data Rules\n\n## Rule: use explicit order\n"
    prepared = agent.workflow_prepare(
        EXAMPLE_BP,
        out=tmp_path / "wf",
        data_rules_markdown=custom,
    )
    assert prepared["ok"] is True
    runbook = (tmp_path / "wf" / "AGENT_RUNBOOK.md").read_text(encoding="utf-8")
    assert "Global Data Rules" in runbook
    assert "use explicit order" in runbook
    blueprint_md = (tmp_path / "wf" / "BLUEPRINT.md").read_text(encoding="utf-8")
    assert "Global Data Rules" in blueprint_md
    manifest = json.loads(
        (tmp_path / "wf" / "workflow_manifest.json").read_text(encoding="utf-8")
    )
    assert len(manifest["dataRulesSha256"]) == 64
"""Tests for Spec Kit-inspired constitution, tasks, and checklist governance."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from blueprint_studio import agent
from blueprint_studio.bundle import build_bundle_zip, generate_artifacts
from blueprint_studio.governance import (
    GovernanceError,
    build_checklist,
    build_tasks,
    canvas_state,
    load_constitution,
    topological_order,
)
from blueprint_studio.model import load_blueprint, normalize_blueprint

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def _bad_blueprint(*, dead_end: bool = True) -> dict:
    edges = [{"from": "a", "to": "b"}]
    if not dead_end:
        edges.append({"from": "b", "to": "c"})
    return normalize_blueprint(
        {
            "meta": {"name": "Blocked", "slug": "blocked"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Frame",
                            "w": 400,
                            "h": 300,
                            "children": [
                                {"id": "k1", "type": "kpi", "name": "Unwired KPI"},
                                {
                                    "id": "t1",
                                    "type": "text",
                                    "name": "Clarify",
                                    "text": "[NEEDS CLARIFICATION] who owns this metric?",
                                },
                            ],
                        }
                    ],
                }
            ],
            "pipeline": {
                "nodes": [
                    {"id": "a", "kind": "extract", "op": "inline", "name": "raw", "config": {}},
                    {"id": "b", "kind": "transform", "op": "sql", "name": "middle", "config": {}},
                    {"id": "c", "kind": "publish", "op": "dataset", "name": "unused", "config": {}},
                ],
                "edges": edges,
            },
        }
    )


def test_load_constitution_explicit(tmp_path: Path):
    path = tmp_path / "constitution.md"
    path.write_text("# House Rules\n\n> **Version:** 2.1.0\n\nNo fabricated data.\n", encoding="utf-8")

    info = load_constitution(path)
    assert info["source"] == "explicit"
    assert info["title"] == "House Rules"
    assert info["version"] == "2.1.0"
    assert len(info["sha256"]) == 64
    assert "No fabricated data." in info["text"]


def test_load_constitution_missing_explicit_raises(tmp_path: Path):
    with pytest.raises(GovernanceError):
        load_constitution(tmp_path / "missing.md")


def test_load_constitution_environment_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "env-constitution.md"
    path.write_text("# Environment Rules\n\n> **Version:** 3.0.0\n", encoding="utf-8")
    monkeypatch.setenv("BLUEPRINT_STUDIO_CONSTITUTION", str(path))
    info = load_constitution()
    assert info["source"] == "environment"
    assert info["title"] == "Environment Rules"
    assert info["version"] == "3.0.0"


def test_tasks_are_dependency_ordered_with_parallel_markers():
    bp = load_blueprint(EXAMPLE_BP)
    info = load_constitution()
    result = build_tasks(bp, constitution=info)
    by_node = {task["node"]: task for task in result["tasks"] if task.get("node")}

    assert result["counts"]["pipelineNodes"] == 8
    assert result["counts"]["frames"] == 6
    assert result["tasks"][0]["id"] == "T001"
    assert by_node["p1"]["parallel"] is True
    assert by_node["p2"]["depends_on"] == [by_node["p1"]["id"]]
    assert by_node["p7"]["depends_on"] == [by_node["p3"]["id"]]
    assert by_node["p8"]["depends_on"] == [by_node["p7"]["id"]]

    dashboard = next(task for task in result["tasks"] if "KPI Dashboard" in task["title"])
    assert by_node["p5"]["id"] in dashboard["depends_on"]
    assert by_node["p8"]["id"] in dashboard["depends_on"]

    phase_names = [phase["name"] for phase in result["phases"]]
    assert phase_names == [
        "Phase 1 — Setup",
        "Phase 2 — Foundations",
        "Phase 3 — Data Contracts",
        "Phase 4 — Canvas & UI",
        "Phase 5 — Integration & Polish",
    ]
    assert phase_names == [name for name in phase_names if name in result["markdown"]]
    assert "**[P]**" in result["markdown"]
    assert result["markdown"].count("## Phase 2 — Foundations") == 1


def test_tasks_reject_cycle():
    bp = normalize_blueprint(
        {
            "meta": {"name": "Cycle"},
            "pages": [
                {
                    "id": "p",
                    "nodes": [
                        {
                            "id": "f",
                            "type": "frame",
                            "name": "F",
                            "w": 100,
                            "h": 100,
                            "children": [{"id": "t", "type": "text", "text": "x"}],
                        }
                    ],
                }
            ],
            "pipeline": {
                "nodes": [
                    {"id": "a", "kind": "transform", "op": "sql", "name": "a", "config": {}},
                    {"id": "b", "kind": "transform", "op": "sql", "name": "b", "config": {}},
                ],
                "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
            },
        }
    )
    with pytest.raises(GovernanceError):
        topological_order(bp)
    with pytest.raises(GovernanceError):
        build_tasks(bp)


def test_checklist_is_ready_for_example():
    bp = load_blueprint(EXAMPLE_BP)
    result = build_checklist(bp, constitution=load_constitution())
    assert result["status"] == "ready"
    assert result["summary"]["fail"] == 0
    assert result["summary"]["total"] == 10
    assert all(check["status"] == "pass" for check in result["checks"])
    assert "Status: READY" in result["markdown"]


def test_checklist_blocks_markers_unwired_widgets_and_dead_ends():
    result = build_checklist(_bad_blueprint(), constitution=load_constitution())
    assert result["status"] == "blocked"
    codes = {check["id"] for check in result["blocked"]}
    assert {"C005", "C007", "C008"} <= codes
    assert any("Unwired KPI" in check["details"] for check in result["blocked"])
    assert "Status: BLOCKED" in result["markdown"]
    assert "Do not hand a blocked bundle" in result["markdown"]


def test_canvas_state_excludes_pipeline_and_keeps_layout():
    bp = load_blueprint(EXAMPLE_BP)
    state = canvas_state(bp)
    assert state["schema"] == "blueprint-studio/canvas/1"
    assert state["meta"]["slug"] == bp["meta"]["slug"]
    assert len(state["pages"]) == len(bp["pages"])
    assert "pipeline" not in state


def test_generate_artifacts_legacy_contract_is_unchanged():
    bp = load_blueprint(EXAMPLE_BP)
    artifacts = generate_artifacts(bp)
    assert set(artifacts) == {"BLUEPRINT.md", "THEME.md", "pipeline.py", "build_all.py", "README.md"}
    assert "Workspace Constitution" not in artifacts["BLUEPRINT.md"]


def test_agent_tasks_and_checklist_actions():
    task_result = agent.tasks(EXAMPLE_BP)
    assert task_result["ok"] is True
    assert task_result["counts"]["total"] > 0
    assert task_result["tasks"][0]["id"] == "T001"

    check_result = agent.checklist(EXAMPLE_BP)
    assert check_result["ok"] is True
    assert check_result["status"] == "ready"
    assert check_result["summary"]["fail"] == 0


def test_agent_bundle_contains_governance_artifacts(tmp_path: Path):
    result = agent.bundle(EXAMPLE_BP, out=tmp_path, strict=True)
    assert result["ok"] is True, result
    root = Path(result["path"])
    for name in (
        "constitution.md",
        "spec.md",
        "tasks.md",
        "checklist.md",
        "canvas.json",
        "bundle-manifest.json",
    ):
        assert (root / name).is_file(), name
    assert "Workspace Constitution" in (root / "spec.md").read_text(encoding="utf-8")
    manifest = json.loads((root / "bundle-manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "ready"
    assert manifest["counts"]["tasks"] == result["tasks"]["total"]
    assert len(manifest["artifactHashes"]["spec.md"]) == 64
    assert manifest["constitution"]["sha256"] == load_constitution()["sha256"]


def test_agent_bundle_zip_contains_governance_artifacts(tmp_path: Path):
    result = agent.bundle(EXAMPLE_BP, out=tmp_path, zip=True, strict=True)
    assert result["ok"] is True, result
    assert result["manifestPath"] is None
    assert result["manifestMember"] == "workforce_brief/bundle-manifest.json"
    with zipfile.ZipFile(io.BytesIO(Path(result["path"]).read_bytes())) as zf:
        names = set(zf.namelist())
        for name in ("spec.md", "constitution.md", "tasks.md", "checklist.md", "canvas.json", "bundle-manifest.json"):
            assert f"workforce_brief/{name}" in names


def test_low_level_bundle_zip_strict_gate_raises():
    with pytest.raises(GovernanceError):
        build_bundle_zip(_bad_blueprint(), strict=True)


def test_agent_bundle_strict_gate_blocks_and_non_strict_exports(tmp_path: Path):
    bad = tmp_path / "bad.blueprint.json"
    bad.write_text(json.dumps(_bad_blueprint(dead_end=False)), encoding="utf-8")

    blocked = agent.bundle(bad, out=tmp_path / "blocked", strict=True)
    assert blocked["ok"] is False
    assert blocked["error"]["type"] == "GovernanceError"
    assert blocked["checklist"]["status"] == "blocked"
    assert not (tmp_path / "blocked" / "blocked").exists()

    exported = agent.bundle(bad, out=tmp_path / "exported", strict=False)
    assert exported["ok"] is True, exported
    assert exported["checklist"]["status"] == "blocked"
    assert (Path(exported["path"]) / "checklist.md").is_file()

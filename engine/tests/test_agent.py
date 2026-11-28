"""Tests for the machine-readable agent interface."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from blueprint_studio import agent

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def test_describe_and_manifest_expose_actions():
    desc = agent.describe()
    assert desc["ok"] is True
    assert desc["name"] == "blueprint_studio"
    assert "build" in desc["actions"]
    assert "tasks" in desc["actions"]
    assert "checklist" in desc["actions"]
    assert "theme_extract" in desc["actions"]

    man = agent.manifest()
    assert man["name"] == "blueprint_studio"
    assert "build" in man["input_schema"]["properties"]["action"]["enum"]


def test_inspect_and_validate_example():
    summary = agent.inspect(EXAMPLE_BP)
    assert summary["ok"] is True
    assert summary["pages"] == 3
    assert summary["frames"] >= 1
    assert "division_scorecard" in summary["datasets"]

    checked = agent.validate(EXAMPLE_BP)
    assert checked["ok"] is True
    assert checked["checked"]["pipelineNodes"] > 0
    assert checked["errors"] == []


def test_validate_reports_structural_errors():
    bad = {
        "meta": {"name": "Bad", "slug": "bad"},
        "pages": [{"id": "pg1", "nodes": [{"type": "text", "id": "t1", "text": "x"}]}],
        "pipeline": {"nodes": [], "edges": []},
    }
    result = agent.validate(bad)
    assert result["ok"] is False
    assert any(e["code"] == "no_frames" for e in result["errors"])


def test_inspect_and_validate_ai_text_prompts(tmp_path: Path):
    bp = json.loads(EXAMPLE_BP.read_text(encoding="utf-8"))
    text_node = next(
        n
        for frame in bp["pages"][0]["nodes"]
        if frame.get("type") == "frame"
        for n in (frame.get("children") or [])
        if n.get("type") == "text"
    )
    text_node["aiText"] = {
        "enabled": True,
        "prompt": "Write a board-read summary.",
        "context": "Use the published datasets.",
        "target": "Two sentences.",
        "criteria": "Do not invent numbers.",
    }
    path = tmp_path / "ai-text.blueprint.json"
    path.write_text(json.dumps(bp), encoding="utf-8")
    summary = agent.inspect(path)
    assert summary["aiTextPrompts"] == [
        {
            "node": text_node["id"],
            "name": text_node["name"],
            "prompt": "Write a board-read summary.",
            "context": "Use the published datasets.",
            "target": "Two sentences.",
            "criteria": "Do not invent numbers.",
        }
    ]
    checked = agent.validate(path)
    assert checked["ok"] is True
    assert checked["checked"]["aiTextPrompts"] == 1


def test_validation_scopes_node_ids_to_frames():
    doc = {
        "meta": {"name": "Scoped IDs", "slug": "scoped_ids"},
        "pages": [
            {
                "id": "pg1",
                "nodes": [
                    {"id": "f1", "type": "frame", "children": [{"id": "title", "type": "text", "text": "One"}]},
                    {"id": "f2", "type": "frame", "children": [{"id": "title", "type": "text", "text": "Two"}]},
                ],
            }
        ],
    }
    result = agent.validate(doc)
    assert result["ok"] is True
    assert not any(e["code"] == "duplicate_node_id" for e in result["errors"])


def test_pipeline_preview_and_build(tmp_path: Path):
    bp_path = tmp_path / "workforce.blueprint.json"
    shutil.copy(EXAMPLE_BP, bp_path)

    preview = agent.pipeline(bp_path, preview_rows=2)
    assert preview["ok"] is True
    assert "division_scorecard" in preview["datasets"]
    assert len(preview["datasets"]["division_scorecard"]["rows"]) == 2

    out = tmp_path / "out"
    built = agent.build(bp_path, out=out, formats=["markdown"])
    assert built["ok"] is True, built
    assert built["outputs"][0]["format"] == "markdown"
    output_path = Path(built["outputs"][0]["path"])
    assert output_path.exists()
    assert output_path.name == "BLUEPRINT.md"
    assert len(built["outputs"][0]["sha256"]) == 64
    assert built["datasets"]["division_scorecard"]["rowCount"] == 5


def test_build_refuses_invalid_blueprint(tmp_path: Path):
    bad = tmp_path / "bad.blueprint.json"
    bad.write_text("{}", encoding="utf-8")
    result = agent.build(bad, out=tmp_path / "out", formats=["markdown"])
    assert result["ok"] is False
    assert result["error"]["type"] == "ValidationError"

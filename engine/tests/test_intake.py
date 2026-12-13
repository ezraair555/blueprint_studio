"""Tests for optional intake brief validation and planning."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blueprint_studio import agent
from blueprint_studio.intake import INTAKE_SCHEMA_ID, split_frontmatter, validate_intake


def _write_brief(tmp_path: Path, frontmatter: str, body: str = "## Scope\n\nEnough detail to pass the body check.") -> Path:
    path = tmp_path / "report.intake.md"
    path.write_text(f"---\n{frontmatter.strip()}\n---\n\n{body}\n", encoding="utf-8")
    return path


def _seed_inputs(tmp_path: Path) -> None:
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "deck.pptx").write_bytes(b"stub")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "headcount.csv").write_text("id,n\n1,2\n", encoding="utf-8")


def test_split_frontmatter_requires_delimiters():
    with pytest.raises(ValueError):
        split_frontmatter("# no frontmatter")
    with pytest.raises(ValueError):
        split_frontmatter("---\nproject_slug: x\n")
    with pytest.raises(TypeError):
        split_frontmatter("---\n- one\n- two\n---\nbody")


def test_validate_intake_resolves_paths_and_formats(tmp_path: Path):
    _seed_inputs(tmp_path)
    brief = _write_brief(
        tmp_path,
        """
schema: blueprint-studio/intake/1
project_slug: q4_workforce_review
source_import:
  kind: office
  path: inputs/deck.pptx
  reference: true
theme:
  mode: extract
  sources: [inputs/deck.pptx]
  name: Corporate Default
pipeline:
  params:
    report_month: "2026-12"
  sources:
    - id: headcount
      path: data/headcount.csv
outputs:
  out_dir: dist/q4
  formats: [pdf, html]
""",
    )
    result = validate_intake(brief)
    assert result["ok"] is True
    assert result["action"] == "brief_validate"
    assert result["schema"] == INTAKE_SCHEMA_ID
    assert result["errors"] == []
    resolved = result["resolved"]
    assert resolved["project_slug"] == "q4_workforce_review"
    assert resolved["blueprint"].endswith("work/import/q4_workforce_review/deck.blueprint.json")
    assert resolved["blueprintPredicted"] is True
    assert resolved["outputs"]["formats"] == ["pdf", "html"]
    assert resolved["outputs"]["outDir"] == str((tmp_path / "dist" / "q4").resolve())
    assert resolved["pipeline"]["sources"][0]["exists"] is True
    assert {c["id"] for c in result["checks"]} >= {"schema", "source_import"}


def test_validate_intake_reports_missing_source_and_bad_format(tmp_path: Path):
    brief = _write_brief(
        tmp_path,
        """
project_slug: missing
source_import:
  path: inputs/nope.pptx
outputs:
  formats: [pdf, keynote]
""",
    )
    result = validate_intake(brief)
    assert result["ok"] is False
    assert any("source not found" in e for e in result["errors"])
    assert any("unsupported format" in e for e in result["errors"])
    # Missing schema is a warning, not a hard error.
    assert any("no schema key" in w for w in result["warnings"])


def test_validate_intake_requires_an_input(tmp_path: Path):
    brief = _write_brief(tmp_path, "project_slug: empty")
    result = validate_intake(brief)
    assert result["ok"] is False
    assert any("provide blueprint" in e for e in result["errors"])


def test_validate_intake_saved_blocks_against_workspace(tmp_path: Path):
    block = tmp_path / "workspace" / "blocks" / "headcount" / "block.json"
    block.parent.mkdir(parents=True)
    block.write_text(json.dumps({"schema": "blueprint-studio/block/1"}), encoding="utf-8")
    good = _write_brief(
        tmp_path,
        """
project_slug: blocks_demo
blueprint: design.blueprint.json
pipeline:
  saved_blocks: [headcount]
""",
    )
    (tmp_path / "design.blueprint.json").write_text("{}", encoding="utf-8")
    result = validate_intake(good)
    assert result["ok"] is True
    assert result["resolved"]["pipeline"]["savedBlocks"][0]["found"] is True

    bad = _write_brief(
        tmp_path,
        """
project_slug: blocks_demo
blueprint: design.blueprint.json
pipeline:
  saved_blocks: [does-not-exist]
""",
    )
    missing = validate_intake(bad)
    assert missing["ok"] is False
    assert any("saved block" in e and "not found" in e for e in missing["errors"])


def test_validate_intake_figma_url_needs_no_local_path(tmp_path: Path):
    brief = _write_brief(
        tmp_path,
        """
project_slug: figma_demo
source_import:
  kind: figma_url
  url: https://www.figma.com/file/abc123/Deck
outputs:
  formats: [pdf]
""",
    )
    result = validate_intake(brief)
    assert result["ok"] is True
    plan = agent.brief_plan(brief)
    actions = [s["action"] for s in plan["plan"]["steps"]]
    assert actions[0] == "figma_url"
    assert plan["plan"]["steps"][0]["status"] == "ready"

    inline = _write_brief(
        tmp_path,
        """
project_slug: figma_inline
source_import:
  kind: figma_url
  path: https://www.figma.com/file/xyz789/Deck
outputs:
  formats: [pdf]
""",
    )
    inline_plan = agent.brief_plan(inline)
    assert inline_plan["ok"] is True
    assert inline_plan["resolved"]["source"]["url"].startswith("https://")
    assert "https://www.figma.com/file/xyz789/Deck" in inline_plan["plan"]["steps"][0]["argv"]


def test_validate_intake_warns_on_undeclared_placeholders(tmp_path: Path):
    _seed_inputs(tmp_path)
    brief = _write_brief(
        tmp_path,
        """
project_slug: params_demo
source_import:
  path: inputs/deck.pptx
pipeline:
  sources:
    - id: headcount
      path: "data/${report_month}.csv"
""",
    )
    result = validate_intake(brief)
    assert any("placeholders without a declared param" in w for w in result["warnings"])
    assert result["ok"] is False  # the referenced file genuinely does not exist


def test_brief_plan_orders_stages_and_marks_waiting_steps(tmp_path: Path):
    _seed_inputs(tmp_path)
    brief = _write_brief(
        tmp_path,
        """
schema: blueprint-studio/intake/1
project_slug: q4
source_import:
  kind: office
  path: inputs/deck.pptx
  reference: true
theme:
  mode: extract
  sources: [inputs/deck.pptx]
  name: Corporate
pipeline:
  params:
    report_month: "2026-12"
  sources:
    - id: headcount
      path: data/headcount.csv
outputs:
  out_dir: dist/q4
  formats: [pdf, html]
""",
    )
    result = agent.brief_plan(brief)
    assert result["ok"] is True
    actions = [step["action"] for step in result["plan"]["steps"]]
    assert actions == [
        "import",
        "theme_extract",
        "validate",
        "checklist",
        "workflow_prepare",
        "workflow_run",
        "workflow_verify",
    ]
    assert result["plan"]["steps"][0]["status"] == "ready"
    assert "--reference" in result["plan"]["steps"][0]["argv"]
    assert result["plan"]["steps"][2]["status"] == "waiting"
    assert result["plan"]["steps"][5]["argv"][-2] == "--param"
    assert result["plan"]["steps"][5]["argv"][-1] == "report_month=2026-12"


def test_brief_plan_existing_blueprint_skips_import(tmp_path: Path):
    (tmp_path / "design.blueprint.json").write_text("{}", encoding="utf-8")
    brief = _write_brief(
        tmp_path,
        """
project_slug: existing
blueprint: design.blueprint.json
outputs:
  out_dir: dist/existing
  formats: [pdf]
""",
    )
    result = agent.brief_plan(brief)
    assert result["ok"] is True
    actions = [step["action"] for step in result["plan"]["steps"]]
    assert "import" not in actions
    assert actions[0] == "validate"
    assert result["plan"]["steps"][0]["status"] == "ready"


def test_brief_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    _seed_inputs(tmp_path)
    brief = _write_brief(
        tmp_path,
        """
project_slug: cli_demo
source_import:
  path: inputs/deck.pptx
outputs:
  formats: [pdf]
""",
    )
    assert agent.main(["brief-validate", str(brief)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["action"] == "brief_validate"

    broken = _write_brief(tmp_path, "project_slug: cli_demo\nsource_import:\n  path: missing.pptx")
    assert agent.main(["brief-validate", str(broken)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False


def test_describe_and_manifest_expose_brief_actions():
    actions = agent.describe()["actions"]
    assert "brief_validate" in actions
    assert "brief_plan" in actions
    enum = agent.manifest()["input_schema"]["properties"]["action"]["enum"]
    assert "brief_validate" in enum
    assert "brief_plan" in enum

"""Tests for the headless pipeline_profile agent action."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blueprint_studio import agent
from blueprint_studio.pipeline.runner import MAX_PROFILE_COLUMNS, MAX_PROFILE_SAMPLE_ROWS

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def test_pipeline_profile_reports_schema_and_stats():
    result = agent.pipeline_profile(EXAMPLE_BP)
    assert result["ok"] is True
    assert result["action"] == "pipeline_profile"
    assert result["datasetCount"] == 2
    assert set(result["datasets"]) == {"division_scorecard", "attrition_trend"}

    scorecard = result["datasets"]["division_scorecard"]
    assert scorecard["rowCount"] == 5
    assert scorecard["columnCount"] == 5
    assert [c["name"] for c in scorecard["columns"]] == [
        "division",
        "headcount",
        "avg_tenure",
        "avg_salary_k",
        "attrition_pct",
    ]
    division = scorecard["columns"][0]
    assert division["dtype"].startswith("object") or "str" in division["dtype"]
    assert division["nullCount"] == 0
    assert division["distinctCount"] == 5
    assert len(scorecard["sampleRows"]) <= MAX_PROFILE_SAMPLE_ROWS
    assert set(scorecard["sampleRows"][0]) == {
        "division",
        "headcount",
        "avg_tenure",
        "avg_salary_k",
        "attrition_pct",
    }
    assert scorecard["truncated"] is False
    assert result["totals"] == {"datasets": 2, "rows": 9, "columns": 8}


def test_pipeline_profile_clamps_limits():
    result = agent.pipeline_profile(EXAMPLE_BP, sample_rows=999, scan_rows=1, max_columns=999)
    assert result["ok"] is True
    dataset = result["datasets"]["division_scorecard"]
    assert len(dataset["sampleRows"]) == MAX_PROFILE_SAMPLE_ROWS
    assert len(dataset["columns"]) == 5  # fewer columns than the cap
    assert dataset["profiledRows"] == 1
    assert dataset["truncated"] is True


def test_pipeline_profile_passes_params():
    result = agent.pipeline_profile(EXAMPLE_BP, params={"report_month": "2026-10"})
    assert result["ok"] is True
    assert result["datasets"]["attrition_trend"]["rowCount"] == 3
    full = agent.pipeline_profile(EXAMPLE_BP, params={"report_month": "2026-11"})
    assert full["datasets"]["attrition_trend"]["rowCount"] == 4


def test_pipeline_profile_empty_pipeline():
    result = agent.pipeline_profile({"meta": {"name": "Empty", "slug": "empty"}, "pipeline": {"nodes": []}})
    assert result["ok"] is True
    assert result["datasetCount"] == 0
    assert result["totals"] == {"datasets": 0, "rows": 0, "columns": 0}
    assert "empty" in result["log"][0].lower()


def test_pipeline_profile_missing_file_is_structured_error(tmp_path: Path):
    result = agent.pipeline_profile(tmp_path / "missing.blueprint.json")
    assert result["ok"] is False
    assert result["action"] == "pipeline_profile"
    assert result["error"]["type"] == "FileNotFoundError"


def test_pipeline_profile_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    assert agent.main(["pipeline-profile", str(EXAMPLE_BP), "--sample-rows", "2"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["action"] == "pipeline_profile"
    assert payload["datasetCount"] == 2
    assert len(payload["datasets"]["division_scorecard"]["sampleRows"]) == 2

    assert agent.main(["pipeline-profile", str(tmp_path / "nope.json")]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False


def test_describe_and_manifest_expose_pipeline_profile():
    assert "pipeline_profile" in agent.describe()["actions"]
    enum = agent.manifest()["input_schema"]["properties"]["action"]["enum"]
    assert "pipeline_profile" in enum
    assert MAX_PROFILE_COLUMNS >= 200

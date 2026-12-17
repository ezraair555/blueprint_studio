"""Acceptance tests for Phase 2: tidy-long bindings, typed params, and pipeline hardening."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from blueprint_studio.bind import apply_bindings
from blueprint_studio.metrics import compute_metrics
from blueprint_studio.model import substitute_text, validate_and_coerce_params
from blueprint_studio.pipeline.codegen import generate_pipeline_code
from blueprint_studio.pipeline.runner import run_pipeline


def _tidy_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"period": "2026-11", "department": "Eng", "metric": "attrition_rate", "value": 0.10, "headcount": 100},
            {"period": "2026-11", "department": "Sales", "metric": "attrition_rate", "value": 0.20, "headcount": 50},
            {"period": "2026-12", "department": "Eng", "metric": "attrition_rate", "value": 0.12, "headcount": 120},
            {"period": "2026-12", "department": "Sales", "metric": "attrition_rate", "value": 0.24, "headcount": 60},
            {"period": "2026-12", "department": "Eng", "metric": "headcount_delta", "value": 20, "headcount": 120},
        ]
    )


def test_tidy_long_kpi_weighted_mean_chart_and_narrative_placeholders():
    bp = {
        "schemaVersion": 2,
        "meta": {"name": "Tidy Test"},
        "parameters": [{"name": "period", "type": "month", "default": "2026-12", "required": True}],
        "pages": [
            {
                "id": "p1",
                "name": "Page 1",
                "nodes": [
                    {
                        "id": "kpi1",
                        "type": "kpi",
                        "name": "Attrition",
                        "bind": {
                            "source": "workforce_monthly",
                            "filter": {"period": "${period}", "department": "All", "metric": "attrition_rate"},
                            "measure": "value",
                            "aggregate": "weighted_mean",
                            "weight_column": "headcount",
                            "format": {"type": "percent", "decimals": 1},
                            "fallback": "error",
                        },
                    },
                    {
                        "id": "chart1",
                        "type": "chart",
                        "name": "Trend",
                        "bind": {
                            "source": "workforce_monthly",
                            "filter": {"metric": "attrition_rate"},
                            "x": "period",
                            "series_col": "department",
                            "measure": "value",
                            "aggregate": "mean",
                            "chartType": "line",
                        },
                    },
                    {
                        "id": "txt1",
                        "type": "text",
                        "name": "Summary",
                        "text": "Eng added {headcount_delta} people in {period}.",
                        "bind": {
                            "source": "workforce_monthly",
                            "filter": {"period": "${period}", "department": "Eng"},
                            "placeholders": {
                                "headcount_delta": {
                                    "filter": {"metric": "headcount_delta"},
                                    "measure": "value",
                                    "aggregate": "sum",
                                    "format": {"type": "number", "decimals": 0},
                                }
                            },
                        },
                    },
                ],
            }
        ],
    }
    bound = apply_bindings(bp, {"workforce_monthly": _tidy_df()}, param_overrides={"period": "2026-12"}, strict=True)
    nodes = {n["id"]: n for n in bound["pages"][0]["nodes"]}
    # Weighted mean: (0.12*120 + 0.24*60) / 180 = 0.16 -> 16.0%
    assert nodes["kpi1"]["text"] == "16.0%"
    # Multi-series chart pivoted from tidy-long without hand-written SQL
    assert nodes["chart1"]["chartType"] == "line"
    assert nodes["chart1"]["categories"] == ["2026-11", "2026-12"]
    series_map = {s["name"]: s["values"] for s in nodes["chart1"]["series"]}
    assert series_map["Eng"] == [0.10, 0.12]
    assert series_map["Sales"] == [0.20, 0.24]
    # Narrative placeholder resolved from same dataset
    assert nodes["txt1"]["text"] == "Eng added 20 people in 2026-12."


def test_fallback_error_raises_on_missing_or_empty_slice():
    bp = {
        "pages": [{"id": "p1", "nodes": [{"id": "k", "type": "kpi", "bind": {"source": "wf", "filter": {"period": "2099-01"}, "measure": "value", "fallback": "error"}}]}]
    }
    with pytest.raises(ValueError, match="produced 0 rows"):
        apply_bindings(bp, {"wf": _tidy_df()})


def test_metrics_supports_tidy_long_filter_and_period():
    bp = {
        "parameters": [{"name": "period", "type": "month", "default": "2026-12"}],
        "metrics": [{
            "id": "eng_attr",
            "dataset": "wf",
            "column": "value",
            "agg": "mean",
            "filter": {"department": "Eng", "metric": "attrition_rate"},
            "period": "${period}",
            "format": {"type": "percent", "decimals": 1},
        }],
    }
    res = compute_metrics(bp, {"wf": _tidy_df()}, param_overrides={"period": "2026-12"})
    assert res["eng_attr"]["formatted"] == "12.0%"


def test_typed_parameter_validation_and_dual_substitution():
    bp = {
        "parameters": [
            {"name": "period", "type": "month", "required": True},
            {"name": "population", "type": "string", "default": "All", "allowed": ["All", "Eng", "Sales"]},
            {"name": "limit", "type": "int", "default": 10},
        ]
    }
    coerced = validate_and_coerce_params(bp, {"period": "2026-12", "limit": "25"}, strict=True)
    assert coerced == {"period": "2026-12", "population": "All", "limit": 25}
    with pytest.raises(ValueError, match="month YYYY-MM"):
        validate_and_coerce_params(bp, {"period": "Dec 2026"})
    with pytest.raises(ValueError, match="not in allowed"):
        validate_and_coerce_params(bp, {"period": "2026-12", "population": "Finance"})
    with pytest.raises(ValueError, match="Unknown parameter"):
        validate_and_coerce_params(bp, {"period": "2026-12", "bogus": "x"}, strict=True)
    assert substitute_text("Period ${period} / {{population}}", coerced) == "Period 2026-12 / All"
    with pytest.raises(ValueError, match="Unresolved"):
        substitute_text("Missing ${nope}", coerced, strict=True)


def test_pipeline_pivot_unpivot_grain_unique_range_and_uniform_cli(tmp_path):
    bp = {
        "meta": {"name": "TidyPipe"},
        "parameters": [{"name": "period", "type": "month", "default": "2026-11"}],
        "pipeline": {
            "nodes": [
                {
                    "id": "n1", "kind": "extract", "op": "inline", "name": "wide_raw",
                    "config": {
                        "columns": ["period", "dept", "hc", "rate"],
                        "rows": [["2026-11", "Eng", 100, 0.1], ["2026-12", "Eng", 120, 0.2]],
                    },
                },
                {
                    "id": "n2", "kind": "transform", "op": "unpivot", "name": "tidy_long",
                    "config": {"idVars": ["period", "dept"], "valueVars": ["hc", "rate"], "varName": "metric", "valueName": "value"},
                },
                {
                    "id": "n3", "kind": "quality", "op": "validate", "name": "grain_check",
                    "config": {
                        "onFail": "fail",
                        "rules": [
                            {"columns": ["period", "dept", "metric"], "check": "unique"},
                            {"column": "value", "check": "range", "arg": "0-200"},
                        ],
                    },
                },
                {
                    "id": "n4", "kind": "transform", "op": "filter", "name": "filtered",
                    "config": {"where": "period = '${period}'"},
                },
                {"id": "n5", "kind": "publish", "op": "dataset", "name": "out_ds", "config": {"dataset": "out_ds"}},
            ],
            "edges": [{"from": "n1", "to": "n2"}, {"from": "n2", "to": "n3"}, {"from": "n3", "to": "n4"}, {"from": "n4", "to": "n5"}],
        },
    }
    res = run_pipeline(bp, params={"period": "2026-12"})
    assert len(res.datasets["out_ds"]) == 2
    assert set(res.datasets["out_ds"]["period"]) == {"2026-12"}

    # Verify generated pipeline.py accepts both --params JSON and --param k=v
    script = tmp_path / "pipeline.py"
    script.write_text(generate_pipeline_code(bp), encoding="utf-8")
    p1 = subprocess.run([sys.executable, str(script), "--params", json.dumps({"period": "2026-12"})], capture_output=True, text=True, check=True)
    assert "Published 1 dataset" in p1.stdout
    p2 = subprocess.run([sys.executable, str(script), "--param", "period=2026-11"], capture_output=True, text=True, check=True)
    assert "Published 1 dataset" in p2.stdout


def test_pipeline_fails_on_bad_range_unknown_check_duplicate_grain_and_collision():
    # Duplicate composite grain fails loudly
    bp_dup = {
        "pipeline": {
            "nodes": [
                {"id": "n1", "kind": "extract", "op": "inline", "name": "raw", "config": {"columns": ["period", "dept", "rate"], "rows": [["2026-12", "Eng", 0.5], ["2026-12", "Eng", 0.6]]}},
                {"id": "n2", "kind": "quality", "op": "validate", "name": "v", "config": {"onFail": "fail", "rules": [{"columns": ["period", "dept"], "check": "unique"}]}},
            ],
            "edges": [{"from": "n1", "to": "n2"}],
        }
    }
    with pytest.raises(ValueError, match="grain"):
        run_pipeline(bp_dup)

    # Range "0-1" rejects 1.5 loudly
    bp_rng = {
        "pipeline": {
            "nodes": [
                {"id": "n1", "kind": "extract", "op": "inline", "name": "raw", "config": {"columns": ["rate"], "rows": [[0.5], [1.5]]}},
                {"id": "n2", "kind": "quality", "op": "validate", "name": "v", "config": {"onFail": "fail", "rules": [{"column": "rate", "check": "range", "arg": "0-1"}]}},
            ],
            "edges": [{"from": "n1", "to": "n2"}],
        }
    }
    with pytest.raises(ValueError, match="above 1"):
        run_pipeline(bp_rng)

    # Unknown check fails loudly
    bp_unk = {
        "pipeline": {
            "nodes": [
                {"id": "n1", "kind": "extract", "op": "inline", "name": "raw", "config": {"columns": ["rate"], "rows": [[0.5]]}},
                {"id": "n2", "kind": "quality", "op": "validate", "name": "v", "config": {"onFail": "fail", "rules": [{"column": "rate", "check": "made_up_rule"}]}},
            ],
            "edges": [{"from": "n1", "to": "n2"}],
        }
    }
    with pytest.raises(ValueError, match="unknown validation check"):
        run_pipeline(bp_unk)

    # Colliding normalized relation names fail loudly
    bp_col = {
        "pipeline": {
            "nodes": [
                {"id": "n1", "kind": "extract", "op": "inline", "name": "My Table", "config": {"columns": ["a"], "rows": [[1]]}},
                {"id": "n2", "kind": "extract", "op": "inline", "name": "my_table", "config": {"columns": ["a"], "rows": [[2]]}},
            ],
            "edges": [],
        }
    }
    with pytest.raises(ValueError, match="collision"):
        generate_pipeline_code(bp_col)

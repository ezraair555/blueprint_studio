"""Tests for pipeline codegen, execution, ops, cycle detection, and bindings."""

from __future__ import annotations

from pathlib import Path

import pytest

from blueprint_studio.bind import apply_bindings
from blueprint_studio.model import load_blueprint, normalize_blueprint
from blueprint_studio.pipeline.codegen import PipelineCycleError, generate_pipeline_code
from blueprint_studio.pipeline.runner import preview_datasets, preview_node, run_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def test_example_pipeline_codegen_run_and_bind(tmp_path: Path):
    bp = load_blueprint(EXAMPLE_BP)
    code = generate_pipeline_code(bp)
    assert "def run(" in code
    assert "argparse" in code
    assert "step_employees_raw" in code

    res = run_pipeline(bp, base_dir=tmp_path)
    assert "division_scorecard" in res.datasets
    assert "attrition_trend" in res.datasets

    sc = res.datasets["division_scorecard"]
    assert len(sc) == 5
    assert int(sc["headcount"].sum()) == 20
    assert (tmp_path / "output" / "division_scorecard.csv").exists()

    prev = preview_datasets(res.datasets, preview_rows=3)
    assert prev["division_scorecard"]["rowCount"] == 5
    assert len(prev["division_scorecard"]["rows"]) == 3

    bound = apply_bindings(bp, datasets=res.datasets, param_overrides={"report_month": "2026-12"})
    dash = bound["pages"][0]["nodes"][1]
    kpi_hc = next(c for c in dash["children"] if c["id"] == "d_kpi_hc")
    assert kpi_hc["text"] == "20"
    tbl = next(c for c in dash["children"] if c["id"] == "d_tbl_div")
    assert len(tbl["rows"]) == 5
    chart = next(c for c in dash["children"] if c["id"] == "d_chart_attr")
    assert chart["data"]["categories"] == ["2026-08", "2026-09", "2026-10", "2026-11"]


def test_preview_extract_node_returns_sample_rows(tmp_path: Path):
    bp = load_blueprint(EXAMPLE_BP)
    result = preview_node(bp, "p1", base_dir=tmp_path, preview_rows=3)
    assert result["node"] == {
        "id": "p1",
        "name": "employees_raw",
        "kind": "extract",
        "op": "inline",
    }
    assert result["preview"]["rowCount"] == 20
    assert len(result["preview"]["rows"]) == 3
    assert result["preview"]["columns"][:2] == ["emp_id", "division"]


def test_preview_rejects_unknown_and_load_nodes(tmp_path: Path):
    bp = load_blueprint(EXAMPLE_BP)
    with pytest.raises(ValueError, match="Unknown pipeline node"):
        preview_node(bp, "missing", base_dir=tmp_path)
    with pytest.raises(ValueError, match="side effects"):
        preview_node(bp, "p6", base_dir=tmp_path)


def test_preview_csv_extract_uses_workspace_base_dir(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "kpis.csv").write_text("metric,value\nreserve,774004\ncash,95558\n", encoding="utf-8")
    bp = normalize_blueprint(
        {
            "meta": {"name": "CSV Preview"},
            "pipeline": {
                "nodes": [
                    {
                        "id": "csv1",
                        "kind": "extract",
                        "op": "csv",
                        "name": "kpis_csv",
                        "config": {"path": "data/kpis.csv"},
                    }
                ],
                "edges": [],
            },
        }
    )
    result = preview_node(bp, "csv1", base_dir=tmp_path, preview_rows=1)
    assert result["node"]["name"] == "kpis_csv"
    assert result["preview"]["columns"] == ["metric", "value"]
    assert result["preview"]["rowCount"] == 2
    assert result["preview"]["rows"] == [["reserve", 774004]]


def test_pipeline_cycle_detection():
    bp = normalize_blueprint(
        {
            "meta": {"name": "Cycle"},
            "pipeline": {
                "nodes": [
                    {"id": "a", "kind": "transform", "op": "sql", "name": "a", "config": {"sql": "SELECT 1"}},
                    {"id": "b", "kind": "transform", "op": "sql", "name": "b", "config": {"sql": "SELECT 1"}},
                ],
                "edges": [
                    {"id": "e1", "from": "a", "to": "b"},
                    {"id": "e2", "from": "b", "to": "a"},
                ],
            },
        }
    )
    with pytest.raises(PipelineCycleError):
        generate_pipeline_code(bp)


def test_pipeline_additional_ops_parquet_python_join_dedupe(tmp_path: Path):
    bp = normalize_blueprint(
        {
            "meta": {"name": "Ops Test"},
            "pipeline": {
                "nodes": [
                    {
                        "id": "n1",
                        "kind": "extract",
                        "op": "inline",
                        "name": "left_tbl",
                        "config": {"columns": ["id", "val"], "rows": [[1, 10], [1, 10], [2, 20]]},
                    },
                    {
                        "id": "n2",
                        "kind": "transform",
                        "op": "dedupe",
                        "name": "left_dedup",
                        "config": {"keys": "id"},
                    },
                    {
                        "id": "n3",
                        "kind": "extract",
                        "op": "inline",
                        "name": "right_tbl",
                        "config": {"columns": ["rid", "label"], "rows": [[1, "A"], [2, "B"]]},
                    },
                    {
                        "id": "n4",
                        "kind": "transform",
                        "op": "join",
                        "name": "joined",
                        "config": {"how": "inner", "on": "l.id = r.rid"},
                    },
                    {
                        "id": "n5",
                        "kind": "transform",
                        "op": "python",
                        "name": "doubled",
                        "config": {"code": "def transform(df, params):\n    df['val2'] = df['val'] * 2\n    return df\n"},
                    },
                    {
                        "id": "n6",
                        "kind": "load",
                        "op": "write_parquet",
                        "name": "save_pq",
                        "config": {"path": "out/test.parquet"},
                    },
                    {
                        "id": "n7",
                        "kind": "publish",
                        "op": "dataset",
                        "name": "final_ds",
                        "config": {},
                    },
                ],
                "edges": [
                    {"id": "e1", "from": "n1", "to": "n2"},
                    {"id": "e2", "from": "n2", "to": "n4"},
                    {"id": "e3", "from": "n3", "to": "n4"},
                    {"id": "e4", "from": "n4", "to": "n5"},
                    {"id": "e5", "from": "n5", "to": "n6"},
                    {"id": "e6", "from": "n6", "to": "n7"},
                ],
            },
        }
    )
    res = run_pipeline(bp, base_dir=tmp_path)
    df = res.datasets["final_ds"]
    assert len(df) == 2
    assert sorted(df["val2"].tolist()) == [20, 40]
    assert (tmp_path / "out" / "test.parquet").exists()

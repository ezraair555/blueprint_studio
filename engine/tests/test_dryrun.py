"""Tests for pipeline dryrun (zero-row DuckDB schema & binder validation)."""

from __future__ import annotations

import json
from pathlib import Path

from blueprint_studio import agent
from blueprint_studio.pipeline.runner import dryrun_pipeline


def _make_blueprint(nodes: list[dict], edges: list[dict], params: list[dict] | None = None) -> dict:
    return {
        "schema": "blueprint-studio/2",
        "meta": {"name": "Dryrun Test", "slug": "dryrun-test"},
        "pages": [],
        "params": params or [],
        "pipeline": {
            "engine": "duckdb",
            "nodes": nodes,
            "edges": edges,
        },
    }


def test_dryrun_valid_pipeline_returns_node_and_dataset_columns():
    bp = _make_blueprint(
        nodes=[
            {
                "id": "p1",
                "kind": "extract",
                "op": "inline",
                "name": "employees",
                "config": {"columns": ["emp_id", "dept", "salary"], "rows": [["1", "eng", "100"]]},
            },
            {
                "id": "p2",
                "kind": "transform",
                "op": "filter",
                "name": "eng_only",
                "config": {"where": "dept = '${target_dept}'"},
            },
            {
                "id": "p3",
                "kind": "transform",
                "op": "select",
                "name": "summary",
                "config": {"columns": "emp_id, salary"},
            },
            {
                "id": "p4",
                "kind": "publish",
                "op": "dataset",
                "name": "headcount",
            },
        ],
        edges=[
            {"id": "e1", "from": "p1", "to": "p2"},
            {"id": "e2", "from": "p2", "to": "p3"},
            {"id": "e3", "from": "p3", "to": "p4"},
        ],
        params=[{"name": "target_dept", "type": "string", "default": "eng"}],
    )

    res = dryrun_pipeline(bp)
    assert res["ok"] is True
    assert res["action"] == "dryrun"
    assert res["nodeCount"] == 4
    assert [n["id"] for n in res["nodes"]] == ["p1", "p2", "p3", "p4"]
    assert res["nodes"][0]["columns"] == ["emp_id", "dept", "salary"]
    assert res["nodes"][2]["columns"] == ["emp_id", "salary"]
    assert res["datasets"] == {"headcount": ["emp_id", "salary"]}


def test_dryrun_stops_at_first_binder_error_with_candidate_columns():
    bp = _make_blueprint(
        nodes=[
            {
                "id": "p1",
                "kind": "extract",
                "op": "inline",
                "name": "raw",
                "config": {"columns": ["id", "dept", "salary"], "rows": [["1", "eng", "100"]]},
            },
            {
                "id": "p2",
                "kind": "transform",
                "op": "select",
                "name": "bad_select",
                "config": {"columns": "id, missing_col"},
            },
            {
                "id": "p3",
                "kind": "publish",
                "op": "dataset",
                "name": "out",
            },
        ],
        edges=[
            {"id": "e1", "from": "p1", "to": "p2"},
            {"id": "e2", "from": "p2", "to": "p3"},
        ],
    )

    res = dryrun_pipeline(bp)
    assert res["ok"] is False
    assert res["action"] == "dryrun"
    assert res["nodeId"] == "p2"
    assert "missing_col" in res["error"]
    assert res["candidateColumns"] == ["id", "dept", "salary"]
    assert [n["id"] for n in res["nodes"]] == ["p1"]


def test_dryrun_join_error_collects_candidate_columns_from_both_inputs():
    bp = _make_blueprint(
        nodes=[
            {
                "id": "p1",
                "kind": "extract",
                "op": "inline",
                "name": "left_tbl",
                "config": {"columns": ["id", "name"], "rows": [["1", "Alice"]]},
            },
            {
                "id": "p2",
                "kind": "extract",
                "op": "inline",
                "name": "right_tbl",
                "config": {"columns": ["id", "role"], "rows": [["1", "Eng"]]},
            },
            {
                "id": "p3",
                "kind": "transform",
                "op": "join",
                "name": "joined",
                "config": {"how": "inner", "on": "l.id = r.bad_key"},
            },
        ],
        edges=[
            {"id": "e1", "from": "p1", "to": "p3"},
            {"id": "e2", "from": "p2", "to": "p3"},
        ],
    )

    res = dryrun_pipeline(bp)
    assert res["ok"] is False
    assert res["nodeId"] == "p3"
    assert "bad_key" in res["error"]
    assert res["candidateColumns"] == ["id", "name", "role"]


def test_dryrun_skips_load_side_effects(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "src.csv").write_text("col_a,col_b\n1,2\n", encoding="utf-8")

    out_csv = tmp_path / "output" / "should_not_exist.csv"
    bp = _make_blueprint(
        nodes=[
            {
                "id": "p1",
                "kind": "extract",
                "op": "csv",
                "name": "src",
                "config": {"path": "data/src.csv", "delimiter": ",", "header": True},
            },
            {
                "id": "p2",
                "kind": "load",
                "op": "write_csv",
                "name": "sink",
                "config": {"path": "output/should_not_exist.csv"},
            },
        ],
        edges=[{"id": "e1", "from": "p1", "to": "p2"}],
    )

    res = dryrun_pipeline(bp, base_dir=tmp_path)
    assert res["ok"] is True
    assert res["nodes"][0]["columns"] == ["col_a", "col_b"]
    assert not out_csv.exists()


def test_dryrun_empty_pipeline():
    bp = _make_blueprint(nodes=[], edges=[])
    res = dryrun_pipeline(bp)
    assert res == {
        "ok": True,
        "action": "dryrun",
        "nodes": [],
        "datasets": {},
        "nodeCount": 0,
    }


def test_agent_dryrun_cli_and_run_dispatch(tmp_path: Path, capsys):
    bp = _make_blueprint(
        nodes=[
            {
                "id": "p1",
                "kind": "extract",
                "op": "inline",
                "name": "raw",
                "config": {"columns": ["a", "b"], "rows": [["1", "2"]]},
            },
            {
                "id": "p2",
                "kind": "transform",
                "op": "sql",
                "name": "bad",
                "config": {"sql": "SELECT nonexistent FROM {{input}}"},
            },
        ],
        edges=[{"id": "e1", "from": "p1", "to": "p2"}],
    )
    bp_path = tmp_path / "test.blueprint.json"
    bp_path.write_text(json.dumps(bp), encoding="utf-8")

    # Python API dispatch
    api_res = agent.run("dryrun", blueprint=bp_path)
    assert api_res["ok"] is False
    assert api_res["nodeId"] == "p2"
    assert api_res["candidateColumns"] == ["a", "b"]

    # CLI dispatch
    rc = agent.main(["dryrun", str(bp_path), "--pretty"])
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["nodeId"] == "p2"
    assert payload["candidateColumns"] == ["a", "b"]
    assert "nonexistent" in payload["error"]

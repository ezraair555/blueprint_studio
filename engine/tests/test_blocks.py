"""Tests for saved pipeline blocks: save, list, insert, dedupe, assets."""

from __future__ import annotations

from pathlib import Path

from blueprint_studio.blocks import insert_block, list_blocks, load_block, save_block


def _blueprint(with_params: bool = True) -> dict:
    return {
        "schema": "blueprint-studio/2",
        "meta": {"name": "Test", "slug": "test"},
        "pages": [],
        "params": [{"name": "period", "type": "string", "default": "2026-11"}] if with_params else [],
        "pipeline": {
            "engine": "duckdb",
            "nodes": [
                {"id": "p1", "kind": "extract", "op": "inline", "name": "raw",
                 "config": {"columns": ["a"], "rows": [["1"]]}},
                {"id": "p2", "kind": "transform", "op": "filter", "name": "kept",
                 "config": {"where": "a > 0 and '${period}' <> ''"}},
                {"id": "p3", "kind": "publish", "op": "dataset", "name": "headcount"},
            ],
            "edges": [{"id": "e1", "from": "p1", "to": "p2"}, {"id": "e2", "from": "p2", "to": "p3"}],
        },
    }


def test_save_block_writes_contract(tmp_path: Path):
    res = save_block(_blueprint(), ["p1", "p2", "p3"], "headcount", tmp_path, name="Headcount")
    assert res["ok"] is True
    assert res["nodes"] == 3 and res["edges"] == 2
    doc = load_block(tmp_path, "headcount")
    assert doc["schema"] == "blueprint-studio/block/1"
    assert [n["id"] for n in doc["nodes"]] == ["b1", "b2", "b3"]
    assert doc["outputs"] == [{"name": "headcount", "columns": ["a"]}]
    assert doc["params"][0]["name"] == "period"


def test_save_block_requires_publish(tmp_path: Path):
    res = save_block(_blueprint(), ["p1", "p2"], "nope", tmp_path)
    assert res["ok"] is False
    assert res["error"]["code"] == "no_output"


def test_insert_block_remaps_ids_and_wires_after(tmp_path: Path):
    save_block(_blueprint(), ["p1", "p2", "p3"], "headcount", tmp_path)
    target = {
        "schema": "blueprint-studio/2",
        "meta": {"name": "T2", "slug": "t2"},
        "pages": [],
        "params": [],
        "pipeline": {"engine": "duckdb",
                     "nodes": [{"id": "p7", "kind": "extract", "op": "inline", "name": "other",
                                "config": {"columns": ["x"], "rows": [["1"]]}}],
                     "edges": []},
    }
    res = insert_block(target, "headcount", tmp_path, after="p7")
    assert res["ok"] is True
    ids = [n["id"] for n in res["blueprint"]["pipeline"]["nodes"]]
    assert ids == ["p7", "p8", "p9", "p10"]
    edges = {(e["from"], e["to"]) for e in res["blueprint"]["pipeline"]["edges"]}
    assert ("p8", "p9") in edges and ("p9", "p10") in edges
    assert ("p7", "p8") in edges
    assert res["paramsAdded"] == ["period"]


def test_insert_is_idempotent_by_output(tmp_path: Path):
    save_block(_blueprint(), ["p1", "p2", "p3"], "headcount", tmp_path)
    first = insert_block(_blueprint(), "headcount", tmp_path)
    assert first["ok"] is True
    second = insert_block(first["blueprint"], "headcount", tmp_path)
    assert second["ok"] is True
    assert second["inserted"] is None
    assert second["reason"] == "already_present"
    assert len(second["blueprint"]["pipeline"]["nodes"]) == 3


def test_insert_rejects_name_collision(tmp_path: Path):
    save_block(_blueprint(), ["p1", "p2", "p3"], "headcount", tmp_path)
    target = {
        "schema": "blueprint-studio/2",
        "meta": {"name": "Collide", "slug": "collide"},
        "pages": [],
        "pipeline": {
            "engine": "duckdb",
            "nodes": [
                {"id": "p4", "kind": "transform", "op": "filter", "name": "raw", "config": {"where": "a > 0"}}
            ],
            "edges": [],
        },
    }
    res = insert_block(target, "headcount", tmp_path)
    assert res["ok"] is False
    assert res["error"]["code"] == "name_collision"
    assert "raw" in res["names"]


def test_insert_copies_assets_and_rewrites_path(tmp_path: Path):
    projects = tmp_path / "projects"
    (projects / "data").mkdir(parents=True)
    (projects / "data" / "hr.csv").write_text("a\n1\n", encoding="utf-8")
    bp = _blueprint()
    bp["pipeline"]["nodes"][0]["config"] = {"path": "data/hr.csv", "delimiter": ","}
    bp["pipeline"]["nodes"][0]["op"] = "csv"
    saved = save_block(bp, ["p1", "p2", "p3"], "hr_block", tmp_path, base_dir=projects)
    assert saved["assets"] == ["hr.csv"]
    block = load_block(tmp_path, "hr_block")
    assert block["nodes"][0]["config"]["path"] == "data/hr.csv"

    target = {"schema": "blueprint-studio/2", "meta": {"name": "T", "slug": "t"}, "pages": [],
              "pipeline": {"engine": "duckdb", "nodes": [], "edges": []}}
    res = insert_block(target, "hr_block", tmp_path, base_dir=projects)
    assert res["ok"] is True
    path = res["blueprint"]["pipeline"]["nodes"][0]["config"]["path"]
    assert path == "data/hr_block/hr.csv"
    assert (projects / path).is_file()


def test_list_blocks_reports_outputs(tmp_path: Path):
    save_block(_blueprint(), ["p1", "p2", "p3"], "headcount", tmp_path, name="Headcount")
    listed = list_blocks(tmp_path)
    assert listed["count"] == 1
    item = listed["blocks"][0]
    assert item["name"] == "Headcount"
    assert item["outputs"] == ["headcount"]
    assert item["nodeCount"] == 3


def test_save_block_dedupes_node_ids_and_skips_empty_data_dir(tmp_path: Path):
    res = save_block(_blueprint(), ["p1", "p1", "p2", "p3"], "headcount", tmp_path)
    assert res["ok"] is True
    assert res["nodes"] == 3
    assert not (tmp_path / "blocks" / "headcount" / "data").exists()


def test_insert_block_warns_on_unknown_after_node(tmp_path: Path):
    save_block(_blueprint(), ["p1", "p2", "p3"], "headcount", tmp_path)
    target = {
        "schema": "blueprint-studio/2",
        "meta": {"name": "T", "slug": "t"},
        "pages": [],
        "pipeline": {"engine": "duckdb", "nodes": [], "edges": []},
    }
    res = insert_block(target, "headcount", tmp_path, after="missing_node")
    assert res["ok"] is True
    assert {"code": "unknown_after_node", "after": "missing_node"} in res["warnings"]


def test_save_block_rejects_asset_path_traversal(tmp_path: Path):
    projects = tmp_path / "projects"
    projects.mkdir()
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n", encoding="utf-8")
    bp = _blueprint()
    bp["pipeline"]["nodes"][0]["op"] = "csv"
    bp["pipeline"]["nodes"][0]["config"] = {"path": "data/../../secret.csv"}

    res = save_block(bp, ["p1", "p2", "p3"], "traversal", tmp_path, base_dir=projects)
    assert res["ok"] is True
    assert res["assets"] == []
    assert {"code": "invalid_asset_path", "path": "data/../../secret.csv", "node": "b1"} in res["warnings"]


def test_insert_block_handles_null_pipeline_and_params(tmp_path: Path):
    save_block(_blueprint(), ["p1", "p2", "p3"], "headcount", tmp_path)
    target = {
        "schema": "blueprint-studio/2",
        "meta": {"name": "Nulls", "slug": "nulls"},
        "pages": [],
        "params": None,
        "pipeline": None,
    }
    res = insert_block(target, "headcount", tmp_path)
    assert res["ok"] is True
    assert len(res["blueprint"]["pipeline"]["nodes"]) == 3
    assert res["paramsAdded"] == ["period"]


def test_list_and_load_block_ignore_non_object_json(tmp_path: Path):
    bad_dir = tmp_path / "blocks" / "bad"
    bad_dir.mkdir(parents=True)
    (bad_dir / "block.json").write_text("[]", encoding="utf-8")

    listed = list_blocks(tmp_path)
    assert listed["count"] == 0

    try:
        load_block(tmp_path, "bad")
        assert False, "Expected ValueError for non-object block.json"
    except ValueError as exc:
        assert "expected JSON object" in str(exc)

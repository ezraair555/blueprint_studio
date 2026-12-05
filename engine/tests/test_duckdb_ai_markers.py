"""DuckDB Data Flow nodes and AI text-box markers in generated Markdown."""

from __future__ import annotations

from pathlib import Path

import duckdb

from blueprint_studio.model import normalize_blueprint
from blueprint_studio.pipeline.codegen import generate_pipeline_code
from blueprint_studio.pipeline.runner import run_pipeline
from blueprint_studio.render.markdown import render_markdown
from blueprint_studio.workflow import prepare_workflow


def _duckdb_blueprint(db_rel: str, out_rel: str, *, query: str = "", table: str = "sales") -> dict:
    return {
        "meta": {"name": "DuckDB Flow", "slug": "duckdb_flow"},
        "pages": [],
        "pipeline": {
            "nodes": [
                {
                    "id": "e1",
                    "kind": "extract",
                    "op": "duckdb",
                    "name": "sales",
                    "config": {"database": db_rel, "query": query, "table": table},
                },
                {
                    "id": "w1",
                    "kind": "load",
                    "op": "write_duckdb",
                    "name": "saved",
                    "config": {"database": out_rel, "table": "sales_copy", "mode": "replace"},
                },
                {"id": "p1", "kind": "publish", "op": "dataset", "name": "sales", "config": {}},
            ],
            "edges": [{"from": "e1", "to": "w1"}, {"from": "e1", "to": "p1"}],
        },
    }


def test_duckdb_extract_and_write_round_trip(tmp_path: Path):
    db_path = tmp_path / "data" / "warehouse.duckdb"
    db_path.parent.mkdir()
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE sales(month VARCHAR, revenue INTEGER)")
    con.execute("INSERT INTO sales VALUES ('Jan', 100), ('Feb', 150)")
    con.close()

    bp = _duckdb_blueprint("data/warehouse.duckdb", "out/out.duckdb")
    res = run_pipeline(bp, base_dir=tmp_path)
    assert len(res.datasets["sales"]) == 2

    out = duckdb.connect(str(tmp_path / "out" / "out.duckdb"))
    try:
        assert out.execute("SELECT COUNT(*) FROM sales_copy").fetchone()[0] == 2
    finally:
        out.close()

    code = generate_pipeline_code(bp)
    compile(code, "<pipeline.py>", "exec")
    assert "read_only=True" in code
    assert "_sql_ident(table)" in code


def test_duckdb_extract_rejects_outside_paths(tmp_path: Path):
    bp = _duckdb_blueprint("../outside.duckdb", "out/out.duckdb")
    try:
        run_pipeline(bp, base_dir=tmp_path)
    except ValueError as exc:
        assert "escapes base directory" in str(exc)
    else:
        raise AssertionError("Expected path containment failure")


def test_markdown_marks_ai_text_boxes_and_directions():
    bp = normalize_blueprint(
        {
            "meta": {"name": "AI Markers", "slug": "ai_markers"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Summary",
                            "role": "page",
                            "preset": "letter",
                            "children": [
                                {
                                    "id": "txt_ai",
                                    "type": "text",
                                    "name": "Executive answer",
                                    "x": 48,
                                    "y": 48,
                                    "w": 600,
                                    "h": 100,
                                    "text": "Static fallback",
                                    "aiText": {
                                        "enabled": True,
                                        "prompt": "Write the monthly answer",
                                        "context": "Use kpis and monthly datasets",
                                        "target": "Two sentences",
                                        "criteria": "Cite revenue; no invented numbers",
                                    },
                                },
                                {
                                    "id": "txt_static",
                                    "type": "text",
                                    "name": "Static note",
                                    "x": 48,
                                    "y": 180,
                                    "w": 600,
                                    "h": 40,
                                    "text": "Do not change this",
                                },
                            ],
                        }
                    ],
                }
            ],
            "pipeline": {"nodes": [], "edges": []},
        }
    )
    md = render_markdown(bp)
    assert "AI Text Box Instructions" in md
    assert "txt_ai" in md
    assert "txt_static" in md
    assert "YES" in md
    assert "Write the monthly answer" in md
    assert "Use kpis and monthly datasets" in md
    assert "Cite revenue; no invented numbers" in md
    assert "Static text; no AI generation" in md


def test_prepare_workflow_markdown_contains_ai_markers(tmp_path: Path):
    bp = normalize_blueprint(
        {
            "meta": {"name": "AI Markers", "slug": "ai_markers"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "preset": "letter",
                            "role": "page",
                            "children": [
                                {
                                    "id": "txt_ai",
                                    "type": "text",
                                    "name": "AI box",
                                    "x": 48,
                                    "y": 48,
                                    "w": 500,
                                    "h": 100,
                                    "text": "Fallback",
                                    "aiText": {"enabled": True, "prompt": "Write the answer"},
                                }
                            ],
                        }
                    ],
                }
            ],
            "pipeline": {"nodes": [], "edges": []},
        }
    )
    res = prepare_workflow(bp, tmp_path / "wf")
    assert res["ok"] is True
    for name in ("BLUEPRINT.md", "spec.md"):
        text = (tmp_path / "wf" / name).read_text(encoding="utf-8")
        assert "AI Text Box Instructions" in text
        assert "txt_ai" in text
        assert "Write the answer" in text
        assert "YES" in text


def test_duckdb_is_a_data_flow_node():
    root = Path(__file__).resolve().parents[2]
    js = (root / "studio" / "js" / "flow.js").read_text(encoding="utf-8")
    assert "op: 'duckdb'" in js
    assert "DuckDB query" in js
    assert "data-ck=\"database\"" in js

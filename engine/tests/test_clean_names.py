"""Tests for extract card clean_names (snake_case column names)."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from blueprint_studio.model import normalize_blueprint
from blueprint_studio.pipeline.codegen import generate_pipeline_code
from blueprint_studio.pipeline.runner import dryrun_pipeline, preview_node, run_pipeline


def _bp_with_pipeline(nodes: list[dict], edges: list[dict]) -> dict:
    return normalize_blueprint(
        {
            "meta": {"name": "Clean Names Test", "slug": "clean_names_test"},
            "pipeline": {"engine": "duckdb", "nodes": nodes, "edges": edges},
        }
    )


def test_clean_names_across_extract_types(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # 1. CSV
    (data_dir / "people.csv").write_text(
        "First Name,Total Pay ($),First Name,2026 Year\nAlice,100,A,2026\n",
        encoding="utf-8",
    )
    # 2. Excel
    pd.DataFrame({"Dept Name": ["Ops"], "Headcount Total": [42]}).to_excel(
        data_dir / "headcount.xlsx", sheet_name="Headcount", index=False
    )
    # 3. JSON
    (data_dir / "items.json").write_text(
        json.dumps([{"ItemCode": "X1", "Unit Price!": 9.5}]),
        encoding="utf-8",
    )
    # 4. Parquet (via DuckDB since pyarrow is optional)
    pq_con = duckdb.connect()
    pq_con.execute(
        f"COPY (SELECT '2026-Q4' AS \"FiscalPeriod\", 0.45 AS \"Gross Margin %\") TO '{(data_dir / 'margins.parquet').as_posix()}' (FORMAT PARQUET)"
    )
    pq_con.close()
    # 5. DuckDB
    con = duckdb.connect(str(data_dir / "warehouse.duckdb"))
    con.execute('CREATE TABLE "Raw Metrics" ("Metric ID" INT, "NetValue" DOUBLE)')
    con.execute('INSERT INTO "Raw Metrics" VALUES (1, 12.5)')
    con.close()

    nodes = [
        {
            "id": "e_csv",
            "kind": "extract",
            "op": "csv",
            "name": "csv_src",
            "config": {"path": "data/people.csv", "clean_names": True},
        },
        {"id": "p_csv", "kind": "publish", "op": "dataset", "name": "csv_ds", "config": {}},
        {
            "id": "e_xlsx",
            "kind": "extract",
            "op": "excel",
            "name": "xlsx_src",
            "config": {"path": "data/headcount.xlsx", "sheet": "Headcount", "clean_names": True},
        },
        {"id": "p_xlsx", "kind": "publish", "op": "dataset", "name": "xlsx_ds", "config": {}},
        {
            "id": "e_json",
            "kind": "extract",
            "op": "json",
            "name": "json_src",
            "config": {"path": "data/items.json", "clean_names": True},
        },
        {"id": "p_json", "kind": "publish", "op": "dataset", "name": "json_ds", "config": {}},
        {
            "id": "e_pq",
            "kind": "extract",
            "op": "parquet",
            "name": "pq_src",
            "config": {"path": "data/margins.parquet", "clean_names": True},
        },
        {"id": "p_pq", "kind": "publish", "op": "dataset", "name": "pq_ds", "config": {}},
        {
            "id": "e_db",
            "kind": "extract",
            "op": "duckdb",
            "name": "db_src",
            "config": {"database": "data/warehouse.duckdb", "table": "Raw Metrics", "clean_names": True},
        },
        {"id": "p_db", "kind": "publish", "op": "dataset", "name": "db_ds", "config": {}},
        {
            "id": "e_in",
            "kind": "extract",
            "op": "inline",
            "name": "in_src",
            "config": {
                "columns": ["Region Name", "Region Name", ""],
                "rows": [["Northeast", "NE", 7]],
                "clean_names": True,
            },
        },
        {"id": "p_in", "kind": "publish", "op": "dataset", "name": "in_ds", "config": {}},
    ]
    edges = [
        {"id": "ed1", "from": "e_csv", "to": "p_csv"},
        {"id": "ed2", "from": "e_xlsx", "to": "p_xlsx"},
        {"id": "ed3", "from": "e_json", "to": "p_json"},
        {"id": "ed4", "from": "e_pq", "to": "p_pq"},
        {"id": "ed5", "from": "e_db", "to": "p_db"},
        {"id": "ed6", "from": "e_in", "to": "p_in"},
    ]
    bp = _bp_with_pipeline(nodes, edges)

    code = generate_pipeline_code(bp)
    assert "_apply_clean_names" in code

    res = run_pipeline(bp, base_dir=tmp_path)
    assert list(res.datasets["csv_ds"].columns) == [
        "first_name",
        "total_pay",
        "first_name_1",
        "col_2026_year",
    ]
    assert list(res.datasets["xlsx_ds"].columns) == ["dept_name", "headcount_total"]
    assert list(res.datasets["json_ds"].columns) == ["item_code", "unit_price"]
    assert list(res.datasets["pq_ds"].columns) == ["fiscal_period", "gross_margin"]
    assert list(res.datasets["db_ds"].columns) == ["metric_id", "net_value"]
    assert list(res.datasets["in_ds"].columns) == ["region_name", "region_name_2", "col"]

    dry = dryrun_pipeline(bp, base_dir=tmp_path)
    assert dry["datasets"]["csv_ds"] == ["first_name", "total_pay", "first_name_1", "col_2026_year"]
    assert dry["datasets"]["xlsx_ds"] == ["dept_name", "headcount_total"]
    assert dry["datasets"]["in_ds"] == ["region_name", "region_name_2", "col"]

    prev = preview_node(bp, "e_csv", base_dir=tmp_path)
    assert prev["preview"]["columns"] == ["first_name", "total_pay", "first_name_1", "col_2026_year"]


def test_clean_names_disabled_preserves_original_columns(tmp_path: Path) -> None:
    bp = _bp_with_pipeline(
        [
            {
                "id": "e_in",
                "kind": "extract",
                "op": "inline",
                "name": "in_src",
                "config": {"columns": ["First Name", "Total Pay"], "rows": [["Bob", 50]]},
            },
            {"id": "p_in", "kind": "publish", "op": "dataset", "name": "in_ds", "config": {}},
        ],
        [{"id": "ed1", "from": "e_in", "to": "p_in"}],
    )
    res = run_pipeline(bp, base_dir=tmp_path)
    assert list(res.datasets["in_ds"].columns) == ["First Name", "Total Pay"]

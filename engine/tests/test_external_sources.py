"""Acceptance tests for Phase 3: external script registration, provenance, and blocks output columns."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from blueprint_studio import airflow as af
from blueprint_studio.blocks import save_block
from blueprint_studio.external_sources import run_all_external_sources
from blueprint_studio.pipeline.runner import run_pipeline


def test_external_python_and_sql_sources_with_provenance_and_grain_check(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    py_script = scripts / "make_tidy.py"
    py_script.write_text(
        "import argparse, json, pathlib\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--params', default='{}')\n"
        "p.add_argument('--param', action='append', default=[])\n"
        "a = p.parse_args()\n"
        "params = json.loads(a.params)\n"
        "period = params.get('period', '2026-12')\n"
        "out = pathlib.Path('data/tidy.csv')\n"
        "out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_text(f'period,dept,metric,value\\n{period},Eng,hc,120\\n{period},Sales,hc,80\\n')\n",
        encoding="utf-8",
    )
    sql_script = scripts / "summary.sql"
    sql_script.write_text("SELECT '${period}' AS period, 200 AS total_hc", encoding="utf-8")

    bp = {
        "meta": {"name": "ExtTest", "slug": "ext-test"},
        "parameters": [{"name": "period", "type": "month", "default": "2026-12"}],
        "external_sources": [
            {
                "id": "py_tidy",
                "type": "python",
                "path": "scripts/make_tidy.py",
                "outputs": [{
                    "name": "workforce_tidy",
                    "path": "data/tidy.csv",
                    "format": "csv",
                    "grain": ["period", "dept", "metric"],
                    "required_columns": ["period", "dept", "metric", "value"],
                }],
            },
            {
                "id": "sql_sum",
                "type": "sql",
                "path": "scripts/summary.sql",
                "outputs": [{"name": "summary_ds", "required_columns": ["period", "total_hc"]}],
            },
        ],
        "pipeline": {"nodes": [], "edges": []},
    }

    res = run_all_external_sources(bp, base_dir=tmp_path, params={"period": "2026-11"})
    assert res["ok"] is True
    assert set(res["datasets"].keys()) == {"workforce_tidy", "summary_ds"}
    assert list(res["datasets"]["workforce_tidy"]["period"]) == ["2026-11", "2026-11"]
    prov = res["provenance"]["workforce_tidy"]
    assert prov["row_count"] == 2 and prov["script_sha256"] and prov["grain"] == ["period", "dept", "metric"]

    # Also accessible through run_pipeline()
    pres = run_pipeline(bp, params={"period": "2026-12"}, base_dir=tmp_path)
    assert "workforce_tidy" in pres.datasets
    assert list(pres.datasets["workforce_tidy"]["period"]) == ["2026-12", "2026-12"]

    # Duplicate grain fails loudly
    py_dup = scripts / "dup.py"
    py_dup.write_text(
        "import pathlib\n"
        "out = pathlib.Path('data/dup.csv')\n"
        "out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_text('period,dept,value\\n2026-12,Eng,1\\n2026-12,Eng,2\\n')\n",
        encoding="utf-8",
    )
    bp_dup = {"external_sources": [{"id": "d", "type": "python", "path": "scripts/dup.py", "outputs": [{"name": "d", "path": "data/dup.csv", "grain": ["period", "dept"]}]}]}
    with pytest.raises(ValueError, match="grain uniqueness"):
        run_all_external_sources(bp_dup, base_dir=tmp_path)


def test_airflow_bundle_packages_and_runs_external_script(tmp_path):
    ws = tmp_path / "ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "gen_data.py").write_text(
        "import argparse, json, pathlib\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--params', default='{}')\n"
        "p.add_argument('--param', action='append', default=[])\n"
        "a = p.parse_args()\n"
        "params = json.loads(a.params)\n"
        "out = pathlib.Path('data/ext_out.csv')\n"
        "out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_text(f'period,value\\n{params.get(\"report_period\", \"2026-12\")},42\\n')\n",
        encoding="utf-8",
    )
    bp = {
        "meta": {"name": "Ext Airflow", "slug": "ext-airflow"},
        "params": [{"name": "report_period", "type": "month", "default": "2026-12"}],
        "external_sources": [{
            "id": "gen_data",
            "type": "python",
            "path": "scripts/gen_data.py",
            "outputs": [{"name": "ext_metrics", "path": "data/ext_out.csv", "format": "csv", "grain": ["period"]}],
        }],
        "pages": [{"id": "p1", "name": "Slide 1", "nodes": [{"id": "n1", "type": "kpi", "name": "KPI", "text": "0", "bind": {"source": "ext_metrics", "measure": "value", "aggregate": "sum"}}]}],
        "outputs": {"markdown": {"enabled": True}, "html": {"enabled": True}, "pdf": {"enabled": False}, "pptx": {"enabled": False}, "docx": {"enabled": False}, "xlsx": {"enabled": False}},
    }
    bundle = af.build_airflow_bundle(ws, bp, config_patch={"formats": ["markdown"]})
    assert bundle["ok"] is True
    zip_path = Path(bundle["zip_path"])
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert any(n.endswith("scripts/gen_data.py") for n in names)
        assert any(n.endswith("DATA_RULES.md") for n in names)


def test_save_block_infers_output_columns(tmp_path):
    bp = {
        "meta": {"slug": "blk-test"},
        "pipeline": {
            "nodes": [
                {"id": "n1", "kind": "extract", "op": "inline", "name": "raw", "config": {"columns": ["period", "dept", "value"], "rows": [["2026-12", "Eng", 10]]}},
                {"id": "n2", "kind": "publish", "op": "dataset", "name": "out_ds", "config": {}},
            ],
            "edges": [{"from": "n1", "to": "n2"}],
        },
    }
    res = save_block(bp, ["n1", "n2"], "tidy_blk", tmp_path)
    assert res["ok"] is True
    blk_doc = json.loads((tmp_path / "blocks" / "tidy_blk" / "block.json").read_text(encoding="utf-8"))
    assert blk_doc["outputs"][0]["columns"] == ["period", "dept", "value"]

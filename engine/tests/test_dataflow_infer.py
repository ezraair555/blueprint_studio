"""Tests for inferring Data Flow pipelines and bindings from slide charts, tables, KPIs, and numbers."""

from __future__ import annotations

import json
from pathlib import Path

from blueprint_studio import agent
from blueprint_studio.bind import apply_bindings
from blueprint_studio.cli import main as cli_main
from blueprint_studio.dataflow_infer import infer_dataflow
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.pipeline.runner import run_pipeline


def _slide_blueprint() -> dict:
    return normalize_blueprint(
        {
            "meta": {"name": "Slide Inference Deck", "slug": "slide_inference_deck"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Executive Deck",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "preset": "slide-16x9",
                            "children": [
                                {
                                    "id": "n_chart",
                                    "type": "chart",
                                    "name": "Revenue Trend",
                                    "x": 40,
                                    "y": 140,
                                    "w": 520,
                                    "h": 280,
                                    "text": "Quarterly Revenue",
                                    "chartType": "column",
                                    "data": {
                                        "categories": ["Q1", "Q2", "Q3"],
                                        "series": [{"name": "Revenue", "values": [100, 120, 150]}],
                                    },
                                },
                                {
                                    "id": "n_table",
                                    "type": "table",
                                    "name": "Benefit Breakdown",
                                    "x": 600,
                                    "y": 140,
                                    "w": 420,
                                    "h": 220,
                                    "text": "Spending Impact",
                                    "columns": ["Segment", "Spending"],
                                    "rows": [["Inside Stadium", "$82"], ["Outside Stadium", "$87"]],
                                },
                                {
                                    "id": "n_kpi_total",
                                    "type": "kpi",
                                    "name": "Total Fan Spending",
                                    "x": 40,
                                    "y": 40,
                                    "w": 240,
                                    "h": 80,
                                    "text": "$169",
                                    "sub": "Total Spending",
                                },
                                {
                                    "id": "n_kpi_standalone",
                                    "type": "kpi",
                                    "name": "Retention KPI",
                                    "x": 300,
                                    "y": 40,
                                    "w": 240,
                                    "h": 80,
                                    "text": "94.2%",
                                    "sub": "Retention Rate",
                                },
                                {
                                    "id": "n_prose",
                                    "type": "text",
                                    "name": "Summary Prose",
                                    "x": 40,
                                    "y": 450,
                                    "w": 900,
                                    "h": 60,
                                    "text": "Total revenue reached $370 while inside spending was $82.",
                                },
                            ],
                        }
                    ],
                }
            ],
        }
    )


def test_infer_dataflow_builds_nodes_links_kpis_and_metrics() -> None:
    bp = _slide_blueprint()
    updated, report = infer_dataflow(bp)

    assert report["ok"] is True
    assert len(report["boundCharts"]) == 1
    assert len(report["boundTables"]) == 1
    assert len(report["boundKpis"]) == 2
    assert len(report["publishedDatasets"]) == 3

    children = {n["id"]: n for n in updated["pages"][0]["nodes"][0]["children"]}
    assert children["n_chart"]["bind"]["dataset"] == report["boundCharts"][0]["dataset"]
    assert children["n_table"]["bind"]["dataset"] == report["boundTables"][0]["dataset"]

    # $169 KPI links via sum(spending) directly to the Benefit Breakdown table dataset!
    assert children["n_kpi_total"]["bind"]["dataset"] == report["boundTables"][0]["dataset"]
    assert children["n_kpi_total"]["bind"]["agg"] == "sum"
    assert children["n_kpi_total"]["bind"]["column"] == "spending"

    # Standalone 94.2% KPI gets its own KPI dataset and format
    assert children["n_kpi_standalone"]["bind"]["format"] == "{:.1%}"

    # Numbers inside prose ($370 = sum of chart revenue, $82 = inside spending) link as certified metrics
    linked_tokens = {item["token"] for item in report["linkedTextNumbers"]}
    assert "$370" in linked_tokens
    assert "$82" in linked_tokens
    assert len(updated["metrics"]) >= 2

    # Pipeline execution + apply_bindings reproduces exact slide numbers!
    res = run_pipeline(updated)
    bound = apply_bindings(updated, datasets=res.datasets)
    bound_children = {n["id"]: n for n in bound["pages"][0]["nodes"][0]["children"]}
    assert bound_children["n_kpi_total"]["text"] == "$169"
    assert bound_children["n_kpi_standalone"]["text"] == "94.2%"
    assert bound_children["n_chart"]["data"]["series"][0]["values"] == [100, 120, 150]
    assert bound_children["n_table"]["rows"] == [["Inside Stadium", 82], ["Outside Stadium", 87]]


def test_infer_dataflow_matches_data_folder_csv_when_present(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "quarterly_revenue.csv").write_text(
        "category,revenue\nQ1,100\nQ2,120\nQ3,150\n",
        encoding="utf-8",
    )
    bp = _slide_blueprint()
    updated, _report = infer_dataflow(bp, base_dir=tmp_path)
    extracts = [n for n in updated["pipeline"]["nodes"] if n["kind"] == "extract"]
    assert any(n["op"] == "csv" and n["config"]["path"] == "data/quarterly_revenue.csv" for n in extracts)


def test_agent_and_cli_infer_dataflow_roundtrip(tmp_path: Path) -> None:
    bp_path = tmp_path / "deck.blueprint.json"
    out_path = tmp_path / "deck_linked.blueprint.json"
    bp_path.write_text(json.dumps(_slide_blueprint(), indent=2), encoding="utf-8")

    res = agent.run("infer_dataflow", blueprint=str(bp_path), out=str(out_path))
    assert res["ok"] is True
    assert out_path.is_file()
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert len(saved["pipeline"]["nodes"]) >= 4

    cli_out = tmp_path / "deck_cli.blueprint.json"
    rc = cli_main(["infer-dataflow", str(bp_path), "--out", str(cli_out)])
    assert rc == 0
    assert cli_out.is_file()

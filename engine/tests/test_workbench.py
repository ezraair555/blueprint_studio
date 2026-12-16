"""Integration tests for the Workbench: intake → wiring → test → build."""

from __future__ import annotations

import base64
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from blueprint_studio import workbench as wb


# --------------------------------------------------------------------------- fixtures
def _make_template(tmp_path: Path) -> Path:
    """A deck with an action title, three metrics, a table, and a picture."""
    from pptx import Presentation
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    title = slide.shapes.add_textbox(Inches(0.6), Inches(0.5), Inches(12), Inches(1.0))
    title.text_frame.text = "Enterprise renewals carried the quarter"
    title.text_frame.paragraphs[0].font.size = Pt(28)
    title.text_frame.paragraphs[0].font.bold = True

    for index, (label, value) in enumerate(
        [("Revenue", "$1,284,000"), ("Margin", "25.1%"), ("Open issues", "7")]
    ):
        metric = slide.shapes.add_textbox(Inches(0.6 + index * 4.2), Inches(2.0),
                                          Inches(3.6), Inches(0.9))
        metric.text_frame.text = value
        metric.text_frame.paragraphs[0].font.size = Pt(32)
        caption = slide.shapes.add_textbox(Inches(0.6 + index * 4.2), Inches(1.7),
                                            Inches(3.6), Inches(0.35))
        caption.text_frame.text = label

    table = slide.shapes.add_table(4, 3, Inches(0.6), Inches(3.4), Inches(8), Inches(2)).table
    rows = [["Region", "Revenue", "Margin"], ["East", "410000", "26.2%"],
            ["West", "470000", "24.8%"], ["Central", "404000", "24.3%"]]
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value

    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000a49444154789c6300010000050001" "0d0a2db40000000049454e44ae426082"
    )
    slide.shapes.add_picture(io.BytesIO(png), Inches(9.2), Inches(3.5), Inches(3), Inches(2))

    target = tmp_path / "template_deck.pptx"
    prs.save(target)
    return target


CSV = """period,revenue,margin,open_issues
2026-07,1098000,25.0,9
2026-08,1120000,24.8,9
2026-09,1190000,25.2,8
2026-10,1215000,25.4,8
2026-11,1250000,25.2,7
2026-12,1284000,25.1,7
"""


@pytest.fixture()
def workspace(tmp_path: Path) -> tuple[Path, str]:
    ws = tmp_path / "ws"
    ws.mkdir()
    deck = _make_template(tmp_path)
    manifest = wb.ingest_template(ws, deck.name, deck.read_bytes(), project_id="deck")
    return ws, manifest["project_id"]


# ------------------------------------------------------------------------------ tests
def test_1_ingest_extracts_every_kind(workspace):
    ws, slug = workspace
    manifest = wb.load_manifest(ws, slug)
    kinds = {s["kind"] for s in manifest["slots"]}
    assert {"metric", "text", "table", "visual"} <= kinds
    assert len(manifest["slots"]) >= 6


def test_2_slot_ids_are_unique_and_bbox_is_positive(workspace):
    ws, slug = workspace
    slots = wb.load_manifest(ws, slug)["slots"]
    ids = [s["id"] for s in slots]
    assert len(ids) == len(set(ids))
    for slot in slots:
        assert slot["bbox"]["w"] >= 0 and slot["bbox"]["h"] >= 0
        assert slot["placeholder"] == "{{ " + slot["id"] + " }}"


def test_3_number_parsing_handles_display_formats():
    assert wb.parse_number("$1,284,000") == (1284000.0, "currency")
    assert wb.parse_number("25.1%") == (25.1, "percent")
    assert wb.parse_number("(1,234)") == (-1234.0, "number")
    assert wb.parse_number("7.3%") == (7.3, "percent")
    assert wb.parse_number("1.28M") == (1280000.0, "number")
    assert wb.parse_number("October 2026") is None


def test_4_template_master_is_byte_identical(tmp_path):
    deck = _make_template(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    manifest = wb.ingest_template(ws, deck.name, deck.read_bytes(), project_id="deck")
    master = ws / manifest["files"]["template"]
    assert master.read_bytes() == deck.read_bytes()
    assert manifest["source_sha256"] == wb._sha256(deck.read_bytes())


def test_5_theme_yaml_is_written(workspace):
    ws, slug = workspace
    theme_path = wb.project_dir(ws, slug) / "theme.yaml"
    assert theme_path.exists()
    import yaml
    theme = yaml.safe_load(theme_path.read_text())
    assert isinstance(theme, dict)
    assert "colors" in theme


def test_6_manifest_round_trips(workspace):
    ws, slug = workspace
    manifest = wb.load_manifest(ws, slug)
    manifest["slots"][0]["name"] = "Renamed"
    wb.save_manifest(ws, manifest)
    again = wb.load_manifest(ws, slug)
    assert again["slots"][0]["name"] == "Renamed"
    assert again["schema"] == wb.WORKBENCH_SCHEMA


def test_7_csv_profile_reports_columns(workspace):
    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    assert profile["kind"] == "csv"
    table = profile["tables"][0]
    assert table["rows"] == 6
    assert {c["name"] for c in table["columns"]} == {"period", "revenue", "margin", "open_issues"}


def test_8_wiring_links_revenue_metric(workspace):
    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    result = wb.generate_wiring(ws, slug, data_source=profile["path"])
    assert result["ok"] is True
    linked = [s for s in result["manifest"]["slots"] if s["status"] == "linked"]
    assert len(linked) >= 3
    metric = next(s for s in linked if s["kind"] == "metric"
                  and "Revenue" in (s["meta"].get("label") or ""))
    assert metric["pipeline_fn"].startswith("slot_")


def test_9_aggregation_reproduces_legacy_value(workspace):
    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    wb.generate_wiring(ws, slug, data_source=profile["path"])
    revenue = next(s for s in wb.load_manifest(ws, slug)["slots"]
                   if s["kind"] == "metric" and (s["meta"].get("label") or "") == "Revenue")
    result = wb.test_slot(ws, slug, revenue["id"])
    assert result["ok"] is True
    assert result["value"] == pytest.approx(1284000.0)
    assert result["display"] == "$1,284,000"


def test_10_test_slot_handles_all_kinds(workspace):
    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    wb.generate_wiring(ws, slug, data_source=profile["path"])
    slots = wb.load_manifest(ws, slug)["slots"]
    table = next(s for s in slots if s["kind"] == "table")
    visual = next(s for s in slots if s["kind"] == "visual")
    table_out = wb.test_slot(ws, slug, table["id"])
    visual_out = wb.test_slot(ws, slug, visual["id"])
    assert table_out["ok"] and table_out["columns"]
    assert visual_out["ok"] and visual_out["artifact"].endswith(".png")


def test_11_build_writes_pyramid_markdown_and_bakes(workspace):
    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    wb.generate_wiring(ws, slug, data_source=profile["path"])
    result = wb.build_project(ws, slug)
    assert result["ok"] is True
    assert result["baked"] >= 5
    markdown = (wb.project_dir(ws, slug) / "blueprint.md").read_text()
    for heading in ("## Situation", "## Complication", "## Decision Ask"):
        assert heading in markdown
    assert "$1,284,000" in markdown
    baked = json.loads((wb.project_dir(ws, slug) / "blueprint.json").read_text())
    values = []
    def walk(nodes):
        for node in nodes or []:
            if node.get("workbenchSlotId") and node.get("text"):
                values.append(node["text"])
            walk(node.get("children"))
    for page in baked["pages"]:
        walk(page["nodes"])
    assert any("$1,284,000" in str(v) for v in values)


def test_12_errors_are_explicit(workspace):
    ws, slug = workspace
    assert wb.test_slot(ws, slug, "s99_m99")["ok"] is False
    assert wb.build_project(ws, slug)["ok"] is False
    with pytest.raises(ValueError):
        wb.ingest_template(ws, "notes.txt", b"hello")
    with pytest.raises(FileNotFoundError):
        wb.load_manifest(ws, "does_not_exist")


def test_13_http_round_trip(tmp_path):
    from blueprint_studio.server import create_server

    ws = tmp_path / "http_ws"
    ws.mkdir()
    deck = _make_template(tmp_path)
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    token = srv.auth_token

    def call(path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            base + path, data=data,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST" if data else "GET",
        )
        with urllib.request.urlopen(req, timeout=180) as response:
            return json.loads(response.read().decode())

    try:
        ingest = call("/api/workbench/ingest", {
            "name": deck.name,
            "data": base64.b64encode(deck.read_bytes()).decode(),
            "projectId": "http_deck",
        })
        assert ingest["ok"] and ingest["manifest"]["slots"]

        wired = call("/api/workbench/wiring", {
            "projectId": "http_deck",
            "dataName": "operations.csv",
            "data": base64.b64encode(CSV.encode()).decode(),
        })
        assert wired["ok"] and wired["linked"] >= 3
        assert "SLOT_SPECS" in wired["code"]

        slot_id = next(s["id"] for s in wired["manifest"]["slots"]
                       if s["kind"] == "metric" and s["status"] == "linked")
        slot = call("/api/workbench/test-slot", {"projectId": "http_deck", "slotId": slot_id})
        assert slot["ok"] is True

        built = call("/api/workbench/build", {"projectId": "http_deck", "formats": ["pdf"]})
        assert built["ok"] and "http_deck.pdf" in built["outputs"]

        listing = call("/api/workbench/projects")
        assert any(p["project_id"] == "http_deck" for p in listing["projects"])

        manifest = call("/api/workbench/manifest?project=http_deck")
        assert manifest["ok"] and manifest["blueprint"]["pages"]
        assert "## Decision Ask" in (manifest["markdown"] or "")

        table_id = next(s["id"] for s in wired["manifest"]["slots"]
                        if s["kind"] == "table" and s["status"] == "linked")
        assert call("/api/workbench/test-slot",
                    {"projectId": "http_deck", "slotId": table_id})["ok"] is True

        req = urllib.request.Request(
            base + "/blueprint-files/http_deck/artifacts/" + table_id + ".csv",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req) as response:
            assert response.status == 200

        try:
            bad = urllib.request.Request(
                base + "/blueprint-files/http_deck/../../../etc/passwd",
                headers={"Authorization": f"Bearer {token}"},
            )
            urllib.request.urlopen(bad)
            raise AssertionError("traversal was not blocked")
        except urllib.error.HTTPError as exc:
            assert exc.code in (400, 403)
    finally:
        srv.shutdown()


def test_14_wiring_populates_real_dataflow_dag_and_runs_natively(workspace):
    """Workbench wiring must create real Data Flow ELT nodes that run via run_pipeline + apply_bindings."""
    from blueprint_studio.bind import apply_bindings
    from blueprint_studio.pipeline.runner import run_pipeline

    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    wired = wb.generate_wiring(ws, slug, data_source=profile["path"])
    bp = wired["blueprint"]

    nodes = (bp.get("pipeline") or {}).get("nodes") or []
    edges = (bp.get("pipeline") or {}).get("edges") or []
    assert any(n.get("kind") == "extract" and n.get("op") == "csv" for n in nodes)
    assert any(n.get("kind") == "publish" and n.get("op") == "dataset" for n in nodes)
    assert len(edges) >= 1

    # Run Blueprint Studio's native pipeline runner directly on the Workbench-wired blueprint!
    pipe_res = run_pipeline(bp, base_dir=ws)
    assert pipe_res.datasets, "Expected at least one published dataset from Data Flow"
    bound_bp = apply_bindings(bp, datasets=pipe_res.datasets, log=[])

    # Confirm bound text metric & table nodes received live values natively via bind.py
    texts = []
    tables = []
    def walk(ns):
        for n in ns or []:
            if (n.get("bind") or {}).get("dataset"):
                if n.get("type") == "table":
                    tables.append(n)
                elif n.get("text"):
                    texts.append(n["text"])
            walk(n.get("children"))
    for pg in bound_bp["pages"]:
        walk(pg["nodes"])

    assert "$1,284,000" in texts
    assert "25.1%" in texts
    assert len(tables) >= 1 and len(tables[0].get("rows") or []) == 6


def test_15_wiring_hydrates_node_bind_ai_text_metrics_and_theme(workspace):
    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    wired = wb.generate_wiring(ws, slug, data_source=profile["path"])
    bp = wired["blueprint"]
    manifest = wired["manifest"]

    # Theme embedded in blueprint.json
    assert isinstance(bp.get("theme"), dict) and bp["theme"].get("colors")

    # Metrics governance synced from linked metric slots
    assert len(bp.get("metrics") or []) >= 3
    assert any(m.get("column") == "revenue" for m in bp["metrics"])

    # Every linked metric/table/visual slot records dataset + page_id + node_id for cross-tab jumps
    linked_data = [s for s in manifest["slots"] if s["status"] == "linked" and s["kind"] != "text"]
    assert linked_data
    for sl in linked_data:
        assert sl["dataset"], f"slot {sl['id']} missing dataset link"
        assert sl["page_id"] and sl["node_id"], f"slot {sl['id']} missing Design canvas coords"

    # Narrative text slot carries native aiText.enabled = True
    ai_nodes = []
    def walk(ns):
        for n in ns or []:
            if (n.get("aiText") or {}).get("enabled"):
                ai_nodes.append(n)
            walk(n.get("children"))
    for pg in bp["pages"]:
        walk(pg["nodes"])
    assert len(ai_nodes) >= 1


def test_16_interactive_slot_binding_overrides_agg_and_chart_type(workspace):
    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    wb.generate_wiring(ws, slug, data_source=profile["path"])
    slots = wb.load_manifest(ws, slug)["slots"]
    rev = next(s for s in slots if s["kind"] == "metric" and (s["meta"].get("label") or "") == "Revenue")
    vis = next(s for s in slots if s["kind"] == "visual")

    # Override Revenue aggregation from last -> sum and verify live calculation!
    upd = wb.update_slot_binding(ws, slug, rev["id"], {"agg": "sum", "format": "currency"})
    assert upd["ok"] is True
    live = wb.test_slot(ws, slug, rev["id"])
    assert live["ok"] is True
    assert live["value"] == pytest.approx(1098000 + 1120000 + 1190000 + 1215000 + 1250000 + 1284000)

    # Override visual chart_type -> line with custom theme color and verify PNG renders!
    upd_v = wb.update_slot_binding(ws, slug, vis["id"], {"chart_type": "line", "color": "#10AC84"})
    assert upd_v["ok"] is True
    live_v = wb.test_slot(ws, slug, vis["id"])
    assert live_v["ok"] is True and live_v["artifact"].endswith(".png")


def test_17_two_way_sync_from_active_blueprint(tmp_path):
    ws = tmp_path / "sync_ws"
    ws.mkdir()
    example_bp = json.loads((Path(__file__).resolve().parents[2] / "examples" / "workforce.blueprint.json").read_text())
    res = wb.sync_from_blueprint(ws, example_bp)
    assert res["ok"] is True
    manifest = res["manifest"]
    assert len(manifest["slots"]) >= 3
    assert manifest["dataflow"]["publish_count"] >= 1
    assert any(s["status"] == "linked" for s in manifest["slots"])


def test_18_http_slot_binding_and_sync_doc_routes(tmp_path):
    from blueprint_studio.server import create_server

    ws = tmp_path / "http_v2_ws"
    ws.mkdir()
    deck = _make_template(tmp_path)
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    token = srv.auth_token

    def call(path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            base + path, data=data,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST" if data else "GET",
        )
        with urllib.request.urlopen(req, timeout=180) as response:
            return json.loads(response.read().decode())

    try:
        ing = call("/api/workbench/ingest", {
            "name": deck.name,
            "data": base64.b64encode(deck.read_bytes()).decode(),
            "projectId": "v2_deck",
        })
        assert ing["ok"] and ing["blueprint"] and ing["theme"]

        wired = call("/api/workbench/wiring", {
            "projectId": "v2_deck",
            "dataName": "operations.csv",
            "data": base64.b64encode(CSV.encode()).decode(),
        })
        assert wired["ok"] and wired["blueprint"]["pipeline"]["nodes"]

        rev = next(s for s in wired["manifest"]["slots"]
                   if s["kind"] == "metric" and (s["meta"].get("label") or "") == "Revenue")
        saved = call("/api/workbench/slot-binding", {
            "projectId": "v2_deck",
            "slotId": rev["id"],
            "patch": {"agg": "mean", "format": "currency"},
        })
        assert saved["ok"] is True and saved["slot"]["binding"]["agg"] == "mean"

        synced = call("/api/workbench/sync-doc", {
            "projectId": "v2_deck",
            "blueprint": saved["blueprint"],
        })
        assert synced["ok"] is True and synced["manifest"]["dataflow"]["publish_count"] >= 1
    finally:
        srv.shutdown()


def test_19_period_parameter_filters_slots_dataflow_and_substitutes_titles(workspace):
    """Changing report_period filters test_slot, Data Flow SQL, and substitutes {{report_period}} in outputs."""
    from blueprint_studio.pipeline.runner import run_pipeline

    ws, slug = workspace
    profile = wb.attach_data_source(ws, slug, "operations.csv", CSV.encode())
    wired = wb.generate_wiring(ws, slug, data_source=profile["path"])
    bp = wired["blueprint"]

    # Default report_period auto-seeded to latest CSV period (2026-12)
    param_map = {p["name"]: p["default"] for p in wired["manifest"]["params"]}
    assert param_map["report_period"] == "2026-12"
    assert "as_of_date" in param_map

    # Verify Data Flow SQL filter node respects report_period=2026-09 natively
    pipe_res = run_pipeline(bp, params={"report_period": "2026-09"}, base_dir=ws)
    assert len(pipe_res.datasets["operations"]) == 3
    assert pipe_res.datasets["operations"]["period"].iloc[-1] == "2026-09"

    # Verify Workbench test_slot filters metric, table, and visual to <= 2026-09
    slots = wired["manifest"]["slots"]
    rev = next(s for s in slots if s["kind"] == "metric" and (s["meta"].get("label") or "") == "Revenue")
    tbl = next(s for s in slots if s["kind"] == "table")
    vis = next(s for s in slots if s["kind"] == "visual")

    rev_09 = wb.test_slot(ws, slug, rev["id"], params={"report_period": "2026-09"})
    assert rev_09["ok"] and rev_09["value"] == pytest.approx(1190000.0)
    assert rev_09["display"] == "$1,190,000"

    tbl_09 = wb.test_slot(ws, slug, tbl["id"], params={"report_period": "2026-09"})
    assert tbl_09["ok"] and len(tbl_09["rows"]) == 3

    vis_09 = wb.test_slot(ws, slug, vis["id"], params={"report_period": "2026-09"})
    assert vis_09["ok"] and vis_09["chart"]["categories"] == ["2026-07", "2026-08", "2026-09"]

    # Put {{report_period}} inside a text slot override and build HTML -> verify substitution!
    txt = next(s for s in slots if s["kind"] == "text" and s["status"] == "linked")
    wb.update_slot_binding(ws, slug, txt["id"], {"text": "Operations Review — {{report_period}}"})
    built = wb.build_project(ws, slug, formats=["html"], params={"report_period": "2026-09"})
    assert built["ok"] is True
    html_text = (wb.project_dir(ws, slug) / "output" / f"{slug}.html").read_text(encoding="utf-8")
    assert "Operations Review — 2026-09" in html_text
    assert "$1,190,000" in html_text


def test_20_dataflow_published_dataset_links_to_template_elements(workspace):
    """Published Data Flow datasets appear as Workbench sources and bind directly to template elements."""
    ws, slug = workspace
    bp_path = wb.project_dir(ws, slug) / "blueprint.json"
    bp = json.loads(bp_path.read_text(encoding="utf-8"))

    # Author a multi-step custom pipeline in Data Flow: Inline -> SQL -> Publish(regional_summary)
    bp["pipeline"] = {
        "engine": "duckdb",
        "nodes": [
            {
                "id": "n_in", "kind": "extract", "op": "inline", "name": "regions_raw",
                "x": 40, "y": 60,
                "config": {
                    "columns": ["region", "sales"],
                    "rows": [["East", 500000], ["West", 750000]],
                },
            },
            {
                "id": "n_sql", "kind": "transform", "op": "sql", "name": "regions_total",
                "x": 280, "y": 60,
                "config": {"sql": "SELECT region, CAST(sales AS DOUBLE) AS sales FROM regions_raw"},
            },
            {
                "id": "n_pub", "kind": "publish", "op": "dataset", "name": "regional_summary",
                "x": 520, "y": 60,
                "config": {"name": "regional_summary"},
            },
        ],
        "edges": [
            {"id": "e1", "from": "n_in", "to": "n_sql"},
            {"id": "e2", "from": "n_sql", "to": "n_pub"},
        ],
    }

    prof = wb.profile_dataflow_datasets(ws, slug, blueprint=bp)
    assert prof["ok"] is True
    assert any(d["path"] == "dataflow://regional_summary" and d["tables"][0]["rows"] == 2 for d in prof["datasets"])

    # Link the Revenue metric slot directly to dataflow://regional_summary (sum of sales = 1,250,000)
    rev = next(s for s in prof["manifest"]["slots"] if s["kind"] == "metric")
    linked = wb.update_slot_binding(ws, slug, rev["id"], {
        "table": "regional_summary",
        "source": "dataflow://regional_summary",
        "column": "sales",
        "agg": "sum",
        "format": "currency",
    })
    assert linked["ok"] is True
    assert linked["slot"]["dataset"] == "regional_summary"
    # Must NOT duplicate the user's Data Flow nodes with wb_ext_ cards
    assert not any(n["id"].startswith("wb_ext_") for n in linked["blueprint"]["pipeline"]["nodes"])

    live = wb.test_slot(ws, slug, rev["id"])
    assert live["ok"] is True
    assert live["value"] == pytest.approx(1250000.0)
    assert live["display"] == "$1,250,000"


def test_21_http_params_and_dataflow_datasets_routes(tmp_path):
    from blueprint_studio.server import create_server

    ws = tmp_path / "http_v3_ws"
    ws.mkdir()
    deck = _make_template(tmp_path)
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=ws)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    token = srv.auth_token

    def call(path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            base + path, data=data,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST" if data else "GET",
        )
        with urllib.request.urlopen(req, timeout=180) as response:
            return json.loads(response.read().decode())

    try:
        call("/api/workbench/ingest", {
            "name": deck.name,
            "data": base64.b64encode(deck.read_bytes()).decode(),
            "projectId": "v3_deck",
        })
        wired = call("/api/workbench/wiring", {
            "projectId": "v3_deck",
            "dataName": "operations.csv",
            "data": base64.b64encode(CSV.encode()).decode(),
        })
        rev = next(s for s in wired["manifest"]["slots"]
                   if s["kind"] == "metric" and (s["meta"].get("label") or "") == "Revenue")

        # Update params via HTTP
        p_res = call("/api/workbench/params", {
            "projectId": "v3_deck",
            "params": {"report_period": "2026-08", "as_of_date": "2026-08-31"},
        })
        assert p_res["ok"] is True

        # Profile published Data Flow datasets via HTTP
        df_res = call("/api/workbench/dataflow-datasets", {
            "projectId": "v3_deck",
            "params": {"report_period": "2026-08"},
        })
        assert df_res["ok"] is True
        assert any(d["dataset"] == "operations" and d["tables"][0]["rows"] == 2 for d in df_res["datasets"])

        # test-slot respects updated report_period=2026-08 -> $1,120,000
        live = call("/api/workbench/test-slot", {
            "projectId": "v3_deck",
            "slotId": rev["id"],
            "params": {"report_period": "2026-08"},
        })
        assert live["ok"] is True and live["display"] == "$1,120,000"
    finally:
        srv.shutdown()

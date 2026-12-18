"""Practice Workbench intake, reviewed linking, and native PowerPoint refill.

Run from the repo root with PYTHONPATH=engine. This example uses synthetic
inputs and an isolated workspace; it is not a general-purpose slide matcher.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pandas as pd
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt

from blueprint_studio import workbench as wb

BASE_PERIOD = "2025-01"


def seed(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=False)
    book = root / "orders_long.xlsx"
    with pd.ExcelWriter(book, engine="openpyxl") as writer:
        pd.DataFrame(
            [("2025-01", "orders", 120), ("2025-02", "orders", 150)],
            columns=["period", "measure", "value"],
        ).to_excel(writer, sheet_name="Monthly", index=False)
        pd.DataFrame(
            [("2025-01", "North", "orders", 70), ("2025-01", "South", "orders", 50),
             ("2025-02", "North", "orders", 90), ("2025-02", "South", "orders", 60)],
            columns=["period", "region", "measure", "value"],
        ).to_excel(writer, sheet_name="By_Region", index=False)

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    title = slide.shapes.add_textbox(Inches(.5), Inches(.35), Inches(3), Inches(.35))
    title.text = "Orders"
    kpi = slide.shapes.add_textbox(Inches(.5), Inches(.78), Inches(3), Inches(.7))
    kpi.name = "KPI_Orders"
    run = kpi.text_frame.paragraphs[0].add_run()
    run.text, run.font.size, run.font.bold = "120", Pt(30), True

    table = slide.shapes.add_table(3, 2, Inches(.5), Inches(1.9), Inches(3.4), Inches(2))
    table.name = "Region_Table"
    for i, row in enumerate((("Region", "Orders"), ("North", "70"), ("South", "50"))):
        for j, value in enumerate(row):
            table.table.cell(i, j).text = value
    chart_data = CategoryChartData()
    chart_data.categories = ["North", "South"]
    chart_data.add_series("Orders", (70, 50))
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(4.2), Inches(1.9), Inches(5.25), Inches(3), chart_data,
    )
    chart.name = "Region_Chart"
    badge = slide.shapes.add_shape(MSO_SHAPE.STAR_5_POINT, Inches(.5), Inches(5.4), Inches(.5), Inches(.5))
    badge.name = "Static_Badge"
    deck.save(root / "orders_template.pptx")
    make_views(root, BASE_PERIOD)


def make_views(root: Path, period: str) -> tuple[Path, int, list[tuple[str, int]]]:
    """Make named, exact-period views from tidy-long sheets; never pool periods."""
    monthly, regions = (pd.read_excel(root / "orders_long.xlsx", sheet_name=name)
                        for name in ("Monthly", "By_Region"))
    kpi = monthly.loc[monthly.period.eq(period) & monthly.measure.eq("orders"), ["period", "value"]]
    rows = regions.loc[regions.period.eq(period) & regions.measure.eq("orders"), ["region", "value"]]
    if (len(kpi) != 1 or sorted(rows.region.tolist()) != ["North", "South"]
            or kpi.value.isna().any() or rows.value.isna().any()):
        raise ValueError(f"{period}: expected one Orders total and one count per region")
    counts = [*kpi.value.tolist(), *rows.value.tolist()]
    if any(v < 0 or int(v) != v for v in counts) or sum(counts[1:]) != counts[0]:
        raise ValueError(f"{period}: invalid counts or regions do not reconcile to Orders")
    rows = rows.sort_values("region").rename(columns={"region": "Region", "value": "Orders"})
    dest = root / "report_inputs.xlsx"
    with pd.ExcelWriter(dest, engine="openpyxl") as writer:
        kpi.rename(columns={"value": "Orders"}).to_excel(writer, sheet_name="KPI", index=False)
        rows.to_excel(writer, sheet_name="Regions", index=False)
    return dest, int(counts[0]), [(str(region), int(count)) for region, count in rows.itertuples(index=False, name=None)]


def link(root: Path) -> None:
    workspace = root / "studio-workspace"
    if workspace.exists():
        raise ValueError("This lab is already linked or was interrupted. Use a fresh lab to relink.")
    deck = root / "orders_template.pptx"
    source, _, _ = make_views(root, BASE_PERIOD)
    slug = wb.ingest_template(workspace, deck.name, deck.read_bytes())["project_id"]
    profile = wb.attach_data_source(workspace, slug, source.name, source.read_bytes())
    draft = wb.generate_wiring(workspace, slug, data_source=profile["path"])
    slots = draft["manifest"]["slots"]
    for kind in ("metric", "table", "visual"):
        if sum(slot["kind"] == kind for slot in slots) != 1:
            raise ValueError(f"Expected exactly one {kind} in the practice deck")
    by_kind = {slot["kind"]: slot for slot in slots}
    kpi_guess = by_kind["metric"].get("binding") or {}
    print(f"Workbench KPI suggestion: {kpi_guess.get('table')}.{kpi_guess.get('column')}")

    # Pin the reviewed meaning, not the embedded number or the heuristic guess.
    patches = {
        "metric": {"table": "KPI", "column": "Orders", "agg": "last"},
        "table": {"table": "Regions", "columns": ["Region", "Orders"], "limit": 2},
        "visual": {"table": "Regions", "category": "Region", "column": "Orders", "chart_type": "bar"},
    }
    for kind, patch in patches.items():
        wb.update_slot_binding(workspace, slug, by_kind[kind]["id"], patch)
    (root / "project.json").write_text(json.dumps({"slug": slug, "source": profile["path"]}), encoding="utf-8")
    print(f"Linked {slug}. Run the baseline before using another period.")


def build(root: Path, period: str) -> None:
    workspace = root / "studio-workspace"
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    slug = project["slug"]
    source, expected, expected_rows = make_views(root, period)
    profile = wb.attach_data_source(workspace, slug, source.name, source.read_bytes())
    if profile["path"] != project["source"]:
        raise ValueError("The attached source path changed; the saved bindings would read the old file")
    result = wb.build_project(workspace, slug, formats=["pptx"], params={"report_period": period}, strict=True)
    refill = result.get("refill", {}).get("pptx", {})
    if not result["ok"] or refill.get("mode") != "in_place_refill":
        raise ValueError(f"Native refill didn't pass: {result}")
    generated = workspace / "blueprints" / slug / "output" / f"{slug}.pptx"
    deck = Presentation(generated)
    shapes = {shape.name: shape for shape in deck.slides[0].shapes}
    kpi, table, chart = (shapes[name] for name in ("KPI_Orders", "Region_Table", "Region_Chart"))
    cells = [(table.table.cell(i, 0).text, int(table.table.cell(i, 1).text)) for i in (1, 2)]
    series = list(chart.chart.series[0].values)
    labels = [category.label for category in chart.chart.plots[0].categories]
    if (kpi.text != str(expected) or cells != expected_rows
            or list(zip(labels, series)) != expected_rows
            or shapes["Static_Badge"].auto_shape_type != MSO_SHAPE.STAR_5_POINT):
        raise ValueError(f"Unexpected deck contents: KPI={kpi.text!r}, table={cells}, chart={list(zip(labels, series))}")
    out = root / "reports" / f"orders-{period}.pptx"
    out.parent.mkdir(exist_ok=True)
    shutil.copy2(generated, out)
    print(f"Verified {period}: Orders={expected}; {expected_rows}. Native refill → {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "link", "run"])
    parser.add_argument("folder", type=Path, help="Dedicated practice directory (must be new for seed)")
    parser.add_argument("--period", default=BASE_PERIOD, help="Month for run, e.g. 2025-02")
    args = parser.parse_args()
    root = args.folder.resolve()
    if args.action == "seed":
        seed(root)
        print(f"Created practice inputs in {root}")
    elif args.action == "link":
        link(root)
    else:
        build(root, args.period)


if __name__ == "__main__":
    main()

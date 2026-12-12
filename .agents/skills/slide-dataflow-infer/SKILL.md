---
name: slide-dataflow-infer
description: Infer Data Flow pipeline items (extract, transform, publish) from charts, tables, KPIs, and numbers on Blueprint Studio slides or pages, and link canvas layers and metrics back to those datasets so numbers stay data-driven.
---

# Slide & Chart to Data Flow Inference

Build an editable, runnable Data Flow pipeline (`pipeline.nodes` and
`pipeline.edges`) from the data already visible in slides, charts, tables,
KPIs, and callout numbers, then link (`bind` and `metrics`) those slide
objects back to the published datasets.

## Use when

- A deck or report was imported from PPTX, PDF, Word, HTML, or Figma and has
  static `chart`, `table`, `kpi`, or numeric `text`/`rect` objects without a
  wired Data Flow pipeline.
- The user asks to populate the Data Flow page from slide/chart data and link
  the numbers in the slide as closely as possible.
- You want every chart, table, KPI, and headline figure backed by published
  datasets so `pipeline.py` and downstream builds stay reproducible.

## Workflow

1. **Inspect the blueprint and workspace `data/` folder first:**
   ```bash
   PYTHONPATH=engine python -m blueprint_studio agent inspect <blueprint.json> --pretty
   ```
   Check whether `<workspace>/data/` (or the project folder `data/` directory)
   already contains `.csv`, `.xlsx`, `.parquet`, or `.json` source files that
   match the slide charts and tables.

2. **Infer Data Flow items and link slide numbers:**
   Run the deterministic inference pass with `--base-dir` pointing to the
   project or workspace root (so matching `data/` files are picked up
   automatically; otherwise `extract:inline` nodes are generated from the
   chart/table/KPI values on the slides):
   ```bash
   PYTHONPATH=engine python -m blueprint_studio agent infer-dataflow <blueprint.json> \
     --base-dir <project_or_workspace_dir> \
     --out <blueprint.json> --pretty
   ```
   Pass `--overwrite` only if the user explicitly asks to replace existing
   `bind` links.

3. **What the inference builds and links:**
   - **Charts (`type: "chart"`):** Extracts `data.categories` and `data.series`
     into an `extract` -> `publish:dataset` pair on the Data Flow canvas and
     sets `bind: {dataset, categoryColumn, valueColumns}`.
   - **Tables (`type: "table"`):** Extracts `columns` and `rows` into an
     `extract` -> `publish:dataset` pair and sets `bind: {dataset, columns, limit}`.
   - **KPIs (`type: "kpi"`):** Matches the KPI number (`$169`, `94.2%`, `4,820`)
     against inferred slide datasets (`first`, `sum`, or `avg` by label and
     value similarity) and binds `{dataset, column, agg, format}`. Standalone
     KPIs on a slide are grouped into a `<slide>_kpis` dataset so every KPI
     still appears in Data Flow.
   - **Numbers in slide text & cards (`text`, `rect`, `ellipse`):** Matches
     formatted values against the published datasets and registers certified
     entries in `blueprint.metrics` (`linkedTextNumbers`), reporting any
     unmatched prose numbers (`unmatchedNumbers`) for review.

4. **Refine transforms and joins when needed:**
   - If a slide KPI or summary table is clearly derived from another table or
     chart on the deck (for example, a total, ratio, filtered subset, or
     group-by), replace the extra `extract:inline` with a `transform:aggregate`,
     `transform:filter`, or `transform:sql` node wired from the upstream extract.
   - Check `unmatchedNumbers` in the JSON report and either link remaining
     calculated figures to a SQL transform / metric or report clearly that
     those narrative numbers have no underlying table/chart source.

## Verification

Verify pipeline execution, bindings, and metrics preserve the original slide numbers:

```bash
PYTHONPATH=engine python -m blueprint_studio agent validate <blueprint.json> --pretty
PYTHONPATH=engine python -m blueprint_studio agent dryrun <blueprint.json> --base-dir <dir> --pretty
PYTHONPATH=engine python -m blueprint_studio agent pipeline <blueprint.json> --base-dir <dir> --pretty
PYTHONPATH=engine python -m blueprint_studio agent metrics-compute <blueprint.json> --pretty
```

## Output contract

Report to the user:
- the updated `*.blueprint.json` path;
- inferred Data Flow `extract` / `transform` / `publish:dataset` nodes and edges;
- bound charts, tables, KPIs, and certified `metrics` linked to slide numbers;
- any `unmatchedNumbers` left unlinked because no backing table/chart/data file matched;
- validation, dryrun, and pipeline execution evidence.

## Rules

- **Do not invent source numbers.** Every inferred `extract:inline` row must
  come verbatim from the slide chart, table, or KPI (or from a verified file
  in `data/`).
- **Do not break existing `bind` or `pipeline` nodes.** Only add new
  non-overlapping Data Flow items and bind unbound layers unless `--overwrite`
  is explicitly requested.
- **Preserve slide visual formatting.** Match KPI and metric `format` strings
  (`"${:,.0f}"`, `"{:.1%}"`, `"{:,.0f}"`) to the original slide display.
- For general document import routing, see [smart-import](../smart-import/SKILL.md).

# Blueprint templates

These are starting points, not finished corporate deliverables. They are intentionally small enough to read and modify.

## `executive-kpi-brief.blueprint.json`

A one-slide executive brief with:

- A conclusion-oriented headline and reporting-period parameter.
- A data-bound headcount KPI.
- A data-bound division table.
- A data-bound monthly attrition chart.
- A note that constrains the AI narrative without rendering into the slide.
- Two inline sample extracts, validation, and two published datasets.

### Open it

In Blueprint Studio:

1. **File → Open .blueprint.json…**
2. Choose `examples/templates/executive-kpi-brief.blueprint.json`.
3. Open **Data Flow** and click **Run** to verify the datasets.
4. Open **Blueprint & Build** and click **Build Selected**.

The template uses the built-in **Blueprint Default** theme. Apply your corporate theme in the **Themes** workspace before using it for real work.

### Replace the samples

The pipeline contains two **Inline sample** nodes:

- `sample_divisions` → publishes `division_metrics`
- `sample_trend` → publishes `monthly_trend`

Replace each inline node with a `csv`, `excel`, `parquet`, `json`, or `sql_db` extract. Keep the published relation names and output columns stable so the KPI, table, and chart bindings continue to work.

### What to customize first

1. The brief: idea, audience, tone, and AI rules.
2. The frame name and notes.
3. The headline and takeaway.
4. Dataset names and column names.
5. The theme.
6. The output formats you actually need.

The generated `BLUEPRINT.md` is the best place to review what an AI or developer will receive.

# Python Workflow Guide

The **Data Flow** workspace builds an ELT graph. The engine compiles that graph into a readable, standalone `pipeline.py` using DuckDB and pandas, runs it for previews, and exposes published datasets to the design.

If you only read one sentence: **the graph owns the numbers; the canvas owns their presentation.**

![Data Flow workspace with ELT nodes](screenshots/data-flow.png)

## 1. The five node families

| Family | Purpose | Examples |
| :--- | :--- | :--- |
| **Extract** | Read source data. | CSV, Parquet, Excel, JSON, SQL database, HTTP JSON, inline sample. |
| **Transform** | Shape the data. | DuckDB SQL, filter, select, join, aggregate, deduplicate, Python function. |
| **Quality** | Check assumptions before publishing. | Validate not-null, unique, range, regex, accepted values. |
| **Load** | Write a durable output. | CSV, Parquet, Excel, DuckDB, SQL database. |
| **Publish** | Expose a relation to the design as a dataset. | `division_scorecard`, `attrition_trend`. |

Every node has:

- `id` — internal graph id.
- `kind` — `extract`, `transform`, `quality`, `load`, or `publish`.
- `op` — the operation, such as `csv` or `aggregate`.
- `name` — the **relation name**. Use `snake_case`; this is the name later nodes and bindings use.
- `config` — operation-specific settings.
- `x`, `y` — graph position.
- `note` — optional documentation shown in `BLUEPRINT.md`.

## 2. Build a graph in the Studio

### 2.1 Add an inline sample

1. Open **Data Flow**.
2. In the left **ELT Nodes** palette, click **Inline sample**.
3. Select the node and edit its config:
   - `columns`: `["division", "headcount", "month", "attrition"]`
   - `rows`: a few representative rows.
4. Rename the node to something meaningful, such as `sample_metrics`.

The inline sample is ideal for designing before the real source exists. Replace it with a CSV, Excel, Parquet, JSON, or SQL extract later without changing the design bindings, as long as the output columns stay the same.

### 2.2 Connect nodes

1. Drag from a node's **right port** to another node's **left port**.
2. Edge creation order matters. The first incoming edge is the node's **primary input**.
3. For SQL transforms, `{{input}}` refers to that primary input. Any upstream relation can also be referenced by its `name`.

A simple graph:

```text
sample_metrics (inline)
        │
        ▼
metrics_checked (validate)
        │
        ├──────────────┐
        ▼              ▼
division_rollup   attrition_by_month
   (aggregate)        (SQL)
        │              │
        ▼              ▼
division_scorecard  attrition_trend
   (publish)          (publish)
```

### 2.3 Run a preview

1. Click **Run** in the bottom drawer.
2. Open **Run preview**.
3. Check:
   - Dataset names.
   - Column names.
   - Row counts.
   - Sample rows and nulls.

If a dataset is missing, the usual cause is a missing **Publish → Dataset** node or a broken edge.

To preview one extract without running the whole graph, select an **Extract** card and
click the eye icon in its header (or open the card editor and choose **Preview data**).
Studio runs only that node and its upstream dependencies, then shows the first 25 rows,
the full row count, and the column names. This is the fastest way to verify a CSV,
Excel, Parquet, JSON, or inline source before wiring it into the rest of the pipeline.

### 2.4 Generate and inspect the Python

Open the **pipeline.py** drawer tab and click **Generate**. The engine emits one function per node in topological order, plus a `run(params)` function that returns a dictionary of published datasets.

You can also click **Copy** to paste the generated code into an editor, or use the CLI:

```bash
PYTHONPATH=engine python -m blueprint_studio pipeline \
  examples/workforce.blueprint.json \
  --param report_month=2026-12
```

## 3. Node reference

### Extract

| Operation | Required config | Notes |
| :--- | :--- | :--- |
| `csv` | `path` | Optional `delimiter` and `header`. |
| `parquet` | `path` | Glob patterns are allowed. |
| `excel` | `path`, optional `sheet` | First sheet when blank. |
| `json` | `path` | Reads a JSON file into a table. |
| `sql_db` | `connection`, `query` | `connection` can be a SQLAlchemy URL or `env:VAR_NAME`. |
| `http_json` | `url`, optional `recordPath` | `recordPath` is a dot path to the list of records. |
| `inline` | `columns`, `rows` | Best for prototypes and tests. |

All string config values may reference parameters with `${name}`.

### Transform

| Operation | Required config | Notes |
| :--- | :--- | :--- |
| `sql` | `sql` | DuckDB SQL. Use `{{input}}` for the first input. |
| `filter` | `where` | SQL boolean expression. |
| `select` | `columns` | Comma-separated; aliases allowed. |
| `join` | `how`, `on` | First input is `l`, second is `r`. |
| `aggregate` | `groupBy`, `measures` | Example: `COUNT(*) AS headcount`. |
| `dedupe` | `keys` | Blank means all columns. |
| `python` | `code` | Define `def transform(df, params): ...` and return a DataFrame. |

A Python transform looks like this:

```python
def transform(df, params):
    df = df.copy()
    df["attrition_rate"] = df["separations"] / df["headcount"]
    return df
```

### Quality

`validate` takes a list of rules:

```json
{
  "rules": [
    { "column": "id", "check": "not_null", "arg": "" },
    { "column": "id", "check": "unique", "arg": "" },
    { "column": "attrition", "check": "range", "arg": "0-1" },
    { "column": "division", "check": "accepted", "arg": "Sales,Operations,Engineering,Support" }
  ],
  "onFail": "warn"
}
```

Use `onFail: "fail"` when bad data must stop the build. Use `"warn"` while exploring.

### Load

| Operation | Config |
| :--- | :--- |
| `write_csv` | `path` |
| `write_parquet` | `path` |
| `write_excel` | `path` |
| `write_duckdb` | `database`, `table`, `mode` (`replace` or `append`) |
| `write_db` | `connection`, `table`, `mode` |

Loads write durable artifacts. They do not automatically become design datasets; add a publish node for that.

### Publish

`dataset` exposes its current input as a named dataset:

```text
name: division_scorecard
kind: publish
op: dataset
```

The design's **Data** tab lists every published dataset name. This is why naming matters: `division_scorecard` is a contract between the pipeline and the layers.

## 4. Parameters

Define parameters in **Blueprint & Build → Parameters**:

| Name | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `report_month` | string | `2026-11` | Reporting period, `YYYY-MM` |
| `input_dir` | string | `data` | Folder containing source extracts |

Use them in two different places:

- **Canvas text:** `{{report_month}}` is substituted in text layers, table cells, and frame notes.
- **Pipeline config:** `${report_month}` is substituted in paths, SQL, URLs, filters, and other config strings.

The engine also supports `{{meta.name}}` and `{{today}}` in canvas text.

## 5. Binding a dataset to a layer

In **Design**, select a KPI, table, or chart and open the right **Data** tab.

### KPI

```json
{
  "dataset": "division_scorecard",
  "column": "headcount",
  "agg": "sum",
  "format": "{:,.0f}"
}
```

Aggregations: `sum`, `avg`, `count`, `min`, `max`, `first`, `last`.

### Table

```json
{
  "dataset": "division_scorecard",
  "columns": ["division", "headcount", "retention"],
  "limit": 10
}
```

Blank `columns` means "all columns". Keep slide tables small; use a `sheet` frame for the full detail.

### Chart

```json
{
  "dataset": "attrition_trend",
  "categoryColumn": "month",
  "valueColumns": ["voluntary", "involuntary"]
}
```

The chart's **Edit data…** dialog holds a static fallback for design time. The binding replaces it when the pipeline runs.

## 6. Build with the pipeline

In **Blueprint & Build**:

1. Keep **Run ELT pipeline & apply bindings** checked.
2. Select formats.
3. Click **Build Selected**.

The engine runs the graph, applies bound values, and renders every enabled frame. The output folder is:

```text
workspace/output/<slug>/
```

For a deterministic CLI build:

```bash
PYTHONPATH=engine .venv/bin/python -m blueprint_studio build \
  examples/workforce.blueprint.json \
  --out dist/workforce \
  --formats pdf,pptx,docx,xlsx,html,markdown
```

To run the generated pipeline independently:

```bash
PYTHONPATH=engine python -m blueprint_studio pipeline \
  examples/workforce.blueprint.json \
  --param report_month=2026-12
```

## 7. Production patterns

### Replace an inline sample with a real extract

Keep the same relation name and output columns, then swap the node:

```text
inline sample  →  csv / parquet / excel / sql_db
```

If the columns stay stable, KPI, table, and chart bindings do not need to change.

### Separate raw, checked, and published data

```text
raw_extract → checked_data → business_rollup → published_dataset
```

This makes quality failures easy to isolate and gives the AI/developer a clear contract.

### Use a stable naming convention

- Raw: `*_raw`
- Checked: `*_checked`
- Business logic: `*_rollup`, `*_summary`
- Published: plain business names, such as `division_scorecard`

### Keep secrets out of the blueprint

Use `env:DATABASE_URL` rather than embedding credentials. The engine resolves `env:` references at runtime. Do not commit credentials or connection strings to the repository.

### Make time explicit

Pass a reporting period parameter through the pipeline and the canvas:

```text
{{report_month}}  → displayed in the document
${report_month}   → used in a path or SQL filter
```

## 8. Troubleshooting

| Problem | Likely cause | Fix |
| :--- | :--- | :--- |
| Dataset not listed in Design → Data | No publish node, or publish node has no input | Add/repair the publish node and run the preview. |
| `{{input}}` unresolved | The SQL node has no incoming edge | Connect the primary input first. |
| Pipeline works in preview but not in the build | Build has **Run ELT pipeline** unchecked | Enable it or run the pipeline first. |
| Column not found | Renamed or missing upstream column | Inspect the preview columns and update the binding. |
| KPI shows the wrong number | Wrong aggregation or duplicate rows | Check the dataset row count and use `dedupe` or a better aggregate. |
| File path works in one place but not another | Relative path resolved from a different working directory | Use paths relative to the project root or absolute paths from a parameter. |
| SQL DB extract fails | Missing driver or environment variable | Install the driver and confirm the `env:` variable is set. |
| Python node fails | Function name or signature is wrong | Define `def transform(df, params):` and return a DataFrame. |

Next: [AI Blueprint Guide](AI_BLUEPRINT_GUIDE.md) to turn the design and pipeline into a reliable AI handoff.

# Blueprint Studio — End-to-End Process

_From data scripts to a scheduled, reproducible report — without redesigning the document._

## The outcome

You have a report that already looks right: last month's board brief, the workforce deck, the Excel pack leadership actually reads. Blueprint Studio's job is not to redesign it. Its job is to make it **reproducible**: link every number, table, and chart in that document to data you control, parameterize it (this month, that population, those filters), and hand the whole thing to a scheduler so next month's edition builds itself.

The document is the template. Your Python is the foundation. The Studio is the linking layer in between.

```text
┌─────────────────┐   ┌──────────────────┐   ┌─────────────────┐
│ 1. FOUNDATION   │   │ 2. WORKBENCH     │   │ 3. LINKING      │
│ your Python /   │──▶│ load document,   │──▶│ bind elements   │
│ SQL → tidy-long │   │ identify elements│   │ to data sources │
│ tables          │   │                  │   │ (Python does it)│
└─────────────────┘   └──────────────────┘   └────────┬────────┘
                                                      │
┌─────────────────┐   ┌──────────────────┐   ┌────────▼────────┐
│ 6. AIRFLOW      │   │ 5. BLUEPRINT +   │   │ 4. THEME        │
│ schedule: data  │◀──│ WORKFLOW         │◀──│ (optional,      │
│ scripts, then   │   │ parameterized,   │   │ after linking)  │
│ workflow        │   │ reproducible     │   │                 │
└─────────────────┘   └──────────────────┘   └─────────────────┘
```

Two principles govern every stage:

- **Data first, design last.** The data contract is settled before the document is opened. Styling is an optional layer applied after linking — never a prerequisite.
- **Never re-render what you can refill.** A document that goes through a design makeover never comes back 1:1. So the original file stays the template, and Python replaces values in place. Fidelity is preserved by construction, not scored after the fact.

---

## Stage 1 — Foundation: data scripts that produce tidy-long tables

**You write:** Python scripts (or SQL) that pull from your sources — database, warehouse, files — and land analysis-ready tables.

**The contract — tidy-long, Excel-friendly:**

- **One row per observation; one column per variable.** No merged cells, no pivot-shaped output, no formatting baked into values.
- **A stable grain, declared per table** (e.g., _one row per employee per month_), with explicit key columns.
- **Typed columns:** dimension columns as clean categoricals (`department`, `location`, `job_family`); measure columns as typed numbers (`headcount`, `attrition_rate`) — never numbers stored as text, never units embedded in values.
- **A `period` column** (month/quarter) on every fact table. This is what makes parameterization possible later: "run for `2026-12`" is a filter, not a rewrite.
- **Excel-friendly** means a human can open the table in Excel and pivot it without cleaning. If it pivots cleanly, it binds cleanly.

**Two ways in:**

| Route | When | Shape |
| :--- | :--- | :--- |
| **Your scripts, external** | You already have Python/SQL that builds the tables | Scripts write tidy tables (CSV/Parquet/DuckDB/Excel) to a known location; Studio ingests them as published datasets |
| **Data Flow page, internal** | The transformation is simple enough to draw | Extract → Transform → Quality → Load → Publish graph in Studio compiles to a standalone `pipeline.py` (DuckDB + pandas) that produces the same tidy tables |

Either way, the output is identical in kind: **published datasets** — named, profiled (types, nulls, distincts, sample rows), and ready to bind. The Data Flow page and your scripts are two producers of one contract, not two systems.

**Stage 1 produces:** named tidy-long datasets + their grain/period declaration. Nothing document-specific yet.

---

## Stage 2 — Workbench: load the document, identify the elements

**You do:** open the existing document (PPTX, DOCX, XLSX, PDF, HTML) in the Workbench.

**The app does:** walks the document and identifies its elements — KPI figures, tables, charts, text blocks, images — and presents them as a list of linkable components, each with a stable identity (page/slide, position, current value, type).

This is identification, not conversion. The goal is an inventory: _here are the 23 things in this document that could be driven by data._ Elements you don't link stay exactly as they are.

**The Design page's role here is narrow and deliberate:** it is a visual index into the Workbench. It shows _which_ element you are about to link, in context, and lets you add an element if the document is missing one. It is not where the document gets redesigned. If you find yourself nudging layout to make an import look right, the process has gone wrong — go back to the original file.

**Stage 2 produces:** an element inventory for the document, each element addressable by a stable ID.

---

## Stage 3 — Linking: bind elements to data (the centerpiece)

**You do:** for each element, pick its data source — a published dataset from Stage 1, whether it came from your scripts or the Data Flow page — and declare how the element reads from it.

**Python does the linking** at build time, in the cleanest way available for that format: native chart data replacement in PPTX, cell/range writes in XLSX, run-level text replacement in DOCX — always editing the original document's structures, never re-drawing the page. The document that comes out is the document that went in, with new values.

### The binding contract

Every link is a declarative binding. A binding says _what_ an element shows, never _how_ it is drawn:

```json
{
  "element_id": "slide3.kpi.attrition_rate",
  "source": "workforce_monthly",
  "filter": { "period": "${period}", "department": "All" },
  "measure": "attrition_rate",
  "aggregate": "weighted_mean",
  "format": { "type": "percent", "decimals": 1 },
  "fallback": "error"
}
```

- **`element_id`** — the stable identity from Stage 2. Bindings survive re-opening the document because they address elements, not pixels.
- **`source`** — a published dataset name from Stage 1. External script output and Data Flow output are interchangeable here.
- **`filter`** — dimension selections, including parameter references (`${period}`). This is where "monthly" lives.
- **`measure` + `aggregate`** — which column, and how rows collapse to the element's grain (sum, mean, weighted mean, latest, count). Tables and charts bind the same way, with row/column dimension declarations instead of a single aggregate.
- **`format`** — presentation of the value (percent, currency, decimals, date), applied by Python at write time so the stored data stays numeric.
- **`fallback`** — what happens when the data is missing or empty: fail the build loudly (`error`, the default), keep the original value, or write a placeholder. Silent stale numbers are the one unacceptable outcome.

Text elements bind too: narrative placeholders (`"Headcount grew {headcount_delta} in {period_label}"`) resolve from the same datasets, so the words and the numbers can never disagree.

**Stage 3 produces:** a linked document definition — original file + element inventory + bindings. Still no new design.

---

## Stage 4 — Theme (optional, after linking)

Once the document is linked and reproducing correctly, you _may_ apply a theme: extract colors, fonts, and type scale from a corporate sample (PPTX/DOCX/XLSX/PDF/HTML) into `theme.json` + `THEME.md`, and map the document's literal colors to theme tokens.

Order matters. Theming before linking couples styling decisions to a document that doesn't reproduce yet. Theming after linking is a pure presentation layer: swap the theme, rebuild, and every value is identical — only the look changes. Skipping this stage entirely is a fully supported path; the original document's own styling is a perfectly good theme.

**Stage 4 produces:** optionally, a theme applied to the linked document.

---

## Stage 5 — Blueprint + workflow: parameterize and package

**Build** compiles the linked document into two artifacts:

- **The blueprint** — the machine- and AI-readable specification of the report: `blueprint.json` (elements + bindings), `BLUEPRINT.md` (human/AI-readable spec), `THEME.md` if themed. This is the document's recipe, readable by a person, an AI agent, or a future you.
- **The workflow** — a self-contained, reproducible run directory: `pipeline.py` (builds/refreshes the tidy tables), `build_all.py` (links data into the document, writes every output format), `verify_workflow.py` (checks outputs against expectations), an agent runbook, and SHA-256 manifests so any run can be audited against what produced it.

### The parameterization model

Parameters are declared once, at the workflow level, and flow everywhere:

```yaml
parameters:
  period:        { type: month,   required: true }        # e.g. 2026-12
  population:    { type: string,  default: "All" }
  output_formats:{ type: list,    default: [pptx, pdf] }
```

- The **data scripts** receive parameters as arguments/environment, so Stage 1 tables are built for the requested period — or built once at full grain and filtered by bindings. Either is valid; declare which.
- The **bindings** reference parameters (`${period}`), resolved at build time.
- The **outputs** are named from parameters (`workforce-brief-2026-12.pptx`), so editions never overwrite each other.

A run with different parameters is a different edition of the same report — no document editing, no script editing.

**Stage 5 produces:** a parameterized workflow directory that reproduces the report on demand: `build_all.py --period 2026-12`.

---

## Stage 6 — Airflow: schedule the whole chain

Finally, orchestration. Airflow owns _when_; Blueprint Studio owns _what_. The DAG mirrors the process stages exactly:

```text
data_scripts ──▶ publish_datasets ──▶ blueprint_workflow ──▶ verify ──▶ deliver
 (your Python/    (tidy tables        (build_all.py          (checks    (file share /
  SQL loads)       land, profiled)     --period {{ ds }})     pass)      email / Teams)
```

- **`data_scripts`** — your Stage 1 Python/SQL, run as ordinary Airflow tasks (`PythonOperator`/`BashOperator`). These are _your_ scripts; Studio doesn't need to know how they work, only where their tidy tables land.
- **`publish_datasets`** — the tables are registered/profiled so bindings resolve against fresh data, and a data-quality gate can fail the run before a bad report is built.
- **`blueprint_workflow`** — runs the Stage 5 workflow with parameters derived from the schedule (`period` from the logical date), producing the edition for that month.
- **`verify`** — output checks (values present, no fallback placeholders, file integrity) gate delivery.
- **`deliver`** — wherever the report goes.

Because parameters flow from the schedule, the monthly report is a DAG with a monthly cron and no human in the loop. A backfill is the same DAG with past logical dates — each edition rebuilds from its own period's data.

**Stage 6 produces:** the report, on schedule, with an audit trail from raw data to delivered file.

---

## The whole thing, in one breath

Write Python that lands tidy-long tables (or draw the flow and let Studio compile it). Open the report you already trust; let the Workbench inventory its elements. Link elements to datasets with declarative bindings; Python refills the original document so it stays true to itself. Theme it later, if ever. Compile a parameterized blueprint + workflow. Let Airflow run data first, document second, every month.

**Data first. Document as template. Design last. Schedule everything.**

---

## Related guides

- [Workbench](WORKBENCH.md) — template-first intake, slot extraction, and manifest contract
- [Python Workflow Guide](PYTHON_WORKFLOW_GUIDE.md) — Extract → Transform → Quality → Load → Publish data flows
- [Document Workflow](DOCUMENT_WORKFLOW.md) — local workflow packaging, `ai_answers.json`, and SHA-256 verification
- [Portable Apache Airflow Integration](AIRFLOW.md) — swappable Airflow profiles, DAG export, and live run triggers
- [AI Blueprint Guide](AI_BLUEPRINT_GUIDE.md) — `BLUEPRINT.md`, `THEME.md`, and agent build contracts
- [Gap Review & Refactoring Plan](GAP_REVIEW_END_TO_END.md) — execution-verified audit against this process with P0–P2 fixes and acceptance tests

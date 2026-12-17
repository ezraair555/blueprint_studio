# Blueprint Studio — Gap Review & Refactoring Prompt (End-to-End Vision)

_Verified Dec 16, 2026. **Status: Phases 1–6 implemented and verified** against live codebase, documentation, and expanded test suite (`32` test files). Companion to [`docs/END_TO_END_PROCESS.md`](END_TO_END_PROCESS.md)._

---

## Verdict in one paragraph

The skeleton of the vision exists — Workbench slot inventory, declarative bindings, published datasets, global data rules (`data_rules.py`), a reproducible workflow bundle, and real Airflow DAG generation — but the two load-bearing ideas are inverted in the current code. **(1)** The document is not refilled in place; it is extracted into blueprint JSON and re-rendered from scratch, so fidelity depends on a lossy importer — exactly the design makeover the vision rejects. **(2)** Your own Python/SQL foundation is not a first-class layer; data must be built inside Studio's ELT graph, in wide shape, because tidy-long is neither a documented contract in `docs/SCHEMA.md` nor supported by the binding model. Airflow chaining exists but runs Studio's generated pipeline rather than registered external data scripts, and its bundle builder overwrites `build_all.py` with a stripped wrapper that drops parameter overrides, AI answers, QA, and `run_manifest.json` while invalidating `workflow_manifest.json`. Everything else is fixable detail; those three are architecture.

**Severity key:** **P0** = vision-breaking · **P1** = will bite in monthly production use · **P2** = correctness/robustness/security debt.

---

## Ground truth & baseline (verified by execution)

- **Canonical process doc:** [`docs/END_TO_END_PROCESS.md`](END_TO_END_PROCESS.md) (authoritative schema contract: [`docs/SCHEMA.md`](SCHEMA.md)).
- **Current test suite:** `28` test files under `engine/tests/` (`201 passed`, `0 failed`).
- **Recently added capability to preserve & extend:** Global data rules (`engine/blueprint_studio/data_rules.py`, `GET/PUT /api/data-rules` in `server.py`, wired into `bundle.py`, `render/markdown.py`, `workflow.py`, `agent.py`; `3` passing tests in `test_data_rules.py`). Currently **not** wired into `workbench.py` or `airflow.py`.
- **Doc-vs-code syntax mismatch to resolve:** `docs/END_TO_END_PROCESS.md` uses `${period}` in binding JSON, while `docs/SCHEMA.md`, `model.py:substitute_text`, `bind.py`, and `examples/workforce.blueprint.json` use `{{param}}` (and `pipeline/codegen.py` also substitutes `${param}`). Standardize and accept both or document one canonical syntax across `SCHEMA.md`, `END_TO_END_PROCESS.md`, `model.py`, `bind.py`, and `pipeline/codegen.py`.

---

## Stage 1 — Foundation: your Python/SQL → tidy-long tables

**Exists:** An in-Studio ELT graph (`engine/blueprint_studio/pipeline/codegen.py`, `runner.py`): extract ops (`csv`/`parquet`/`excel`/`json`/`duckdb`/`sql_db`/`http_json`/`inline`), transforms (SQL, filter, join, aggregate, group_by, dedupe, embedded Python, validate), publish nodes whose name = dataset name, profiling/preview/dry-run. Blocks (`blocks.py`) freeze subgraphs for reuse. Global rules live in `data_rules.py`.

**Missing / partial (verified):**
- **P0 — Tidy-long is not a contract anywhere.** No canonical schema (`period`, dimensions, `metric`, `value`, `unit`, declared grain) in `docs/SCHEMA.md` or default `data_rules.py`, no multi-column grain uniqueness validation (validate `unique` in `codegen.py:L688` is single-column only), and no `pivot`/`unpivot` op (`0` matches in `codegen.py`). Worse, bindings assume wide: `metrics.py:compute_metrics()` (`L135`) has zero `filter`/`period`/`where` support, so a tidy `metric_name`/`value` table cannot feed a KPI without a hand-written SQL pivot per metric; charts assume category + multiple value columns; `dataflow_infer.py` generates wide shapes from sample rows.
- **P0 — External scripts are second-class.** No Python _extract/source_ op (embedded Python transform requires an upstream DataFrame), no script path/module registration, no `.sql` file reference (queries live as strings in blueprint JSON), no source registry with declared outputs/schema/owner/cadence. Blocks are copy-expand, not live references, and `blocks.py:save_block()` (`L188`) writes `"outputs": [{"name": ..., "columns": []}]`, so schema guarantees are nil.
- **P1 — Published datasets are ephemeral.** In-memory `dict[str, DataFrame]` only; no persistence, version, hash, run timestamp, or parameter snapshot. Durability needs an explicit load node decoupled from publish.
- **P1 — Excel-friendliness is thin:** single sheet by name, no named ranges/tables, no header offset, no multi-sheet publish, no type contract.
- **P1 — Global data rules not yet connected to Workbench/Airflow:** `data_rules.py` is wired into `workflow.py`/`bundle.py`/`agent.py` but has `0` references in `workbench.py` and `airflow.py`.
- **P2 — Logic hazards (verified):**
  - `codegen.py:L21,149,736`: `_safe_ident` normalization unchecked for collisions (raw UI names vs normalized relation names).
  - `codegen.py`: `dedupe` uses `DISTINCT ON` with no `ORDER BY` (arbitrary survivor); `join` uses `SELECT *` (duplicate columns).
  - `codegen.py:L692–700`: validate `range` splits string args on `..` or `,`, not `-` — so `"0-1"` parses to no bounds and passes silently; unknown check types also pass silently.
  - Every node always executes on Studio "Run" (including load side-effects); `studio/js/flow.js:fallbackCode()` silently passes through unsupported ops.

---

## Stage 2 — Workbench: load document, identify elements

**Exists:** `workbench.py:extract_slots()` (`L512`) dispatches by extension to PPTX/DOCX/XLSX/PDF slot extractors; PPTX walks groups, detects tables/charts/pictures/OLE, classifies text, attaches nearest metric labels. UI (`studio/js/workbench.js`) presents a page-grouped slot inventory with linked counts and inspector — matches the vision well.

**Partial / logic issues (verified):**
- **P1 — Classification is crude.** Whole-shape text only: purely numeric → metric; ≥8 chars → text; shorter dropped. Mixed labels (`"Revenue: $1.2M"`) become narrative; years/dates/page numbers become metrics; no run-level slots within a shape. Silent cap at `MAX_SLOTS = 400` (`workbench.py:L43,526,2493`).
- **P1 — DOCX/XLSX/PDF slot models are weak:** DOCX bbox is synthetic flow layout (`page=1`); XLSX is one whole-sheet table slot + headline metrics from rows 1–2 only; PDF has no table/chart slots.
- **P1 — Slot↔node tagging is greedy bbox matching** (`workbench.py:tag_nodes()`, `L552`). Untagged slots get no `workbenchSlotId`, and `_bake_values()` (`L2840`) writes only to tagged nodes — **a linked-but-untagged slot silently produces no output change.** Grouped shapes also risk coordinate mismatch against `importer.py:_walk_shapes()` (`L226`).
- **P2:** New Design elements only become Workbench slots if they classify or already carry `bind`/`aiText`.

---

## Stage 3 — Linking: bind elements to data, document stays true to original

**Exists:** Declarative bindings synced via `workbench.py:_sync_blueprint_dataflow()` across manifest slot, `slot.binding`, and blueprint `node.bind` (`docs/SCHEMA.md` §1.4, consumed by `bind.py:apply_bindings()`). Manual linking plus `generate_wiring()` auto-matching; Data Flow published datasets and uploaded files usable as sources.

**Missing / logic issues (verified):**
- **P0 — The original document is never refilled in place; build re-renders from blueprint JSON.** `workbench.py:ingest_template()` (`L640,664`) stores `template/template_master{ext}` untouched — and `build_project()` (`L2676`) never mutates a copy of it. Instead it bakes values into blueprint JSON and calls `render_format()` (`L2736`), which builds from scratch (`Presentation()`, `Document()`, `Workbook()`). There is no in-place OOXML substitution anywhere. **This is the single largest divergence from [`docs/END_TO_END_PROCESS.md`](END_TO_END_PROCESS.md)** — "Python refills the original" requires an in-place refill build path (native PPTX chart-data/table-cell/run-level text replacement, XLSX cell/range writes via `load_workbook`, DOCX run/table replacement against a copy of `template_master`), with full re-render reserved for cross-format export.
- **P1 — Two binding engines & two `pipeline.py` CLIs that diverge:**
  - Workbench-generated `pipeline.py` (`workbench.py:L1246–1247`) accepts `--params <JSON>` and `--param k=v` and drives `SLOT_SPECS` directly; `build_project()` does not pass datasets into `render_format()`, leaving `node.bind` inert there.
  - Data Flow codegen `pipeline.py` (`pipeline/codegen.py:L786–796`) emits per-parameter `--<param-name>` flags only (no `--params <JSON>`), and `bind.py:apply_bindings()` has no period/filter selector and ignores `chartType`.
  - Unify onto one binding engine and one uniform `pipeline.py` CLI contract (`--params <JSON>` + repeatable `--param k=v`).
- **P1 — Binding expressiveness & silent-failure gaps:**
  - Charts bind a single value column; text elements cannot bind to dataset columns via `{placeholder}` resolution (only AI narrative), so prose and numbers can disagree.
  - No `filter`/dimension selector in node bindings; no `fallback` policy (`error` / `keep` / `placeholder`).
  - `workbench.py:L2739`: render exceptions are caught and tucked into `manifest["report"]["render_error"]` while `build_project()` still returns `ok: True`.
- **P1 — Auto-wiring overreach:** Table/visual slots default to `tables[0]` and first columns; every text slot auto-links; metric matching fits legacy values within 2% (risk of coincidental column match); unknown table name falls back to first dataset instead of erroring.
- **P2:** Format conversion loses decimal precision; image slots replaced by chart PNGs; Workbench never sets `bind.metric`, bypassing certified-metric lineage.

---

## Stage 4 — Theme after linking (optional)

**Exists:** Post-linking theme swap (`theme_override`), token resolution (`token:<key>`) at render time, and `POST /api/theme/tokenize` (`server.py:L1103–1109` → `theme/extract.py:map_colors_to_tokens()`).

**Partial (verified):**
- **P1 — Theme is extracted and applied at ingest by default** (`workbench.py:L672–676`: `extract_theme` → `normalize_theme` merges over Blueprint Default; extracted `theme.logo` can overlay onto imported layout), contradicting "optional, after linking".
- **P1 — Imported nodes keep hardcoded hex/fonts** unless `/api/theme/tokenize` is explicitly run. Once Stage 3 uses in-place refill on `template_master`, the original document's styling _is_ the default theme, and theming becomes a genuinely optional overlay.

---

## Stage 5 — Blueprint + workflow, parameterized

**Exists:** Strong foundation in `workflow.py:prepare_workflow()` (`L926`) and `run_workflow()` (`L1145`): emits blueprint/theme JSON, `pipeline.py`, `build_all.py`, vendored engine, governance docs (`BLUEPRINT.md`, `THEME.md`, `DATA_RULES.md`, constitution/spec/tasks/checklist), agent runbook, `verify_workflow.py`, SHA-256 `workflow_manifest.json`, and `run_manifest.json`.

**Partial / logic issues (verified):**
- **P1 — Parameters are declared but untyped and unvalidated.** `type` is documentary; no coercion, requiredness, allowed-values, or unknown-parameter checks; CLI values remain raw strings; `sql_db` params are string-interpolated instead of bound parameters.
- **P1 — Flagship example's `report_month` parameter is cosmetic (verified).** In `examples/workforce.blueprint.json`, `report_month` appears `6` times in labels/titles and `0` times in pipeline `filter`/`sql` nodes (`p2`, `p7`). Changing `--param report_month` relabels outputs without changing aggregates.
- **P1 — Parameterized source paths are not bundled** (`workflow.py:collect_blueprint_sources()`, `L140`, skips parameterized paths); missing/remote sources only warn and `prepare_workflow()` still returns `ok: True` (only `agent.py:bundle(strict=True)` enforces checklist blocking).
- **P2:** Unpinned `>=` requirements, no lockfile/font manifest; `prepare_workflow()` does not clean stale files in existing output dirs; `blueprint.json` copied without credential redaction; QA/metrics recorded without gating success; Data Flow UI does not pass parameter overrides.

---

## Stage 6 — Airflow orchestration

**Exists:** `airflow_graph.py` canonical graph + Mermaid two-way sync; `airflow.py:generate_dag_code()` emits real Airflow DAGs (AST-checked, local `--local` dry-run without Airflow), bundle ZIPs, server profiles (`workspace/airflow_profiles.json`), REST API control, and Studio UI. `10` passing tests in `test_airflow.py`.

**Missing / logic issues (verified):**
- **P0 — External data scripts are not a first-class DAG step.** The DAG runs Studio's generated `pipeline.py`. `python` task cards are no-ops reporting `ok: True`; `bash` cards (`airflow.py:L953–955`) don't bundle script files, pass workflow parameters/env, or enforce output dataset contracts.
- **P0/P1 — Airflow bundle prep breaks the workflow contract (verified).** `airflow.py:L1191–1240,1258–1260` (`_ensure_build_all_accepts_params`) overwrites `build_all.py` with a stripped wrapper that calls `apply_bindings(bp, datasets)` without `param_overrides`, ignores `ai_answers.json`, skips metrics/QA, writes no `run_manifest.json`, defaults formats to `pdf,pptx`, reruns `pipeline.py` inside `build_all.py` (double execution of ELT/load side-effects), and invalidates `workflow_manifest.json` so `verify_workflow.py` fails.
- **P1 — Stub task kinds silently succeed (verified in `airflow.py:L944–960`):** `branch` unconditionally returns `passed: True`; `sensor` is a single `Path.exists()` check (no poke/timeout/freshness); `notify` sends nothing; missing `pipeline.py` skips as success; `publish` can copy stale files or succeed with zero artifacts.
- **P1 — Parameter & schedule bugs:** UI trigger sends literal `{{ ds[:7] }}` strings overriding Airflow macro expansion; `task_resolve_params` ignores Airflow `context["params"]`; macros lack prior-month / period-end helpers (a 1st-of-month DAG defaults to the _current_ month); configured timezone is not applied via `pendulum` (`0` refs to `pendulum` in `airflow.py`); cron strings are unvalidated.
- **P1 — Security (verified):**
  - `server.py:L410–414` & `L533–534`: `/airflow-files/` is **not** included in the authenticated prefix tuple in `do_GET()`, allowing unauthenticated download of Airflow bundle ZIPs whenever the server is reachable.
  - `workspace/airflow_profiles.json` stores passwords/tokens in plaintext; generated DAG embeds full graph config (risking secret leakage); subprocesses inherit worker env with no timeout.
- **P2:** Deploy is manual ZIP upload for MWAA/Composer/Astronomer; no per-task retries/timeouts/pools/trigger rules; `agent.py` exposes no Airflow commands.

---

## Prioritized Implementation Plan (Prompt Order)

Work strictly in this order. Keep the existing `201` pytest tests passing after every phase, add the new acceptance tests listed below, and update `docs/SCHEMA.md`, `docs/END_TO_END_PROCESS.md`, `docs/WORKBENCH.md`, `docs/AIRFLOW.md`, `docs/DOCUMENT_WORKFLOW.md`, and `docs/AGENT_INTERFACE.md` in the same change whenever a contract changes.

### Phase 1 (P0) — In-place refill build path
- Add a native refill path in `workbench.py` / `engine/blueprint_studio/refill/` that copies `template/template_master{ext}` and updates bound elements in place:
  - **PPTX:** native chart workbook/series XML replacement, table cell updates, run-level text replacement preserving slide masters, shapes, and formatting.
  - **XLSX:** `openpyxl.load_workbook` cell/named-range writes preserving formulas/styles on untouched sheets/cells.
  - **DOCX:** run-level text and table cell updates preserving document styles/headers/footers.
- Keep full `render_format()` strictly for cross-format exports (e.g., PPTX template → PDF/HTML/Markdown) or canvas-originated projects.
- **Acceptance tests (`test_workbench.py` / new `test_refill.py`):**
  1. Ingest a styled PPTX with a native chart, table, KPI text, and an untouched custom shape/master; bind new dataset values; build → assert output PPTX preserves untouched slide master/shape XML verbatim while chart series, table cells, and KPI text reflect updated values.
  2. Repeat for XLSX (untouched formula cell + bound data cell) and DOCX (untouched header/style + bound run/table cell).

### Phase 2 (P0) — Tidy-long as the foundation contract & unified binding engine
- Define the canonical tidy-long contract (`period`, dimensions, `metric`, `value`, `unit`, declared `grain`) in `docs/SCHEMA.md`, `docs/END_TO_END_PROCESS.md`, and default `data_rules.py`.
- Add `filter` (including parameter refs, supporting both `${param}` and `{{param}}`), `measure`, `aggregate`, `format`, and `fallback` (`error` default | `keep` | `placeholder`) to `bind.py:apply_bindings()` and `metrics.py:compute_metrics()`.
- Add text `{placeholder}` resolution from bound datasets so prose and numbers stay synchronized.
- Add `pivot` / `unpivot` transforms and multi-column `unique` grain validation to `pipeline/codegen.py` & `runner.py`.
- Unify Workbench `SLOT_SPECS` execution and `bind.py:apply_bindings()` into one binding engine and unify `pipeline.py` CLI flags (`--params <JSON>` + repeatable `--param k=v`) across both `workbench.py` and `pipeline/codegen.py`.
- **Acceptance tests (`test_tidy_binding.py`, `test_data_rules.py`):**
  1. Tidy-long table (`period, department, metric, value`) feeds KPI, multi-series chart, table, and narrative `{placeholder}` without hand-written SQL pivots.
  2. Multi-column grain uniqueness check fails loudly on duplicate composite keys.
  3. Both `pipeline/codegen.py` and `workbench.py` generated `pipeline.py` accept `--params '{"period":"2026-12"}'` and `--param period=2026-12`.

### Phase 3 (P0) — External script registration & Airflow first-class tasks
- Add a first-class external source manifest (script path/module or `.sql` file, declared output datasets + schema/grain, accepted parameters, cadence) in Studio, Workbench, and `docs/SCHEMA.md`.
- Register external script outputs as published datasets with provenance (source script hash, run timestamp, parameters, row count, schema).
- Wire `data_rules.py` into `workbench.py` and `airflow.py` bundles.
- Bundle registered scripts into Airflow payloads and run them as real upstream DAG tasks before `publish_datasets` / `blueprint_workflow`.
- **Acceptance tests (`test_external_sources.py`, `test_airflow.py`):**
  1. Register an external Python script that writes a tidy Parquet/CSV for `--period`; run Studio + Airflow `--local` DAG → script executes first, output registers as published dataset with provenance, document builds with that period's numbers.

### Phase 4 (P0/P1) — One `build_all.py` & intact workflow manifests under Airflow
- Remove `airflow.py:_ensure_build_all_accepts_params()` wrapper replacement; make canonical `workflow.py` `build_all.py` natively accept `--params <JSON>`, `--param k=v`, `--skip-pipeline` (so Airflow doesn't double-run ELT), `--ai-answers`, and `--formats`.
- Preserve `param_overrides`, `ai_answers.json`, certified metrics, QA checks, and `run_manifest.json` identically locally and under Airflow.
- Re-compute or verify `workflow_manifest.json` after Airflow payload assembly so `verify_workflow.py` passes inside the extracted Airflow bundle ZIP.
- **Acceptance tests (`test_airflow.py`, `test_workflow.py`):**
  1. Extract generated Airflow bundle ZIP → `verify_workflow.py` exits `0`.
  2. Run DAG `--local --param report_period=2026-12` with `ai_answers.json` → `run_manifest.json` exists, parameter-bound text updates, AI answers apply, and `pipeline.py` executes exactly once (verified via sentinel/counter).

### Phase 5 (P1) — Fail loudly, typed parameters, & working flagship example
- **Fail loudly:**
  - Linked-but-untagged Workbench slot fails build instead of silently no-oping.
  - `build_project()` returns `ok: False` on `render_error` or missing data when `fallback == "error"`.
  - Unknown dataset/table/parameter raises an error instead of falling back to `tables[0]` or literal `${foo}`.
  - Airflow `branch`, `notify`, `sensor`, and `python` nodes either execute real logic (with timeout/freshness) or raise `NotImplementedError` / fail validation at DAG generation time — never silently return `ok: True`.
  - Zero-artifact `publish` fails loudly.
- **Typed parameters & schedule correctness:**
  - Coerce and validate declared `type` (`month`, `date`, `int`, `float`, `string`, `list`), `required`, and `allowed` values end-to-end; use SQL bind parameters for `sql_db`.
  - Add prior-month / period-end macros (`prev_month`, `month_end`), apply configured timezone via `pendulum`, validate cron expressions, fix UI trigger literal-macro bug, and read `context["params"]`.
- **Fix flagship example:** Update `examples/workforce.blueprint.json` so `report_month` actually filters pipeline rows and produces measurably different KPI/table/chart values for two different months.
- **Theme-after-linking default:** Do not overwrite imported styling with Blueprint Default tokens or stamp logos during Workbench ingest unless theming is explicitly applied.
- **Acceptance tests (`test_workflow.py`, `test_airflow.py`, `test_workbench.py`):**
  1. `workforce.blueprint.json` built for two distinct `report_month` values produces different numeric KPIs.
  2. Invalid parameter type, missing required parameter, unknown table, untagged linked slot, and empty `publish` all fail with non-zero exit / `ok: False`.
  3. Airflow DAG honors timezone, `context["params"]`, and `prev_month` macro; stubbed/unconfigured `branch` or missing sensor target fails.

### Phase 6 (P2) — Robustness & security sweep
- **Security (treat as P1 if exposed beyond loopback):**
  - Add `"/airflow-files/"` to the authenticated prefix tuple in `server.py:do_GET()` (`L411`).
  - Redact secrets/tokens from generated DAGs, exported bundles, and `blueprint.json`; move Airflow profile credentials to OS keyring / env-var references instead of plaintext `workspace/airflow_profiles.json`.
  - Enforce subprocess timeouts and sanitized environment in Airflow/pipeline runners.
- **Correctness:**
  - Detect `_safe_ident` relation-name collisions; add explicit `ORDER BY` to `dedupe`; disambiguate `join` columns; fix `validate` range `"0-1"` parsing and reject unknown check types; clean stale files before `prepare_workflow()` / `publish`; expose Airflow commands in `agent.py`.
- **Acceptance tests (`test_server.py`, `test_airflow.py`, `test_dryrun.py`):**
  1. Unauthenticated `GET /airflow-files/<bundle>.zip` returns `401 Unauthorized`; authenticated request returns `200`.
  2. `validate` range `"0-1"` rejects `1.5`, unknown check fails, and colliding relation names raise an error.

---

## Verification checklist for any refactoring run

```bash
cd /home/lucas/Applications/BlueprintStudio
# 1. Full unit + integration regression suite (baseline: 201 passed)
PYTHONPATH=engine .venv/bin/pytest -q

# 2. Agent & CLI smoke check
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.agent describe --pretty

# 3. Verify markdown doc links across docs/ and README.md
```

# Blueprint Studio — Local Document Workflow

> **Template-first overview:** For the full 6-stage lifecycle (Foundation → Workbench → Linking → Theme → Blueprint + Workflow → Airflow), start with [End-to-End Process](END_TO_END_PROCESS.md).

Blueprint Studio separates **layout design**, **data computation**, **theme styling**, and **AI narrative drafting** into one reproducible local loop. Every document run produces exact artifacts and SHA-256 manifests so a monthly deck, report, or workbook can be regenerated or verified without guessing what changed.

## The End-to-End Loop

```
Design + Data Flow + Theme
  -> Prepare Agent Workflow
  -> run pipeline.py for data
  -> agent writes ai_answers.json
  -> build_all.py --ai-answers ai_answers.json
  -> final document + run_manifest.json
```

You can run this entire loop from the **Local Document Studio UI** (`http://127.0.0.1:8050/` via `launchers/Start-BlueprintStudio.ps1` on Windows, or `http://127.0.0.1:8765/` via `run_studio.py` / `./start_studio.sh`), or completely headlessly from the CLI and agent interface.

---

## 1. Start from Scratch or an Uploaded Document

### Option A — Start from scratch
1. Open the **Design** workspace and create frames (`F`) with explicit roles (`slide`, `page`, `web`, `sheet`).
2. Add text, KPI cards, tables, charts, images, and icons.
3. For narrative sections that an AI agent will draft each reporting period, enable **AI Text Brief** on the text/box/note layer and fill in the prompt, context, target answer, and criteria.

### Option B — Start from an uploaded file
1. Click **Import** (or drag and drop a `.pptx`, `.potx`, `.docx`, `.dotx`, `.xlsx`, `.xltx`, `.csv`, `.html`, or `.pdf` onto the Design stage).
2. Review the **Import Report** modal to see exact element counts, warnings, and any approximated features (see [`IMPORT_EDITING.md`](IMPORT_EDITING.md)).
3. For `.csv` / `.xlsx` / `.xltx` uploads, leave **"Also save as a Data Flow source (extract + publish dataset)"** checked to store the raw file under `workspace/imports/<slug>/` and append an Extract + Publish dataset pair to the Data Flow pipeline.
4. Open the **Themes** workspace and click **Apply theme tokens to canvas** to replace exact hex matches with `token:<key>` references so later theme edits propagate automatically to imported layers.

---

## 2. Design + Data Flow + Themes

### Data Flow
- Build your Extract -> Transform -> Quality -> Load -> Publish graph in the **Data Flow** workspace.
- Use the toolbar tools before building:
  - **Validate** (`POST /api/validate`) — statically checks pages, frames, bindings, pipeline edges, and extract paths without mutating anything.
  - **Profile** (`POST /api/pipeline/profile`) — executes the pipeline and shows per-dataset row/column counts, column dtypes, null counts, distinct counts, and up to 5 sample rows.
  - **Export pipeline.py** (`POST /api/generate`) — downloads the standalone DuckDB + pandas script.
- Bind KPIs, tables, and charts on the Design canvas to published datasets so computed numbers never have to be hand-typed.

### Themes
- Extract corporate themes from sample Office/PDF/HTML files or edit tokens directly in the **Themes** workspace.
- Use **Apply theme tokens to canvas** (`POST /api/theme/tokenize`) after importing a file so `fill`, `stroke`, `color`, `headerFill`, `headerColor`, and chart series colors reference `token:<key>` instead of hardcoded hex values.

---

## 3. Blueprint & Build — Agent Workflow UI

Switch to **Blueprint & Build** to manage parameters, formats, and the **Agent Workflow** section:

| Button | Endpoint | What it does |
| :--- | :--- | :--- |
| **Prepare Agent Workflow** | `POST /api/workflow/prepare` | Generates a self-contained workflow folder under `workspace/workflows/<slug>/`, merges the generated text files into the viewer, and opens `AGENT_RUNBOOK.md`. |
| **Run Workflow** | `POST /api/workflow/run` | Runs the workflow using enabled formats and parameter defaults, writes outputs + `run_manifest.json` under `workspace/workflows/<slug>/output/`, and displays download links served from `/workflow-files/<slug>/...`. |
| **Export AI Prompts** | `POST /api/ai/prompts` | Downloads `ai_prompts.json` containing every `aiText.enabled` node in deterministic document order. |
| **Import AI Answers…** | `POST /api/ai/apply` | Uploads an `ai_answers.json` file, safely updates matching `aiText.enabled` nodes without changing layout geometry or prompts, regenerates viewer files, and opens an import report showing updated, skipped, unanswered, and unknown IDs. |

You can inspect every workflow artifact directly in the Blueprint & Build viewer tabs:
- `AGENT_RUNBOOK.md`
- `BLUEPRINT.md` and `THEME.md`
- `ai_prompts.json` and `ai_answers.template.json`
- `workflow.json` and `workflow_manifest.json`
- `pipeline.py`, `build_all.py`, and `verify_workflow.py`
- `blueprint.json`

---

## 4. Workflow Directory Artifacts

Preparing a workflow (`Prepare Agent Workflow` or `python -m blueprint_studio.workflow prepare <blueprint> --out <dir>`) creates a portable directory containing:

| Artifact | Purpose |
| :--- | :--- |
| `AGENT_RUNBOOK.md` | Step-by-step instructions for an AI agent or engineer, listing datasets, parameters, prompts, and exact commands. |
| `blueprint.json` / `theme.json` | Canonical normalized blueprint and active theme snapshot. |
| `BLUEPRINT.md` / `THEME.md` | Human- and AI-readable layout, data-binding, and brand specifications. |
| `pipeline.py` | Standalone DuckDB + pandas ELT script that produces the published datasets. |
| `build_all.py` | Standalone multi-format build script supporting `--formats`, `--param`, and `--ai-answers`. |
| `ai_prompts.json` | Machine-readable list of every `aiText.enabled` node in document order (`page_id`, `frame_id`, `node_id`, prompt, context, criteria). |
| `ai_answers.template.json` | Ready-to-fill JSON template (`{"answers": [{"node_id": "...", "text": ""}]}`). |
| `workflow.json` | Workflow metadata: slug, version, engine version, blueprint/theme SHA-256 digests, enabled formats, parameters, prompt count. |
| `workflow_manifest.json` | SHA-256 inventory of every prepared file in the workflow directory. |
| `verify_workflow.py` | Zero-dependency verification script that validates `workflow_manifest.json` and `output/run_manifest.json`. |
| `blueprint_studio/` | Vendored Python engine so the workflow folder runs without the Studio server. |

---

## 5. Running & Verifying from the Command Line

Inside a prepared workflow directory (for example `workspace/workflows/<slug>/`):

```bash
# 1. Inspect or run the data pipeline
python pipeline.py --out output/datasets --param report_period=2026-12

# 2. Agent reads AGENT_RUNBOOK.md, ai_prompts.json, and pipeline outputs,
#    then writes ai_answers.json matching ai_answers.template.json.

# 3. Render final documents with AI answers applied
python build_all.py 
  --out output 
  --formats pdf,pptx,docx,xlsx,html,markdown 
  --param report_period=2026-12 
  --ai-answers ai_answers.json

# 4. Verify every prepared input and rendered output against SHA-256 manifests
python verify_workflow.py
```

Or run the equivalent commands via the module CLI:

```bash
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.workflow prepare path/to/doc.blueprint.json --out dist/wf --pretty
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.workflow prompts path/to/doc.blueprint.json --pretty
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.workflow apply path/to/doc.blueprint.json --answers ai_answers.json --out dist/doc.applied.json --pretty
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.workflow run dist/wf --ai-answers ai_answers.json --pretty
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.workflow verify dist/wf --pretty
```

---

## 6. Manifests & Reproducibility Rules

1. **No layout mutation during AI application.** `apply_ai_answers` only updates the `text` field of existing `aiText.enabled` nodes. Coordinates (`x`, `y`, `w`, `h`), styling, bindings, and `aiText` prompts remain untouched. Unknown node IDs are reported and ignored; empty answers are skipped rather than erasing placeholders.
2. **Deterministic prompt ordering.** Prompts are always emitted in `page -> frame/node -> group child` document order.
3. **Strict path containment.** All server-side workflow directories live under `workspace/workflows/<slug>/` and saved import sources live under `workspace/imports/<slug>/`. Caller-supplied filesystem paths are rejected on HTTP endpoints, and `/workflow-files/<slug>/<path>` requires the same session authentication as `/files/`.
4. **Input and output hashing.** `workflow_manifest.json` records SHA-256 digests of every prepared artifact. `run_manifest.json` records SHA-256 digests of the input blueprint, theme, `ai_answers.json`, parameters, dataset row/column summaries, and every rendered output file.
5. **Verification gate.** Running `python verify_workflow.py` (or `blueprint_studio.workflow verify <dir>`) confirms that no prepared workflow file or rendered output has gone missing or drifted since generation.

---

## 7. Trust, Scenarios, and Reusable Design

The same workflow now covers the full analytical lifecycle:

- **Start anywhere.** Begin with a blank blueprint, import PDF/PPTX/DOCX/XLSX/
  CSV/HTML, or use **Figma Import** (`.fig`, `.svg`, or Figma URL + token).
  See `FIGMA_IMPORT.md`.
- **Certify metrics.** Define metrics in `blueprint.metrics` with owner,
  formula, source, refresh policy, target, and thresholds. Bind KPIs with
  `bind.metric` and inspect lineage in `metrics.json`.
- **Write with evidence.** AI prompts include metric values and allowed
  numbers; answers carry citations. `qa_report.json` flags unsupported numeric
  claims and missing citations.
- **Review before release.** Set Draft / In review / Approved, save immutable
  versions, and restore any prior state from Blueprint & Build.
- **Compare scenarios.** Capture parameter/metric/dataset snapshots and compare
  budget vs actual, forecast vs plan, or period over period.
- **Reuse design IP.** Save a frame as a template and insert it into any page;
  templates preserve geometry, bindings, and AI prompts.

See `TRUST_AND_QA.md` for the release gate and `FIGMA_IMPORT.md` for the Figma
on-ramp.

---

## 8. DuckDB and AI Text Boxes

- **DuckDB in Data Flow:** add **DuckDB query** to read a `.duckdb` file with a
  table or SQL query, and **Write DuckDB** to persist a relation as a table.
  The generated `pipeline.py` opens extracts read-only and quotes table
  identifiers safely. Database paths use the same workspace containment rules
  as other sources and are copied into portable workflows.
- **AI text boxes:** `BLUEPRINT.md` and `spec.md` include an **AI Text Box
  Instructions** table. Each text box is marked `YES` or `no`; AI-enabled boxes
  include the exact prompt, context, target answer, and criteria. The agent
  writes only those boxes via `ai_answers.json`, leaving static text and layout
  untouched.

# Blueprint Studio

A Figma-style visual design canvas, ELT data code-flow designer, corporate theme extractor, and multi-format document/script blueprint compiler.

Design once on an infinite canvas — then compile synchronized **PDF**, **PowerPoint (.pptx)**, **Word (.docx)**, **Excel (.xlsx)**, **HTML**, **Python ELT pipelines (`pipeline.py`)**, and AI-ready **Markdown specifications (`BLUEPRINT.md` & `THEME.md`)** in your corporate theme.

## Screenshots

| Design workspace | Data Flow |
| :---: | :---: |
| [![Design workspace](docs/screenshots/design-workspace.png)](docs/screenshots/design-workspace.png) | [![Data Flow](docs/screenshots/data-flow.png)](docs/screenshots/data-flow.png) |

| Themes | Blueprint & Build |
| :---: | :---: |
| [![Themes](docs/screenshots/themes.png)](docs/screenshots/themes.png) | [![Blueprint & Build](docs/screenshots/blueprint-build.png)](docs/screenshots/blueprint-build.png) |

The screenshots use an anonymized board-report example. See the
[screenshot index](docs/screenshots/README.md) for the full set, including text
formatting, AI text briefs, and the icon library.

## Architecture

- **`studio/`** — Zero-build browser Studio UI (Figma-style infinite canvas, multi-page/multi-frame artboards, smart snap guides, layers tree with drag-reordering, reusable components, ELT node graph, corporate theme extractor/editor, and Blueprint & Build panel). Works offline for designing/editing and connects automatically to the local Python engine.
- **`engine/blueprint_studio/`** — Local Python engine & CLI:
  - **Figma starting points:** local `.fig` decoding (including vector-geometry PNG fallbacks and embedded images), editable SVG import, and
    Figma URL + token import into the same Design/Data Flow/Theme model. URL
    imports download image fills, render complex vectors as PNG fallbacks, and
    attach source-reference/diff pages.
  - **Local Windows launcher:** `launchers/Start-BlueprintStudio.ps1` serves
    the Studio on `http://127.0.0.1:8050` with token-authenticated API access.
  - **JSON-only agent interface:** every action returns one JSON object without
    requiring the Studio server — import, validate, build, workflow, metrics,
    QA, scenarios, templates, blocks, and optional intake briefs. The current
    catalog is in [`docs/AGENT_INTERFACE.md`](docs/AGENT_INTERFACE.md).
  - **Reproducible Agent Workflow:** Prepares self-contained workflow directories
    (`AGENT_RUNBOOK.md`, `ai_prompts.json`, `ai_answers.template.json`,
    `workflow.json`, `pipeline.py`, `build_all.py`, `verify_workflow.py`, and
    SHA-256 `workflow_manifest.json` / `run_manifest.json`), with authenticated
    `/api/workflow/*`, `/api/ai/*`, `/api/validate`, `/api/pipeline/profile`,
    `/api/theme/tokenize`, and `/workflow-files/<slug>/<path>` endpoints.
  - **Renderers:** Zero-dependency exact-layout PDF writer, native `python-pptx` slides (with native charts & `.potx` template support), flow-layout `python-docx` Word reports, `openpyxl` Excel workbooks (headers, zebra striping, filters, frozen panes, native charts), standalone responsive HTML, and `BLUEPRINT.md`.
  - **ELT Code-Flow Engine:** Compiles visual Extract → Transform → Quality → Load → Publish graphs into standalone `pipeline.py` scripts (DuckDB + pandas), validates graphs, profiles published datasets (types, nulls, distincts, sample rows), previews extract cards, and binds published datasets directly into KPIs, tables, and charts.
  - **AI text briefs:** Marks text layers with a generation prompt, context, target answer, and criteria; exports deterministic `ai_prompts.json` and safely applies `ai_answers.json` without mutating layout geometry.
  - **Icon library:** Adds outline icons beside the Image tool, with a searchable set of 48 finance, operations, governance, insurance, weather, and communication symbols.
  - **Design editing controls:** A contextual text toolbar (font, size, bold, italic, underline, alignment), a searchable icon library, and discoverable layer renaming that propagates through the spec and export metadata.
  - **Corporate Theme Extractor & Tokenization:** Inspects sample `.pptx/.potx`, `.docx/.dotx`, `.xlsx/.xltx`, `.pdf`, and `.html/.css` files to extract colors, fonts, type scales, margins, and logos into editable `theme.json` + human/AI-readable `THEME.md` instructions (with a lossless machine-readable JSON block), and maps matching canvas hex colors to `token:<key>` references via **Apply theme tokens to canvas**.
  - **Source Reference & Fidelity:** PDF and Office imports get a local LibreOffice-rendered reference page per frame. Design mode offers Blueprint/Original/Overlay/Diff views, and each frame gets a fidelity score plus a red-highlight diff against the imported Blueprint render. Reference assets are non-exported and stored under `workspace/imports/_references/`.
  - **Standalone Bundle Exporter:** Packages `constitution.md`, `spec.md`, `tasks.md`, `checklist.md`, `bundle-manifest.json`, `canvas.json`, `BLUEPRINT.md`, `THEME.md`, `blueprint.json`, `pipeline.py`, `build_all.py`, and the vendored engine into a runnable `.zip`. The checklist is a strict pre-flight gate by default.
- **`docs/SCHEMA.md`** — Canonical JSON, Theme, Pipeline, and HTTP API contract.
- **`docs/DOCUMENT_WORKFLOW.md`** — End-to-end designer/data/agent document workflow, artifacts, manifests, and verification.
- **`docs/IMPORT_EDITING.md`** — Truthful format-by-format import fidelity matrix and Data Flow source capture.
- **`docs/AGENT_INTERFACE.md`** — JSON-only agent API and CLI contract.
- **`docs/INTAKE.md`** — Optional `*.intake.md` briefs: frontmatter contract, validation, and the ordered agent plan.
- **`docs/BLOCKS.md`** — Reusable pipeline blocks ("saved sources"): contract, insert semantics, CLI and HTTP surface.
- **`docs/REPO_REVIEW.md`** — Repository review and agent-readiness notes.
- **`examples/`** — Ready-to-run Workforce Intelligence Brief blueprint, demo corporate theme, and copyable starter templates.

## Local Document Studio

A local-first edition for analysts and consultants: design, data pipelines,
themes, certified metrics, document QA, AI text-box instructions, scenarios,
version history, and reusable templates all share one `blueprint.json`.

- **Windows:** `powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1` → `http://127.0.0.1:8050`
- **Start from:** blank, PPTX/DOCX/PDF/HTML/XLSX/CSV, Figma `.fig`/`.svg`, or Figma URL + token
- **Build:** `pipeline.py` for data, `build_all.py` for documents, `BLUEPRINT.md` / `AGENT_RUNBOOK.md` for agents
- **Guide:** [End-to-End Process](docs/END_TO_END_PROCESS.md) · [Document Workflow](docs/DOCUMENT_WORKFLOW.md)

## Documentation

New to Blueprint Studio? Start with the guided path:

- **[Documentation index](docs/README.md)** — the full learning path and file map.
- **[End-to-End Process](docs/END_TO_END_PROCESS.md)** — the 6-stage process from tidy-long data scripts and Workbench intake through declarative linking, optional theming, parameterized workflows, and Airflow scheduling.
- **[Getting Started: PowerPoint to a repeatable report](docs/GETTING_STARTED.md)** — import and link a deck, set up drive data and parameters, add AI narrative, and run the two-period UI/CLI lab.
- **[Getting Started: Airflow](docs/GETTING_STARTED_AIRFLOW.md)** — optional Part 2: connect the Airflow tab, deploy a workflow, and run your first report.
- **[Workbench](docs/WORKBENCH.md)** — template-first intake: load an existing PPTX/DOCX/XLSX/PDF, inventory elements, and wire slots to datasets.
- **[Document Workflow](docs/DOCUMENT_WORKFLOW.md)** — Design + Data Flow + Themes -> `Prepare Agent Workflow` -> `pipeline.py` -> `ai_answers.json` -> `build_all.py` -> verified final documents.
- **[Portable Apache Airflow](docs/AIRFLOW.md)** — schedule data scripts, workflow builds, verification, and delivery across any Airflow environment.
- **[Figma Import](docs/FIGMA_IMPORT.md)** — start from a `.fig`, `.svg`, or Figma URL and continue in Design, Data Flow, Themes, and Blueprint & Build.
- **[Trust, Metrics & QA](docs/TRUST_AND_QA.md)** — certified metrics, lineage, evidence-bound narratives, document QA, review history, scenarios, and templates.
- **[Import & Editing Fidelity](docs/IMPORT_EDITING.md)** — format-by-format matrix of what imports cleanly, what is approximated, and how to save tabular uploads as Data Flow sources.
- **[Agent import skills](.agents/skills/README.md)** — portable PPTX-first skills for PPTX, Word, HTML, PDF, Figma, and XLSX imports, with staging, fidelity, and validation checks.
- **[Design Guide](docs/DESIGN_GUIDE.md)** — frames, layers, KPI cards, tables, charts, components, and themes.
- **[Python Workflow Guide](docs/PYTHON_WORKFLOW_GUIDE.md)** — build and bind an Extract → Transform → Quality → Load → Publish pipeline.
- **[AI Blueprint Guide](docs/AI_BLUEPRINT_GUIDE.md)** — prepare `BLUEPRINT.md`, `THEME.md`, `blueprint.json`, and `pipeline.py` for an AI or developer handoff.
- **[Templates](docs/TEMPLATES.md)** — copy-paste briefs, frame plans, data contracts, and AI prompts.
- **[Data Contract](docs/SCHEMA.md)** — the exact v2 JSON, theme, pipeline, and HTTP contract.
- **[Agent Interface](docs/AGENT_INTERFACE.md)** — JSON-only API for tools and automation.
- **[Bundle Governance](docs/GOVERNANCE.md)** — workspace constitution, dependency-ordered tasks, and the pre-flight checklist gate.
- **[Local Windows Guide](docs/LOCAL_WINDOWS.md)** — PowerShell launcher on port `8050` with `.venv` management, PID/log handling, and status/stop commands.

The flagship starter project is at [`examples/workforce.blueprint.json`](examples/workforce.blueprint.json).

## Quick Start (Windows & Ubuntu / Linux)

Blueprint Studio uses **one shared cross-platform codebase** (`studio/` + `engine/`) with native launchers for both operating systems so both stay in sync automatically.

### Windows (Local Document Studio on Port 8050)
Run the PowerShell launcher (no admin rights or external modules required):
```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1
```
It creates `.venv` if needed, installs `requirements.txt`, starts the local engine on `http://127.0.0.1:8050/`, writes `workspace\.studio-token`, and opens Blueprint Studio in your default browser. Manage it with `-Status`, `-Restart`, or `.\launchers\Stop-BlueprintStudio.ps1` (see [`launchers/README.md`](launchers/README.md) and [`docs/LOCAL_WINDOWS.md`](docs/LOCAL_WINDOWS.md)).

You can also launch directly with `python run_studio.py --port 8050 --open` (or `start_studio.bat` on port `8765`).

### Ubuntu / Linux
1. **Export from Windows** (or sync the repo via Git):
   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" export_ubuntu.py --include-workspace
   ```
   This creates `dist/BluePrintStudio-ubuntu.tar.gz` with Unix line endings and executable permissions pre-set.
2. **Copy to your Linux host & install once**:
   ```bash
   tar -xzf BluePrintStudio-ubuntu.tar.gz
   cd BluePrintStudio
   # Core install (prompts whether to enable optional Airflow; pass --no-airflow to opt out or --with-airflow to enable):
   ./setup_ubuntu.sh --no-airflow
   # Optional: enable Airflow (and optionally install local Docker Airflow):
   # ./setup_ubuntu.sh --with-airflow
   # ./setup_ubuntu.sh --install-airflow-docker
   ```
3. **Run on Linux**:
   ```bash
   ./start_studio.sh          # localhost only (http://127.0.0.1:8765)
   ./start_studio.sh --lan    # accessible from another machine (http://<linux-host-ip>:8765)
   ```
   To auto-start on Linux boot as a background service:
   ```bash
   ./setup_ubuntu.sh --service
   ```

### Command Line Interface (CLI)
```powershell
$env:PYTHONPATH = "engine"
python -m blueprint_studio serve --port 8765 --open

# Build all formats from a blueprint JSON
python -m blueprint_studio build examples/workforce.blueprint.json --out dist/workforce --formats pdf,pptx,docx,xlsx,html,markdown

# Extract a corporate theme + THEME.md from sample corporate files
python -m blueprint_studio theme extract sample_deck.pptx sample_report.docx --name "Acme Corporate" --out workspace/themes/acme

# Generate standalone pipeline.py and run it
python -m blueprint_studio pipeline examples/workforce.blueprint.json --param report_month=2026-12

# Import a local document or Figma file into a staged blueprint (add --reference for source/diff images)
python -m blueprint_studio import path/to/deck.pptx --reference --out work/import/deck

# Import a local .fig/.svg or Figma URL (reads FIGMA_TOKEN env var or --token-stdin)
python -m blueprint_studio figma import path/to/design.fig --reference
python -m blueprint_studio figma url "https://www.figma.com/design/<key>/My-File" --reference

# Export a self-contained runnable bundle folder
python -m blueprint_studio generate examples/workforce.blueprint.json --out dist/bundle
```

### Agent interface

For tools and automation, use the JSON-only agent interface. It does not require
the Studio server to be running:

```bash
PYTHONPATH=engine python -m blueprint_studio.agent describe --pretty
PYTHONPATH=engine python -m blueprint_studio.agent inspect examples/workforce.blueprint.json --pretty
PYTHONPATH=engine python -m blueprint_studio.agent validate examples/workforce.blueprint.json --pretty
PYTHONPATH=engine python -m blueprint_studio.agent tasks examples/workforce.blueprint.json --pretty
PYTHONPATH=engine python -m blueprint_studio.agent checklist examples/workforce.blueprint.json --pretty
PYTHONPATH=engine python -m blueprint_studio.agent pipeline-profile examples/workforce.blueprint.json --pretty
PYTHONPATH=engine python -m blueprint_studio.agent build examples/workforce.blueprint.json \
  --out reports/latest --formats pdf,html,markdown --pretty
```

Every action returns one JSON object with `ok`, `action`, and either structured
outputs or an `error`. See [docs/AGENT_INTERFACE.md](docs/AGENT_INTERFACE.md)
for the full contract and Python API.

### Tests

```bash
python -m pip install -r requirements-dev.txt
PYTHONPATH=engine python -m pytest engine/tests -q
```

## Navigating Studio

Use the workspace tabs or your browser’s Back and Forward buttons to move
between Workbench, Design, Data Flow, Themes, Blueprint, and Airflow (when
enabled). Back and Forward also revisit pages you opened in Design. These
moves do not switch projects or undo edits; use the editor’s Undo and Redo
buttons to change edit history. A Design page URL applies to the blueprint
open in that browser, not to a shared copy of the report.

## Keyboard Shortcuts (Design Canvas)
| Action | Shortcut |
| :--- | :--- |
| Select / Move | `V` |
| Hand / Pan | `H` or `Space` + Drag |
| Frame / Artboard | `F` |
| Rectangle / Ellipse / Line / Arrow | `R` / `O` / `L` / `Shift+L` |
| Text / Image / Icon | `T` / `I` / `J` |
| KPI / Chart / Table / Note | `K` / `C` / `G` / `N` |
| Zoom In / Out / 100% / Fit | `Ctrl +` / `Ctrl -` / `Ctrl 0` / `Shift+1` |
| Undo / Redo | `Ctrl+Z` / `Ctrl+Shift+Z` |
| Copy / Paste / Duplicate | `Ctrl+C` / `Ctrl+V` / `Ctrl+D` |
| Group / Ungroup / Component | `Ctrl+G` / `Ctrl+Shift+G` / `Ctrl+Alt+K` |
| Bring Front / Send Back | `]` / `[` |
| Nudge 1px / 10px | Arrow keys / `Shift` + Arrows |
| Hard refresh Studio (bypass cache) | `Ctrl+Shift+B` |

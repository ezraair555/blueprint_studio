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
  - **Agent interface:** `python -m blueprint_studio.agent` returns one JSON
    object per action (`describe`, `inspect`, `validate`, `tasks`, `checklist`,
    `build`, `pipeline`, `theme_extract`, `bundle`, `save`) without requiring
    the Studio server.
  - **Renderers:** Zero-dependency exact-layout PDF writer, native `python-pptx` slides (with native charts & `.potx` template support), flow-layout `python-docx` Word reports, `openpyxl` Excel workbooks (headers, zebra striping, filters, frozen panes, native charts), standalone responsive HTML, and `BLUEPRINT.md`.
  - **ELT Code-Flow Engine:** Compiles visual Extract → Transform → Quality → Load → Publish graphs into standalone `pipeline.py` scripts (DuckDB + pandas), previews any extract card's first rows without running the full graph, and binds published datasets directly into KPIs, tables, and charts.
  - **AI text briefs:** Marks text layers with a generation prompt, context, target answer, and criteria; exports the briefs into `BLUEPRINT.md` / `spec.md` so monthly AI-written sections stay grounded and reproducible.
  - **Icon library:** Adds outline icons beside the Image tool, with a searchable set of 48 finance, operations, governance, insurance, weather, and communication symbols.
  - **Design editing controls:** A contextual text toolbar (font, size, bold, italic, underline, alignment), a searchable icon library, and discoverable layer renaming that propagates through the spec and export metadata.
  - **Corporate Theme Extractor:** Inspects sample `.pptx/.potx`, `.docx/.dotx`, `.xlsx/.xltx`, `.pdf`, and `.html/.css` files to extract colors, fonts, type scales, margins, and logos into editable `theme.json` + human/AI-readable `THEME.md` instructions (with a lossless machine-readable JSON block).
  - **Standalone Bundle Exporter:** Packages `constitution.md`, `spec.md`, `tasks.md`, `checklist.md`, `bundle-manifest.json`, `canvas.json`, `BLUEPRINT.md`, `THEME.md`, `blueprint.json`, `pipeline.py`, `build_all.py`, and the vendored engine into a runnable `.zip`. The checklist is a strict pre-flight gate by default.
- **`docs/SCHEMA.md`** — Canonical JSON, Theme, Pipeline, and HTTP API contract.
- **`docs/AGENT_INTERFACE.md`** — JSON-only agent API and CLI contract.
- **`docs/REPO_REVIEW.md`** — Repository review and agent-readiness notes.
- **`examples/`** — Ready-to-run Workforce Intelligence Brief blueprint, demo corporate theme, and copyable starter templates.

## Documentation

New to Blueprint Studio? Start with the guided path:

- **[Documentation index](docs/README.md)** — the full learning path and file map.
- **[Getting Started](docs/GETTING_STARTED.md)** — install, open the Studio, and build a first project.
- **[Design Guide](docs/DESIGN_GUIDE.md)** — frames, layers, KPI cards, tables, charts, components, and themes.
- **[Python Workflow Guide](docs/PYTHON_WORKFLOW_GUIDE.md)** — build and bind an Extract → Transform → Quality → Load → Publish pipeline.
- **[AI Blueprint Guide](docs/AI_BLUEPRINT_GUIDE.md)** — prepare `BLUEPRINT.md`, `THEME.md`, `blueprint.json`, and `pipeline.py` for an AI or developer handoff.
- **[Templates](docs/TEMPLATES.md)** — copy-paste briefs, frame plans, data contracts, and AI prompts.
- **[Data Contract](docs/SCHEMA.md)** — the exact v2 JSON, theme, pipeline, and HTTP contract.
- **[Agent Interface](docs/AGENT_INTERFACE.md)** — JSON-only API for tools and automation.
- **[Bundle Governance](docs/GOVERNANCE.md)** — workspace constitution, dependency-ordered tasks, and the pre-flight checklist gate.

The one-slide starter project is at [`examples/templates/executive-kpi-brief.blueprint.json`](examples/templates/executive-kpi-brief.blueprint.json).

## Quick Start (Windows & Ubuntu / Beelink)

Blueprint Studio uses **one shared cross-platform codebase** (`studio/` + `engine/`) with native launchers for both operating systems so both stay in sync automatically.

### Windows
Double-click **`start_studio.bat`** (or run `.\start_studio.bat` in PowerShell). It starts the local engine on `http://127.0.0.1:8765` and opens Blueprint Studio in your browser.

### Ubuntu / Linux (Beelink)
1. **Export from Windows** (or sync the repo via Git):
   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" export_ubuntu.py --include-workspace
   ```
   This creates `dist/BluePrintStudio-ubuntu.tar.gz` with Unix line endings and executable permissions pre-set.
2. **Copy to your Beelink & install once**:
   ```bash
   tar -xzf BluePrintStudio-ubuntu.tar.gz
   cd BluePrintStudio
   ./setup_ubuntu.sh
   ```
3. **Run on Beelink**:
   ```bash
   ./start_studio.sh          # localhost only (http://127.0.0.1:8765)
   ./start_studio.sh --lan    # accessible from your Windows browser (http://<beelink-ip>:8765)
   ```
   To auto-start on Beelink boot as a background service:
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

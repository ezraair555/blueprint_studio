# Blueprint Studio

A Figma-style visual design canvas, ELT data code-flow designer, corporate theme extractor, and multi-format document/script blueprint compiler.

Design once on an infinite canvas — then compile synchronized **PDF**, **PowerPoint (.pptx)**, **Word (.docx)**, **Excel (.xlsx)**, **HTML**, **Python ELT pipelines (`pipeline.py`)**, and AI-ready **Markdown specifications (`BLUEPRINT.md` & `THEME.md`)** in your corporate theme.

## Architecture

- **`studio/`** — Zero-build browser Studio UI (Figma-style infinite canvas, multi-page/multi-frame artboards, smart snap guides, layers tree with drag-reordering, reusable components, ELT node graph, corporate theme extractor/editor, and Blueprint & Build panel). Works offline for designing/editing and connects automatically to the local Python engine.
- **`engine/blueprint_studio/`** — Local Python engine & CLI:
  - **Renderers:** Zero-dependency exact-layout PDF writer, native `python-pptx` slides (with native charts & `.potx` template support), flow-layout `python-docx` Word reports, `openpyxl` Excel workbooks (headers, zebra striping, filters, frozen panes, native charts), standalone responsive HTML, and `BLUEPRINT.md`.
  - **ELT Code-Flow Engine:** Compiles visual Extract → Transform → Quality → Load → Publish graphs into standalone `pipeline.py` scripts (DuckDB + pandas) and binds published datasets directly into KPIs, tables, and charts.
  - **Corporate Theme Extractor:** Inspects sample `.pptx/.potx`, `.docx/.dotx`, `.xlsx/.xltx`, `.pdf`, and `.html/.css` files to extract colors, fonts, type scales, margins, and logos into editable `theme.json` + human/AI-readable `THEME.md` instructions (with a lossless machine-readable JSON block).
  - **Standalone Bundle Exporter:** Packages `BLUEPRINT.md`, `THEME.md`, `blueprint.json`, `pipeline.py`, `build_all.py`, and the vendored engine into a runnable `.zip`.
- **`docs/SCHEMA.md`** — Canonical JSON, Theme, Pipeline, and HTTP API contract.
- **`examples/`** — Ready-to-run Workforce Intelligence Brief blueprint and demo corporate theme.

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

## Keyboard Shortcuts (Design Canvas)
| Action | Shortcut |
| :--- | :--- |
| Select / Move | `V` |
| Hand / Pan | `H` or `Space` + Drag |
| Frame / Artboard | `F` |
| Rectangle / Ellipse / Line / Arrow | `R` / `O` / `L` / `Shift+L` |
| Text / Image | `T` / `I` |
| KPI / Chart / Table / Note | `K` / `C` / `G` / `N` |
| Zoom In / Out / 100% / Fit | `Ctrl +` / `Ctrl -` / `Ctrl 0` / `Shift+1` |
| Undo / Redo | `Ctrl+Z` / `Ctrl+Shift+Z` |
| Copy / Paste / Duplicate | `Ctrl+C` / `Ctrl+V` / `Ctrl+D` |
| Group / Ungroup / Component | `Ctrl+G` / `Ctrl+Shift+G` / `Ctrl+Alt+K` |
| Bring Front / Send Back | `]` / `[` |
| Nudge 1px / 10px | Arrow keys / `Shift` + Arrows |

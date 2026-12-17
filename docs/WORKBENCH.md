# Workbench — Template-First Intake → AI Data Wiring → Executable Blueprint

Status: implemented 2026-12-15; updated 2026-12-16 with in-place OOXML refill (`engine/blueprint_studio/refill/`), shape/paragraph locators, global `DATA_RULES.md` copy, and fail-loudly build semantics. Contract version `blueprint-studio/workbench/1`.

> **Full lifecycle:** See [End-to-End Process](END_TO_END_PROCESS.md) for how Stage 2 (Workbench) and Stage 3 (Linking) fit between Stage 1 (tidy-long data scripts) and Stages 4–6 (optional Theme, parameterized Blueprint + Workflow, and Airflow scheduling).

## Why

Blueprint Studio historically starts from a **blank canvas** or a **raw import**:
`/api/import` turns a deck into editable nodes, then a person hand-wires a
pipeline and hand-binds nodes. That is designer-first. The Workbench flips the
order: **start from the artifact you already ship**, keep its layout, and wire
data underneath it.

## The loop

```
.pptx/.xlsx/.docx/.pdf
        │  POST /api/workbench/ingest
        ▼
 template/template_master.<ext>   (byte-identical source, never mutated)
 template/template_master.json    (slot map: bbox, kind, legacy value)
 blueprint.json                   (editable import, nodes tagged workbenchSlotId)
 theme.yaml                       (extracted design tokens)
 manifest.json                    (the contract below)
        │  POST /api/workbench/wiring
        ▼
 pipeline.py                      (one function per slot, standalone, CLI-testable)
 wiring_prompt.md                 (agent prompt for higher-quality wiring)
        │  POST /api/workbench/test-slot
        ▼
 {"value": 1284000, "display": "$1,284,000"}  |  artifacts/<slot>.png
        │  POST /api/workbench/build
        ▼
 blueprint.md  (Situation / Complication / Decision Ask + slot bindings)
 blueprint.json (slot values baked into nodes)
 artifacts/     (charts, table CSVs)
        │  existing /api/render
        ▼
 PDF · PPTX · DOCX · XLSX · HTML · Markdown
```

## manifest.json

Stored at `workspace/blueprints/<project_slug>/manifest.json`.

```jsonc
{
  "schema": "blueprint-studio/workbench/1",
  "project_id": "westwyk_board_report",
  "name": "Westwyk Board Report",
  "source_artifact": "blueprints/<slug>/source/<file>",
  "source_kind": "pptx",
  "status": "ingested | wired | built",
  "files": {
    "template":  "blueprints/<slug>/template/template_master.pptx",
    "blueprint": "blueprints/<slug>/blueprint.json",
    "pipeline":  "blueprints/<slug>/pipeline.py",
    "theme":     "blueprints/<slug>/theme.yaml",
    "markdown":  "blueprints/<slug>/blueprint.md",
    "manifest":  "blueprints/<slug>/manifest.json"
  },
  "slots": [
    {
      "id": "s01_m01",
      "kind": "metric",              // metric | text | visual | table
      "page": 1,
      "page_label": "Slide 1",
      "name": "Revenue",
      "placeholder": "{{ s01_m01 }}",
      "legacy_value": "$1,284,000",
      "bbox": {"x": 640, "y": 180, "w": 240, "h": 64},
      "status": "unlinked",          // unlinked | linked | ignored
      "pipeline_fn": "",             // "slot_s01_m01" once wired
      "artifact_path": "",
      "node_id": "n_ab12cd",         // blueprint node tagged with workbenchSlotId
      "meta": {"format": "currency", "numeric": 1284000.0}
    }
  ],
  "data_sources": [
    {
      "id": "ds1", "name": "kpis.csv", "kind": "csv",
      "path": "blueprints/<slug>/data/kpis.csv",
      "tables": [{"name": "kpis", "rows": 1, "columns": [{"name": "revenue", "type": "DOUBLE"}]}]
    }
  ],
  "wiring": {"generated_at": "...", "mode": "heuristic|answers", "linked": 4, "unlinked": 2}
}
```

Writes to `manifest.json` are the single source of truth. The Workbench
persists the manifest server-side on every mutation (`/api/workbench/manifest`
POST), and the frontend mirrors it in `BP.state.manifest`.

## Backend surface

| Route | Method | Purpose |
|---|---|---|
| `/api/workbench/projects` | GET | list manifests (`?project=` for one) |
| `/api/workbench/manifest` | GET | read one manifest |
| `/api/workbench/manifest` | POST | patch slots / data sources (rename, ignore, link) |
| `/api/workbench/ingest` | POST | parse upload → slots + theme + blueprint + manifest |
| `/api/workbench/wiring` | POST | attach data source, generate `pipeline.py` |
| `/api/workbench/test-slot` | POST | execute one slot fn in a subprocess |
| `/api/workbench/build` | POST | validate, bake values, write `blueprint.md` |
| `/workbench-files/<slug>/<path>` | GET | serve template/artifacts/code |

## Slot extraction rules

* **PPTX** — pictures, charts, OLE/think-cell graphic frames → `visual`.
  Tables → `table`. Text whose trimmed value parses as a number
  (currency / percent / thousands / K-M-B, parenthesised negatives) → `metric`.
  Text ≥ 8 chars → `text`. Static chrome shorter than 8 chars is dropped.
* **XLSX** — one `table` slot per populated sheet range; `%`/`$` formatted
  numeric cells in the top block become `metric` slots.
* **DOCX** — tables → `table`, inline images → `visual`, numeric paragraphs →
  `metric`, paragraphs ≥ 12 chars → `text`.
* **PDF** — positioned text records via pypdfium2; numeric text → `metric`;
  image objects → `visual`. No raw XML chart parsing anywhere.

Coordinates are page-local pixels (96 dpi). PPTX uses `EMU/9525`; PDF uses
`pt × 4/3`. The importer uses the same basis, so slot bboxes match node bboxes
and slots are attached to nodes automatically (`workbenchSlotId`).

## Generated pipeline.py

Standalone, no Blueprint Studio import required:

```bash
python pipeline.py --slot s01_m01          # one slot → JSON on stdout
python pipeline.py --all                   # every slot
python pipeline.py --list                  # specs
```

`SLOT_SPECS` is a plain dict at the top of the file — the person can edit it.
Aggregation is chosen by **reproducing the legacy value**: for each candidate
(`last`, `sum`, `mean`, `min`, `max`, `first`) the engine picks the one closest
to the number already in the deck. If no legacy number exists it falls back to
an additive/rate heuristic.

Charts use `plotnine` when installed and `matplotlib` otherwise; tables use
`great_tables` when installed and a pandas/HTML fallback otherwise. Both are
optional, so a bare `requirements.txt` install still runs.

## Build

`build_project()` runs `pipeline.py --all`, then:

1. validates every non-ignored slot is `linked` (unlinked slots are reported,
   not fatal);
2. writes `blueprint.md` with Pyramid Principle sections — **Situation**,
   **Complication**, **Decision Ask** — plus the slot-binding table;
3. bakes values into `blueprint.json`: metric → node text/value, text → node
   text, table → node table data, visual → node `src` pointing at
   `blueprints/<slug>/artifacts/<slot>.png`;
4. stamps `manifest.status = "built"`.

Compiling to PDF/PPTX/DOCX/XLSX/HTML/Markdown is the existing `/api/render`
path with `base_dir = workspace`, so artifacts resolve.

## Integration tests

`engine/tests/test_workbench.py` — 12 tests:

1. ingest a generated PPTX with a metric, an action title, a table, and a picture;
2. slot kinds and bboxes are correct and slots are unique;
3. number parsing handles `$1,284,000`, `25.1%`, `(1,234)`, `7.3%`, `1.28M`;
4. `template_master.pptx` is byte-identical to the upload;
5. theme.yaml has colors and fonts;
6. manifest round-trips through load/save without loss;
7. CSV profiling reports columns and row counts;
8. wiring links the revenue slot to the revenue column;
9. aggregation choice reproduces the legacy value;
10. `test_slot` returns the live value and display string;
11. `build` writes `blueprint.md` with all three Pyramid sections and bakes values;
12. unknown slot / empty answers fail cleanly with `ok: false`.

## Files touched

Backend
* `engine/blueprint_studio/workbench.py` (new)
* `engine/blueprint_studio/server.py` (routes + static serving)
* `requirements.txt` (optional plotnine / great-tables)

Frontend
* `studio/index.html` (nav order, `#ws-workbench` markup, script tag)
* `studio/js/workbench.js` (new)
* `studio/js/app.js` (router + default view)
* `studio/js/core.js` (default workspace, manifest state)
* `studio/js/blueprint.js` (manifest hydration, Compile Final Output)
* `studio/js/flow.js` (load generated pipeline.py into the drawer)
* `studio/css/studio.css` (workbench styles)

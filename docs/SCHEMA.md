# Blueprint Studio — Data Contract (v2)

> **2026-12-16 End-to-End additions:** Dual parameter syntax (`{{param}}` and `${param}`) with typed coercion (`month`, `date`, `int`, `float`, `bool`, `string`, `list`, `required`, `allowed`); tidy-long declarative bindings (`source`/`dataset`, `filter`, `period`, `measure`/`column`, `aggregate`/`agg` including `weighted_mean` & `latest`, `series_col`, structured `format`, `fallback`, narrative `{placeholder}`); `pivot`/`unpivot` & multi-column `unique` grain validation; first-class `external_sources[]` (Python/SQL scripts with provenance); and in-place OOXML refill (`engine/blueprint_studio/refill/`).

This is the single contract between the **Studio** (browser UI in `studio/`) and the
**Engine** (Python package in `engine/blueprint_studio`). Both sides MUST follow it.

- Units: all geometry is CSS pixels at **96 dpi** (1 in = 96 px, 1 pt = 4/3 px).
  Font sizes on nodes are **px**. Theme `typeScale` sizes are **pt** (corporate docs speak pt);
  convert with `px = pt * 4/3`.
- Colors: `"#RRGGBB"`, `"transparent"`, or a theme token `"token:<colorKey>"` (e.g. `"token:primary"`).
- Fonts: family name, or `"token:heading" | "token:body" | "token:mono"`.
- IDs: short strings, unique within the document.

---

## 1. Blueprint document (`*.blueprint.json`)

```jsonc
{
  "schema": "blueprint-studio/2",
  "meta": { "name": "Workforce Brief", "slug": "workforce_brief", "version": "1.0.0",
            "author": "", "description": "", "updated": "2026-11-25T19:00:00Z" },
  "brief": { "idea": "", "audience": "", "tone": "", "aiRules": "", "notes": "" },
  "params": [ { "name": "report_month", "type": "string|number|date|bool",
                "default": "2026-11", "description": "Reporting period" } ],
  "theme": { /* Theme object, §2 — the active theme embedded in the doc */ },
  "pages": [ { "id": "pg1", "name": "Executive Deck", "nodes": [ /* FrameNode | Node (loose) */ ] } ],
  "components": [ { "id": "cmp1", "name": "KPI Card", "nodes": [ /* Node */ ] } ],
  "pipeline": { /* Pipeline, §3 */ },
  "outputs": {
    "pdf":  { "enabled": true }, "pptx": { "enabled": true }, "docx": { "enabled": true },
    "xlsx": { "enabled": true }, "html": { "enabled": true }, "markdown": { "enabled": true }
  },
  "importFidelity": { /* optional source-reference summary; see §1.1 */ }
}
```

### 1.1 Frames (artboards)

Top-level nodes on a page with `type: "frame"` are artboards. Each frame becomes one
slide / page / sheet section in output. Frame `x,y` are positions on the infinite canvas;
**children coordinates are frame-local** (relative to the frame's top-left).
Loose (non-frame) top-level nodes are design scraps and are NOT exported.

```jsonc
{ "id": "f1", "type": "frame", "name": "Cover", "x": 0, "y": 0, "w": 1280, "h": 720,
  "fill": "token:background", "role": "slide|page|web|sheet|board",
  "preset": "slide-16x9|slide-4x3|letter|letter-landscape|a4|a4-landscape|web|mobile|sheet|custom",
  "clip": true, "notes": "speaker / designer notes",
  "export": { "pdf": true, "pptx": true, "docx": true, "html": true, "xlsx": true },
  "children": [ /* Node */ ],
  "reference": { /* optional, non-exported source-render metadata */
    "kind": "source-render", "src": "/import-files/_references/.../source-001.png",
    "path": "imports/_references/.../source-001.png", "page": 1,
    "width": 1600, "height": 900, "engine": "LibreOffice 26.8.3.1",
    "sourceSha256": "...", "diffSrc": "/import-files/.../diff-001.png",
    "fidelity": { "score": 94.8, "meanDelta": 13.0, "changedPct": 6.2 }
  } }
```

`reference` is optional metadata added by PDF/Office imports when a local source
render is available. It is ignored by all export renderers; it powers the
Design-mode Blueprint/Original/Overlay/Diff view and the `importFidelity`
summary. Reference image assets are served from the authenticated
`/import-files/` route. Figma frames also carry a top-level `sourceId` with the
original Figma node id for reference/fidelity mapping. Single-frame `.fig`
files can attach the embedded thumbnail as a reference.

Presets (w×h px): slide-16x9 1280×720 · slide-4x3 960×720 · letter 816×1056 ·
letter-landscape 1056×816 · a4 794×1123 · a4-landscape 1123×794 · web 1440×900 ·
mobile 390×844 · sheet 1280×800.

Role routing: `slide` → PPTX slide (also PDF page, HTML section) · `page` → DOCX flow section
(also PDF page, HTML section) · `web` → HTML section (also PDF page) · `sheet` → XLSX focus
(tables/charts/KPIs become sheets) · `board` → whiteboard, exported only to markdown.
`export` flags can switch a frame off for a format. XLSX always collects tables/charts/KPIs
from all exported frames.

### 1.2 Node (common fields)

```jsonc
{ "id": "n1", "type": "rect|ellipse|line|text|image|icon|kpi|chart|table|note|group",
  "name": "Hero", "nameCustom": false, "x": 40, "y": 40, "w": 400, "h": 120, "rotation": 0,
  "opacity": 1, "visible": true, "locked": false,
  "fill": "token:surface", "stroke": "token:border", "strokeWidth": 1, "radius": 8, "shadow": false,
  // text-capable nodes (rect, ellipse, text, kpi, chart(title), table(title), note):
  "text": "Hello {{report_month}}", "textStyle": "title|h1|h2|h3|body|caption|null",
  "fontFamily": "token:heading", "fontSize": 24, "fontWeight": 700, "italic": false, "underline": false,
  "color": "token:text", "align": "left|center|right", "valign": "top|middle|bottom",
  "lineHeight": 1.25,
  "intent": "Free-text designer/AI build intent for this layer",
  "bind": null,
  "aiText": null }
```

Resolution order for text styling: explicit node value (non-null) → theme `typeScale[textStyle]` → defaults.
`{{param_name}}` placeholders in any text are replaced with param values; `{{meta.name}}`,
`{{today}}` are built-ins.

### 1.3 Type-specific fields

| type | extra fields |
| :--- | :--- |
| `rect`, `ellipse` | optional text fields |
| `line` | `flipY` (bool; false = (x,y)→(x+w,y+h), true = (x,y+h)→(x+w,y)), `arrowStart`, `arrowEnd` (bool). Uses `stroke`/`strokeWidth`. |
| `text` | text fields; `fill` usually `transparent` |
| `image` | `src` (data URL or path relative to project), `fit`: `cover|contain|fill` |
| `icon` | `icon` (library key), `src` (rendered PNG data URL for exports), `color`, `iconStroke` (1–6) |
| `kpi` | `text` = value, `sub` = label, `delta` (e.g. "+3.2%"), `trend`: `up|down|flat` |
| `chart` | `text` = title, `chartType`: `bar|column|line|area|pie|doughnut|waterfall|combo`, `data`: `{ "categories": [..], "series": [ { "name": "", "values": [..], "color": null } ] }`, `showLegend`, `showValues` |
| `table` | `text` = title, `columns`: [str], `rows`: [[..]], `headerFill`, `headerColor`, `zebra` (bool), `fontSize` |
| `note` | sticky note / comment. NEVER rendered into documents; listed in markdown only |
| `group` | `children`: [Node] — children keep **frame-local** coordinates; group x/y/w/h = children bounds |

### 1.4 Data binding (`bind`)

Binds a node to a pipeline dataset (§3, op `dataset`). When the engine runs the pipeline,
bound values replace static content.

```jsonc
{ "dataset": "division_scorecard",
  "column": "headcount", "agg": "sum|avg|count|min|max|first|last",   // kpi
  "format": "{:,.0f}",                                                  // python format spec
  "columns": ["division", "headcount"], "limit": 25,                   // table
  "categoryColumn": "month", "valueColumns": ["voluntary", "involuntary"] } // chart
```

### 1.5 AI text generation (`aiText`)

Marks a text-capable layer (`text`, `rect`, `ellipse`, or `note`) for AI authoring. The
layer's current `text` remains the static fallback until an AI writer fills it. The
prompt is exported into `BLUEPRINT.md` / `spec.md` under **AI Text Generation Prompts**
so a downstream agent can review context and produce a grounded target answer.

```jsonc
"aiText": {
  "enabled": true,
  "prompt": "Write a concise board-read paragraph explaining the 2026 YTD budget variance.",
  "context": "Review monthly_table, budget_table, and budget_chart; compare 2026 YTD with 2025.",
  "target": "2–3 sentences naming the largest favorable and unfavorable variances.",
  "criteria": "Use only pipeline values; do not invent numbers; mention reserve fund and net income; max 70 words."
}
```

Set `aiText` to `null` for static text. `enabled: false` keeps the metadata but excludes
the layer from the generated prompt table.

### 1.6 Visual generation intents (`intent` on image/chart)

Image and chart layers may carry an `intent` such as:

```jsonc
{
  "type": "image",
  "name": "Chart 1",
  "intent": "Replace chart with a Chart of CPI for Philadelphia from 2022-2026"
}
```

The Studio marks supported intents as **Build-ready** and applies them during
Build (or with **Apply to canvas now**). Unsupported visual intents are marked
**AI update needed** and exported to `ai_prompts.json` with
`"kind": "visual"` and `"output_type": "image"`. The agent writes a generated
asset under `assets/` and returns `image_path`, or returns a `chart` object with
`chartType` and `data`, in `ai_answers.json`.

Successful replacements set `"intentStatus": "applied"` so the canvas, layers
panel, and `BLUEPRINT.md` show that the visual is current rather than pending.

---

## 2. Theme (`theme.json`, embedded at `blueprint.theme`)

```jsonc
{
  "id": "acme", "name": "Acme Corporate", "version": "1.0", "description": "",
  "sources": [ { "file": "Acme_Template.pptx", "kind": "pptx" } ],
  "colors": {
    "primary": "#1F3A93", "secondary": "#2E86DE", "accent1": "#1F3A93", "accent2": "#2E86DE",
    "accent3": "#10AC84", "accent4": "#F79F1F", "accent5": "#EE5253", "accent6": "#8E44AD",
    "dark1": "#000000", "light1": "#FFFFFF", "dark2": "#1E272E", "light2": "#F1F2F6",
    "background": "#FFFFFF", "surface": "#F5F7FA", "text": "#1E272E", "textMuted": "#57606F",
    "border": "#D2DAE2", "hyperlink": "#2E86DE", "success": "#10AC84", "warning": "#F79F1F", "danger": "#EE5253"
  },
  "chartPalette": ["#1F3A93", "#2E86DE", "#10AC84", "#F79F1F", "#EE5253", "#8E44AD"],
  "fonts": { "heading": "Calibri Light", "body": "Calibri", "mono": "Consolas" },
  "typeScale": {   // sizes in pt
    "title":   { "size": 36, "weight": 700, "font": "heading", "color": "token:primary" },
    "h1":      { "size": 24, "weight": 700, "font": "heading", "color": "token:primary" },
    "h2":      { "size": 18, "weight": 600, "font": "heading", "color": "token:text" },
    "h3":      { "size": 14, "weight": 600, "font": "heading", "color": "token:text" },
    "body":    { "size": 11, "weight": 400, "font": "body",    "color": "token:text" },
    "caption": { "size": 9,  "weight": 400, "font": "body",    "color": "token:textMuted" }
  },
  "spacing": { "unit": 8, "pageMargin": 72, "slideMargin": 48 },        // px
  "shapes":  { "radius": 6, "strokeWidth": 1, "shadow": false },
  "tables":  { "headerFill": "token:primary", "headerText": "#FFFFFF", "zebraFill": "token:light2",
               "border": "token:border", "fontSize": 10 },              // fontSize pt
  "slide":   { "w": 1280, "h": 720, "layouts": ["Title Slide", "Title and Content"] },
  "page":    { "size": "letter", "w": 816, "h": 1056,
               "margins": { "top": 96, "right": 96, "bottom": 96, "left": 96 } },
  "logo":    null,   // or { "src": "data:image/png;base64,...", "placement": "top-right|top-left|bottom-right|bottom-left" }
  "templates": { "pptx": null, "docx": null, "xlsx": null },  // optional paths to corporate template files
  "voice": "Confident, concise, data-first.",
  "rules": [ "Use primary for titles; accents only for data.", "Max 3 accent colors per slide." ]
}
```

`THEME.md` is the human/AI-readable rendering of this object. It MUST contain a fenced
` ```json ` block directly under the heading `## Machine-Readable Tokens` holding the full
theme object, so THEME.md can be re-imported losslessly.

---

## 3. Pipeline (ELT code flow)

```jsonc
{ "engine": "duckdb",
  "nodes": [ { "id": "p1", "kind": "extract|transform|quality|load|publish",
               "op": "csv", "name": "employees_raw", "config": { "path": "data/employees.csv" },
               "x": 40, "y": 120, "note": "" } ],
  "edges": [ { "id": "e1", "from": "p1", "to": "p2" } ] }
```

Each node yields a relation named `name` (snake_case identifier). Inputs are the upstream
nodes in **edge order** (first edge = left/primary input). Any string config value may use
`${param_name}` which is substituted from blueprint `params` (CLI overrides allowed).

| kind | op | config |
| :--- | :--- | :--- |
| extract | `csv` | `path`, `delimiter` (","), `header` (true) |
| extract | `parquet` | `path` (globs allowed) |
| extract | `excel` | `path`, `sheet` |
| extract | `json` | `path` |
| extract | `sql_db` | `connection` (SQLAlchemy URL or `env:VAR_NAME`), `query` |
| extract | `http_json` | `url`, `recordPath` (dot path to list) |
| extract | `inline` | `columns` [str], `rows` [[..]] — sample data for prototyping |
| transform | `sql` | `sql` (DuckDB SQL; may reference any upstream relation by name; `{{input}}` = first input) |
| transform | `filter` | `where` |
| transform | `select` | `columns` (e.g. `"a, b AS c"`) |
| transform | `join` | `how` (`inner|left|right|full|anti`), `on` (e.g. `"l.id = r.id"`; first input aliased `l`, second `r`) |
| transform | `aggregate` | `groupBy`, `measures` (e.g. `"COUNT(*) AS headcount, AVG(tenure) AS avg_tenure"`) |
| transform | `group_by` | `groupBy`, `summaries` (`[{fn, column, alias}]`), `sortDescBy` |
| transform | `dedupe` | `keys` (comma list, blank = all columns) |
| transform | `python` | `code` defining `def transform(df, params): return df` (pandas) |
| quality | `validate` | `rules`: [ { "column", "check": `not_null|unique|range|regex|accepted`, "arg" } ], `onFail`: `warn|fail` |
| load | `write_csv` / `write_parquet` / `write_excel` | `path` |
| load | `write_duckdb` | `database`, `table`, `mode` (`replace|append`) |
| load | `write_db` | `connection`, `table`, `mode` |
| publish | `dataset` | (none) — exposes its input as a dataset named `name` for §1.4 binding |

The engine generates a standalone, readable `pipeline.py` (argparse params, one function
per node in topological order, `run(params) -> dict[str, pandas.DataFrame]` of published datasets).

---

## 4. Engine HTTP API (`python -m blueprint_studio serve`, default port 8765)

All bodies JSON (UTF-8). Errors: HTTP 4xx/5xx with `{ "error": "message" }`.

| Method & path | Request | Response |
| :--- | :--- | :--- |
| `GET /` and static | — | serves `studio/` |
| `GET /api/health` | — | `{ ok, version, capabilities: { pdf, pptx, docx, xlsx, html, duckdb, matplotlib } }` |
| `POST /api/generate` | `{ blueprint }` | `{ files: { "BLUEPRINT.md": str, "THEME.md": str, "pipeline.py": str, "build_all.py": str, "README.md": str } }` |
| `POST /api/render` | `{ blueprint, formats: ["pdf","pptx","docx","xlsx","html","markdown"], runPipeline: bool, params: {} }` | `{ outputs: [ { format, file, url, bytes } ], log: [str] }` — files written to `workspace/output/<slug>/`, served at `url` (`/files/...`) |
| `POST /api/pipeline/run` | `{ blueprint, params: {}, previewRows: 50 }` | `{ datasets: { name: { columns, rows, rowCount } }, log: [str] }` |
| `POST /api/pipeline/preview` | `{ blueprint, nodeId, params: {}, previewRows: 50 }` | `{ node: { id, name, kind, op }, preview: { columns, rows, rowCount }, log: [str] }` — runs only the target node and its upstream dependencies |
| `POST /api/theme/extract` | `{ name, files: [ { name, data } ] }` (`data` = base64) | `{ theme, markdown, report: [str] }` |
| `POST /api/theme/markdown` | `{ theme }` | `{ markdown }` |
| `POST /api/theme/parse-markdown` | `{ markdown }` | `{ theme }` |
| `GET /api/themes` · `POST /api/themes` | — · `{ theme }` | `{ themes: [ { id, name } ] }` · saves `workspace/themes/<id>/theme.json` + `THEME.md` |
| `GET /api/themes/<id>` | — | `{ theme }` |
| `GET /api/projects` · `POST /api/projects` | — · `{ blueprint }` | list `{ projects: [ { slug, name, updated } ] }` · saves `workspace/projects/<slug>.blueprint.json` |
| `GET /api/projects/<slug>` | — | `{ blueprint }` |
| `POST /api/bundle` | `{ blueprint }` | `application/zip` — self-contained bundle (see §5) |

## 5. Export bundle layout

```
<slug>/
├── constitution.md     # workspace engineering contract
├── spec.md             # full design + data + build specification (AI/human readable)
├── tasks.md            # dependency-ordered implementation tasks
├── checklist.md        # pre-flight readiness gate
├── bundle-manifest.json # status, counts, artifact inventory, hashes
├── canvas.json         # portable visual layout state
├── BLUEPRINT.md        # legacy alias of spec.md
├── THEME.md            # corporate theme instructions + machine-readable tokens
├── blueprint.json      # source of truth
├── theme.json
├── pipeline.py         # generated ELT code flow (standalone)
├── build_all.py        # renders every enabled output from blueprint.json
├── requirements.txt
├── blueprint_studio/   # vendored engine (pure Python) so the bundle runs anywhere
└── README.md
```

`bundle-manifest.json` is the machine-readable status surface. A
`checklist.md` with unchecked blockers is not a ready-to-implement handoff. The
agent-facing `bundle` action is strict by default; see
[`GOVERNANCE.md`](GOVERNANCE.md).

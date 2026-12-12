# Design Guide

This guide covers the **Design** workspace: pages, frames, layers, data-aware components, themes, and multi-format output rules. The goal is a design that is visually intentional and structurally machine-readable.

![Design workspace with the Layers and Design inspector](screenshots/design-workspace.png)

## 1. The document hierarchy

```text
Blueprint
└── Page
    └── Frame (artboard; the only thing that exports)
        └── Layers (text, rect, ellipse, line, image, KPI, chart, table, group)
```

- A **page** groups related frames. It does not appear in the output directly.
- A **frame** is a slide, document page, web section, or spreadsheet board. Frames define the output geometry.
- A **layer** lives inside a frame. Its coordinates are **frame-local**: `(0,0)` is the frame's top-left, not the canvas origin.
- Loose top-level layers are **design scraps**. They are helpful while working, but they are not exported.

## 2. Create a frame

1. Open **Design**.
2. Pick the **Frame** tool (`F`) and drag on the canvas, or open the **Assets** tab in the left panel and choose an **Add Frame Preset**.
3. Select the new frame and use the right **Design** inspector to set:
   - **Frame name** — a human-readable page name.
   - **Preset** — the page geometry.
   - **Output role** — how the frame feeds each format.
   - **Background** — usually `token:background`.
   - **Speaker / Designer Notes** — context for humans and AI.
   - **Include Frame In** — format-specific export switches.

### Frame presets

| Preset | Size (px) | Typical use |
| :--- | ---: | :--- |
| `slide-16x9` | 1280×720 | Executive decks, PPTX |
| `slide-4x3` | 960×720 | Legacy presentations |
| `letter` | 816×1056 | Word reports, PDF pages |
| `letter-landscape` | 1056×816 | Landscape reports |
| `a4` | 794×1123 | A4 documents |
| `a4-landscape` | 1123×794 | A4 landscape |
| `web` | 1440×900 | Web pages and HTML sections |
| `mobile` | 390×844 | Mobile layouts |
| `sheet` | 1280×800 | Excel-focused boards |

### Frame roles

| Role | Primary output | What to put there |
| :--- | :--- | :--- |
| `slide` | PPTX, PDF, HTML | One idea per frame; title, evidence, takeaway. |
| `page` | DOCX, PDF, HTML | Flowing report sections; headings, paragraphs, tables. |
| `web` | HTML, PDF | Responsive sections; can use wider geometry. |
| `sheet` | XLSX | Tables, KPIs, and charts destined for workbook sheets. |
| `board` | Markdown | Whiteboard or design notes; not rendered as a visual page. |

A frame can be included in several formats, but its **role** still controls the primary renderer. For example, a `slide` frame can also contribute to PDF and HTML, while its tables and charts can still be collected into XLSX.

## 3. Draw and arrange layers

Use the toolbar or keyboard shortcuts:

| Action | Shortcut / control |
| :--- | :--- |
| Select / move | `V` |
| Pan | `H`, or hold `Space` and drag |
| Frame | `F` |
| Rectangle / ellipse | `R` / `O` |
| Line / arrow | `L` / `Shift+L` |
| Text / image | `T` / `I` |
| Icon | `J` |
| KPI / chart / table / note | `K` / `C` / `G` / `N` |
| Zoom in / out / 100% | `Ctrl +` / `Ctrl -` / `Ctrl 0` |
| Fit page / selection | `Shift+1` / `Shift+2` |
| Undo / redo | `Ctrl+Z` / `Ctrl+Shift+Z` |
| Duplicate | `Ctrl+D` |
| Group / ungroup | `Ctrl+G` / `Ctrl+Shift+G` |
| Create component | `Ctrl+Alt+K` |
| Bring front / send back | `]` / `[` |
| Nudge 1 px / 10 px | Arrow keys / `Shift` + arrows |
| Hard refresh Studio (bypass cache) | `Ctrl+Shift+B` |

When a text-capable layer is selected, a contextual **Text** toolbar appears beside it
with font family, size, bold, italic, underline, and left/center/right alignment. The
same controls remain available in the right **Design → Typography** section.
The font library includes **Century New Gothic**; on Linux it uses the
metric-compatible **URW Gothic** fallback when the exact font is not installed.
PDF exports embed the resolved TrueType/OpenType font when available; other
formats keep the family name and rely on the viewer's font substitution.

![Contextual text formatting toolbar](screenshots/text-formatting.png)

The **Icon** tool sits beside **Image** in the element toolbar. It opens a searchable
library of 48 outline icons covering finance, operations, governance, insurance,
weather, and communication. Pick an icon, set its color and stroke width, and resize it
like any other layer. The icon is rendered as a vector on the canvas and rasterized into
a PNG data URL for PDF, PPTX, and DOCX exports.

![Searchable icon library in the Design inspector](screenshots/icon-library.png)

Useful habits:

- Turn on **Smart snap guides** in the right inspector when nothing is selected.
- Use the **Layers** panel to rename layers: double-click the name or use the pencil icon. Names appear in `BLUEPRINT.md`, the AI prompt table, and export diagnostics; a manual rename is marked `nameCustom` so generated-report rebuilds can preserve it.
- Use **groups** for related layers. Groups keep frame-local child coordinates.
- Create a **component** for repeated blocks such as a KPI card, section header, or callout. Components appear in **Assets** and can be inserted into other frames.
- Use **notes** for comments and AI instructions that should not be rendered. Notes appear in `BLUEPRINT.md` under Designer & Speaker Notes.

## 4. Build a one-slide KPI brief

This is the smallest useful design pattern.

### 4.1 Frame

1. Add a `slide-16x9` frame named **Executive Brief**.
2. Set **Output role** to `slide`.
3. Set the background to `token:background`.

### 4.2 Title block

1. Add a text layer at `(64, 48)`, size `800×64`.
2. Name it **Title**.
3. Set **Text style** to `title`.
4. Type a conclusion-oriented headline, for example:

   ```text
   Headcount grew 3.2% while retention reached a three-year high
   ```

5. Add a smaller **Subtitle** text layer with:

   ```text
   Workforce review · {{report_month}}
   ```

The `{{report_month}}` placeholder is replaced from the blueprint parameters.

### 4.3 KPI row

1. Add three KPI layers (`K`) across the frame.
2. Set each KPI's **Value**, **Label**, **Delta**, and **Trend** in the Design inspector.
3. For the first KPI, open the **Data** tab and bind it:
   - **Dataset:** `division_scorecard`
   - **Column:** `headcount`
   - **Aggregation:** `sum`
   - **Format spec:** `{:,.0f}`
4. Add a short **Intent** such as:

   ```text
   Show total active headcount for the reporting month. Use the pipeline value; do not type a number.
   ```

### 4.4 Evidence block

1. Add a chart (`C`) on the left and a table (`G`) on the right.
2. For the chart:
   - Set the title in the Design tab.
   - Open **Edit data…** to set a static fallback.
   - In the **Data** tab, bind `categoryColumn` and `valueColumns` to a published dataset.
3. For the table:
   - Open **Edit cells…** to create the fallback columns and rows.
   - In the **Data** tab, bind the dataset and limit the row count.
4. Keep the table to 5–10 rows on a slide. Put the full table in a `sheet` frame for Excel.

### 4.5 Takeaway

Add a text layer at the bottom:

```text
Takeaway: Protect the retention gains in Sales and Support.
```

The title and takeaway should make sense even if the audience never reads the chart.

## 5. Typography and color

Use the theme, not ad-hoc styling:

- Prefer **Text style** values: `title`, `h1`, `h2`, `h3`, `body`, `caption`.
- Prefer **color tokens**: `token:primary`, `token:text`, `token:textMuted`, `token:surface`, `token:border`, `token:accent3`.
- Use a hard-coded hex value only when the layer genuinely needs a one-off treatment.
- Keep to one primary, one secondary, and at most three accent colors per frame.
- Use the same heading and body families across frames; theme changes should update the whole document.

Text sizes:

- Node `fontSize` is in **CSS pixels**.
- Theme `typeScale` sizes are in **points**. The engine converts them with `px = pt × 4/3`.
- When a text style is selected, the type scale wins unless you explicitly override the node.

### AI-written text

Text, rectangle, ellipse, and note layers have an **AI Text Generation** section in both
the **Design** and **Data** tabs. Turn on **Use prompt** and define:

- **Generation prompt** — the writing task.
- **Context to review** — datasets, parameters, and facts to inspect.
- **Target answer / expected output** — the result shape to aim for.
- **Criteria / constraints** — required facts, tone, length, and no-invention rules.

The layer keeps its current text as a static fallback. Enabled prompts are exported to
`BLUEPRINT.md` / `spec.md` and the layer is marked with an **AI** badge in Layers and on
the canvas.

![AI Text Generation fields in the Data inspector](screenshots/ai-text-brief.png)

## 6. Data-aware layers

Only three layer types can bind to pipeline datasets:

| Layer | Binding fields | Result |
| :--- | :--- | :--- |
| `kpi` | `dataset`, `column`, `agg`, `format` | One computed value. |
| `table` | `dataset`, `columns`, `limit` | Rows and columns from a published dataset. |
| `chart` | `dataset`, `categoryColumn`, `valueColumns` | Categories and series from a published dataset. |

Use the right **Data** tab. The **Dataset** list is populated by **Publish → Dataset** nodes in the Data Flow workspace. If the list is empty, add a publish node first.

Binding rules:

- The dataset name must match the publish node's relation name exactly.
- The column names must exist in the dataset's output.
- A KPI with `agg: sum` sums the column; `avg` averages it; `count` counts rows.
- A table with blank **Columns** returns all columns.
- A chart needs one category column and one or more value columns.

Always provide a sensible static fallback in the Design inspector. The fallback is what you see before the pipeline runs and what remains if the engine is offline.

## 7. Themes

Open the **Themes** workspace to:

1. **Extract** a theme from sample `.pptx`, `.potx`, `.docx`, `.dotx`, `.xlsx`, `.xltx`, `.pdf`, `.html`, or `.css` files.
2. Edit colors, fonts, type scale, spacing, table styling, and brand rules.
3. Copy or download **THEME.md**.

`THEME.md` is both a human-readable brand guide and a machine-readable token source. The engine expects the full theme JSON in the `## Machine-Readable Tokens` block so it can round-trip without loss.

Use theme tokens throughout the design. A design that hard-codes `#1F3A93` everywhere will not respond correctly when the corporate theme changes.

## 8. Components and reusable blocks

- Select one or more layers and press `Ctrl+Alt+K`, or use **Assets → Save selection as component**.
- Insert a component from **Assets** into another frame.
- Keep component contents generic and data-aware: a KPI card component should include a value, label, and delta layer with a clear naming convention.
- Name components by purpose, not appearance: **KPI Card / Headcount**, not **Blue Box 3**.

## 9. Multi-format output design

Decide the output package before you draw:

| If the audience needs… | Build… |
| :--- | :--- |
| A presentation | `slide-16x9` frames with `role: slide` |
| A narrative report | `letter` frames with `role: page` |
| A workbook | `sheet` frames with tables and charts |
| A web page | `web` frames with `role: web` |
| An AI/developer specification | At least one complete frame plus the Blueprint & Build brief and pipeline |

The **Export** tab in the right panel shows all enabled formats and all frames in the document. Use it as a final check before building.

## 10. Design review checklist

Before you build:

- [ ] Every exported page is a **frame**, not a loose layer.
- [ ] Every frame has the correct **role** and **Include Frame In** settings.
- [ ] Titles state the takeaway, not just the topic.
- [ ] KPIs, tables, and charts are either bound to a published dataset or deliberately static.
- [ ] Bound layers have a readable fallback value.
- [ ] Colors and fonts use theme tokens wherever possible.
- [ ] No text overflows its frame at the target size.
- [ ] Tables are limited to a readable row count for the format.
- [ ] Frame notes and layer intents explain decisions that an AI or developer cannot infer from geometry.
- [ ] The **Blueprint & Build** brief has an audience, tone, and AI rules.

Next: [Python Workflow Guide](PYTHON_WORKFLOW_GUIDE.md) to make the numbers real.

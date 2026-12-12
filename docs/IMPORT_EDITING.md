# Blueprint Studio — Document Import & Editing Fidelity

Blueprint Studio lets you upload an existing document and convert it into an editable Blueprint Canvas (`blueprint.json`) so you can refine layouts, bind live Data Flow datasets, apply corporate theme tokens, and re-export across PDF, PPTX, DOCX, XLSX, HTML, and Markdown.

Because every source format has different internal primitives, the importer is intentionally explicit about what becomes natively editable, what is approximated, and what is not preserved. Every import also opens an **Import Report** modal listing exact counts (`pages`, `frames`, `text`, `tables`, `charts`, `images`, and `unsupported/approximated items`) plus format-specific warnings.

From the CLI, use `python -m blueprint_studio import <file> [--reference] [--save-source] [--json]` (or `python -m blueprint_studio figma import|url`) to stage a `*.blueprint.json` and `import-report.txt` safely under `work/import/<slug>/`. A Figma-exported `.json` passed through the generic `import` command requires `--figma-json`; `figma import` selects that route automatically.

---

## Source Reference & Fidelity

PDF and Office imports are also rendered locally with LibreOffice into page images. The images are attached to imported frames as a non-exported reference layer:

- **Blueprint** shows only the editable Canvas nodes.
- **Original** shows the source page exactly as LibreOffice rendered it.
- **Overlay** blends the source reference over the editable result.
- **Diff** shows a red-highlight difference between the source and the imported Blueprint's PDF render.

Each compared frame stores `reference.fidelity.score` (0–100), mean pixel delta, and changed-pixel percentage. `importFidelity` on the blueprint summarizes the source hash, renderer version, page count, average score, and warnings. Reference/diff images live under `workspace/imports/_references/` and are excluded from exports.

LibreOffice is a local consistency reference, not a perfect Microsoft Office renderer. Install the original document's fonts for best results; if exact Office fidelity is required, use an Office-exported PDF as the source reference. Reference failures never block the editable import.

---

## Format-by-Format Fidelity Matrix

| Source Format | Becomes Editable | Approximated | Not Preserved |
| :--- | :--- | :--- | :--- |
| **PowerPoint** (`.pptx`, `.potx`) | Slide frames (`slide` role) with exact slide pixel size and speaker notes; positioned text boxes and solid-fill/stroked rectangles & ellipses; native tables (cells + first header cell fill); native charts (type, title, legend flag, categories, series values); lines/connectors; embedded raster images (<= 2.5 MiB); grouped shapes flattened into slide children. | Complex auto-shapes (arrows, callouts, stars, chevrons) become `rect` (or `ellipse` for ovals); text formatting takes the first non-empty run's font/size/bold/italic/color and paragraph alignment; `.potx` templates are opened by patching the OOXML content-type in memory. | Slide master placeholders without text/fill/stroke, SmartArt, animations/transitions, gradients/pattern fills, shadows, embedded audio/video/OLE objects, rotated/mixed-run rich text styling, images > 2.5 MiB. |
| **Word** (`.docx`, `.dotx`) | Letter/A4 page frames (`page` role) using section page size and margins; paragraphs mapped to `title`, `h1`, `h2`, `h3`, or `body` text layers with first-run font family and color; tables (header + up to 30 body rows); inline DrawingML images (<= 2.5 MiB). | Flow paragraphs and tables are estimated in height and laid out sequentially into fixed page frames; large tables are capped at 30 body rows on canvas; `.dotx` content-types are patched in memory. | Headers and footers, footnotes/endnotes, multi-column sections, exact Word pagination/line wrapping, floating shapes/text boxes, tracked changes/comments, rich inline mixed styles, charts, SmartArt, images > 2.5 MiB. |
| **Excel** (`.xlsx`, `.xltx`) | One `sheet` frame per worksheet with title and editable table node; first-cell solid fill imported as `headerFill`; starter inline ELT Extract + Publish dataset pairs created for the first 3 non-empty sheets. With **"Also save as a Data Flow source"** checked, the full raw workbook is saved under `workspace/imports/<slug>/` and wired to an `excel` Extract + Publish dataset pair. | Canvas table preview is bounded to 30 body rows × 16 columns (read up to 50 rows for non-empty scanning); workbook is opened with `data_only=True`, so cached formula values are read rather than live Excel formulas. | Excel formulas, cell-level conditional formatting, merged-cell spans, embedded charts, pivot tables, macros (`.xlsm`), images, and column widths/row heights. |
| **CSV** (`.csv`) | One `sheet` frame with title, editable table node, and an inline starter Extract + Publish dataset pair. With **"Also save as a Data Flow source"** checked, the full raw CSV is saved under `workspace/imports/<slug>/` and wired to a `csv` Extract + Publish dataset pair so the pipeline reads all rows. | Canvas table preview is capped at 30 body rows × 16 columns; UTF-8 decoding with replacement characters for invalid bytes; standard comma delimiter parsing. | Non-comma delimiters (tab/semicolon) in the initial canvas preview (you can change the delimiter on the saved CSV Extract node in Data Flow), formatting/types (all canvas cells are strings until parsed by DuckDB/pandas). |
| **HTML** (`.html`, `.htm`) | One `web` frame (1280 px wide, auto-height) containing editable `h1`/`h2`/`h3`/`p` text layers, `ul`/`ol` bulleted text layers, `hr` dividers, `table` nodes (up to 30 body rows), and embedded `data:image/` `<img>` layers. | Semantic document flow is stacked vertically inside a single fixed-width `web` frame with estimated line heights; tables capped at 30 body rows; `<script>`, `<style>`, and `<noscript>` tags are stripped. | CSS Grid/Flexbox layouts, absolute positioning, external `http(s)` or relative-path images (non-`data:image/`), `<svg>`, `<canvas>`, forms/inputs, interactive scripts, and inline rich text spans. |
| **PDF** (`.pdf`) | One frame per PDF page matching the PDF page size (`page` or `slide` role based on aspect ratio) with positioned `text` layers from `pypdfium2` text objects, editable `table` nodes inferred from ruled grids or cell rectangles, and `image` objects for embedded images and chart/vector regions. PDFium reads text inside Form XObjects and complex font encodings, with a legacy content-stream parser as fallback. | Table cells become editable columns/rows and cell text nodes are removed to avoid duplication. Charts are rasterized as single image objects, not native chart/series nodes. If no text is extractable (e.g., scanned PDFs), page images are preserved where possible and an OCR warning is emitted. | Native chart series/data, merged/spanned table cells, editable vector paths, annotations/form fields, encrypted PDFs, and scanned/OCR-only editable text. |

---

## Saving Tabular Imports as Data Flow Sources

When importing `.csv`, `.xlsx`, or `.xltx` files in the Studio UI:

1. Check **"Also save as a Data Flow source (extract + publish dataset)"** in the Import modal (enabled by default for tabular files).
2. The server validates the 25 MiB upload cap, sanitizes the filename, and writes the full raw file strictly inside `workspace/imports/<slug>/<safe-filename>` (appending `_2`, `_3`, etc. on collision; custom caller-supplied output paths are rejected).
3. The UI appends a real `csv` or `excel` **Extract** node connected to a **Publish -> Dataset** node below any existing pipeline nodes.
4. Unlike the 30-row canvas table preview, the Data Flow extract node reads the **entire** saved file through DuckDB/pandas so KPIs, aggregations, charts, and full Excel exports use every row.

---

## Connecting Imported Colors to Your Theme

Imported `.pptx`, `.docx`, and `.xlsx` files often carry hardcoded hex colors (for example `#1F3A93` or `#1E272E`). By default, editing your corporate theme later will only update layers that reference `token:<key>`.

To connect an imported document to your theme:
1. Leave **"Also extract & apply corporate theme"** checked during import (or select an existing corporate theme in **Themes**).
2. Open the **Themes** workspace and click **Apply theme tokens to canvas** (`POST /api/theme/tokenize`).
3. Every exact hex match in `fill`, `stroke`, `color`, `headerFill`, `headerColor`, and chart series `color` is replaced with `token:<key>`, while non-matching colors are left untouched.

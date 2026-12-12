---
name: html-import
description: Import local HTML or HTM files into editable Blueprint Studio web frames, preserving semantic headings, paragraphs, lists, dividers, tables, and embedded data-image assets while stripping scripts and styles. Use for static HTML reports that do not depend on CSS layout or remote assets.
---

# HTML import

Convert a static HTML document into one editable web frame. This is a semantic
content import, not a browser rendering of the page.

## Use when

- The source is `.html` or `.htm`.
- The document consists primarily of headings, paragraphs, lists, rules,
  tables, and `data:image/` images.
- A 1280 px-wide, auto-height Blueprint web frame is an acceptable starting
  point.

Do not use when exact CSS Grid/Flexbox, absolute positioning, remote images,
SVG/canvas, forms, or JavaScript behavior is essential. The importer strips
`<script>`, `<style>`, and `<noscript>` and does not execute page code.

## Editable output and limits

Editable: `h1`/`h2`/`h3` and paragraph text, `ul`/`ol` as bulleted text,
`hr` dividers, tables up to 30 body rows, and embedded `data:image/` images.
Content is stacked vertically with estimated line heights.

Not preserved: CSS layout and styling, external `http(s)` or relative-path
images, `<svg>`, `<canvas>`, forms/inputs, scripts, inline rich text spans, or
interactive behavior. HTML is not in the source-reference renderer's supported
extension set, so do not promise an automatic Original/Diff view.

## Workflow

1. Inspect the HTML for external assets and layout dependencies before import.
   If important images are remote/relative, download them only with user
   authorization and decide whether to inline them as `data:image/` or place
   them manually later. Never silently drop them.
2. Import from the repository root using the CLI (do not pass `--reference`,
   because HTML has no automatic source renderer):

   ```bash
   PYTHONPATH=engine python -m blueprint_studio import path/to/brief.html --json
   ```

   Or use the Python API directly:

   ```python
   from pathlib import Path
   import json

   from blueprint_studio.importer import import_document

   source = Path("path/to/brief.html")
   blueprint, report = import_document(source.name, source.read_bytes())
   out_dir = Path("work/import") / blueprint["meta"]["slug"]
   out_dir.mkdir(parents=True, exist_ok=True)
   out_path = out_dir / f"{blueprint['meta']['slug']}.blueprint.json"
   out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
   (out_dir / "import-report.txt").write_text("\n".join(report), encoding="utf-8")
   print("\n".join(report))
   ```

   Theme extraction may run, but it does not reconstruct the original CSS
   layout. Pass `--no-extract-theme` (or `extract_corporate_theme=False`) if the
   user does not want source styling hints.
3. Read the report and check the first/last heading, paragraphs, lists, table
   rows, and every embedded image. Verify that no remote image was silently
   treated as available.
4. Review the web frame in Design. Repair vertical spacing, width, overflow,
   and table presentation manually. Do not claim responsive HTML behavior.
5. Validate and inspect:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent validate work/import/<slug>/<slug>.blueprint.json --pretty
   PYTHONPATH=engine python -m blueprint_studio.agent inspect work/import/<slug>/<slug>.blueprint.json --pretty
   ```

6. Build an HTML proof and a PDF/PNG visual check into a temporary directory.
   Compare content order and image presence against the source. If the user
   needs a source image comparison, capture it manually and label it as a
   manual reference, not an engine-generated fidelity score.

## Verification

- `agent validate` returns `ok: true` and the web frame has role `web`.
- No script/style/noscript content was executed or recreated as visible text.
- Remote images are either explicitly resolved or listed as missing.
- Table row truncation and unsupported layout features appear in the handoff.
- The rendered proof contains the expected first/last content and images.

## Output contract

Return staged blueprint path, web-frame dimensions, text/table/image counts,
external-asset and CSS limitations, validation/build evidence, and manual
styling work. State explicitly that automatic source-reference/fidelity
rendering is not supported for HTML.

See [smart-import](../smart-import/SKILL.md) for common staging/re-import rules
and the [fidelity matrix](../../../docs/IMPORT_EDITING.md) for HTML details.

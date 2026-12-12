---
name: pptx-import
description: Import PowerPoint .pptx or .potx decks into editable Blueprint Studio slide frames, including positioned text, tables, charts, images, notes, theme tokens, and optional source-reference/fidelity review. Use first for any PowerPoint-led import or document-to-design workflow.
---

# PowerPoint import

This is the reference import path. Its goal is an editable slide deck in
Blueprint Studio, not a flattened screenshot and not a promise of perfect
PowerPoint rendering.

## Use when

- The source is `.pptx` or `.potx`.
- The user wants editable slide frames, text, tables, charts, images, notes, or
  a corporate theme extracted from a deck.
- The user asks to compare the imported result against the original.

Do not use for legacy `.ppt`; convert it to `.pptx` first. Macros and embedded
OLE content are not part of the editable contract.

## What the importer preserves

- Slide size, aspect-ratio preset, frame role `slide`, and speaker notes.
- Positioned text boxes with first-non-empty-run font/size/weight/italic/color
  and paragraph alignment.
- Solid-fill/stroked rectangles, ellipses, lines, and connectors.
- Native tables with cell text and first-header-cell fill.
- Native charts with chart type, title, legend flag, categories, and series.
- Embedded raster images up to 2.5 MiB; groups are flattened into slide
  children.
- Theme colors/fonts when `extract_corporate_theme=True` (the default).

Complex auto-shapes can become rectangles/ellipses. The import report records
approximations.

## Known losses to disclose

Slide masters with empty placeholders, SmartArt, animations/transitions,
gradients/pattern fills, shadows, audio/video/OLE objects, mixed-run rich text
styling, rotated-text fidelity, and images larger than 2.5 MiB are not fully
preserved. See the [fidelity matrix](../../../docs/IMPORT_EDITING.md).

## Workflow

1. **Preflight.** Confirm `.pptx`/`.potx`, readable bytes, and no requirement to
   modify the source. For the Studio HTTP API the decoded upload limit is
   25 MiB. For direct Python imports, memory is the practical limit.
2. **Import into an editable blueprint (and optionally attach references).**
   Run from the repository root in the project Python environment. Using the CLI:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio import path/to/deck.pptx \
     --reference --workspace workspace --json
   ```

   This stages `work/import/<slug>/<slug>.blueprint.json` and
   `import-report.txt`, refuses to overwrite an existing output without
   `--overwrite`, and attaches LibreOffice source-reference/diff images when
   `--reference` is passed. Pass `--no-extract-theme` only when the source theme
   is unwanted. Or use the Python API directly:

   ```python
   from pathlib import Path
   import json

   from blueprint_studio.importer import import_document

   source = Path("path/to/deck.pptx")
   blueprint, report = import_document(source.name, source.read_bytes())
   # Use extract_corporate_theme=False only when the source theme is unwanted.

   out_dir = Path("work/import") / blueprint["meta"]["slug"]
   out_dir.mkdir(parents=True, exist_ok=True)
   out_path = out_dir / f"{blueprint['meta']['slug']}.blueprint.json"
   out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
   (out_dir / "import-report.txt").write_text("\n".join(report), encoding="utf-8")
   print("\n".join(report))
   ```

   Refuse to overwrite an existing output unless the user explicitly approves.
3. **Add source references for fidelity review (if using the Python API).**
   LibreOffice renders the source pages and the module compares them with the
   Blueprint PDF render:

   ```python
   from blueprint_studio.reference import add_source_references

   workspace = Path("workspace")
   fidelity = add_source_references(
       blueprint,
       source.name,
       source.read_bytes(),
       imports_dir=workspace / "imports",
       workspace_dir=workspace,
   )
   # Re-write the blueprint after adding frame.reference/importFidelity.
   ```

   The Studio UI/API does this by default for supported Office/PDF imports.
   Reference/diff assets stay under `workspace/imports/_references/` and are
   excluded from exports. LibreOffice is a consistency reference, not exact
   Microsoft PowerPoint rendering; install source fonts for best results.
4. **Review warnings before touching layout.** Check slide count, frame
   dimensions, notes, tables, charts, images, and every unsupported/approximated
   item. Replace placeholders deliberately; never hide them just to make the
   report look clean.
5. **Tokenize theme colors when appropriate.** In Studio, use **Themes →
   Apply theme tokens to canvas** after import so exact hex matches follow the
   corporate theme. Do not tokenize if the user wants source-hardcoded colors.
6. **Validate and inspect:**

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent validate work/import/<slug>/<slug>.blueprint.json --pretty
   PYTHONPATH=engine python -m blueprint_studio.agent inspect work/import/<slug>/<slug>.blueprint.json --pretty
   ```

7. **Render a proof.** Build PPTX and PDF into a temporary directory. Open both
   or inspect them with the available PDF tools; compare slide count, last
   text row/chart, images, and any warning-prone objects.

## Fidelity review

When references were requested, inspect `blueprint["importFidelity"]` and each
frame's `reference.fidelity`:

- `averageScore` / `minScore` are comparison aids, not acceptance guarantees.
- `meanDelta` and `changedPct` help locate page differences.
- Missing references or a zero compared-frame count mean fidelity was not
  established.
- Use Design's **Blueprint / Original / Overlay / Diff** views for human
  review. Never include those reference layers in exports.

## Verification

- `agent validate` reports `ok: true`; `agent inspect` shows one slide frame
  per source slide and the expected node counts.
- Speaker notes survive on a sample slide.
- Native tables/charts are still editable, not images.
- The PPTX and PDF proofs exist and have the expected slide/page count.
- Source-reference coverage matches the number of frames, or warnings explain
  the gap.
- The final report names unsupported objects and remaining manual cleanup.

## Output contract

Return the staged blueprint path, slide/frame count, editable text/table/chart/
image counts, theme-extraction choice, approximation warnings, reference/fidelity
coverage, validation/build evidence, and manual cleanup items. Never claim a
perfect PowerPoint round trip.

For general staging/re-import rules, see
[smart-import](../smart-import/SKILL.md). For the full format matrix, see
[Import & Editing Fidelity](../../../docs/IMPORT_EDITING.md).

---
name: word-import
description: Import Word .docx or .dotx documents into editable Blueprint Studio page frames with heading-styled text, tables, inline images, theme colors, and optional LibreOffice source-reference/fidelity review. Use for Word-led report modernization after the PPTX reference path is understood.
---

# Word import

Convert a Word document into editable page frames. Word's flowing layout is
estimated into fixed Blueprint pages; this is not a pagination-preserving Word
round trip.

## Use when

- The source is `.docx` or `.dotx`.
- The desired output is an editable report, brief, memo, or appendix.
- The user accepts that text flow and page breaks will be reviewed after
  import.

Convert legacy `.doc` to `.docx` first. Do not use this skill for PowerPoint or
spreadsheet sources.

## Editable output and limits

Editable: section-based Letter/A4 page frames, title/h1/h2/h3/body text layers,
first-run font family/color, tables (header plus up to 30 body rows), and inline
DrawingML images up to 2.5 MiB. Theme extraction is enabled by default.

Not preserved: headers/footers, footnotes/endnotes, multi-column sections,
exact Word pagination/line wrapping, floating shapes/text boxes, tracked
changes/comments, rich inline mixed styles, charts, SmartArt, and images larger
than 2.5 MiB. Large tables are truncated on the canvas at 30 body rows.

## Workflow

1. Confirm the source and stage a new draft. Never edit the source in place.
2. Run from the repository root. Using the CLI (add `--reference` for
   LibreOffice Original/Overlay/Diff review, `--no-extract-theme` if source
   styling is unwanted):

   ```bash
   PYTHONPATH=engine python -m blueprint_studio import path/to/report.docx \
     --reference --workspace workspace --json
   ```

   Or using the Python API directly:

   ```python
   from pathlib import Path
   import json

   from blueprint_studio.importer import import_document

   source = Path("path/to/report.docx")
   blueprint, report = import_document(source.name, source.read_bytes())
   out_dir = Path("work/import") / blueprint["meta"]["slug"]
   out_dir.mkdir(parents=True, exist_ok=True)
   out_path = out_dir / f"{blueprint['meta']['slug']}.blueprint.json"
   out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
   (out_dir / "import-report.txt").write_text("\n".join(report), encoding="utf-8")
   print("\n".join(report))
   ```

   Use `extract_corporate_theme=False` only when the user explicitly does not
   want the source theme.
3. For Original/Overlay/Diff review when using the Python API, attach
   references before writing the final staged blueprint:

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
   ```

   LibreOffice supplies the source page images. Missing LibreOffice, fonts, or
   rendering failures must be reported as a reference gap; editable import can
   still proceed.
4. Read the report. Check heading levels, paragraph order, table row limits,
   inline images, page-size/margins, and theme extraction warnings.
5. Review every page for flow problems: estimated text heights, table splits,
   whitespace, and content pushed past a frame. Correct layout in Design rather
   than claiming Word pagination was preserved.
6. Validate and inspect:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent validate work/import/<slug>/<slug>.blueprint.json --pretty
   PYTHONPATH=engine python -m blueprint_studio.agent inspect work/import/<slug>/<slug>.blueprint.json --pretty
   ```

7. Build DOCX and PDF proofs into a temporary directory. Compare page count,
   final paragraph, table tails, and non-empty images against the source.

## Verification

- `agent validate` returns `ok: true`; page frames have role `page` and the
  intended page size.
- All intended headings and the final paragraph are present.
- Table truncation and image omissions appear in the handoff if present.
- DOCX/PDF proofs exist and were inspected for overflow and page breaks.
- Reference/fidelity coverage is reported honestly when requested.

## Output contract

Return staged blueprint path, page/frame counts, heading/table/image counts,
truncation and unsupported-feature warnings, reference coverage, validation and
render evidence, and manual reflow work. Never claim exact Word pagination.

See [smart-import](../smart-import/SKILL.md) for common staging/re-import rules
and the [fidelity matrix](../../../docs/IMPORT_EDITING.md) for the complete
Word boundary.

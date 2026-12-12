---
name: pdf-import
description: Import text-based PDF pages into editable Blueprint Studio page or slide frames with positioned text, page sizing, source-reference rendering, and fidelity/diff review. Use for born-digital PDFs; route scanned or image-only PDFs through OCR first.
---

# PDF import

Extract editable text from PDF content streams and retain a rendered source
page for comparison. PDF is a fixed-layout format; the importer does not
reconstruct its drawing or table semantics.

## Use when

- The source is a readable, text-based `.pdf`.
- Editable text layers with approximate positions are useful.
- Source page images and a fidelity/diff review are valuable.

For scanned/image-only PDFs, OCR first and import the OCR-produced text-based
PDF or rebuild the layout. Do not represent a blank frame as a successful
import. Encrypted PDFs and CID/ToUnicode/custom-encoded fonts may not extract
correctly.

## Editable output and limits

Editable: one frame per PDF page matching `/MediaBox`, role `page` or `slide`
based on aspect ratio, and positioned text layers with font size/basic bold
from uncompressed or `FlateDecode` `BT ... ET` streams.

Not preserved: vector drawings, embedded images, table cell structure, charts,
annotations/form fields, complex font encodings, encryption, and scanned/OCR
content. Table cells commonly appear as independent text runs. Widths/heights
are estimated from font size and character count.

## Workflow

1. Preflight for extractable text. If every page produces a blank frame or a
   "no extractable text" warning, stop and report the OCR requirement.
2. Import from the repository root. The CLI supports `--reference` for
   `pypdfium2` source rendering and fidelity comparison in one command:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio import path/to/document.pdf \
     --reference --workspace workspace --json
   ```

   Or use the Python API directly:

   ```python
   from pathlib import Path
   import json

   from blueprint_studio.importer import import_document

   source = Path("path/to/document.pdf")
   blueprint, report = import_document(source.name, source.read_bytes())
   out_dir = Path("work/import") / blueprint["meta"]["slug"]
   out_dir.mkdir(parents=True, exist_ok=True)
   out_path = out_dir / f"{blueprint['meta']['slug']}.blueprint.json"
   out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
   (out_dir / "import-report.txt").write_text("\n".join(report), encoding="utf-8")
   print("\n".join(report))
   ```

3. If using the Python API, attach source references and compare the editable
   render. PDF references use `pypdfium2`; LibreOffice is not needed for the
   source page raster:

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
   # Re-write the staged blueprint after attaching references.
   ```

   Reference rendering is capped at 40 source pages. A cap or missing page
   images must be stated explicitly.
4. Review page roles, `/MediaBox` sizes, reading order, text encoding, and any
   blank/scanned-page warning. Rebuild true tables manually if cell structure
   matters.
5. Validate and inspect:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent validate work/import/<slug>/<slug>.blueprint.json --pretty
   PYTHONPATH=engine python -m blueprint_studio.agent inspect work/import/<slug>/<slug>.blueprint.json --pretty
   ```

6. Build a PDF proof into a temporary directory. Use `pdfinfo` for page
   count/size and `pdftotext -layout` to confirm first/last text survives.
   Compare Original/Overlay/Diff views where references exist.

## Verification

- `agent validate` returns `ok: true` with the expected frame count.
- No blank frame is presented as successfully imported scanned content.
- Extracted reading order and encoding are usable; garbled text is reported.
- Reference pages and compared frames match, or the cap/gap is disclosed.
- PDF proof page count/size and extracted text match expectations.

## Output contract

Return staged blueprint path, page/frame roles and sizes, extracted text node
count, scanned/encoding warnings, reference/fidelity coverage, validation and
PDF proof evidence, and table/image/manual rebuild work.

See [smart-import](../smart-import/SKILL.md) for common staging/re-import rules
and the [fidelity matrix](../../../docs/IMPORT_EDITING.md) for PDF limits.

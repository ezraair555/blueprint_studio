---
name: xlsx-import
description: Import Excel .xlsx or .xltx workbooks into editable Blueprint Studio sheet frames and starter Data Flow datasets, with bounded previews, optional full-file source wiring, theme extraction, and LibreOffice reference review. Use for workbook-to-report work where data coverage must be explicit.
---

# Excel import

Create editable sheet frames and starter datasets from a workbook. Separate
the **canvas preview** from the **full data source**: the 30-row preview is not
the full dataset.

## Use when

- The source is `.xlsx` or `.xltx`.
- The user needs worksheet tables on the canvas, starter ELT nodes, a full Data
  Flow source, or a combination.
- Formula results can be read as cached values.

Convert legacy `.xls` to `.xlsx`. `.xlsm` macros are not supported. Do not use
this skill for a CSV source.

## Editable output and limits

- One `sheet` frame per worksheet, with title and editable table.
- Canvas table preview: up to 30 body rows × 16 columns; non-empty scanning
  reads up to 50 rows. Larger sheets are truncated and reported.
- First-cell solid fill becomes `headerFill` when detectable.
- First three non-empty sheets get starter inline Extract + Publish dataset
  pairs.
- `data_only=True`: cached formula results are read, not live formulas.

Not preserved: formulas, conditional formatting, merged spans, embedded
charts, pivots, macros, images, column widths, and row heights.

## Workflow

1. Decide whether the user needs only a visual preview or a full Data Flow
   source. For full data, use `--save-source` on the CLI (or the Studio import
   modal with **Also save as a Data Flow source** enabled). It writes the raw
   workbook safely under `workspace/imports/<slug>/` and appends an `excel`
   Extract with `config: {path, sheet: 0}` plus a Publish dataset node. Direct
   `import_document` calls without `--save-source` create only the bounded
   inline starter data.
2. For a CLI import (add `--save-source` for full data and `--reference` for
   LibreOffice source renders):

   ```bash
   PYTHONPATH=engine python -m blueprint_studio import path/to/workbook.xlsx \
     --save-source --reference --workspace workspace --json
   ```

   Or using the Python API directly from the repository root:

   ```python
   from pathlib import Path
   import json

   from blueprint_studio.importer import import_document

   source = Path("path/to/workbook.xlsx")
   blueprint, report = import_document(source.name, source.read_bytes())
   out_dir = Path("work/import") / blueprint["meta"]["slug"]
   out_dir.mkdir(parents=True, exist_ok=True)
   out_path = out_dir / f"{blueprint['meta']['slug']}.blueprint.json"
   out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
   (out_dir / "import-report.txt").write_text("\n".join(report), encoding="utf-8")
   print("\n".join(report))
   ```

   Pass `--no-extract-theme` (or `extract_corporate_theme=False`) only if the
   user does not want theme hints.
3. For Original/Overlay/Diff review when using the Python API, attach
   references before the final blueprint write:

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

4. Read the report and inspect every worksheet frame. Check sheet names, table
   headers, row/column truncation, cached formula values, and starter dataset
   count. More than three non-empty sheets requires explicit source wiring for
   the remaining sheets.
5. If full data is required outside the UI, save the raw workbook through the
   authenticated `/api/import` path with `saveSource: true`, then use the
   returned `source` record to add an `excel` Extract and Publish node. Do not
   point an Extract at an arbitrary caller-supplied path; the server enforces
   workspace containment.
6. Validate and inspect:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent validate work/import/<slug>/<slug>.blueprint.json --pretty
   PYTHONPATH=engine python -m blueprint_studio.agent inspect work/import/<slug>/<slug>.blueprint.json --pretty
   ```

7. Run the pipeline preview against the intended datasets and build an XLSX
   proof. Confirm whether totals reflect the 30-row preview or the full saved
   source; never conflate them.

## Verification

- `agent validate` returns `ok: true`; worksheet frame count matches the
  workbook.
- Table row/column limits and formula/data-only behavior are disclosed.
- Full-data Extract nodes point to a contained `imports/...` path and preview
  beyond row 30 when full data is required.
- Dataset counts and column names match the intended sheets.
- Reference/fidelity coverage is reported when requested.
- XLSX proof opens and uses the intended dataset scope.

## Output contract

Return staged blueprint path, worksheet frame count, table dimensions,
starter/full dataset node names and paths, truncation/formula warnings,
reference coverage, validation/pipeline/build evidence, and manual cleanup.

See [smart-import](../smart-import/SKILL.md) for common staging/re-import rules
and [Saving Tabular Imports as Data Flow Sources](../../../docs/IMPORT_EDITING.md#saving-tabular-imports-as-data-flow-sources)
for the full-source path.

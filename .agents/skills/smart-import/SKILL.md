---
name: smart-import
description: Route an existing PPTX, Word, HTML, PDF, Figma, or XLSX source into an editable Blueprint Studio project. Use when the source format is unclear, when several formats are involved, or when an import needs staging, fidelity review, validation, and handoff.
---

# Smart import router

Turn an existing document into a **reviewable Blueprint draft**, not directly
into a finished deliverable. The editable `blueprint.json` is the product;
rendered documents are downstream artifacts.

## Choose the format skill

| Source | Load |
|---|---|
| `.pptx`, `.potx` | [pptx-import](../pptx-import/SKILL.md) — first priority and reference path |
| `.docx`, `.dotx` | [word-import](../word-import/SKILL.md) |
| `.html`, `.htm` | [html-import](../html-import/SKILL.md) |
| `.pdf` | [pdf-import](../pdf-import/SKILL.md) |
| `.fig`, `.svg`, Figma-exported `.json`, or Figma URL | [figma-import](../figma-import/SKILL.md) |
| `.xlsx`, `.xltx` | [xlsx-import](../xlsx-import/SKILL.md) |

For a PowerPoint-first engagement, prove the PPTX path end to end before
generalizing the workflow to the other formats.

## Inputs to establish

1. Source path or Figma URL/key.
2. Desired outcome: editable Design canvas, Data Flow source, theme extraction,
   or a combination.
3. Whether to create a new project or append imported pages to an existing
   project. Default to a new draft.
4. Whether source-reference/fidelity images are wanted. They are local review
   aids and are excluded from exports.
5. For Figma URL imports only: a read-only personal access token supplied at
   runtime. Never request a token for a local `.fig` or `.svg`.

Ask only for a missing input that blocks the import. Do not ask for output
paths outside the repository; stage under `work/import/` unless the user names
another safe workspace-relative location.

## Workflow

1. **Identify by extension and content.** Do not trust the filename alone.
   Unsupported legacy `.ppt`, `.doc`, and `.xls` files must be converted to
   `.pptx`, `.docx`, and `.xlsx` first. `.xlsm` macros are not supported.
2. **Preserve the source.** Read bytes only. Never overwrite, rename, or
   "repair" the original.
3. **Load the matching format skill** and follow its import path. For most
   imports, the first-class CLI stages the draft, saves `import-report.txt`,
   runs validation, and optionally attaches references:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio import path/to/source.ext \
     --reference --json
   ```

   Pass `--no-extract-theme` to skip corporate theme extraction, `--save-source`
   for full CSV/XLSX Data Flow wiring, or `--out path/to/dir` to choose a safe
   staging directory. The equivalent Python API is:

   ```python
   from pathlib import Path
   from blueprint_studio.importer import import_document

   source = Path("path/to/source.ext")
   blueprint, report = import_document(source.name, source.read_bytes())
   ```

   Figma uses `python -m blueprint_studio figma import|url` (or
   `blueprint_studio.figma.import_figma_file` / `figma_api_import`).
4. **Stage a draft.** The CLI stages under `work/import/<slug>/<slug>.blueprint.json`
   with `import-report.txt` beside it, and refuses to overwrite an existing
   blueprint unless `--overwrite` is passed explicitly.
5. **Attach references only through supported paths.** PPTX, Word, XLSX, and
   PDF support `--reference` (via `blueprint_studio.reference.add_source_references`);
   HTML and CSV do not. Figma URL and single-frame local `.fig`/`.svg` have
   their own reference paths. A reference failure is a warning, not a reason to
   invent a clean result.
6. **Review the report.** Surface unsupported objects, approximations, missing
   images, blank/scanned pages, and row/column truncation. A non-empty
   blueprint with warnings is not a fully faithful import.
7. **Validate and inspect** before handoff:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent validate work/import/<slug>/<slug>.blueprint.json --pretty
   PYTHONPATH=engine python -m blueprint_studio.agent inspect work/import/<slug>/<slug>.blueprint.json --pretty
   ```

8. **Render a sample deliverable** to a temporary output directory and inspect
   it. Use the format appropriate to the frame role (`pptx` for slide frames,
   `docx`/`pdf` for page frames, `xlsx` for sheet frames).
9. **Hand off with an honest boundary:** editable nodes, approximations,
   reference coverage, data-source coverage, and what a human still needs to
   repair.

## Re-import rule

The current importers create fresh node and frame ids. Treat every run as a
new draft. Do not claim preservation of layout edits, data bindings, or slot
ids on re-import. If an update to an existing project is requested, compare the
new draft and migrate approved changes deliberately.

## Verification

- The source still exists unchanged and the staged blueprint is a new file.
- The report was read; warnings appear in the handoff.
- `agent validate` returns `ok: true` (or every failure is reported and fixed).
- `agent inspect` agrees with the expected pages/frames/datasets.
- A sample output exists and was opened or programmatically inspected.
- Reference/diff assets, when requested, live under
  `workspace/imports/_references/` and are absent from exports.
- No token, credential, or source document appears in generated logs or
  manifests.

## Output contract

Return:

- staged blueprint path;
- source format and import route;
- editable object counts and dataset counts;
- approximation/unsupported-object summary;
- reference/fidelity coverage, if requested;
- validation and sample-render evidence;
- remaining manual cleanup.

See the [repository fidelity matrix](../../../docs/IMPORT_EDITING.md) for the
format-level boundaries and [Figma Import](../../../docs/FIGMA_IMPORT.md) for
Figma-specific privacy rules.

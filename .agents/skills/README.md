# Blueprint Studio import skills

Portable Agent Skills for turning existing documents into editable Blueprint
Studio projects. They work with Positron Assistant, GitHub Copilot, and other
agents that read `.agents/skills/<name>/SKILL.md`.

## Priority

PPTX is the reference implementation and first priority. The remaining formats
follow in the requested order:

| Priority | Skill | Source formats | Import path |
|---|---|---|---|
| 1 | [pptx-import](pptx-import/SKILL.md) | `.pptx`, `.potx` | `blueprint_studio.importer.import_document` |
| 2 | [word-import](word-import/SKILL.md) | `.docx`, `.dotx` | `blueprint_studio.importer.import_document` |
| 3 | [html-import](html-import/SKILL.md) | `.html`, `.htm` | `blueprint_studio.importer.import_document` |
| 4 | [pdf-import](pdf-import/SKILL.md) | `.pdf` | `blueprint_studio.importer.import_document` |
| 5 | [figma-import](figma-import/SKILL.md) | `.fig`, `.svg`, Figma-exported `.json`, Figma URL | `blueprint_studio.figma.import_figma_file` / `figma_api_import` |
| 6 | [xlsx-import](xlsx-import/SKILL.md) | `.xlsx`, `.xltx` | `blueprint_studio.importer.import_document` |

[smart-import](smart-import/SKILL.md) is the router: use it when the format is
not yet known or when an import needs the common staging, validation, and
handoff contract.

## Data Flow & Binding Skills

- [slide-dataflow-infer](slide-dataflow-infer/SKILL.md) — Infer Data Flow nodes
  (`extract`, `transform`, `publish`) from charts, tables, KPIs, and numbers on
  slides/pages and link (`bind` and `metrics`) slide layers to those datasets.

## Shared conventions

- Prefer the first-class CLI (`PYTHONPATH=engine python -m blueprint_studio import <file> [--reference] [--save-source] [--json]` or `figma import|url`) or the underlying Python API.
- Stage generated drafts under `work/import/`; never modify the source file.
- Do not overwrite an existing `*.blueprint.json` unless the user explicitly
  asks. A fresh import creates fresh node ids, so it is not a binding-preserving
  update.
- Read the import report before claiming success. Warnings are part of the
  result, not noise.
- Keep source references and `_references` assets non-exported. They are review
  aids, not deliverable content.
- Preserve privacy: local imports stay local. Only the Figma URL path needs a
  token or network access, and that token must never be logged or persisted.
- Validate the staged blueprint before handing it to Design, Data Flow, or a
  build.

## Maintenance check

Run the structural skill checks with the repository test suite:

```bash
PYTHONPATH=engine python -m pytest engine/tests/test_agent_skills.py -q
```

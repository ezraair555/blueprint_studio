# Blueprint Studio — agent guide

Blueprint Studio turns an editable `blueprint.json` into PDF, PPTX, DOCX,
XLSX, HTML, Markdown, and a reproducible Python data workflow. Work from the
repository root and use the project's Python environment.

## Start here

- **Importing an existing document:** read
  [`.agents/skills/smart-import/SKILL.md`](.agents/skills/smart-import/SKILL.md),
  then the format-specific skill. PPTX is the first-priority/reference path.
- **Building or changing a report:** read
  [`docs/DOCUMENT_WORKFLOW.md`](docs/DOCUMENT_WORKFLOW.md) and
  [`docs/SCHEMA.md`](docs/SCHEMA.md).
- **Using the JSON agent API:** read
  [`docs/AGENT_INTERFACE.md`](docs/AGENT_INTERFACE.md). Prefer it over scraping
  Studio UI output.
- **Starting from a written brief:** read [`docs/INTAKE.md`](docs/INTAKE.md).
  `brief-validate` / `brief-plan` check an optional `*.intake.md` and print the
  exact ordered agent commands; neither writes files.

## Commands

```bash
# One-time setup (or activate the existing .venv first)
python -m pip install -r requirements-dev.txt

# Import a local document or .fig/.svg into work/import/<slug>/
PYTHONPATH=engine python -m blueprint_studio import path/to/file.pptx --reference --json
PYTHONPATH=engine python -m blueprint_studio figma import path/to/file.fig --reference --json

# Validate a staged or saved blueprint
PYTHONPATH=engine python -m blueprint_studio.agent validate path/to/file.blueprint.json --pretty
PYTHONPATH=engine python -m blueprint_studio.agent inspect path/to/file.blueprint.json --pretty

# Profile published datasets before writing KPI/chart/table bindings
PYTHONPATH=engine python -m blueprint_studio.agent pipeline-profile path/to/file.blueprint.json --pretty

# Or call the JSON agent interface directly for in-memory Figma import
PYTHONPATH=engine python -m blueprint_studio.agent figma-import path/to/file.fig --pretty

# Run the full suite before committing
PYTHONPATH=engine python -m pytest engine/tests -q
```

## Working rules

- Keep source files immutable. Stage generated import drafts under
  `work/import/` and generated deliverables under a separate output directory.
- Treat `blueprint.json` as the source of truth. Generated PDFs, decks, and
  documents are derived artifacts.
- Do not claim a clean import from an exit code alone: inspect the import report
  and warnings, validate the blueprint, and open the rendered output.
- Never write Figma tokens, Studio auth tokens, or source documents into logs,
  manifests, or commits.
- Reference images under `workspace/imports/_references/` are local design aids
  and must stay out of exported deliverables.
- A new import creates new node ids. Do not describe it as a re-import that
  preserves data bindings or layout edits unless that behavior is implemented
  and tested.

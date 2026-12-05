# Copilot instructions — Blueprint Studio

Blueprint Studio is a local-first document system. One `blueprint.json` drives
four surfaces: Design, Data Flow, Themes, and Blueprint & Build.

## Setup

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest engine/tests -q
```

On Windows, use `Start-BlueprintStudio.ps1` in `launchers/` instead.

## Architecture rules

- `blueprint.json` is the source of truth; generated files are derivatives.
- Design + Data Flow + Theme are one model. Do not create a separate
  technology-only planning phase.
- Only top-level `frame` nodes export. Child coordinates are frame-local.
- Every data-bearing KPI, table, or chart binds to a published dataset.
- Never invent numbers, dates, sources, or citations. Missing data must be
  visible.
- `pipeline.py` supplies data; `build_all.py` renders documents;
  `BLUEPRINT.md`, `spec.md`, `THEME.md`, and `AGENT_RUNBOOK.md` are the
  human/AI contract.
- AI text generation is opt-in per text box. Only update `aiText.enabled`
  nodes through `ai_answers.json`; preserve layout, styling, and bindings.
- Keep the HTTP server authenticated and path-contained. Never add wildcard
  CORS, unauthenticated API routes, or unrestricted file reads/writes.

## Tests

- Python: `python -m pytest engine/tests -q`
- JavaScript: `for file in studio/js/*.js; do node --check "$file"; done`
- Add a regression test for every new renderer, pipeline op, agent action, or
  import path.

## Documentation

- `docs/LOCAL_DOCUMENT_STUDIO.md` — onboarding and workflow
- `docs/DOCUMENT_WORKFLOW.md` — artifact and reproducibility contract
- `docs/FIGMA_IMPORT.md` — Figma on-ramp
- `docs/TRUST_AND_QA.md` — metrics, QA, citations, review, scenarios, templates
- `docs/IMPORT_EDITING.md` — import fidelity matrix
- `docs/AGENT_INTERFACE.md` — JSON agent API

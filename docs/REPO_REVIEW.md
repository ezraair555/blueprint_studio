# Blueprint Studio — Repository Review (2026-11-27)

Repository: `ezraair555/blueprint_studio`  
Branch reviewed: `main`  
Commit reviewed: `88001c1` (`Add new-user guides and AI blueprint templates`)

> **Update 2026-11-28:** This review records the repository at `88001c1`.
> Current `main` is `daf0078`; the suite now has 39 passing tests, and the
> agent interface, Spec Kit-inspired governance, AI text briefs, contextual text
> formatting, layer renaming, the icon library, and documentation screenshots
> have landed. The remaining recommendations below still apply unless marked
> otherwise.

## What is strong

- **One schema contract.** `docs/SCHEMA.md` is explicit about frames, nodes,
  bindings, themes, pipelines, and export routing.
- **Real multi-format output.** PDF, PPTX, DOCX, XLSX, HTML, Markdown, and a
  standalone bundle all come from the same normalized blueprint.
- **Useful documentation path.** Getting Started, Design, Python Workflow, AI
  Blueprint, Templates, and the schema now form a coherent learning sequence.
- **Test coverage at the engine boundary.** The suite covers model, pipeline,
  renderers, server, imports, themes, and the new agent interface (18 tests
  passing on 2026-11-27).
- **Local-first.** The engine works without the browser or a hosted service.
- **Useful HTTP API.** The Studio server exposes health, render, pipeline,
  theme, project, import, and bundle endpoints.

## Gaps found

1. **No agent contract.** The human CLI prints prose; an agent had to scrape
   `Built pdf -> ...` lines and could not inspect or validate a project first.
2. **No structured errors.** CLI failures are plain `Error: ...` strings, not
   stable machine-readable failures.
3. **No project metadata.** There is no `pyproject.toml`, no package install
   target, and no dev-requirements file; `PYTHONPATH=engine` is required.
4. **Tests need a runner.** Tests are pytest-style, but `requirements.txt`
   does not include pytest.
5. **No CI workflow.** There is no `.github/workflows` test matrix in the
   reviewed commit.

## What was added

- `engine/blueprint_studio/agent.py` — JSON-only Python API and CLI for
  `describe`, `manifest`, `inspect`, `validate`, `build`, `pipeline`,
  `theme_extract`, `bundle`, and `save`.
- `engine/blueprint_studio/cli.py` — `agent` subcommand forwarding to the new
  interface.
- `engine/tests/test_agent.py` — tests for catalog, inspect, validate, pipeline
  preview, build, hashes, and failure handling.
- `docs/AGENT_INTERFACE.md` — contract and examples.
- `README.md` — agent-interface quick start.
- `requirements-dev.txt` — test runner dependency.

## Recommended next steps

1. Add `pyproject.toml` with a console script, package discovery for `engine/`,
   and a `pytest` extra; then `pip install -e .` replaces `PYTHONPATH=engine`.
2. Add `.github/workflows/tests.yml` running the suite on Python 3.11–3.14.
3. Add a thin `POST /api/agent` endpoint that maps the same actions to the
   existing HTTP server for remote callers.
4. Pin the tool manifest version and publish it alongside the skill so agents
   can register the tool without reading this repository.
5. Tag a release once the interface and CI are in place.

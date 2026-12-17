# Blueprint Studio — Agent Interface

> **Airflow CLI actions (added 2026-12-16):** `airflow-profiles`, `airflow-validate`, and `airflow-bundle` are available directly via `python -m blueprint_studio.agent`.

Blueprint Studio has two front doors:

- the human CLI (`python -m blueprint_studio ...`) for interactive use
- the agent interface (`python -m blueprint_studio.agent ...`) for tools and
  automation

The agent interface is intentionally narrow: every action returns one JSON
object on stdout, never a traceback, and never requires the Studio server to be
running. Existing non-bundle CLI and HTTP behavior is preserved; `bundle` adds
the governance artifacts described in [`GOVERNANCE.md`](GOVERNANCE.md).

## Quick start

From the repository root:

```bash
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.agent describe --pretty
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.agent inspect examples/workforce.blueprint.json --pretty
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.agent validate examples/workforce.blueprint.json --pretty
```

Build a report:

```bash
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.agent build \
  examples/workforce.blueprint.json \
  --out /tmp/workforce \
  --formats pdf,html,markdown \
  --param report_month=2026-11 \
  --pretty
```

`--pretty` is optional; compact JSON is the default for machine callers.

### Optional intake brief

If you keep a Markdown brief per report, validate it before running any stage:

```bash
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.agent brief-plan \
  workspace/briefs/q4-workforce.intake.md --pretty
```

`brief_validate` checks paths, theme sources, saved blocks, formats, and
placeholders without side effects. `brief_plan` returns the same checks plus an
ordered `argv` plan (`import` → `theme_extract` → `validate` → `checklist` →
`workflow_prepare` → `workflow_run` → `workflow_verify`) with `ready` or
`waiting` status per step. The contract is in [`INTAKE.md`](INTAKE.md).

### Profiling before binding

`pipeline_profile` executes the pipeline once and returns per-dataset
`rowCount`, `columnCount`, per-column `dtype`/`nullCount`/`distinctCount`,
and sample rows. Use it to confirm exact column names before writing a
KPI/chart/table binding:

```bash
PYTHONPATH=engine .venv/bin/python -m blueprint_studio.agent pipeline-profile \
  examples/workforce.blueprint.json --sample-rows 3 --pretty
```

Caps: 5 sample rows, 100,000 scanned rows, 200 columns per dataset; the
`truncated` flag reports when a cap applied. This is a real pipeline run, not a
free schema peek.

## Actions

| Action | CLI | What it does |
|---|---|---|
| `describe` | `agent describe` | Capabilities, formats, roles, presets, action catalog |
| `manifest` | `agent manifest` | Function-calling tool schema |
| `brief_validate` | `agent brief-validate <intake.md>` | Validate an optional intake brief: frontmatter, input paths, theme sources, blocks, formats, placeholders |
| `brief_plan` | `agent brief-plan <intake.md>` | Validate the brief and return the ordered `argv` plan for the stages below |
| `inspect` | `agent inspect <blueprint>` | Summary: pages, frames, nodes, datasets, bindings, AI text prompts, outputs |
| `validate` | `agent validate <blueprint>` | Structural, pipeline, and binding checks |
| `tasks` | `agent tasks <blueprint>` | Generate dependency-ordered `tasks.md` from the pipeline graph |
| `checklist` | `agent checklist <blueprint>` | Run the cross-modal pre-flight gate |
| `build` | `agent build <blueprint> --out DIR` | Run pipeline, bind data, render formats, hash outputs |
| `pipeline` | `agent pipeline <blueprint>` | Run and preview published datasets |
| `pipeline_profile` | `agent pipeline-profile <blueprint>` | Run and profile datasets: dtypes, nulls, distincts, sample rows |
| `theme_extract` | `agent theme-extract <files...> --name NAME --out DIR` | Extract `theme.json` + `THEME.md` |
| `bundle` | `agent bundle <blueprint> --out DIR` | Generate a self-contained bundle directory or zip |
| `save` | `agent save <blueprint> --out FILE` | Normalize and save; optionally copy into Studio projects |
| `workflow_prepare` | `agent workflow-prepare <blueprint> --out DIR` | Prepare a portable workflow directory (`AGENT_RUNBOOK.md`, `ai_prompts.json`, `ai_answers.template.json`, `workflow.json`, `pipeline.py`, `build_all.py`, `verify_workflow.py`, `workflow_manifest.json`) |
| `workflow_run` | `agent workflow-run <source> [--out DIR] [--ai-answers FILE]` | Run workflow end-to-end (optional AI answers -> pipeline -> binding -> render) and write `run_manifest.json` |
| `ai_prompts` | `agent ai-prompts <blueprint>` | Collect all `aiText.enabled` prompts in deterministic document order |
| `ai_apply` | `agent ai-apply <blueprint> --answers FILE [--out FILE]` | Apply AI answers to existing `aiText.enabled` nodes without mutating layout geometry or prompts |
| `workflow_verify` | `agent workflow-verify <dir>` | Verify `workflow_manifest.json` and/or `output/run_manifest.json` SHA-256 digests |
| `import` | `agent import <file> [--out DIR] [--reference]` | Import a local document (`.pptx/.docx/.xlsx/.csv/.html/.pdf`) or Figma (`.fig/.svg`; add `--figma-json` for a Figma-exported `.json`) |
| `figma_import` | `agent figma-import <file> [--out DIR] [--reference]` | Import a local `.fig`, `.svg`, or Figma-exported `.json` |
| `figma_url` | `agent figma-url <url> [--token-stdin \| --token-env FIGMA_TOKEN]` | Import a Figma file by URL/key (reads `FIGMA_TOKEN` or stdin; token is never stored) |
| `metrics_validate` | `agent metrics-validate <blueprint>` | Validate metric definitions and dataset columns |
| `metrics_compute` | `agent metrics-compute <blueprint>` | Compute certified metrics with lineage |
| `qa` | `agent qa <blueprint>` | Run structural, data, narrative, accessibility, and output QA |
| `snapshot` | `agent snapshot <blueprint> --workspace DIR` | Save a versioned blueprint snapshot |
| `versions` | `agent versions <slug> --workspace DIR` | List version history |
| `review_status` | `agent review-status <blueprint> <status>` | Set draft/in_review/approved with history |
| `scenario_capture` | `agent scenario-capture <blueprint> --workspace DIR --name NAME` | Capture parameters, dataset fingerprints, and metrics |
| `scenario_compare` | `agent scenario-compare <slug> <left> <right> --workspace DIR` | Compare two scenarios |
| `template_save` | `agent template-save <frame.json> --workspace DIR --name NAME` | Save a reusable frame template |
| `template_list` | `agent template-list --workspace DIR` | List frame templates |
| `template_load` | `agent template-load <id> --workspace DIR` | Load a frame template |

### Workflow artifacts & Local Studio HTTP endpoints

When running with the local Studio server (e.g. `powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1` on `http://127.0.0.1:8050/` or `python run_studio.py --port 8050`), the same workflow capabilities are exposed via authenticated HTTP endpoints (using the session cookie or `Authorization: Bearer <token>` from `workspace/.studio-token`):

- `POST /api/workflow/prepare` — writes `workspace/workflows/<slug>/` with `AGENT_RUNBOOK.md`, `ai_prompts.json`, `ai_answers.template.json`, `workflow.json`, `pipeline.py`, `build_all.py`, `verify_workflow.py`, and `workflow_manifest.json`.
- `POST /api/workflow/run` — runs the workflow into `workspace/workflows/<slug>/output/`, writes `run_manifest.json`, and returns download `url` paths under `/workflow-files/<slug>/...`.
- `GET /workflow-files/<slug>/<path>` — authenticated file download strictly confined to `workspace/workflows/<slug>/`.
- `POST /api/ai/prompts` and `POST /api/ai/apply` — export prompts and apply `ai_answers.json` without mutating layout.
- `POST /api/validate` — returns the same validation schema as `agent.validate`.
- `POST /api/pipeline/profile` — returns per-dataset row/column counts, dtypes, nulls, distincts, and sample rows.
- `POST /api/theme/tokenize` — replaces exact theme palette hex colors on canvas nodes and chart series with `token:<key>`.

See [`DOCUMENT_WORKFLOW.md`](DOCUMENT_WORKFLOW.md) for the complete designer/data/agent loop and [`LOCAL_WINDOWS.md`](LOCAL_WINDOWS.md) for the port `8050` Windows launcher.

### Build inputs

- `blueprint` — path to a `*.blueprint.json` (Python API also accepts a dict)
- `out` — output directory
- `formats` — comma-separated CLI list or `formats` array in Python
- `params` — `--param key=value` (repeatable) or a dict
- `theme` — optional `theme.json` override
- `--no-pipeline` — skip pipeline execution and use static values

### Governance inputs

- `--constitution PATH` — explicit workspace constitution; otherwise resolution
  follows `BLUEPRINT_STUDIO_CONSTITUTION` → cwd → repository root → user config.
- `--allow-blocked` — bundle a draft even when the checklist has blockers. The
  default is strict: a blocked checklist returns a `GovernanceError`.

```bash
PYTHONPATH=engine python -m blueprint_studio.agent tasks \
  examples/workforce.blueprint.json --pretty

PYTHONPATH=engine python -m blueprint_studio.agent checklist \
  examples/workforce.blueprint.json --pretty
```

`tasks` returns `tasks`, `phases`, `counts`, and the rendered `markdown`.
`checklist` returns `status` (`ready` or `blocked`), `summary`, individual
`checks`, `blocked`, `warnings`, and its rendered `markdown`.

### Bundle output

```json
{
  "ok": true,
  "action": "bundle",
  "path": "/abs/path/dist/workforce_brief",
  "zip": false,
  "constitution": {"source": "repository", "sha256": "..."},
  "tasks": {"total": 17, "parallel": 7},
  "checklist": {"status": "ready", "summary": {"pass": 10, "warn": 0, "fail": 0}},
  "manifestPath": "/abs/path/dist/workforce_brief/bundle-manifest.json"
}
```

For a zip, `manifestPath` is `null` and `manifestMember` is the path inside the
archive. A blocked strict bundle returns `ok: false` and includes the
`checklist` details under `error.details`.

### Build output

```json
{
  "ok": true,
  "action": "build",
  "blueprint": {"name": "...", "slug": "...", "pages": 3, "frames": 6},
  "formats": ["pdf", "html"],
  "outputs": [
    {
      "format": "pdf",
      "path": "/abs/path/report.pdf",
      "bytes": 12345,
      "sha256": "..."
    }
  ],
  "datasets": {
    "kpis": {"columns": ["revenue"], "rows": [], "rowCount": 1}
  },
  "warnings": [],
  "log": ["[bind] ..."]
}
```

Paths are absolute, sizes are bytes, and hashes are SHA-256. The `log` is
diagnostic; agents should treat `outputs` and `datasets` as the machine facts.

## Python API

```python
from blueprint_studio import agent

print(agent.describe())

summary = agent.inspect("report.blueprint.json")
checks = agent.validate("report.blueprint.json")

result = agent.build(
    "report.blueprint.json",
    out="reports/latest",
    formats=["pdf", "html"],
    params={"report_period": "2026-10"},
)
if not result["ok"]:
    raise RuntimeError(result["error"])

preview = agent.pipeline("report.blueprint.json", preview_rows=5)
```

All functions return dictionaries. They do not print. `agent.run(action, **kwargs)`
is the generic dispatcher used by the CLI.

## Error contract

Failures are data, not tracebacks:

```json
{
  "ok": false,
  "action": "build",
  "error": {
    "type": "ValidationError",
    "message": "Blueprint failed validation; fix errors before building.",
    "details": {
      "errors": [{"code": "missing_bind_dataset", "message": "..."}],
      "warnings": []
    }
  }
}
```

`validate` returns `ok: false` when there are structural errors; warnings do not
block a build. Build runs validation first and refuses to render an invalid
graph.

## Tool manifest

Use `agent manifest` when registering this as a function-calling tool. The
manifest declares one `action` enum and the common inputs. A minimal call:

```json
{
  "action": "build",
  "blueprint": "/home/lucas/reports/monthly.blueprint.json",
  "out": "/home/lucas/reports/latest",
  "formats": ["pdf", "html"],
  "params": {"report_period": "2026-10"}
}
```

## Global data rules

`describe`, `inspect`, and `pipeline_profile` include a `dataRules` object with
the global Markdown document (`markdown`), `sha256`, `bytes`, `file`, and
`exists`. When the workspace has no `DATA_RULES.md`, the built-in default is
returned with `exists: false`; read-only agent actions do not create it.

Edit the canonical document in **Data Flow → Data Rules**, or through the
local HTTP API:

```bash
curl -H "Authorization: Bearer $(cat workspace/.studio-token)" \
  http://127.0.0.1:8790/api/data-rules

curl -X PUT -H "Authorization: Bearer $(cat workspace/.studio-token)" \
  -H "Content-Type: application/json" \
  -d '{"markdown":"# Global Data Rules\n"}' \
  http://127.0.0.1:8790/api/data-rules
```

Saves are atomic and keep a timestamped backup under
`workspace/.data-rules-backups/`. Generated `BLUEPRINT.md`, `AGENT_RUNBOOK.md`,
and workflow manifests carry the rules or their SHA-256 so a downstream agent
can prove which version it used.

## Design rules

- **Local-first.** No server, no browser, no network requirement.
- **One JSON document.** CLI stdout is exactly one JSON object.
- **No hidden side effects.** Only `build`, `theme_extract`, `bundle`, and
  `save` write files; `inspect`, `validate`, `describe`, `manifest`, `tasks`,
  `checklist`, and `pipeline` do not.
- **Absolute evidence.** Build returns absolute paths, byte counts, and hashes.
- **No external delivery.** The interface never emails, uploads, or publishes.
- **Frame-local IDs.** Node IDs are checked within each frame; duplicate frame
  IDs are errors. This matches the frame-local coordinate contract.
- **Backward compatible.** `python -m blueprint_studio build` and the HTTP API
  keep their existing behavior.

## Integration with OpenClaw / gold_skills

The gold Blueprint Studio skill should call `describe` first, then `inspect`
and `validate`, then `build`. A typical agent command is:

```bash
PYTHONPATH=/home/lucas/Applications/BlueprintStudio/engine \
  /home/lucas/Applications/BlueprintStudio/.venv/bin/python \
  -m blueprint_studio.agent build /path/report.blueprint.json \
  --out /path/reports/latest --formats pdf,html --pretty
```

The agent can read `outputs[].path` and attach or link the result without
parsing human log lines.

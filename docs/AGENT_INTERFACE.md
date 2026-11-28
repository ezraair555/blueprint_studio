# Blueprint Studio — Agent Interface

Blueprint Studio has two front doors:

- the human CLI (`python -m blueprint_studio ...`) for interactive use
- the agent interface (`python -m blueprint_studio.agent ...`) for tools and
  automation

The agent interface is intentionally narrow: every action returns one JSON
object on stdout, never a traceback, and never requires the Studio server to be
running. The existing CLI and HTTP API are unchanged.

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

## Actions

| Action | CLI | What it does |
|---|---|---|
| `describe` | `agent describe` | Capabilities, formats, roles, presets, action catalog |
| `manifest` | `agent manifest` | Function-calling tool schema |
| `inspect` | `agent inspect <blueprint>` | Summary: pages, frames, nodes, datasets, bindings, outputs |
| `validate` | `agent validate <blueprint>` | Structural, pipeline, and binding checks |
| `build` | `agent build <blueprint> --out DIR` | Run pipeline, bind data, render formats, hash outputs |
| `pipeline` | `agent pipeline <blueprint>` | Run and preview published datasets |
| `theme_extract` | `agent theme-extract <files...> --name NAME --out DIR` | Extract `theme.json` + `THEME.md` |
| `bundle` | `agent bundle <blueprint> --out DIR` | Generate a self-contained bundle directory or zip |
| `save` | `agent save <blueprint> --out FILE` | Normalize and save; optionally copy into Studio projects |

### Build inputs

- `blueprint` — path to a `*.blueprint.json` (Python API also accepts a dict)
- `out` — output directory
- `formats` — comma-separated CLI list or `formats` array in Python
- `params` — `--param key=value` (repeatable) or a dict
- `theme` — optional `theme.json` override
- `--no-pipeline` — skip pipeline execution and use static values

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

## Design rules

- **Local-first.** No server, no browser, no network requirement.
- **One JSON document.** CLI stdout is exactly one JSON object.
- **No hidden side effects.** Only `build`, `theme_extract`, `bundle`, and
  `save` write files; `inspect`, `validate`, `describe`, `manifest`, and
  `pipeline` do not.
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

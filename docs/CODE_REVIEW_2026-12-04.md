# Blueprint Studio code review — 2026-12-04

Scope: the Antigravity/local working copy at `/home/lucas/Applications/BlueprintStudio`.
Method: direct source review, `pytest`, `ruff`, and targeted Wonder (Muse Wonder 1.0)
second-opinion review. Findings were verified with harmless local proofs; no
external targets or destructive payloads were used.

## Baseline

- Tests: **18 passed** (`PYTHONPATH=engine .venv/bin/python -m pytest engine/tests -q`).
- Lint: **151 ruff findings**, concentrated in `importer.py` (42) and
  `theme/extract.py` (36). 35 are auto-fixable.
- The installed copy has no `.git` metadata, so this is a file-based review,
  not a PR review. The older `docs/REPO_REVIEW.md` recommendations
  (`pyproject.toml`, CI, release tagging) are still open.

## Critical

### 1. The localhost API is an unauthenticated code-execution and file-access boundary

Evidence:

- `server.py:89-92` returns `Access-Control-Allow-Origin: *`; no route checks
  authentication or `Origin`/`Host`.
- `server.py:276` and `server.py:320` execute caller-supplied pipelines.
- `pipeline/codegen.py:268` executes `transform.python` code with `exec()`.
- `pipeline/codegen.py:445-457` accepts absolute paths and `../` for pipeline
  inputs and outputs. Verified: an extract node read `/etc/passwd`, and a load
  node wrote outside its `base_dir`.
- `render/__init__.py:31-47` and `render/html.py:36-45` read any local file
  named by an image `src` and base64-embed it in rendered HTML. Verified with
  `/etc/hostname`.
- `server.py:240-242` serves rendered output under `/files/...`.

Impact: with Studio running, a malicious web page can POST to
`127.0.0.1:8765`, read local files through rendered output, write files through
load nodes, or execute Python through a transform. Binding to localhost does
not stop browser-originated requests; `--lan` additionally exposes the same
API to the network.

Recommended fix:

1. Generate a per-launch random token, require it on every `/api/*` request,
   and validate `Origin` and `Host` (DNS-rebinding protection).
2. Replace wildcard CORS with the exact Studio origin; reject cross-origin
   writes.
3. Treat blueprint pipelines as untrusted code: disable `transform.python` for
   HTTP callers and run pipelines in a sandboxed subprocess with a read-only
   input root and a dedicated output root.
4. Require an explicit, authenticated opt-in for `--lan`.

### 2. Pipeline paths escape the workspace

`codegen.py:445-457` returns absolute paths unchanged and joins relative paths
without containment checks. This affects CSV/Parquet/JSON/Excel extracts,
`http_json` (SSRF), `sql_db` (arbitrary DSNs), and every load operation.

Fix: resolve both paths and require `is_relative_to(base_dir)`; reject absolute
paths by default. Use separate allowlisted input and output roots. For
`http_json`, allowlist schemes/hosts and block private/link-local addresses.

## High

### 3. HTML/CSS injection in rendered reports

`render/html.py:342-345` interpolates theme color **keys** and font families
into a `<style>` block without escaping. Verified: a font value containing
`</style><script>...` broke out of the stylesheet and produced executable
markup.

Fix: validate theme keys against a fixed token set, sanitize font names, escape
CSS values with a real CSS escaper, and add a restrictive Content-Security-Policy
to generated HTML.

### 4. Generated `pipeline.py` source injection

`pipeline/codegen.py:393-398` interpolates `meta.name` and `meta.description`
raw into a triple-quoted module docstring. A value containing `"""` changes
the generated source (at minimum causing syntax corruption; the current
`from __future__` placement happens to block the simplest execution payloads).

Fix: emit the header as `#` comments or use `_py_repr(header_doc)` instead of
an f-string docstring. Add a regression test with quotes/newlines in metadata.

### 5. Unbounded request and work sizes

`server.py:117-119` reads any `Content-Length`; `server.py:366` and `:440`
base64-decode unbounded uploads; `previewRows` is unbounded and duplicate
formats are rendered repeatedly.

Fix: cap body/upload size (for example 25 MB) with HTTP 413, clamp
`previewRows` to 1–200, dedupe/cap formats, and set handler timeouts.

## Medium

### 6. The importer fabricates chart data

`importer.py:284-286` replaces an unreadable chart with
`[10, 20, 30]`. That violates the workspace constitution and the Blueprint
Studio rule against invented numbers.

Fix: keep the chart frame with an explicit "source chart could not be read"
state and an empty dataset; record the failure in the import report.

### 7. Silent overwrites and weak auditability

- `server.py:401-423` overwrites existing themes/projects with the same slug;
  `server.py:282-286` reuses output directories.
- `server.py:81-83` silences request logging.
- 25 `except Exception: pass` blocks (mostly `importer.py` and
  `theme/extract.py`) hide partial imports.

Fix: return 409 or version existing slugs, log requests and suppressed
exceptions, and surface import warnings in the API response.

### 8. Spreadsheet formula injection

`render/xlsx.py:298-299` and `:326-335` write source strings directly. Values
beginning with `=`, `+`, `-`, or `@` become live formulas when opened in Excel.

Fix: force string cells for untrusted text (prefix `'` or set
`cell.data_type = "s"`).

### 9. Smaller hardening items

- `server.py:143-145`: re-check containment after appending `index.html`; a
  symlinked index can escape the served directory.
- `server.py:247,465`: return generic client errors; log detailed exceptions
  server-side instead of exposing paths/SQL.
- `codegen.py:21,598`: sanitized relation-name collisions can overwrite a
  registered dataset; reject duplicate normalized names.

## Suggested order

1. Lock down the HTTP boundary (token + Origin/Host checks + CORS).
2. Sandbox pipeline execution and enforce path containment.
3. Fix HTML/CSS escaping and generated-source interpolation.
4. Add request limits and the chart-data/overwrite/formula-injection fixes.
5. Add regression tests for each item, then address packaging/CI and the
   151 lint findings (`ruff --fix` first, then the broad `except` blocks).

## Verification artifacts

Harmless proofs used during review:

- Read `/etc/passwd` through a generated extract node.
- Wrote a CSV outside the configured pipeline `base_dir`.
- Embedded `/etc/hostname` in a rendered HTML image node.
- Injected a `</style><script>` sequence through a theme font value.

All temporary files and marker paths were removed after verification.

## Remediation — 2026-12-04 19:25 ET

Implemented by **Gemini 4 Neon** via the Gemini CLI (`--approval-mode yolo`)
from the scoped brief in `/tmp/neon-blueprint-fixes.md`, then independently
verified by Ezra.

Backup before changes:
`/tmp/blueprint-studio-backup-20261204-1909.tar.zst`.

Changed files:

- `engine/blueprint_studio/server.py` — per-process auth token, tokenized
  startup URL, HttpOnly/SameSite=Strict cookie, Bearer/cookie auth for
  `/api/*` and `/files/*`, Origin/Host validation, exact-origin CORS, 25 MiB
  body/upload caps, `previewRows` clamp, format dedupe, 409 overwrite
  protection, token-redacted request logging.
- `engine/blueprint_studio/pipeline/codegen.py` — lexical path containment for
  pipeline inputs/outputs; safe module docstring emission.
- `engine/blueprint_studio/render/__init__.py` — lexical `base_dir`
  containment for image file loads.
- `engine/blueprint_studio/render/html.py` — theme color-key allowlist, CSS
  escaping for fonts, escaped image `src`, restrictive CSP meta tag.
- `engine/blueprint_studio/importer.py` — removed fabricated chart data; empty
  chart plus import warning; bound loop variable in `_walk_shapes`.
- `engine/blueprint_studio/render/xlsx.py` — formula-like strings forced to
  string cells with `quotePrefix`.
- `engine/tests/test_security.py` — 10 new security regression tests;
  `test_server.py` and `test_import.py` updated for auth.

Verification after remediation:

- `pytest engine/tests -q`: **28 passed**.
- `ruff check engine`: **146 pre-existing findings**, down from 151; no new
  findings in the new security tests.
- Original exploit proofs re-run: absolute and `../` pipeline reads blocked,
  outside writes blocked, `/etc/hostname` image read blocked, `</style>`
  breakout blocked, metadata payload compiles without executing.
- HTTP checks: no token → 401, valid token → 200, evil Origin → 403, evil
  preflight → 403 with no `Access-Control-Allow-Origin`, token query → 302
  with HttpOnly cookie.
- Example `examples/workforce.blueprint.json` still builds HTML, PDF, and
  Markdown successfully.
- Launcher integration: `run_server()` writes the token to
  `workspace/.studio-token` (mode 600); `open_blueprint_studio.sh` validates
  it against `/api/health` and opens the tokenized URL. Verified the launcher
  produces the expected URL and the service returns 401 without a token, 200
  with it.

Operational note: the server prints a tokenized URL at startup and writes the
token to `workspace/.studio-token`. Use `open_blueprint_studio.sh` (or the
printed URL / `Authorization: Bearer <token>`); API calls without the token
receive 401. The token changes on each restart. `blueprint-studio.service`
was restarted after the fixes and is active on `127.0.0.1:8790`.

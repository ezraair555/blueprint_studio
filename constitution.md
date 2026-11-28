# Blueprint Studio Workspace Constitution

> **Version:** 1.0.0 · **Status:** Active · **Scope:** every Blueprint Studio
> project and every exported bundle on this host.

This constitution is the workspace-level contract above individual project
specs. A project may add stricter rules, but it must not weaken these rules.
When a project spec and this document disagree, this document wins.

## 1. Source of truth

1. `blueprint.json` is the machine source of truth. `BLUEPRINT.md` / `spec.md`,
   `tasks.md`, `checklist.md`, and rendered artifacts are derivatives.
2. Generated artifacts must be reproducible from the blueprint and its declared
   inputs. Do not patch generated output by hand.
3. The project spec must stay unified: layout, data nodes, and stack intent are
   one design surface. Do not introduce a separate technology-only planning
   phase.

## 2. Data integrity

1. Never invent a number, person, date, source, or citation. Missing or stale
   data must be rendered as a visible gap and called out in the checklist.
2. Every data-bearing KPI, table, or chart must bind to a published dataset.
   Static text and intentionally fixed values are allowed, but they must be
   distinguishable from live data.
3. Preserve provenance: source paths, query text, parameters, and freshness
   belong in the bundle. Do not ship credentials, tokens, or private records.
4. Local persistence defaults to DuckDB. Pipelines must be deterministic for a
   fixed input set and must not require network access during a build.

## 3. Engineering rules

1. Python code must be Python 3.10+ compatible, use type hints on public
   functions, and avoid unnecessary dependencies.
2. Keep renderers pure: build functions return structured results and do not
   print or mutate global state.
3. Every new renderer, pipeline operator, or agent action needs a regression
   test. A change is not complete until the full test suite passes.
4. Errors must be explicit and machine-readable. Do not silently drop an
   unavailable renderer, dataset, or source file.
5. Preserve existing public APIs unless a breaking change is explicitly
   approved and documented.

## 4. Bundle contract

Every exported bundle must contain:

- `constitution.md` — this workspace contract;
- `spec.md` — the unified project specification, with a constitution header;
- `tasks.md` — dependency-ordered implementation tasks;
- `checklist.md` — the pre-flight readiness gate;
- `bundle-manifest.json` — status, artifact inventory, and hashes;
- `canvas.json` — the visual layout state;
- the runnable engine, pipeline, build script, theme, and source blueprint.

A bundle with unresolved pre-flight failures must not be handed to a coding
agent as ready-to-implement.

## 5. Review gate

Before export, verify every checkbox in `checklist.md`. A reviewer must be able
to answer: what is being built, which data feeds it, what is missing, and what
the next executable task is. If any answer is absent, the bundle is not ready.

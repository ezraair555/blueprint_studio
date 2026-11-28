# Bundle Governance

Blueprint Studio remains a visual-first, single-bundle compiler. It does not
adopt Spec Kit's multi-step slash-command state machine, and it does not split
the project into a technology-free `spec` pass and a separate `plan` pass. The
stack is part of the design intent.

Three Spec Kit conventions are adopted because they make handoffs stronger
without adding authoring ceremony:

1. a workspace constitution above every project;
2. dependency-ordered `tasks.md` derived from the pipeline graph;
3. a pre-flight `checklist.md` that blocks ambiguous bundles.

## 1. Workspace constitution

The canonical file is [`constitution.md`](../constitution.md) at the repository
root. It applies to every project and every exported bundle. A project spec may
add stricter rules, but it must not weaken the constitution.

Resolution order:

1. explicit `--constitution PATH` or Python `constitution=` argument;
2. `BLUEPRINT_STUDIO_CONSTITUTION`;
3. `./constitution.md`;
4. the repository root `constitution.md`;
5. `~/.config/blueprint_studio/constitution.md`;
6. a built-in fallback, which is reported as a warning in the checklist.

Every bundle includes `constitution.md`, its SHA-256, and a header reference in
`spec.md` and the legacy `BLUEPRINT.md` alias.

## 2. Dependency-ordered tasks

`tasks.md` is generated from the pipeline graph, not hand-written. The task
compiler uses a deterministic topological sort and emits stable IDs (`T001`,
`T002`, ...) in five phases:

- **Phase 1 — Setup** — resolve the constitution and validate the blueprint.
- **Phase 2 — Foundations** — extracts, transforms, and quality nodes.
- **Phase 3 — Data Contracts** — load and publish nodes.
- **Phase 4 — Canvas & UI** — one task per frame; frames are independent and
  marked `[P]`.
- **Phase 5 — Integration & Polish** — build all formats, then pass the
  checklist and package the bundle.

Each task records its dependencies by ID. Pipeline tasks inherit edges from the
node graph; frame tasks depend on the publish tasks for their bound datasets.
Cycles are rejected instead of producing a misleading task list.

Example:

```text
- [ ] **T002** **[P]** — employees_raw — extract.inline
  - Implement `employees_raw` as `extract.inline` (path=`data/employees.csv`).
  - Depends on: —
  - Blueprint node: `p1`
```

## 3. Pre-flight checklist

`checklist.md` is a hard gate, not a second task list. It checks:

- constitution presence and schema version;
- at least one exportable frame and no empty frames;
- no `[NEEDS CLARIFICATION]` markers anywhere in the blueprint;
- every binding targets a published dataset;
- every KPI/chart/table has either a binding or an explicit static payload;
- every pipeline node reaches a load/publish terminal, and every terminal has
  an upstream input;
- published datasets are actually used (warning);
- the pipeline graph is acyclic.

`bundle` uses `strict=True` by default. A blocked checklist returns a
structured `GovernanceError` and does not create the bundle. Use
`strict=False` or `--allow-blocked` only to inspect a deliberately incomplete
draft. The HTTP bundle endpoint and low-level `build_bundle_zip()` retain the
permissive default for backward compatibility; the bundle still contains the
blocked checklist and manifest status.

## 4. Bundle additions

A full bundle now contains:

```text
<slug>/
├── constitution.md
├── spec.md
├── tasks.md
├── checklist.md
├── bundle-manifest.json
├── canvas.json
├── BLUEPRINT.md        # legacy alias of spec.md
├── THEME.md
├── blueprint.json
├── theme.json
├── pipeline.py
├── build_all.py
├── requirements.txt
├── blueprint_studio/
└── README.md
```

`bundle-manifest.json` records the checklist status, task counts, artifact
inventory, constitution hash, and SHA-256 hashes of the generated text
artifacts. `canvas.json` carries the visual state without the data pipeline.

## 5. Commands

```bash
PYTHONPATH=engine python -m blueprint_studio.agent tasks \
  examples/workforce.blueprint.json --pretty

PYTHONPATH=engine python -m blueprint_studio.agent checklist \
  examples/workforce.blueprint.json --pretty

PYTHONPATH=engine python -m blueprint_studio.agent bundle \
  examples/workforce.blueprint.json --out dist --zip
```

`tasks` and `checklist` are read-only. Only `bundle` writes files.

## Why not the rest of Spec Kit?

- **No separate `plan.md`.** Blueprint components and executable data nodes are
  concrete stack choices; splitting them would create a second authoring pass.
- **No feature state machine.** The canvas, node graph, and blueprint JSON
  already hold live state. A deterministic bundle directory is cleaner for an
  agent handoff than branch tracking or slash commands.
- **No duplicate spec.** `spec.md` and `BLUEPRINT.md` are the same content; the
  alias preserves existing consumers while giving new agents the conventional
  filename.

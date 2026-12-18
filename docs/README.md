# Blueprint Studio Documentation

Blueprint Studio turns one source document into a designed deliverable, a runnable data pipeline, and an AI-ready specification. This index is the shortest path from "I opened the app" to "I handed a complete blueprint to an AI or developer."

## Screenshots

The [screenshot index](screenshots/README.md) maps every major workspace and
recent editing feature to a captured image. A quick view of the Design
workspace:

![Blueprint Studio Design workspace](screenshots/design-workspace.png)

## Start here

| Guide | Use it when |
| :--- | :--- |
| **[End-to-End Process](END_TO_END_PROCESS.md)** | Turning an existing report into a data-linked, parameterized, Airflow-scheduled workflow (Stages 1–6). |
| **[Gap Review & Refactoring Plan](GAP_REVIEW_END_TO_END.md)** | Codebase & test audit against the 6-stage process, with prioritized P0–P2 fixes and acceptance tests. |
| **[Getting Started](GETTING_STARTED.md)** | PowerPoint intake, folder and dataset setup, AI narrative, and building your first project. |
| **[Getting Started: Airflow](GETTING_STARTED_AIRFLOW.md)** | Optional Part 2: connect the Airflow tab, deploy a DAG, and trigger and verify a report run. |
| **[Workbench](WORKBENCH.md)** | Template-first intake: loading an existing PPTX/DOCX/XLSX/PDF and wiring slots to datasets. |
| **[Portable Apache Airflow](AIRFLOW.md)** | Scheduling data scripts, workflow builds, verification, and delivery on Airflow. |
| **[Design Guide](DESIGN_GUIDE.md)** | Creating pages, frames, layers, KPI cards, charts, tables, and themes. |
| **[Python Workflow Guide](PYTHON_WORKFLOW_GUIDE.md)** | Building an Extract → Transform → Quality → Load → Publish graph and binding data to the design. |
| **[AI Blueprint Guide](AI_BLUEPRINT_GUIDE.md)** | Preparing `BLUEPRINT.md`, `THEME.md`, `blueprint.json`, and `pipeline.py` for an AI or developer handoff. |
| **[Templates](TEMPLATES.md)** | Copy-paste briefs, frame plans, data contracts, and AI prompts. |
| **[Agent Interface](AGENT_INTERFACE.md)** | Calling Blueprint Studio from a tool or automation with JSON-only actions. |
| **[Intake Briefs](INTAKE.md)** | Writing an optional `*.intake.md` brief and resolving it to the ordered agent plan. |
| **[Bundle Governance](GOVERNANCE.md)** | Workspace constitution, dependency-ordered tasks, and the pre-flight checklist gate. |
| **[Repository Review](REPO_REVIEW.md)** | Strengths, gaps, and the agent-readiness roadmap. |

The exact JSON, theme, pipeline, and HTTP contract is in **[SCHEMA.md](SCHEMA.md)**. If this guide and the schema disagree, the schema is authoritative.

## The mental model

A Blueprint Studio project has four inputs and one output:

```text
Design (what it looks like)
   + Theme (the corporate tokens and type rules)
   + Data Flow (where numbers come from)
   + Brief & AI Rules (how it should be reasoned about)
   = one blueprint that builds PDF / PPTX / DOCX / XLSX / HTML / Markdown
```

A useful way to remember it:

- **Frames are the pages.** Only frames export. Loose layers on the canvas are design scraps.
- **Nodes are the layers.** Text, rectangles, images, icons, KPIs, charts, and tables live inside frames.
- **The pipeline is the source of truth for numbers.** A bound KPI, table, or chart must never be hand-typed in the final artifact.
- **The theme is the source of truth for appearance.** Use tokens such as `token:primary`, not hard-coded colors.
- **`blueprint.json` is the machine source.** `BLUEPRINT.md` is the human/AI explanation. `THEME.md` is the brand contract. `pipeline.py` is the executable data contract.

## Recommended learning path

0. **Understand the 6-stage process** — read **[End-to-End Process](END_TO_END_PROCESS.md)** (`Data first. Document as template. Design last. Schedule everything.`).
1. **Open the starter demo** — File → **Load starter demo (Workforce)**. Study its frames, pipeline, and Blueprint & Build output.
2. **Build a one-slide KPI brief** — follow the 15-minute walkthrough in [Getting Started](GETTING_STARTED.md).
3. **Add a real data flow** — replace the inline sample with a CSV, Excel, Parquet, JSON, or SQL extract. Follow [Python Workflow Guide](PYTHON_WORKFLOW_GUIDE.md).
4. **Bind the data** — select a KPI, table, or chart, open the **Data** tab, and choose the published dataset.
5. **Run a full build** — open **Blueprint & Build**, select formats, and click **Build Selected**.
6. **Package for AI** — click **.ZIP Bundle** and hand the bundle, not a screenshot, to the AI. Follow [AI Blueprint Guide](AI_BLUEPRINT_GUIDE.md).

## Where things live

| Path | Purpose |
| :--- | :--- |
| `studio/` | Browser UI. No build step. |
| `engine/blueprint_studio/` | Python engine and renderers. |
| `workspace/projects/` | Saved `*.blueprint.json` projects. |
| `workspace/themes/` | Saved themes (`theme.json` + `THEME.md`). |
| `workspace/output/` | Generated artifacts from the Studio. |
| `workspace/workflows/` | Portable workflow directories with prompts, runbooks, and manifests. |
| `workspace/versions/` | Immutable blueprint snapshots and review history. |
| `workspace/scenarios/` | Captured parameter/metric scenarios for comparison. |
| `workspace/templates/` | Reusable frame templates. |
| `workspace/imports/` | CSV/Excel sources saved from document imports. |
| `docs/SCHEMA.md` | Canonical v2 data contract. |
| `docs/AGENT_INTERFACE.md` | JSON-only agent API and CLI contract. |
| `docs/DOCUMENT_WORKFLOW.md` | Design + Data Flow + Theme → agent-ready workflow. |
| `docs/FIGMA_IMPORT.md` | `.fig`, `.svg`, and Figma URL import. |
| `docs/TRUST_AND_QA.md` | Certified metrics, lineage, QA, review, scenarios, and templates. |
| `docs/GOVERNANCE.md` | Constitution, tasks, checklist, and bundle manifest rules. |
| `constitution.md` | Workspace engineering rules applied to every bundle. |
| `docs/REPO_REVIEW.md` | Repository review and agent-readiness notes. |
| `docs/screenshots/` | Documentation captures of each workspace and recent editing feature. |
| `examples/` | Demo blueprint, themes, and templates. |

## One rule to carry forward

**Design the output; specify the data; let the engine calculate.** If a number is important enough to appear in a deliverable, it should come from a published dataset or be clearly marked as static editorial content.

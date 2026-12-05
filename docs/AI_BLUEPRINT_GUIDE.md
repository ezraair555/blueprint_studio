# AI Blueprint Guide

A Blueprint Studio bundle is designed to be handed to an AI coding assistant, a developer, or a downstream automation. The AI should receive **the bundle**, not a screenshot and not a vague request.

The bundle separates four kinds of truth:

| Artifact | Truth it carries | Who should change it |
| :--- | :--- | :--- |
| `BLUEPRINT.md` | Intent, audience, rules, page structure, layer intent, data flow | Humans and AI authors |
| `THEME.md` | Brand tokens, typography, spacing, table rules, machine-readable theme | Design/brand owners |
| `blueprint.json` | Exact geometry and the complete machine source | The Studio; advanced users by hand |
| `pipeline.py` | Executable Extract → Transform → Quality → Load → Publish logic | Data engineers and AI coders |

`BLUEPRINT.md` is the narrative specification. `blueprint.json` is the source of truth. If the two disagree, fix `blueprint.json` first, then regenerate the bundle.

## 1. What "blueprint" means here

A complete blueprint answers five questions:

1. **What is being made?** Deliverable types, page count, format, and audience.
2. **What does each page prove?** The takeaway, evidence, and call to action.
3. **Where do the numbers come from?** Dataset names, columns, aggregations, and fallback behavior.
4. **What must never be invented?** Data, claims, logos, legal language, and brand colors.
5. **How will the result be checked?** Acceptance criteria and known gaps.

If an AI cannot answer those five questions from the bundle, the bundle is incomplete.

## 2. Author the brief before generating

Open **Blueprint & Build** and fill in the left panel:

### Core idea

One paragraph. State the decision the audience should make, not just the topic.

```text
Give the leadership team a monthly view of headcount, retention, and attrition by division so they can decide where to intervene next quarter.
```

### Target audience

Name the people and their context.

```text
Executive leadership team and division VPs. They know the business but will read this between meetings.
```

### Visual tone

Describe the design posture.

```text
Confident, concise, data-first. Generous whitespace. One takeaway per slide. No decorative charts.
```

### AI / developer rules

This is the most important field for AI handoff. Write explicit, testable rules:

```text
1. Preserve the frame geometry and layer hierarchy in blueprint.json.
2. All colors and fonts must resolve from THEME.md tokens; never hard-code a brand color.
3. Bound KPIs, tables, and charts must use pipeline datasets; never type a number by hand.
4. Keep slide titles under 12 words and lead with the conclusion.
5. Limit slide tables to 8 rows; put the full table in the workbook sheet.
6. Do not add logos, people, or claims that are not present in the source material.
7. If a dataset is empty or missing, render a visible gap; do not substitute an invented value.
```

### Frame notes and layer intent

Geometry tells an AI *where* something is. Intent tells it *why*.

- Use **frame notes** for page-level direction: "This page is the executive summary; the audience should leave knowing retention is improving but Sales is the risk."
- Use the **Data → AI / Developer Build Intent** field on individual layers for behavior: "Compute from `division_scorecard.headcount`; format with thousands separators; do not add a delta unless the previous period exists."
- Use **notes** (`N`) for comments that should appear in `BLUEPRINT.md` but not in the rendered artifact.

Good intent is specific:

```text
KPI: total active headcount for the reporting month.
Source: division_scorecard.headcount, sum.
Fallback: show "—" if the dataset has zero rows.
Do not label this as "employees" if the source includes contractors.
```

Bad intent is a restatement of the layer name:

```text
This is the headcount KPI.
```

## 3. The generated BLUEPRINT.md

The engine generates a Markdown specification with these sections:

1. **Design Brief** — idea, audience, tone, AI rules, notes.
2. **Parameters** — names, types, defaults, descriptions.
3. **Theme Summary** — colors, fonts, dimensions, voice, pointer to `THEME.md`.
4. **Pages, Frames & Layers** — frame roles, geometry, layer names, content/style summary, binding, intent, plus an **AI Text Generation Prompts** table for marked text layers.
5. **Designer & Speaker Notes** — frame notes and sticky notes.
6. **Data Pipeline (ELT)** — engine, Mermaid graph, node table, relation names, config.
7. **Outputs & Build Commands** — enabled formats, artifact names, build commands.

This is why naming matters. A layer called `Rectangle 17` is noise; a layer called `KPI · Headcount` is an instruction.

### Marking a text box for AI generation

Select a text, rectangle, ellipse, or note layer in **Design**. In the right panel, open
**AI Text Generation**, enable **Use prompt**, and fill in:

- **Generation prompt** — what the writer should produce.
- **Context to review** — datasets, parameters, and facts it should inspect.
- **Target answer / expected output** — the shape or answer the writer should target.
- **Criteria / constraints** — must-use facts, length, tone, and “do not invent” rules.

The layer's current text remains the static fallback. When enabled, the prompt block is
exported into `BLUEPRINT.md` and `spec.md` so a downstream AI agent has explicit
instructions instead of guessing what belongs in that box.

`BLUEPRINT.md` and `spec.md` include an **AI Text Box Instructions** table that
lists every text-capable box, its node ID, whether AI generation is required
(`YES` / `no`), the full prompt/context/target/criteria directions, and the
fallback text. The layer table also has an `AI text` column so reviewers can see
at a glance which boxes an agent must fill.

![AI Text Generation fields in the Data inspector](screenshots/ai-text-brief.png)

For generated reports, keep the prompts in a project-level `ai_prompts.json` and merge
that file into the blueprint during the monthly build. That way a rebuild does not wipe
the writing briefs. A generated board-report project uses this pattern: `build_blueprint.py` applies
`ai_prompts.json` to the generated nodes and updates `meta.aiPromptCount`.

## 4. The complete handoff package

Use **Blueprint & Build → .ZIP Bundle**. The bundle contains:

```text
<slug>/
├── constitution.md     # workspace engineering contract
├── spec.md             # human/AI design + data specification
├── tasks.md            # dependency-ordered implementation tasks
├── checklist.md        # pre-flight readiness gate
├── bundle-manifest.json # status, counts, artifact inventory, hashes
├── canvas.json         # portable visual layout state
├── BLUEPRINT.md        # legacy alias of spec.md
├── THEME.md            # brand rules and machine-readable tokens
├── blueprint.json      # exact source of truth
├── theme.json          # standalone theme
├── pipeline.py         # generated ELT script
├── build_all.py        # renders enabled outputs
├── requirements.txt
├── blueprint_studio/   # vendored engine
└── README.md
```

Before handing it over:

- [ ] The brief has an audience and a decision.
- [ ] `aiRules` contains at least five testable rules.
- [ ] Every page is a frame with a correct role.
- [ ] Every bound layer names its dataset and column/aggregation.
- [ ] The pipeline runs and the preview datasets are non-empty.
- [ ] The theme is embedded and `THEME.md` is present.
- [ ] The bundle builds locally in a clean folder.
- [ ] Known gaps are written down, not hidden.
- [ ] `checklist.md` says **READY**, not **BLOCKED**.

## 5. A reliable AI implementation prompt

Use this as the outer prompt when handing the bundle to an AI. Replace the bracketed fields.

```text
You are implementing a Blueprint Studio deliverable.

Attached bundle:
- BLUEPRINT.md: the design, content, and AI/developer rules
- THEME.md: the only allowed source for colors, fonts, spacing, and table styling
- blueprint.json: the exact geometry and source of truth
- pipeline.py: the data contract and executable ELT logic
- build_all.py: the local build entry point

Task:
Produce [PDF / PPTX / DOCX / XLSX / HTML / Markdown] for [audience] that satisfies the brief.

Hard constraints:
1. Preserve frame order, frame roles, and layer geometry from blueprint.json unless the brief explicitly allows a layout change.
2. Use only THEME.md tokens for color, type, spacing, and table styling. Do not introduce a new brand color.
3. Use only values produced by pipeline.py for bound KPIs, tables, and charts. Never invent, estimate, or hard-code a number.
4. If a dataset is missing, empty, or has the wrong columns, stop and report the exact dataset and column. Do not silently substitute.
5. Keep the page count and output formats listed in the brief.
6. Do not add logos, people, awards, claims, or legal language that are not in the bundle.
7. Put implementation notes and unresolved issues in a separate HANDOFF_NOTES.md.

Definition of done:
- All requested formats build without errors.
- Every bound layer resolves to a dataset column.
- Every page passes the visual checklist in BLUEPRINT.md.
- No placeholder tokens such as {{report_month}} remain unresolved.
- The output filenames match the slug in blueprint.json.

Before coding, summarize:
(a) the five most important constraints,
(b) every dataset and column you will use,
(c) any ambiguity that could change the output.
```

## 6. AI review loop

Use a two-pass loop instead of accepting the first render:

### Pass 1 — Structural review

- Does the output contain every frame, in the right order?
- Are the frame sizes and roles correct?
- Are tables and charts bound, not static?
- Are theme tokens applied consistently?

### Pass 2 — Editorial review

- Does each title state a takeaway?
- Is the evidence on the page sufficient for the claim?
- Is anything invented, overstated, or missing?
- Is the page readable at the target size?

Ask the AI to return a **change list against `blueprint.json`**, not an unrelated rewrite. That keeps the Studio as the source of truth.

## 7. Common AI failure modes

| Failure | Prevention |
| :--- | :--- |
| Invents a number because a dataset is empty | Explicit rule: render a visible gap and report the dataset. |
| Changes the layout to "improve" it | Preserve geometry unless the brief grants permission. |
| Hard-codes a brand color | Require theme tokens and include `THEME.md`. |
| Produces a beautiful deck with no data lineage | Bind KPIs, tables, and charts; include `pipeline.py`. |
| Writes generic slide titles | Require conclusion-oriented titles and give examples. |
| Drops the workbook or report | List every required format and acceptance criterion. |
| Leaves `{{param}}` placeholders | Include a final unresolved-placeholder check. |

## 8. Minimum viable AI handoff

If you cannot produce a full bundle yet, the minimum useful handoff is:

1. `BLUEPRINT.md` with brief, frame plan, and AI rules.
2. `THEME.md` with tokens.
3. `blueprint.json` with exact geometry.
4. A list of dataset names and columns.
5. A definition of done.

A screenshot alone is not a blueprint: it shows appearance but not data lineage, behavior, or acceptance criteria.

Next: use the copy-paste structures in [Templates](TEMPLATES.md).

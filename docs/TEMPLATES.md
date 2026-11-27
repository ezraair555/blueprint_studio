# Templates

Copy these structures into your project, a README, or a handoff note. Replace bracketed values and delete what does not apply.

For a working JSON starting point, open [`examples/templates/executive-kpi-brief.blueprint.json`](../examples/templates/executive-kpi-brief.blueprint.json).

## 1. One-page project brief

Use this in **Blueprint & Build → Project Brief & AI Rules**.

```markdown
## Project brief

**Name:** [Executive workforce brief]
**Slug:** [workforce_executive_brief]
**Audience:** [Executive leadership team and division VPs]
**Decision to support:** [Where should we intervene next quarter?]
**Tone:** [Confident, concise, data-first]
**Deliverables:** [PDF, PPTX, DOCX, XLSX, HTML, Markdown]
**Reporting period:** [2026-11]
**Owner:** [People Analytics]

### Core idea

[One paragraph explaining what the audience should understand or decide after reading.]

### Success looks like

- [The reader can state the main takeaway after 30 seconds.]
- [Every number can be traced to a named dataset.]
- [The same blueprint produces all requested formats without manual edits.]

### AI / developer rules

1. Preserve frame order, frame roles, and layer geometry from `blueprint.json`.
2. Use only colors, fonts, spacing, and table styles defined in `THEME.md`.
3. Bound KPIs, tables, and charts must use pipeline datasets; never invent numbers.
4. If a dataset is empty or a column is missing, show a visible gap and report the issue.
5. Keep slide titles under 12 words and lead with the conclusion.
6. Limit slide tables to 8 rows; put full detail in the workbook.
7. Do not add logos, people, claims, or legal language not provided in the source material.

### Known gaps

- [ ] [Replace the inline sample with the HRIS extract.]
- [ ] [Confirm the retention definition with HR.]
- [ ] [Add the approved corporate logo.]
```

## 2. Frame plan

Create one row per frame before drawing. This prevents a beautiful deck with no structure.

| # | Frame name | Role | Preset | Audience question | Takeaway | Evidence | Outputs |
| ---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Cover | slide | slide-16x9 | What is this? | Workforce health is improving overall | Period, owner, confidentiality | PPTX, PDF |
| 2 | Executive summary | slide | slide-16x9 | What should I know? | Retention is up; Sales is the risk | 3 KPIs, one trend chart | PPTX, PDF |
| 3 | Division detail | sheet | sheet | Where is the variance? | Sales and Support need attention | Full table, filters | XLSX |
| 4 | Actions | page | letter | What happens next? | Three owned actions with dates | Action table, owners | DOCX, PDF |

### Frame-level notes

Write these into the frame's **Speaker / Designer Notes**:

```text
Purpose: [why this frame exists]
Audience question: [what they are trying to answer]
Takeaway: [the sentence they should remember]
Evidence: [datasets and columns used]
Do not: [things the AI should avoid]
```

## 3. Data contract

Fill this in before building the pipeline. It becomes the contract between the graph and the design.

| Dataset | Grain | Columns | Source | Owner | Refresh |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `division_metrics` | one row per division | `division`, `headcount`, `retention` | HRIS extract | People Analytics | Monthly |
| `monthly_trend` | one row per month | `month`, `voluntary`, `involuntary` | HRIS extract | People Analytics | Monthly |

### Binding recipes

KPI:

```json
{
  "dataset": "division_metrics",
  "column": "headcount",
  "agg": "sum",
  "format": "{:,.0f}"
}
```

Table:

```json
{
  "dataset": "division_metrics",
  "columns": ["division", "headcount", "retention"],
  "limit": 10
}
```

Chart:

```json
{
  "dataset": "monthly_trend",
  "categoryColumn": "month",
  "valueColumns": ["voluntary", "involuntary"]
}
```

## 4. AI-ready BLUEPRINT.md skeleton

This is the narrative structure to aim for. The Studio generates a populated version; use this when writing one by hand or reviewing an AI-generated draft.

````markdown
# [Project name] — Blueprint Specification

> Schema: blueprint-studio/2 · Slug: [slug] · Version: [1.0.0] · Author: [name] · Updated: [date]

[One-paragraph description of the deliverable.]

## 1. Design Brief

| Field | Details |
| :--- | :--- |
| **Idea / Goal** | [The decision this deliverable supports.] |
| **Audience** | [Who reads it and in what context.] |
| **Tone** | [Voice and visual posture.] |
| **AI Rules** | [Testable implementation rules.] |
| **Notes** | [Constraints, assumptions, known gaps.] |

## 2. Parameters

| Name | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `report_month` | string | `2026-11` | Reporting period in YYYY-MM. |

## 3. Theme Summary

- Theme: [name and id]
- Primary / secondary / text / background: [tokens or hex values]
- Heading / body / mono fonts: [families]
- Slide size: [1280×720 px]
- Page size: [letter, 816×1056 px]

See `THEME.md` for the full token contract.

## 4. Pages, Frames & Layers

### Page: [Executive Deck]

#### Frame: [Executive Summary] (`f_exec_summary`)

- **Role:** `slide` · **Preset:** `slide-16x9` · **Size:** `1280×720 px`
- **Frame notes:** [Purpose, audience question, takeaway, evidence.]
- **Export:** `pdf`, `pptx`, `html`

| ID | Type | Name | Geometry | Content / Style | Binding | Intent |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `n_title` | `text` | Headline | `64,48,1000×64` | [Headline] (title) | — | State the takeaway, not the topic. |
| `n_kpi` | `kpi` | KPI · Headcount | `64,184,360×132` | 0 (title) | `division_metrics.headcount` sum | Compute from the pipeline; show a gap if empty. |
| `n_table` | `table` | Division scorecard | `64,352,650×260` | Division scorecard (h3) | `division_metrics` cols=division,headcount,retention | Limit to 10 rows. |

## 5. Designer & Speaker Notes

| Location | Source | Note |
| :--- | :--- | :--- |
| Executive Deck / Executive Summary | Frame Notes | [What the presenter should say.] |

## 6. Data Pipeline (ELT)

Engine: `duckdb` — generated script: `pipeline.py`

```mermaid
flowchart LR
  p1["sample_divisions (extract.inline)"] --> p2["divisions_checked (quality.validate)"]
  p2 --> p3["division_metrics (publish.dataset)"]
```

| ID | Kind | Op | Relation Name | Config | Note |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `p1` | `extract` | `inline` | `sample_divisions` | [columns and sample rows] | Replace with the real extract. |
| `p2` | `quality` | `validate` | `divisions_checked` | [rules] | Warn on invalid rows. |
| `p3` | `publish` | `dataset` | `division_metrics` | — | Design binding contract. |

## 7. Outputs & Build Commands

| Format | Enabled | Artifact |
| :--- | :--- | :--- |
| `pdf` | yes | `[slug].pdf` |
| `pptx` | yes | `[slug].pptx` |
| `docx` | yes | `[slug].docx` |
| `xlsx` | yes | `[slug].xlsx` |
| `html` | yes | `[slug].html` |
| `markdown` | yes | `BLUEPRINT.md` |

```bash
PYTHONPATH=engine python -m blueprint_studio build [slug].blueprint.json \
  --out dist/[slug] --formats pdf,pptx,docx,xlsx,html,markdown
```

## 8. Acceptance Criteria

- [ ] All requested formats build without errors.
- [ ] Every bound layer resolves to a dataset column.
- [ ] No `{{parameter}}` placeholders remain.
- [ ] No invented numbers or claims.
- [ ] Page count and frame order match the brief.
- [ ] Theme tokens are used consistently.
- [ ] The output is readable at the target size.
````

## 5. Compact AI handoff prompt

Use the full prompt in [AI Blueprint Guide](AI_BLUEPRINT_GUIDE.md#5-a-reliable-ai-implementation-prompt). This shorter version is useful when the AI already has the bundle:

```text
Implement the attached Blueprint Studio bundle.

Read BLUEPRINT.md first, then THEME.md, blueprint.json, pipeline.py, and build_all.py.
Preserve frame order, frame roles, and layer geometry.
Use only theme tokens for styling.
Use only pipeline outputs for bound KPIs, tables, and charts.
Never invent a number, claim, logo, or legal statement.
If data is missing, stop and report the dataset and column.

Before coding, list:
1. the five most important constraints,
2. every dataset and column you will use,
3. any ambiguity that could change the output.

Definition of done:
all requested formats build cleanly, every binding resolves,
no unresolved {{placeholders}} remain, and layout matches blueprint.json.
```

## 6. Review checklist for AI output

| Check | Pass condition |
| :--- | :--- |
| Structure | Every frame is present, in order, at the correct size. |
| Content | Every headline states a conclusion. |
| Data lineage | Every bound KPI, table, and chart traces to a published dataset. |
| Missing data | Gaps are visible and explained; nothing is invented. |
| Theme | Colors and fonts resolve from `THEME.md`. |
| Readability | No overflow, clipped text, or unreadable tables. |
| Formats | The requested formats exist and open correctly. |
| Handoff | Known gaps and assumptions are recorded in `HANDOFF_NOTES.md`. |

The best template is the one your team can fill in consistently. Start with the one-page brief, add the frame plan, then make the data contract explicit before drawing.

# Intake Briefs — optional Markdown + YAML entry point

An **intake brief** is one Markdown file that names the source document, theme
inputs, data sources, parameters, and output formats for a report. It is a
*checked specification*, not a new build engine: `brief-plan` resolves it to
the same `python -m blueprint_studio.agent` actions the Studio already runs.

Use it when you want a reviewable, version-controlled brief that a person or an
assistant can execute. Skip it when you already have a `*.blueprint.json` and
just want to build.

## File layout

```
workspace/briefs/q4-workforce.intake.md
inputs/Q4_Deck.pptx
data/headcount.csv
```

Relative paths resolve from the **brief's directory** unless `--base-dir` is
passed. The brief never writes files; `brief-validate` and `brief-plan` only
read.

## Frontmatter

The file must start with `---`, contain a YAML mapping, and close with `---`.
The Markdown body carries the judgment calls that cannot be typed: scope,
layer renames, chart replacements, binding intent, and acceptance notes.

| Key | Required | Meaning |
| :--- | :--- | :--- |
| `schema` | recommended | `blueprint-studio/intake/1`. Missing is a warning; a different value is an error. |
| `project_slug` | yes | Stable project name; normalized with `slugify` (a change is reported as a warning). |
| `blueprint` | one of these | Path to an existing `*.blueprint.json`. Use this to skip import. |
| `source_import` | one of these | `{kind, path, reference, out_dir}`. `kind` is `auto`, `office`, `pdf`, `html`, `figma_file`, or `figma_url`. `path` must exist for local kinds; `figma_url` accepts `url` (or an `http(s)` path). `reference: true` adds LibreOffice reference/diff pages. |
| `theme.mode` | no | `extract` (default when `sources` are present), `existing`, or `none`. |
| `theme.sources` | for `extract` | Sample `.pptx/.potx/.docx/.xlsx/.pdf/.html` files that define the palette and type scale. |
| `theme.path` | for `existing` | Path to an existing `theme.json`. |
| `theme.out_dir` | no | Defaults to `<workspace>/themes/<name>`. |
| `theme.name` | no | Human name recorded in `THEME.md`. |
| `pipeline.params` | no | Scalar values substituted into `${name}` placeholders. |
| `pipeline.sources` | no | `[{id, path}]` data inputs. Each path must exist; ids must be unique. |
| `pipeline.saved_blocks` | no | Block slugs from `workspace/blocks/<slug>/block.json` (see [`BLOCKS.md`](BLOCKS.md)). Missing blocks are errors. |
| `outputs.out_dir` | no | Build destination. Defaults to `<base>/dist/<project_slug>`. |
| `outputs.formats` | no | Subset of `pdf`, `pptx`, `docx`, `xlsx`, `html`, `markdown`. Unknown formats are errors. |
| `outputs.pptx_template` | no | Optional `.potx` template; must exist. |
| `outputs.strict_checklist` | no | Default `true`. When false, `brief-plan` omits the `checklist` stage. |
| `workflow.out_dir` | no | Workflow staging directory. Defaults to `<base>/workflow/<project_slug>`. |
| `workflow.constitution` | no | Optional `constitution.md` for the checklist gate. |
| `workspace` | no | Workspace root for blocks and themes. Defaults to `<base>/workspace`. |

Unknown top-level keys are reported as warnings so typos do not pass silently.
Placeholders without a matching `pipeline.params` key are also warnings.

## Example

```markdown
---
schema: blueprint-studio/intake/1
project_slug: q4_workforce_review
source_import:
  kind: office
  path: inputs/Q4_Deck.pptx
  reference: true
theme:
  mode: extract
  sources:
    - inputs/Q4_Deck.pptx
  name: Corporate Default
pipeline:
  params:
    report_month: "2026-12"
  sources:
    - id: headcount
      path: data/headcount.csv
    - id: attrition
      path: data/attrition.csv
outputs:
  out_dir: dist/q4_workforce_review
  formats: [pptx, pdf, html, markdown]
  strict_checklist: true
workflow:
  constitution: constitution.md
---

# Blueprint Intake Brief: Q4 Workforce Review

## 1. Design scope

- Keep slides 1–4; drop slide 5 (appendix).
- Slide 2: replace the think-cell clustered bar with a native chart layer
  (`cht_hc_trend`) bound to `pub_hc_monthly`.
- Slide 3: replace the think-cell waterfall with `cht_hc_bridge`, sized to the
  original bounding box; compare against the reference overlay.

## 2. Theme

- Extract palette, fonts, and type scale from the deck; tokenize matching canvas
  hex colors to `token:<key>` references.

## 3. Data Flow

- `pub_kpi_summary`: one row — `total_hc` (`#,##0`), `vol_attrition_pct` (`0.0%`).
- `pub_hc_monthly`: trailing 12 months (`month`, `headcount`, `target`).
- `pub_dept_table`: top 8 departments by headcount plus an `Other` rollup.
- Quality: assert non-null `department`, `headcount > 0`, and a non-empty
  `report_month` slice.

## 4. Bindings

- `kpi_total_hc` → `pub_kpi_summary.total_hc`
- `kpi_attrition` → `pub_kpi_summary.vol_attrition_pct`
- `cht_hc_trend` → `pub_hc_monthly`
- `tbl_departments` → `pub_dept_table`

## 5. Acceptance

- `validate` and `checklist` pass with zero blockers.
- `workflow_prepare` → `workflow_run` → `workflow_verify` completes cleanly.
```

## Commands

```bash
# Check every path, format, block, and placeholder. Read-only.
PYTHONPATH=engine python -m blueprint_studio.agent brief-validate \
  workspace/briefs/q4-workforce.intake.md --pretty

# Validate and print the ordered command plan.
PYTHONPATH=engine python -m blueprint_studio.agent brief-plan \
  workspace/briefs/q4-workforce.intake.md --pretty
```

Windows PowerShell:

```powershell
$env:PYTHONPATH = "engine"
python -m blueprint_studio.agent brief-plan workspace\briefs\q4-workforce.intake.md --pretty
```

Optional overrides: `--workspace DIR` (blocks/themes) and `--base-dir DIR`
(path resolution).

## Output contract

Both actions return one JSON object:

```jsonc
{
  "ok": true,
  "action": "brief_plan",
  "schema": "blueprint-studio/intake/1",
  "frontmatter": { },
  "body": { "characters": 812, "headings": ["…"] },
  "checks": [ { "id": "source_import", "status": "ok", "message": "…" } ],
  "errors": [],
  "warnings": [],
  "resolved": {
    "base_dir": "…",
    "workspace": "…",
    "blueprint": "…",
    "blueprintPredicted": true,
    "outputs": { "outDir": "…", "formats": ["pdf"] },
    "workflow": { "outDir": "…" }
  },
  "plan": {
    "steps": [
      {
        "id": "import",
        "action": "import",
        "argv": ["-m", "blueprint_studio.agent", "import", "…"],
        "command": "PYTHONPATH=engine python -m blueprint_studio.agent import …",
        "env": { "PYTHONPATH": "engine" },
        "status": "ready",
        "requires": [],
        "produces": ["…"]
      }
    ]
  }
}
```

`brief_validate` returns the same object without `plan`. Check statuses are
`ok`, `warning`, or `error`; `ok` is false only when at least one check is an
error. The process exit code is `0` for `ok: true` and `1` otherwise.

## Plan semantics

Stages appear in execution order:

1. `import` (or `figma_import` / `figma_url`) when `source_import` is set.
2. `theme_extract` when `theme.mode: extract`.
3. `validate`.
4. `checklist` unless `outputs.strict_checklist: false`.
5. `workflow_prepare`.
6. `workflow_run` with `--formats` and one `--param` per scalar parameter.
7. `workflow_verify`.

A step is `ready` when every file in `requires` exists now, otherwise
`waiting`, with the missing paths in `waitingOn`. Downstream steps are expected
to be waiting on the first run; re-run `brief-plan` after each stage to watch
them flip.

When the brief imports a document, `resolved.blueprint` is a **prediction**
(`blueprintPredicted: true`) based on the source stem. The import action prints
the authoritative `blueprintPath`; use that value for later stages rather than
the prediction.

Before writing bindings, run
`agent pipeline-profile <blueprint> --sample-rows 3` to confirm exact column
names, dtypes, null counts, and row counts for every published dataset.

The theme step writes `theme.json` + `THEME.md` for handoff. Import already
embeds an extracted theme in the blueprint; pass `--theme` to a later build only
when you want to pin a specific theme file.

## What this is not

- It does not replace `blueprint.json`, `workflow.json`, or `pipeline.py`.
- It does not start the Studio server or call HTTP routes.
- It does not invent design edits. The Markdown body is for a person or an
  assistant; only the frontmatter is machine-checked.

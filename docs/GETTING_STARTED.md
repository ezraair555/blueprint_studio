# Getting started: turn a PowerPoint into a repeatable report

**Start with the deck you already trust.** Import it into **Workbench**, reproduce one reporting period using its source data, then change the reporting period and rebuild. Keep the original deck as the template; change the data and the run parameters, not the slide values by hand.

**Follow along:** The [practice lab](#the-cli-lab-link-once-run-twice) makes a one-slide PowerPoint and a two-tab Excel workbook. It starts at **120 Orders** (North 70, South 50) and reruns at **150 Orders** (North 90, South 60). You can use those files in the UI or run the entire refill from a terminal. No real data, model account, or Airflow required.

1. [Choose a route and open Studio](#1-choose-a-route-and-open-studio)
2. [Load the PowerPoint](#2-load-the-powerpoint-in-workbench)
3. [Set up your drive and data](#3-set-up-your-drive-and-data)
4. [Link the elements](#4-link-the-elements-and-prove-the-baseline)
5. [Set the parameters](#5-set-the-run-parameters)
6. [Add AI narrative](#6-add-an-ai-narrative-without-letting-ai-own-the-numbers)
7. [Build and check the reports](#7-build-and-check-the-reports)
8. [Maintain the scripts](#8-maintain-the-workflow-after-the-first-run)

## 1. Choose a route and open Studio

| What you need | Start here |
| --- | --- |
| The same PowerPoint design and native editable objects, with new numbers | **Workbench → native PowerPoint refill.** It starts from a copy of the original deck and updates supported linked shapes. |
| Redesign slides, add layers, or publish Word/PDF/HTML/Excel versions | Open the **Blueprint** produced by Workbench, use **Design** for the layout and **Data Flow** for the data, then render in **Blueprint**. This is a new render, not a byte-for-byte copy of the deck. |

On an existing installation, open Studio the usual way and confirm the Python engine is connected. For a fresh install, follow [Quick Start](../README.md) or the [Windows launcher guide](LOCAL_WINDOWS.md). Use a Chromium-based browser if you want the project-folder picker. In the terminal examples, start in the Blueprint Studio folder and use its Python environment:

```bash
source .venv/bin/activate
export PYTHONPATH=engine
python -m blueprint_studio --help
```

On Windows PowerShell, use `Set-Item Env:PYTHONPATH engine` and substitute `.\.venv\Scripts\python.exe` for `python` if you haven't activated the virtual environment. For the Bash heredoc below, use Bash or save its Python body as a `.py` file and pass the same arguments. If the engine is already running, don't start a second copy just to run the CLI.

## 2. Load the PowerPoint in Workbench

1. Save a dated input copy of the original `.pptx`. If you have a legacy `.ppt`, save it as `.pptx` in PowerPoint first. Keep the input immutable. For future edits to the template, name the native shapes in PowerPoint's **Selection Pane** and keep those names stable; this helps you locate and review the right targets.
2. Open **Workbench**. Click its template drop area or drop the `.pptx` directly on that area. Pick the resulting project if it isn't already selected. Prefer this over a generic Design import when the source file should remain the report template.
3. Review the slot inventory slide by slide. A *slot* is a replaceable item Workbench found: a metric, table, visual, or text item. Check the legacy value or preview. Leave static copy, artwork, and slide-master elements untouched; mark slots you don't want to change as ignored where applicable. A chart pasted as a picture has no editable series: replace it with a native chart in PowerPoint or build a new data-bound chart in Design.

**CLI alongside the UI:** To inspect what a deck becomes as an editable design draft without changing your original or creating a Workbench project, run:

```bash
python -m blueprint_studio import "path/to/report.pptx" --reference --workspace work/import/report-workspace --out work/import/report --json
```

The import/inspection command is not the Workbench refill path. For terminal-driven Workbench intake and binding, use the [practice lab](#the-cli-lab-link-once-run-twice); it calls Workbench's Python API. For a complex layout, check the [import and editing guide](IMPORT_EDITING.md) before treating the imported preview as authoritative.

## 3. Set up your drive and data

Use a **dedicated report folder**, not the root of your drive. It can be on your computer, a mounted drive, or a Google Drive/OneDrive folder already available as local files. Download or export cloud-only Google Sheets to `.xlsx` or `.csv` and make streamed files available offline before using them. The folder picker is **not** a Google Drive login or a folder-URL connector. A scheduled job on the Beelink sees only the files and mounts available to its own account, not a drive letter on your Windows laptop.

```text
orders-report/
  template/orders_template.pptx   # original, read-only to the workflow
  data/orders_long.xlsx           # source snapshot for the run
  data/report_inputs.xlsx         # optional, prepared report views
  blueprint.json                  # saved report definition
  scripts/                        # your maintained preparation / run code
  output/                         # generated files; never the next run's input
```

- **Save the Blueprint on your drive:** in the top-bar file menu use **Save to Project Folder** and select your dedicated folder. Use **Open Project Folder…** when returning to a folder that already contains a saved `blueprint.json`. Grant the browser access to that folder when it asks. Verify the expected files appear in the Data Flow file list after opening or rescanning. If the picker isn't available, export the blueprint and attach the needed files explicitly.
- **Feed Workbench:** in the project's data source area, use **Attach file** for the report-ready workbook, or select a published Data Flow dataset when available. Attach is a copy into Studio, not a live watch of the original workbook. A folder linked in the UI and an attachment in Workbench are different things: after editing the file, re-scan or reattach as appropriate, rerun the preview, and verify the figures actually changed.
- **Feed Data Flow:** add the file as an extract, select the exact workbook sheet, add any filters or transformations, then use a **Publish → Dataset** node with a stable name. Preview the published dataset, not just the file. A CLI job should use real, accessible paths or stage the workbook into its working folder; browser folder permissions don't carry over to Python.

### Keep tidy-long data; expose report-ready views

Tidy-long means **one row per observation** at an explicit level of detail. A workbook can keep facts on the tabs where they belong. In the practice workbook:

| Sheet | Unique key | Example row |
| --- | --- | --- |
| `Monthly` | `period + measure` | `2025-01, orders, 120` |
| `By_Region` | `period + region + measure` | `2025-01, North, orders, 70` |

Use real numeric values, period strings such as `2025-01` (or consistent ISO dates), one header row, no merged cells, and no visual subtotals mixed into the fact rows. Keep units explicit: a fraction such as `0.083` and a number such as `8.3` are not interchangeable in a percentage format. Distinguish missing from zero. Check uniqueness and reconciliation **before** attaching data; don't add monthly totals to their own regional detail.

A numeric column named `value` may contain revenue, headcount, and rates. A matcher looking at headers and numbers alone cannot know which rows it means. Keep the workbook tidy-long and publish **named report views**. In the lab, the `KPI` sheet exposes `period, Orders` and the `Regions` sheet exposes `Region, Orders`. Both are filtered to the requested month **before** the deck sees them. For more measures, use a filtered view per metric or pivot verified measures to named columns. Keep the output tab names and column names stable from run to run.

## 4. Link the elements and prove the baseline

**Start with the same period as the existing PowerPoint.** Click **Auto-Wire & Sync Data Flow** against the attached file or dataset and treat the results as *proposals*. Metric matching can use both label/column similarity and closeness to the existing slide value. This helps when the deck and data are in sync; it does not prove the period, unit, dimension, or business definition matches. Equal numbers, rounded values, repeated measures, and multiple tabs with the same column names need human review.

Open each important slot in the Workbench **Binding Inspector**. Confirm its source and its worksheet/table (or published dataset). Review the proposed binding, adjust it, and test the slot before building:

| Slot | What to bind | Baseline check |
| --- | --- | --- |
| Orders KPI | `KPI → Orders`; **last** for the one-row monthly total. For additive transaction data, sum the right filtered rows instead. | One value: `120`. No currency or percent formatting for a count. |
| Regional table | `Regions`; columns `Region, Orders`, in that order. | Exactly North 70, South 50; no duplicated rows or hidden total. |
| Regional chart | `Regions`; category `Region` and value `Orders`. | Same two labels and values as the table. Open **Edit Data** in PowerPoint to confirm it's an editable native chart. |
| Narrative | A text slot or a Design text layer with a specific instruction and approved facts. | It says what the data supports and fits without clipping. |

When binding in **Design** instead, select the layer, open its **Data** inspector, and choose the published dataset. Set the KPI field/aggregation, table columns, or chart axes/series there. Use the Data Flow jump to inspect the dataset feeding that layer. These are Blueprint-layer bindings; native refill still needs mappings to the original PowerPoint slots.

**Acceptance gate:** if the original deck says 120 and preview gives 120, also check the actual contributing rows and make one controlled change. A correct binding changes for the right reason when you run February. A matching value alone is not a test. Leave ambiguous slots unlinked until resolved and never release required fields with an unexplained fallback to the old value.

## 5. Set the run parameters

Parameters are **values supplied for a run**, not new copies of your script. Start with one:

| Name | Example | Rule |
| --- | --- | --- |
| `report_period` | `2025-01` | Canonical Workbench period; match the format of your source. Set it explicitly before testing and before the final build. |
| `region` *(optional custom example)* | `North` | Define it only if your transform uses it. Validate the value against known regions; adding a parameter doesn't filter a dataset by itself. |

Set the Workbench project's run values in **Parameters**. Confirm the effective **report period** when building, especially if the project already has a saved default. If you call Workbench from Python, pass `params={"report_period": "2025-02"}` to `build_project` as the per-run override. Don't set a competing `period` while `report_period` is still set. Workbench's built-in period filter can act as a **through-period cutoff**, not an equality filter. For an exact-month chart or table, use an explicit equality condition in your preparation step. Sort before using *last*. Use a weighted mean or recompute numerator/denominator for rates when the metric calls for it.

Use the same effective parameters for the data, the title/date labels, the AI facts, and the output filename. Keep paths, credentials, and secrets out of the narrative prompts. If a required period has no rows, fail the run rather than quietly rolling forward last month's figures.

## 6. Add an AI narrative without letting AI own the numbers

Use **Python/Data Flow for facts; AI for writing**. Start with one text box such as “Monthly takeaway.” In **Design**, select a text layer, enable its AI text controls, and specify the instruction, the data context it should use, and acceptance criteria. Workbench also finds candidate **AI Text** slots in imported decks; review them separately, since you may want to preserve most existing copy. A slot's prompt/intent or a flagged layer is a request to generate content, **not** proof a model has run. A chart image intent does not turn into a new image on its own.

> Write one sentence (at most 24 words) comparing this month's Orders total with the prior month. Use only the supplied totals and dates. Do not add a cause, forecast, or recommendation. If either total is missing, return “Comparison not available.”

Supply the approved facts for the target run (e.g. February 150; January 120; increase 30). In **Blueprint → Agent Workflow**, click **Prepare Agent Workflow**, then **Export AI Prompts**. Give the scoped facts and prompt to an approved model or agent and review the response. Keep the returned layer IDs. Import the reviewed answer JSON with **Blueprint → Import AI Answers…**; then rebuild and check that exact layer in the deliverable. Don't paste a previous month's answer into the next run unchanged. Don't send private data to an unapproved model.

**CLI from an exported/saved Blueprint:** in these examples `project/blueprint.json` is the current saved Blueprint with its data sources accessible, not the original PPTX. Use a separate output directory. The prompt result's exact `node_id` must be used, not a layer label or a Workbench slot ID.

```bash
python -m blueprint_studio.workflow prepare project/blueprint.json --out work/orders-workflow --pretty
python -m blueprint_studio.workflow prompts work/orders-workflow --pretty
```

After reviewing the model's reply, save a file such as `work/ai_answers.json`. Replace the example ID with the actual ID from your prompt output:

```json
{
  "answers": [
    {"node_id": "REPLACE_WITH_NODE_ID", "text": "February orders rose to 150, up 30 from January."}
  ]
}
```

Pass the answers directly into the next Workflow build, or stage a separate Blueprint with the answers applied:

```bash
python -m blueprint_studio.workflow apply work/orders-workflow --answers work/ai_answers.json --out work/blueprint_with_ai.json --pretty
```

This import/apply step doesn't call a model. Keep AI text short and inspect wrapping in the actual output. A new Design-only AI layer is included in a **Blueprint render**; if retaining the original PowerPoint you must also target an existing text slot in that native template. For native text refill, review the Workbench text slot and use its **slot ID**. With the Python API, pass `answers={"exact_text_slot_id": {"text": "February orders rose to 150, up 30 from January."}}` to `wb.build_project` along with the effective `report_period`. That is a different ID and shape from the Blueprint Workflow answer file. See [Workbench: the loop](WORKBENCH.md#the-loop).

## 7. Build and check the reports

**Same PowerPoint design:** In the Workbench project, select the PowerPoint output and use **Build Blueprint** when the required slots test cleanly. Review the PowerPoint output and the refill diagnostics. Native refill edits supported shapes in a new copy of the original. It doesn't convert screenshots into charts or resize a native table to fit arbitrary extra rows. If style or exact fidelity matters, verify you got native refill rather than a Blueprint render and open the baseline beside the output. Native replacement is limited, especially for mixed formatting, unsupported chart types, or complex embedded objects. Treat skipped/unmatched required slots as a release failure.

**Multiple outputs or redesign:** In **Blueprint**, choose the formats under **Build Outputs**, then build. For the terminal equivalent with reviewed AI answers and a previously prepared workflow:

```bash
python -m blueprint_studio.agent validate project/blueprint.json --pretty
python -m blueprint_studio.workflow verify work/orders-workflow --pretty
python -m blueprint_studio.workflow run work/orders-workflow --formats pptx,html,pdf --ai-answers work/ai_answers.json --out work/reports/2025-02 --pretty
```

Omit `--ai-answers` for a deterministic proof run without AI text. Prepare the workflow from the intended version of the Blueprint; after changing the saved definition or source paths, refresh the staged workflow and verify it again. The Workflow build is a **Blueprint render**, not the CLI for native template refill. Use the lab below for that route.

**Review before you send:** Open the generated file, check the period/date on each page, reconcile at least one KPI, table and chart to the same source slice, and scan for old values, blank/overflowing narrative, or missing fonts. Check PowerPoint **Edit Data** and table cells if stakeholders need the objects to remain editable. Record the effective parameters, source version, template/Blueprint version and approval with the output. A green build tells you the program finished; it doesn't certify the business numbers.

## The CLI lab: link once, run twice

From the repo root, run these commands after setting `PYTHONPATH=engine` as above. `seed` requires a new folder; choose a different suffix if you've already created this one. To walk through the UI first, stop after `seed`, open `orders_template.pptx` in Workbench, and attach `report_inputs.xlsx`. Keep any real projects separate from the lab.

```bash
python examples/powerpoint_quickstart.py seed work/orders-lab
python examples/powerpoint_quickstart.py link work/orders-lab
python examples/powerpoint_quickstart.py run work/orders-lab --period 2025-01
python examples/powerpoint_quickstart.py run work/orders-lab --period 2025-02
```

1. **Seed** creates the matching PowerPoint and tidy-long workbook, plus the baseline view. Open the input files and locate the three replaceable items.
2. **Link** prepares exact-period views, creates a separate local Workbench workspace, and asks its heuristic to propose bindings. The sample prints the KPI suggestion, then pins reviewed bindings for the sample's one metric, table, and chart. The result is a real Workbench project with `manifest.json`, `blueprint.json`, and a generated `pipeline.py`. For a new deck, don't blindly reuse those selectors: inspect its slots, validate the facts and pin your own binding rules.
3. **Run** rebuilds the same named views from the source tabs, passes `report_period`, and invokes the native Workbench build in strict mode. It re-opens the emitted PPTX and checks the KPI, table cells, chart categories and values, and an untouched native shape. On success look in `work/orders-lab/reports/` for both decks. No manual edits to the PowerPoint or re-linking between periods.

| Period | Expected KPI | Expected Regional table and chart |
| --- | ---: | --- |
| `2025-01` baseline | 120 | North 70; South 50 |
| `2025-02` rerun | 150 | North 90; South 60 |

There is no general-purpose “auto-link this arbitrary PowerPoint by number” command. The safe automation is **propose once, confirm meaning once, rerun a saved mapping**. For a bigger deck, record slide/shape and business measure IDs, use same-period labels and values to generate candidates, reject ties or mismatched units, and store the approved mappings. A sampled/rounded equality is not a reason to write a binding automatically. The lab script shows where to put your deterministic selections and how to prove that a second period actually changes the numbers.

For your own deck, this optional Bash recipe runs the same proposal step in a **fresh** workspace. The workbook must already be prepared for the deck's baseline period. It prints the proposed mapping for review; it does not build over or edit your input deck.

```bash
python - "path/to/baseline.pptx" "path/to/report_inputs.xlsx" <<'PY'
import json
import sys
from pathlib import Path
from blueprint_studio import workbench as wb

deck, book = map(Path, sys.argv[1:])
ws = Path("work/pptx-pilot")
ws.mkdir(parents=True, exist_ok=False)
slug = wb.ingest_template(ws, deck.name, deck.read_bytes())["project_id"]
source = wb.attach_data_source(ws, slug, book.name, book.read_bytes())
proposal = wb.generate_wiring(ws, slug, data_source=source["path"])
print("Project:", slug)
for slot in proposal["manifest"]["slots"]:
    print(json.dumps({key: slot.get(key) for key in
                      ("id", "name", "kind", "status", "binding")}))
PY
```

Use these exact IDs to review and pin bindings with `wb.update_slot_binding`, as the sample does. Run `wb.test_slot` on each required binding and compare to the baseline before calling `wb.build_project` with `formats=["pptx"]`, `strict=True` and the explicit `report_period`. A separate CLI workspace is not automatically listed in the workbench of a server using a different workspace directory.

## 8. Maintain the workflow after the first run

**Version the inputs and the rules; regenerate the outputs.** Keep the original template, saved blueprint, approved binding definitions, data schema, metric definitions and your handwritten data/runner scripts together. Use project-relative paths and keep a small de-identified fixture and its expected values in version control. Keep raw confidential data, tokens, personal drive paths and generated deliverables out of Git. Lock versions for a production runner.

| Thing you need to change | Where it belongs |
| --- | --- |
| Source schema, measure, period/filter rules | Your maintained data preparation script or Data Flow transform, with a test on the old and new slices. |
| Which shape, field, aggregation, or format a report shows | Workbench binding or Blueprint Data inspector. Save/version the mapping; don't hand-patch a result deck. |
| Text the agent writes every run | Versioned prompt/context and approved results for that run. Treat stored paragraphs for a past period as past output. |
| Generated `pipeline.py` or workflow package | Regenerate from the saved project when bindings change. Expect rewiring to rewrite generated code; put durable custom logic in your own script/module and publish stable inputs. Review generated diffs before replacing a known-good workflow bundle. |
| PowerPoint layout revision | Store a new template version. Re-inventory slots and verify the mappings and editable objects on the baseline before promoting it. Do not assume old shape references mean the same thing after copying or deleting slides. |

**Generated Python workflow:** the prepared folder includes `build_all.py` and workflow manifests. After verifying the folder, run `python build_all.py --formats pptx,html` from inside it with the expected Python environment, or use `workflow run` from the repo as shown above. Keep its tested input paths and dependencies with the job. When replacing a workflow package, test the new copy in a separate folder before switching the scheduler to it.

**Monthly runbook:** Snapshot the inputs → validate columns, keys, period, and totals → produce report views → run the saved mappings → review/apply narrative for that period → build into a run-specific folder → open and reconcile results → archive parameters and approved output. Retain the last known-good template/mapping/runner and input snapshot so a rerun is reproducible. Set the job to fail before publishing on missing rows, unmatched links, or failed QA. Only schedule after the manual rerun succeeds; Airflow is [optional](AIRFLOW.md), and a normal scheduler can run the same validated CLI job.

### Common problems

| Symptom | First check |
| --- | --- |
| Deck still shows last month's values | Confirm the effective `report_period` and the attached copy/selected sheet; check refill diagnostics for skipped bindings. A linked folder does not refresh an attachment by itself. |
| Table/chart shows both months | Use an **exact** period filter before publishing the dataset. The Workbench through-period cutoff is not a monthly slice. |
| Drive files not found when a job runs | Confirm the files are real local/mounted files readable by the runner's user; re-stage them if Studio's browser session did the mounting or copying. |
| Value matches but the metric is wrong | Check unit, dimensions, grain and aggregation. Rename the prepared fields or bind explicitly to eliminate ambiguity. |
| AI text is flagged but not present | Check that reviewed answers were imported for this run, the `node_id` is correct and enabled, and the route renders that layer. Check overflow in the actual file. |
| Chart looks right but isn't editable | Inspect the original: an image is not a native chart. Use actual PowerPoint chart data or rebuild the chart as its own Blueprint layer. |

**Next:** [Part 2: Set up Airflow and run your first scheduled workflow](GETTING_STARTED_AIRFLOW.md) · [End-to-end process](END_TO_END_PROCESS.md) · [Workbench reference](WORKBENCH.md) · [Python workflow guide](PYTHON_WORKFLOW_GUIDE.md) · [Trust and QA](TRUST_AND_QA.md) · [Runnable lab source](../examples/powerpoint_quickstart.py).

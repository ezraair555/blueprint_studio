# Getting Started with Blueprint Studio

This guide takes you from a fresh checkout to a built, data-backed deliverable. It assumes you are on Ubuntu/Linux or can run the same commands in a terminal on another platform.

![Blueprint Studio Design workspace with a sample board report](screenshots/design-workspace.png)

## 1. What you need

- Python 3.10 or newer
- A modern browser (Firefox, Chrome, or Edge)
- Optional: Microsoft Office or LibreOffice to open the generated `.pptx`, `.docx`, and `.xlsx` files

The engine is local. It listens on `127.0.0.1` by default and does not send your project to a cloud service.

## 2. Install and start

From the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run_studio.py --open
```

On Ubuntu/Beelink, the included setup script does the same thing:

```bash
bash setup_ubuntu.sh
bash start_studio.sh
```

Open the URL printed in the terminal. The default is:

```text
http://127.0.0.1:8765/
```

If port `8765` is already in use, choose another port:

```bash
python run_studio.py --port 8790 --open
```

> On the Beelink installation, Blueprint Studio uses port `8790` because Graphify already owns `8765`. Use the URL shown by your launcher or service.

The top-right **Engine** pill should say **Engine online**. If it says **Engine offline**, the browser UI can still be used for design, but rendering, pipeline execution, and `.zip` bundles need the Python engine running.

### Auto-start on Ubuntu

```bash
bash setup_ubuntu.sh --service
```

The generated service is a **user** service. Check it with:

```bash
systemctl --user status blueprint-studio.service
```

If the service points at port `8765` and that port is occupied, edit the service `ExecStart` line to a free port, then run:

```bash
systemctl --user daemon-reload
systemctl --user restart blueprint-studio.service
```

## 3. Take the 15-minute tour

### Step 1 — Open a project

In the top bar, open **File** and choose one of:

- **New blank blueprint** — starts with one empty 16:9 frame.
- **Load starter demo (Workforce)** — a complete example with a deck, report, workbook, themed design, and ELT pipeline.
- **Open .blueprint.json…** — loads a project from disk.
- **Open from Engine Workspace…** — opens a project saved under `workspace/projects/`.

Start with **Load starter demo (Workforce)** if you want to see the whole system before making your own.

### Step 2 — Understand the four workspaces

The tabs across the top are not separate apps. They are four views of the same
blueprint, arranged in the order of the data-to-design workflow:

| Workspace | What you do there |
| :--- | :--- |
| **Data Flow** | Build the Extract → Transform → Quality → Load → Publish graph and preview datasets. |
| **Design** | Draw frames and layers, set layout, bind KPIs/tables/charts, choose output formats. |
| **Themes** | Extract or edit corporate colors, fonts, spacing, and `THEME.md`. |
| **Blueprint & Build** | Write the brief and AI rules, define parameters, generate `BLUEPRINT.md`, render artifacts, and download the `.zip` bundle. |

![Data Flow workspace](screenshots/data-flow.png)

### Step 3 — Inspect a frame

1. Click **Design**.
2. In the left **Layers** panel, click a frame such as **Cover**.
3. Look at the right **Design** inspector:
   - **Preset** sets the page size.
   - **Output role** decides which formats the frame feeds.
   - **Speaker / Designer Notes** become speaker notes and appear in `BLUEPRINT.md`.
   - **Include Frame In** can switch a frame off for a specific format.

Only **frames** export. A text layer or KPI sitting loose on the canvas is a design scrap, not a page.

### Step 4 — Make one change

Try a small edit:

1. Select the **Cover** frame.
2. Press `T` for the Text tool, or click the **T** toolbar button.
3. Drag a text box inside the frame.
4. Type a title in the inspector.
5. Set **Text style** to `title` and **Text color** to `token:primary` or `#FFFFFF` depending on the background.

When a text layer is selected, the contextual **Text** toolbar appears beside it
with font, size, bold, italic, underline, and alignment controls. Use `J` for
the searchable **Icon** library when you need a symbol rather than a text box.

Press `Ctrl+Z` if you want to undo.

### Step 5 — Run the example pipeline

1. Click **Data Flow**.
2. Select the **Inline sample** node (`employees_raw`).
3. Click **Run** in the bottom drawer.
4. Open the **Run preview** tab.

You should see the published datasets, including `division_scorecard` and `attrition_trend`. These are the names that KPI, table, and chart layers bind to.

### Step 6 — Bind a KPI

1. Return to **Design**.
2. Select a KPI card such as **KPI · Headcount**.
3. Open the right **Data** tab.
4. Set **Dataset** to `division_scorecard`.
5. Set **Column** to `headcount`.
6. Set **Aggregation** to `sum`.
7. Set **Format spec** to `{:,.0f}`.

The KPI now receives its value from the pipeline instead of the static text.

### Step 7 — Build the outputs

1. Click **Blueprint & Build**.
2. In the left panel, tick the formats you want: PDF, PowerPoint, Word, Excel, HTML, and Markdown.
3. Keep **Run ELT pipeline & apply bindings** checked if the design contains bound layers.
4. Click **Build Selected**.

Generated files appear in the panel and under:

```text
workspace/output/<project-slug>/
```

Click an output link to open or download it.

### Step 8 — Save and package

- **File → Save to Engine Workspace** saves `workspace/projects/<slug>.blueprint.json`.
- **File → Export .blueprint.json** downloads the source document.
- **Blueprint & Build → .ZIP Bundle** produces a standalone handoff containing the design specification, theme, blueprint JSON, generated `pipeline.py`, `build_all.py`, and the vendored engine.

## 4. A safe first project

Use this order to avoid rework:

1. **Brief first.** In **Blueprint & Build**, write the idea, audience, tone, and AI rules.
2. **Frames second.** Decide the slide/page/workbook structure before drawing details.
3. **Data third.** Build the pipeline and confirm the dataset names and columns.
4. **Bindings fourth.** Bind KPIs, tables, and charts to those datasets.
5. **Theme last.** Apply the corporate theme after the structure is stable.
6. **Build and inspect.** Open each output and check overflow, missing values, and page breaks.

## 5. Where to go next

- [Design Guide](DESIGN_GUIDE.md) — frames, layers, KPI cards, tables, charts, components, and themes.
- [Python Workflow Guide](PYTHON_WORKFLOW_GUIDE.md) — the ELT graph, parameters, validation, and generated `pipeline.py`.
- [AI Blueprint Guide](AI_BLUEPRINT_GUIDE.md) — how to prepare a bundle that an AI can implement reliably.
- [Templates](TEMPLATES.md) — copy-paste project briefs and data contracts.

## 6. Quick troubleshooting

| Symptom | Check |
| :--- | :--- |
| **Engine offline** | Is `run_studio.py` still running? Did setup finish? Click the Engine pill to re-check. |
| **Nothing appears in the browser** | Use the printed URL and port; another process may own the default port. |
| **KPI still shows the typed value** | Is the layer bound to a published dataset? Did the pipeline run successfully? |
| **Dataset missing from the Data tab** | Add a **Publish → Dataset** node and give it a snake_case name. |
| **Output is missing a frame** | Check the frame's **Output role** and **Include Frame In** settings. |
| **Word output looks different from the slide** | That is expected: `slide` frames feed PPTX, `page` frames feed DOCX flow, and `web` frames feed HTML. |

# Portable Apache Airflow Integration (Optional)

New to Airflow? Start with [Getting Started: Airflow](GETTING_STARTED_AIRFLOW.md) for the first run from Studio’s Airflow tab. This page is the integration reference.

> **Optional module:** Apache Airflow is **not** required to install or run Blueprint Studio. Core Python dependencies (`requirements.txt`) never install `apache-airflow` or Docker. You can opt out on any machine (hiding the Airflow tab and disabling `/api/airflow/*` routes) while keeping Airflow enabled on dedicated hosts.
>
> - **Ubuntu / Linux opt-out:** `./setup_ubuntu.sh --no-airflow` (or answer `N` at the interactive prompt; default on fresh non-interactive installs is disabled)
> - **Ubuntu / Linux opt-in:** `./setup_ubuntu.sh --with-airflow` (add `--install-airflow-docker` to also build/start the optional local Docker container via `scripts/setup_airflow_docker.sh`)
> - **Windows opt-out / opt-in:** `.\launchers\Start-BlueprintStudio.ps1 -NoAirflow` / `-WithAirflow` (add `-InstallAirflowDocker` or run `scripts\Setup-AirflowDocker.ps1` to build/start optional local Airflow in Docker Desktop)
> - **Per-run / env override:** `python run_studio.py --no-airflow` (or `--with-airflow`), or `BLUEPRINT_STUDIO_AIRFLOW=0` / `1`
> - **Export without Airflow:** `python export_ubuntu.py --no-airflow` (omits `airflow/` Docker files and seeds `workspace/studio_config.json` with `{"airflow_enabled": false}`)
> - **Persistent workspace setting:** `workspace/studio_config.json` (`{"airflow_enabled": true|false}`)

Status: implemented 2026-12-16; hardened with canonical `build_all.py` (no wrapper overwrite), intact `workflow_manifest.json`, registered `external_sources` execution, `prev_month`/`month_end` macros, timezone-aware `start_date`, cron validation, fail-loudly task kinds (`branch`/`sensor`/`python`/`notify`/`publish`), secret redaction, `/airflow-files/` token auth, and `blueprint_studio.agent` CLI commands (`airflow-profiles`, `airflow-validate`, `airflow-bundle`). Contract version `blueprint-studio/airflow/1`.

> **End-to-end lifecycle:** Airflow is Stage 6 of the [Blueprint Studio End-to-End Process](END_TO_END_PROCESS.md) (`data_scripts -> publish_datasets -> blueprint_workflow -> verify -> deliver`).

## Why

Blueprint Studio documents and DuckDB/pandas pipelines can be scheduled and triggered automatically on **any** Apache Airflow 2.6+ or 3.0+ server — and swapped across servers (**Local Docker / Astro**, **Self-Hosted Linux**, **AWS MWAA**, **Google Cloud Composer**, **Astronomer**, or corporate clusters) without editing a single line of DAG code.

## Portability Guarantees

1. **Swappable Server Profiles (`workspace/airflow_profiles.json`):**
   - Store multiple named Airflow server targets and swap the active server in one click from the **Airflow** page.
   - **Secret-free portable export/import:** `GET /api/airflow/profiles/export` strips all raw passwords/tokens and preserves environment-variable references (`AIRFLOW_API_TOKEN`, `MWAA_WEB_TOKEN`, etc.).
2. **Zero Hardcoded Host Paths in Generated DAGs:**
   Every generated `dags/<dag_id>.py` resolves its workflow bundle at runtime in strict order:
   1. `BLUEPRINT_STUDIO_BUNDLES_DIR` environment variable
   2. Airflow Variable `blueprint_studio_bundles_dir`
   3. Sibling folder `<dag_dir>/blueprint_bundles/<project_slug>`
3. **Three Swappable Execution Backends:**
   - **Python Bundle (`python_bundle`):** Pure Python (`pipeline.py` -> `build_all.py`) with vendored Blueprint Studio engine inside the bundle — zero runtime dependency on the Studio server.
   - **Docker (`docker`):** Runs the same portable bundle inside a configured runner container image.
   - **Blueprint Studio API (`http_studio`):** Calls `/api/workbench/build` or `/api/build` over HTTP using a token stored in an Airflow Variable.
4. **Airflow 2.x & 3.x Dual Compatibility:**
   - Generated DAGs auto-import from `airflow.sdk` / `airflow.providers.standard` (Airflow 3.x) with fallback to `airflow` / `airflow.operators.python` (Airflow 2.x).
   - Live REST API client auto-detects `/api/v2` (Airflow 3.x) and `/api/v1` (Airflow 2.x).
5. **Runtime Parameter Mapping (`dag_run.conf` + Airflow Macros):**
   - Automatically maps `report_period` -> `{{ ds[:7] }}` and `as_of_date` -> `{{ ds }}`.
   - Manual triggers can override `conf.params` and `conf.formats`.
6. **Dry-Run Without Airflow Installed:**
   `python3 dags/<dag_id>.py --local --param report_period=2026-12` executes all 5 DAG tasks locally in plain Python.

## HTTP API Surface

- `GET /api/airflow/profiles` — list server profiles (secrets masked), presets, active profile
- `POST /api/airflow/profiles` — upsert / set_active / delete / import server profiles
- `GET /api/airflow/profiles/export` — export secret-free portable server profiles JSON
- `POST /api/airflow/test` — live health & version check (auto-detects Airflow v1 / v2)
- `POST /api/airflow/generate` — generate AST-verified DAG `.py` + `airflow_variables.json`
- `POST /api/airflow/bundle` — build self-contained portable ZIP bundle (`/airflow-files/<dag_id>_airflow_bundle.zip`)
- `POST /api/airflow/deploy` — deploy DAG + bundle to active server's `dags_dir` / Git-Sync folder (or return ZIP)
- `POST /api/airflow/runs` — inspect live DAG status & recent DAG runs
- `POST /api/airflow/trigger` — trigger a live DAG run with parameters
- `POST /api/airflow/toggle` — pause or unpause DAG schedule on active server

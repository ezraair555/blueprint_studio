# Getting started, part 2: run a Blueprint report with Airflow

← [Part 1: Turn a PowerPoint into a repeatable report](GETTING_STARTED.md)

**Goal:** connect the **Airflow** tab to a scheduler, deploy a report, and see one successful manual run. Then give it a schedule. Airflow calls a workflow a **DAG**: in this guide it means the steps that build your report.

The tab **connects to a running Airflow server**. It does not install or start the server process. Start the server once (or use one you already have); after that, use the tab to configure, deploy and start report runs. Airflow is optional: you can still build reports without it.

## 1. Start or choose an Airflow server

Begin with a Blueprint that already builds the right report in Studio. Verify one fixed reporting period and save your work. Use sample data for your first scheduled workflow.

**Already have Airflow running, including on a Beelink?** Reuse it. Open Studio, select **Airflow**, and skip to [Connect in the Airflow tab](#2-connect-in-the-airflow-tab). Do not install a second container on the same port. If your server is provided by an administrator, get its base URL, authentication method and approved DAG upload location.

**New local install:** use the commands from the Blueprint Studio folder. The bundled Airflow 2.10.5 container is for local use. Install and start [Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/) or [Docker Desktop on Windows](https://docs.docker.com/desktop/setup/install/windows-install/). On Windows, use Linux-container mode. Check that `docker info` works before running the installer.

**Ubuntu/Linux**

```bash
./setup_ubuntu.sh --install-airflow-docker
./start_studio.sh --with-airflow
```

If an existing Studio instance holds the port, stop it normally before launching another. If your local Airflow container is already installed but stopped, start the existing container instead of reinstalling it: `docker start airflow-standalone`.

**Windows PowerShell**

```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -InstallAirflowDocker
```

For an existing Windows install and an already running Airflow server, use `-WithAirflow` instead of `-InstallAirflowDocker`. See the [Windows setup guide](LOCAL_WINDOWS.md) for prerequisites and launcher usage.

On the host that runs this container, open [the local Airflow login](http://127.0.0.1:8080) and verify the login before configuring Studio. The installer prints the local password-file location. Use the **working Airflow login**, typically user `admin` with the bundled standalone setup. Keep passwords out of screenshots, Git and exported profiles. If the installer’s `.admin_password` does not sign in, check the Airflow home for `standalone_admin_password.txt` (an Airflow-generated password may apply), or ask the owner of that instance for its current login. Do not delete the Airflow container or its database to fix login.

If the **Airflow** tab is hidden, relaunch Studio with `--with-airflow` (Linux) or `-WithAirflow` (Windows). If you received an export built with `--no-airflow`, the bundled Docker installer is omitted; get a full Blueprint Studio copy for local Docker setup or connect to an existing server. See [Airflow reference](AIRFLOW.md) for all opt-in and opt-out settings.

## 2. Connect in the Airflow tab

If a profile already exists, pick it in **Active Server** and click **Test Server**. Otherwise click **+ Add Server** and use these settings for the bundled local container:

| Field | Local setting |
| --- | --- |
| **Profile Name** | `Local Airflow`, or a name you’ll recognize |
| **Airflow Base URL** | `http://127.0.0.1:8080`. Do not append `/api/v1`. |
| **REST API Version** | **Auto** (the bundled Airflow 2 instance uses **v1**) |
| **Auth Mode** | **Basic**. Set **Username (Basic)** to your Airflow user. If you apply a local preset, check the username; it may not be `admin`. |
| **Local Secret (optional, never exported)** | The working Airflow password for this profile; for managed environments, prefer a configured **Password Env Var** or **Token Env Var (Bearer)** as applicable. Put the variable **name** in the profile, not its value. The variable must exist in the Studio backend’s environment. |
| **Deploy Mode** | **Local / Mounted DAGs Folder** |
| **DAGs Directory (for Local / Git-Sync deploy)** | The actual **absolute host path** where the container reads its DAGs. For the stock install, use your Airflow home’s `dags` subfolder: e.g. `/home/yourname/airflow/dags` on Linux or `C:\Users\yourname\airflow\dags` on Windows. Do not enter `/opt/airflow/dags` unless that path really is accessible to the Studio backend. |
| **Default Execution Backend** | **Python Bundle (Standalone)** |

Click **Test** in the editor, then **Save Server Profile**. Select it in **Active Server**, then click **Test Server**. Fix any connection or authentication error before continuing. A successful test means Studio can talk to Airflow’s API; it does not prove the scheduler can read your DAG folder or the worker can build the report.

**Two machines or a containerized Studio?** The Base URL and the folder are interpreted by the **Studio backend**, not by the browser on your laptop. If Studio and Airflow both run on the Beelink host, a browser on your laptop can still use the server profile’s `127.0.0.1`. If the backend runs elsewhere, it must be able to reach the server over an approved network path and write to a mounted DAGs folder, or you must use a portable upload. Don’t expose a development container directly to the internet.

**Managed or remote Airflow:** use its approved URL and auth settings, leave **Verify TLS** enabled for HTTPS, and use **Portable ZIP Bundle (Any Server)** if Studio cannot write to its DAGs folder. **Download Portable ZIP**, then have the operator publish the ZIP’s `dags/` contents (including the companion bundle folder) using that server’s normal deployment process. The REST connection can start a run after the DAG is installed; it is not a general-purpose DAG upload API. See [Airflow reference](AIRFLOW.md) for managed profiles and runtime dependencies.

## 3. Configure and deploy your first report

1. Under **Target**, choose **Active Blueprint** for the report open in Studio, or select the correct saved project from the list. Confirm it is the report you just tested. An isolated CLI lab workspace is not automatically listed by the running Studio.
2. Set **DAG ID** to a unique name such as `bps_orders_demo`. Set **Schedule Preset** to **Manual Only (On-Demand)**. Leave **Catchup** unchecked for the first test.
3. For the bundled local container, set **Execution Mode** to **Python Bundle (Portable)**. Choose **PPTX** as a first output format and clear formats you don’t need. Set **AI Text Boxes** to **Skip AI Text Step** for the first test; neither schedule setup nor a first build needs a model account. Leave the default task graph in place.
4. In the parameter mappings, use the same exact period that passed your check in Studio. For example, set `report_period` to `2025-01` **if** that is the name and format your report uses. Use **+ Add Param** if it’s not listed. Enter a fixed value for the first run rather than a date expression. Mapping a parameter only passes a value; your data workflow must actually use it to filter or prepare the inputs.
5. Click **Save Config**, then **Generate DAG** to preview the Python DAG. Review the ID, manual schedule, parameter values and outputs. Generation alone does not install it in Airflow.
6. Click **Deploy to Server** for a local/mounted DAGs folder. A successful deploy writes the DAG and its companion bundle to the configured folder. For portable deployment, finish uploading first. Give the scheduler time to discover the DAG. If it does not appear in Airflow, check **DAG Import Errors**, the folder mount and the scheduler logs before retrying.

For this first run, use portable data sources staged with the report and make sure the worker can read the inputs. A file available through the Studio browser’s folder picker is not automatically mounted in an Airflow worker. The **Python Bundle** path runs the Blueprint workflow; it is not a promise to run the exact native Workbench refill or the separate `powerpoint_quickstart.py` demo from Part 1. Compare the scheduled output to your locally rendered Blueprint before depending on it.

## 4. Start the run from Studio and verify the result

1. In the **Airflow** tab, confirm the **Active Server** and **DAG ID**. Click **Refresh Runs**. Once the DAG exists, use **Pause / Unpause** if it is paused. Keep the schedule manual so this does not start a periodic job.
2. Click **Trigger Run**. A queued run is normal: the request was accepted, but the report is not finished yet. Click **Refresh Runs** to watch it move to **success** or **failed**. If it stays queued or fails, open that run in Airflow and inspect the failing task’s log.
3. Open the generated report from the deployed bundle’s `output/` on the worker filesystem (visible under the mounted DAGs folder for the stock local setup). Check the date label and at least one total against your Part 1 result. Check that a new file was produced, not merely that an old file exists. The artifact location can differ for other execution modes or remote hosts; start with the task logs in those cases.

**You’re done with the first run when** the DAG is visible, the manual run is successful, and you’ve opened the new report and checked its reporting period and totals.

## 5. Add a schedule only after the manual run works

Pause the DAG before changing its schedule. Choose the desired **Schedule Preset** or **Cron Expression** and check **Timezone**. Pick a time after the source data is normally ready. Leave **Catchup** unchecked unless you explicitly want historical intervals rerun. Replace the fixed test period with your report’s intended scheduled-period mapping. For example, `{{ ds[:7] }}` yields the month of Airflow’s **logical date**; it is not necessarily the month in which the job is triggered. Verify that the calculated period agrees with both your source-data cutoff and the report label before enabling automatic runs.

After changing schedules, report settings, mappings, or bundled inputs, **Save Config → Generate DAG → Deploy to Server** again (or redeploy the portable bundle). Check the new definition and next run in Airflow before unpausing. Changing the tab does not update an already deployed file. Keep only one active schedule for a reporting job. Pause the DAG if you need to stop future automatic runs; pause does not cancel a run already in progress.

Treat a packaged input file as a snapshot. For repeated runs, either refresh the staged inputs and redeploy, or use a source the worker can reliably reach, with versioned paths and validated period rules. Have someone review the report and check job failures before using the workflow to publish or distribute reports.

## If something goes wrong

| Symptom | First check |
| --- | --- |
| No Airflow tab | Relaunch Studio with Airflow enabled and make sure the Studio engine is connected. |
| **Test Server** cannot connect | Confirm the container/server is running and that the URL is reachable from Studio’s backend. Check port/host before changing auth. |
| **Test Server** returns 401 or 403 | Use the Airflow account or approved API token, correct API version, and a role allowed to view and trigger DAGs. Studio’s own token does not authenticate to Airflow. |
| **Deploy to Server** says it prepared a ZIP, or the DAG never appears | Check **Deploy Mode** and **DAGs directory**. Upload the full `dags/` tree if using ZIP. Verify the worker/scheduler can see and read it and check Airflow import errors. |
| **Trigger Run** says DAG not found or it stays queued | Wait for DAG discovery, confirm the ID and server, check the pause state and verify the scheduler and worker are running. |
| Run succeeds but the report is missing or off by a month | Check the worker’s artifact path, task logs and output formats. Reconcile the effective parameter, snapshot and date cutoff, not the calendar date you clicked **Trigger Run**. |

**Next:** [Airflow profiles, packaging and execution reference](AIRFLOW.md) · [Python workflow guide](PYTHON_WORKFLOW_GUIDE.md) · [Trust and QA](TRUST_AND_QA.md)

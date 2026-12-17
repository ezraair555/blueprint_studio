# Blueprint Studio — Local Document Studio on Windows

This guide covers running Blueprint Studio locally on Windows using the built-in PowerShell launchers (`launchers/Start-BlueprintStudio.ps1` and `launchers/Stop-BlueprintStudio.ps1`).

## Prerequisites

- Windows 10 / 11 with **Windows PowerShell 5.1+** or **PowerShell 7+**. No third-party PowerShell modules are required.
- **Python 3.10+** installed (`py -3`, `python`, or `python3` available on `PATH`, or pass `-Python C:/Python312/python.exe`).

## Execution-Policy Bypass

Windows PowerShell defaults to blocking unsigned local `.ps1` scripts. Run the launcher with `-ExecutionPolicy Bypass` (no permanent system policy change required):

```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1
```

With PowerShell 7 (`pwsh`):

```powershell
pwsh -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1
```

## First Run

On the first run from the repository root:

1. The launcher resolves the repository root relative to `launchers`.
2. If `.venv\Scripts\python.exe` does not exist, it discovers Python (`-Python`, then `py -3`, `python`, `python3`) and creates `.venv`.
3. It installs `requirements.txt` into `.venv` and records `.venv\.requirements-installed`. Use `-Install` at any time to refresh dependencies after pulling updates.
4. It starts `run_studio.py --host 127.0.0.1 --port 8050` in the background with no visible console window (`-WindowStyle Hidden`).
5. It waits for `workspace\.studio-token` and verifies `GET http://127.0.0.1:8050/api/health` with `Authorization: Bearer <token>`.
6. Unless `-NoBrowser` is passed, it opens `http://127.0.0.1:8050/?token=<token>` in your default browser.

## Dashboard & Authentication Token

- **Same Studio UI**: The Local Document Studio dashboard served on `http://127.0.0.1:8050/` is the exact same Blueprint Studio web application used across all environments.
- **Token Required**: Blueprint Studio generates a fresh per-launch authentication token in `workspace\.studio-token`.
  - Opening `http://127.0.0.1:8050/?token=<token>` sets an `HttpOnly`, `SameSite=Strict` session cookie and redirects to `/`.
  - Direct API clients (scripts, curl, PowerShell, or local agents) must pass `Authorization: Bearer <token>` on `/api/*` and `/files/*` requests. Requests without a valid token receive `401 Unauthorized`.
  - Cross-origin browser requests are rejected with `403 Forbidden`.

## Managing the Local Server

### Reuse an Existing Healthy Instance

Running `Start-BlueprintStudio.ps1` again while Blueprint Studio is healthy on the target port reuses the running server and opens the authenticated browser URL without spawning a duplicate process.

### Check Status

```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Status
```

### Stop

```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Stop-BlueprintStudio.ps1
# or:
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Stop
```

### Restart

```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Restart
```

`-Stop` and `-Restart` only ever stop the PID recorded in `workspace\blueprint-studio.pid`, and only after inspecting its Windows process command line to confirm it contains `run_studio.py`. Unrelated processes are never terminated.

### Optional Apache Airflow on Windows

Airflow is completely optional and is never installed by `Start-BlueprintStudio.ps1` unless requested:

```powershell
# Opt out (hides Airflow tab, disables /api/airflow/*)
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -NoAirflow

# Opt in (connect to remote Airflow without Docker)
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -WithAirflow

# Opt in AND build/start local Airflow via Docker Desktop (127.0.0.1:8080, DAGs in %USERPROFILE%\airflow\dags)
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -InstallAirflowDocker
```

To inspect or stop the optional local Airflow container directly:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Setup-AirflowDocker.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\scripts\Setup-AirflowDocker.ps1 -Stop
```

### Port Conflicts

If another application is already listening on `127.0.0.1:8050`, the launcher detects that the port is open while `/api/health` fails, prints a clear port conflict error, and exits without killing anything. Choose another port with `-Port`:

```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Port 8060
```

## Logs & Runtime Files

All runtime state is kept inside `workspace`:

| File | Purpose |
| :--- | :--- |
| `workspace\.studio-token` | Active per-launch Bearer/cookie authentication token. |
| `workspace\blueprint-studio.pid` | Process ID of the background `run_studio.py` server. |
| `workspace\studio.stdout.log` | Standard output log from `run_studio.py`. |
| `workspace\studio.stderr.log` | Request and error log from `run_studio.py` (tokens redacted). |
| `workspace\workflows\<slug>` | Reproducible workflow directories created via `/api/workflow/*`. |

## Running Workflows Offline (Without the Server)

The workflow CLI runs directly using the repository virtual environment:

```powershell
$env:PYTHONPATH = "engine"
.\.venv\Scripts\python.exe -m blueprint_studio.workflow prepare examples\workforce.blueprint.json --out workspace\workflows\workforce_brief --pretty
.\.venv\Scripts\python.exe -m blueprint_studio.workflow run workspace\workflows\workforce_brief --formats pdf,html,markdown --pretty
.\.venv\Scripts\python.exe -m blueprint_studio.workflow verify workspace\workflows\workforce_brief --pretty
```

# Blueprint Studio Windows Launchers

Local PowerShell launchers for running the Blueprint Studio Local Document Studio on Windows (default port `8050`).

Compatible with **Windows PowerShell 5.1+** and **PowerShell 7+** with no external modules.

## Quick Start (Execution-Policy Bypass)

If script execution is restricted on your Windows machine, invoke the launcher with `-ExecutionPolicy Bypass`:

```powershell
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1
```

On **first run**, the launcher will:
1. Locate Python 3 (`-Python`, `py -3`, `python`, then `python3`).
2. Create `.venv\Scripts\python.exe` in the repository root if missing.
3. Install `requirements.txt` into `.venv`.
4. Start `run_studio.py --host 127.0.0.1 --port 8050` in the background with no visible console window.
5. Wait for `workspace\.studio-token` and an authenticated `GET /api/health` check.
6. Open `http://127.0.0.1:8050/?token=<token>` in your default browser (unless `-NoBrowser` is passed).

## Parameters (`Start-BlueprintStudio.ps1`)

| Parameter | Default | Description |
| :--- | :--- | :--- |
| `-Port` | `8050` | Local TCP port to bind. |
| `-HostName` | `127.0.0.1` | Bind host (loopback recommended). |
| `-NoBrowser` | `false` | Start the server without opening a browser tab. |
| `-Install` | `false` | Force re-installation of `requirements.txt` into `.venv`. |
| `-Restart` | `false` | Stop the verified Blueprint Studio PID and start a fresh instance. |
| `-Stop` | `false` | Stop the verified Blueprint Studio PID recorded in `workspace\blueprint-studio.pid`. |
| `-Status` | `false` | Print running state, PID, port status, health status, and log paths. |
| `-Python` | `""` | Optional explicit path to a Python 3 executable for creating `.venv`. |

## Common Operations

```powershell
# Check status
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Status

# Stop the server (either command works)
powershell -ExecutionPolicy Bypass -File .\launchers\Stop-BlueprintStudio.ps1
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Stop

# Restart cleanly (regenerates workspace\.studio-token)
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Restart

# Start headless on a custom port
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -Port 8060 -NoBrowser
```

## Logs, PID File, and Security

- **PID file**: `workspace\blueprint-studio.pid`
- **Logs**: `workspace\studio.stdout.log` and `workspace\studio.stderr.log`
- **Token**: `workspace\.studio-token` (rotated on each restart)
- **Same Studio UI**: The local dashboard at `http://127.0.0.1:8050/` is the exact same Blueprint Studio UI. A valid session token (`?token=<token>` once to set the `HttpOnly` cookie, or `Authorization: Bearer <token>` for API calls) is required for all `/api/*` and `/files/*` endpoints.
- **Process safety**: `-Stop` and `-Restart` verify that the recorded PID's command line contains `run_studio.py` before stopping it and never kill unrelated processes. If another service occupies the requested port, the launcher reports a clear port conflict error.

## Optional Apache Airflow on Windows

Airflow is optional and never installed by default. Apache Airflow does not run natively on Windows (POSIX-only), so local Windows Airflow runs via **Docker Desktop** using `scripts\Setup-AirflowDocker.ps1` and `airflow\Dockerfile`:

```powershell
# Opt out completely (hides Airflow tab and disables /api/airflow/*)
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -NoAirflow

# Enable Airflow UI/API (connect to remote MWAA / Composer / Astronomer / Linux host)
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -WithAirflow

# Enable Airflow AND build/start optional local Airflow in Docker Desktop (127.0.0.1:8080)
powershell -ExecutionPolicy Bypass -File .\launchers\Start-BlueprintStudio.ps1 -InstallAirflowDocker

# Check status or stop the optional local Windows Airflow container
powershell -ExecutionPolicy Bypass -File .\scripts\Setup-AirflowDocker.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\scripts\Setup-AirflowDocker.ps1 -Stop
```

For full Windows documentation, see [docs/LOCAL_WINDOWS.md](../docs/LOCAL_WINDOWS.md).

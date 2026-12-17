"""Persistent per-workspace feature toggles for Blueprint Studio.

Manages optional Apache Airflow integration so Blueprint Studio can run on
machines where Airflow is enabled (e.g. a dedicated server / Beelink) as well
as machines where users opt out of Airflow completely.

Precedence for airflow_enabled:
    1. Explicit CLI/server override (--with-airflow / --no-airflow)
    2. Environment variable BLUEPRINT_STUDIO_AIRFLOW (1/true/yes/on vs 0/false/no/off)
    3. <workspace_dir>/studio_config.json key "airflow_enabled"
    4. Default (True unless overridden by caller)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

STUDIO_CONFIG_FILENAME = "studio_config.json"
AIRFLOW_ENV_VAR = "BLUEPRINT_STUDIO_AIRFLOW"

_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "enabled"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off", "disabled"})


def parse_bool_env(raw: str | None) -> bool | None:
    """Parse an optional boolean environment variable string."""
    if raw is None:
        return None
    val = raw.strip().lower()
    if not val:
        return None
    if val in _TRUE_VALUES:
        return True
    if val in _FALSE_VALUES:
        return False
    return None


def studio_config_path(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / STUDIO_CONFIG_FILENAME


def read_studio_config(workspace_dir: Path) -> dict[str, Any]:
    path = studio_config_path(workspace_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_studio_config(
    workspace_dir: Path,
    *,
    airflow_enabled: bool | None = None,
    extra: dict[str, Any] | None = None,
) -> Path:
    """Merge and atomically persist workspace/studio_config.json."""
    ws = Path(workspace_dir)
    ws.mkdir(parents=True, exist_ok=True)
    cfg = read_studio_config(ws)
    if extra:
        cfg.update(extra)
    if airflow_enabled is not None:
        cfg["airflow_enabled"] = bool(airflow_enabled)
    path = studio_config_path(ws)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def resolve_airflow_enabled(
    workspace_dir: Path,
    *,
    cli_override: bool | None = None,
    default: bool = True,
) -> bool:
    """Resolve whether Airflow integration is enabled for this workspace."""
    if cli_override is not None:
        return bool(cli_override)

    env_val = parse_bool_env(os.environ.get(AIRFLOW_ENV_VAR))
    if env_val is not None:
        return env_val

    cfg = read_studio_config(workspace_dir)
    if isinstance(cfg.get("airflow_enabled"), bool):
        return cfg["airflow_enabled"]

    return bool(default)


def main() -> None:
    parser = argparse.ArgumentParser(description="Read or update Blueprint Studio workspace config.")
    parser.add_argument("--workspace", default="workspace", help="Workspace directory path.")
    parser.add_argument(
        "--set-airflow",
        choices=["true", "false"],
        help="Persist airflow_enabled in workspace/studio_config.json.",
    )
    parser.add_argument("--get-airflow", action="store_true", help="Print resolved airflow_enabled value.")
    args = parser.parse_args()

    ws = Path(args.workspace).resolve()
    if args.set_airflow is not None:
        enabled = args.set_airflow == "true"
        path = write_studio_config(ws, airflow_enabled=enabled)
        print(f"Saved {path} (airflow_enabled={str(enabled).lower()})")
        return

    if args.get_airflow:
        print("true" if resolve_airflow_enabled(ws) else "false")
        return

    print(json.dumps(read_studio_config(ws), indent=2))


if __name__ == "__main__":
    main()

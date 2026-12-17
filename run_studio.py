#!/usr/bin/env python3
"""Launch Blueprint Studio local server (UI + Python engine)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENGINE_DIR = ROOT / "engine"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from blueprint_studio.server import run_server  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Blueprint Studio server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Open Studio in the default browser.")
    airflow_group = parser.add_mutually_exclusive_group()
    airflow_group.add_argument(
        "--with-airflow",
        dest="airflow_enabled",
        action="store_true",
        default=None,
        help="Enable optional Apache Airflow integration for this run.",
    )
    airflow_group.add_argument(
        "--no-airflow",
        "--without-airflow",
        dest="airflow_enabled",
        action="store_false",
        help="Disable optional Apache Airflow integration for this run.",
    )
    args = parser.parse_args()
    run_server(
        host=args.host,
        port=args.port,
        open_browser=args.open,
        airflow_enabled=args.airflow_enabled,
    )


if __name__ == "__main__":
    main()

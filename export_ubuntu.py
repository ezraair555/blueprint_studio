#!/usr/bin/env python3
"""Package Blueprint Studio into a clean, Linux-ready archive for Ubuntu/Linux."""

from __future__ import annotations

import argparse
import io
import json
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent

INCLUDE_PATHS = [
    "studio",
    "engine/blueprint_studio",
    "engine/tests",
    "examples",
    "docs",
    "airflow",
    "scripts",
    "run_studio.py",
    "requirements.txt",
    "requirements-dev.txt",
    "setup_ubuntu.sh",
    "start_studio.sh",
    "start_studio.bat",
    "export_ubuntu.py",
    "constitution.md",
    "README.md",
    ".gitignore",
]

AIRFLOW_OPTIONAL_PATHS = {"airflow", "scripts/setup_airflow_docker.sh", "scripts/Setup-AirflowDocker.ps1"}
EXCLUDE_PARTS = {"__pycache__", ".pytest_cache", ".venv", "venv", "dist", "node_modules", ".git"}
LF_SUFFIXES = {".py", ".sh", ".js", ".css", ".html", ".md", ".json", ".txt", ".yml", ".yaml", ".toml"}
EXEC_FILES = {"setup_ubuntu.sh", "start_studio.sh", "run_studio.py", "setup_airflow_docker.sh"}


def should_skip(path: Path, *, include_airflow: bool = True) -> bool:
    if any(part in EXCLUDE_PARTS for part in path.parts):
        return True
    if path.suffix in {".pyc", ".pyo"}:
        return True
    if not include_airflow:
        rel = path.relative_to(ROOT).as_posix()
        if rel == "airflow" or rel.startswith("airflow/") or rel in AIRFLOW_OPTIONAL_PATHS:
            return True
    return False


def _disabled_airflow_config_bytes() -> bytes:
    return (json.dumps({"airflow_enabled": False}, indent=2) + "\n").encode("utf-8")


def export_ubuntu_tar(
    out_path: Path,
    include_workspace: bool = False,
    include_airflow: bool = True,
) -> tuple[Path, int]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    roots = [r for r in INCLUDE_PATHS if include_airflow or r not in AIRFLOW_OPTIONAL_PATHS]
    if include_workspace:
        roots.extend(["workspace/projects", "workspace/themes"])

    count = 0
    with tarfile.open(out_path, "w:gz") as tar:
        for rel in roots:
            src = ROOT / rel
            if not src.exists():
                continue
            files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
            for f in files:
                if should_skip(f, include_airflow=include_airflow):
                    continue
                arcname = f"BluePrintStudio/{f.relative_to(ROOT).as_posix()}"
                raw = f.read_bytes()
                if f.suffix.lower() in LF_SUFFIXES:
                    raw = raw.replace(b"\r\n", b"\n")
                info = tarfile.TarInfo(name=arcname)
                info.size = len(raw)
                info.mode = 0o755 if f.name in EXEC_FILES else 0o644
                tar.addfile(info, io.BytesIO(raw))
                count += 1
        if not include_airflow:
            cfg_bytes = _disabled_airflow_config_bytes()
            info = tarfile.TarInfo(name="BluePrintStudio/workspace/studio_config.json")
            info.size = len(cfg_bytes)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(cfg_bytes))
            count += 1
    return out_path, count


def export_ubuntu_zip(
    out_path: Path,
    include_workspace: bool = False,
    skip_bat: bool = True,
    include_airflow: bool = True,
) -> tuple[Path, int]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    roots = [r for r in INCLUDE_PATHS if include_airflow or r not in AIRFLOW_OPTIONAL_PATHS]
    if include_workspace:
        roots.extend(["workspace/projects", "workspace/themes"])

    count = 0
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in roots:
            if skip_bat and rel.endswith(".bat"):
                continue
            src = ROOT / rel
            if not src.exists():
                continue
            files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
            for f in files:
                if should_skip(f, include_airflow=include_airflow):
                    continue
                arcname = f"BluePrintStudio/{f.relative_to(ROOT).as_posix()}"
                raw = f.read_bytes()
                if f.suffix.lower() in LF_SUFFIXES:
                    raw = raw.replace(b"\r\n", b"\n")
                info = zipfile.ZipInfo(arcname)
                info.compress_type = zipfile.ZIP_DEFLATED
                mode = 0o755 if f.name in EXEC_FILES else 0o644
                info.external_attr = (0o100000 | mode) << 16
                zf.writestr(info, raw)
                count += 1
        if not include_airflow:
            cfg_bytes = _disabled_airflow_config_bytes()
            info = zipfile.ZipInfo("BluePrintStudio/workspace/studio_config.json")
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100000 | 0o644) << 16
            zf.writestr(info, cfg_bytes)
            count += 1
    return out_path, count


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Ubuntu/Linux archive (.tar.gz or .zip) of Blueprint Studio.")
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "dist" / "BluePrintStudio-ubuntu.tar.gz",
        help="Output .tar.gz or .zip path (default: dist/BluePrintStudio-ubuntu.tar.gz)",
    )
    parser.add_argument(
        "--zip",
        action="store_true",
        help="Also build dist/BluePrintStudio-ubuntu.zip (omits .bat for email/Ubuntu cleanliness).",
    )
    parser.add_argument(
        "--include-workspace",
        action="store_true",
        help="Include saved workspace/projects and workspace/themes in the archive.",
    )
    parser.add_argument(
        "--no-airflow",
        "--without-airflow",
        dest="include_airflow",
        action="store_false",
        default=True,
        help="Omit optional Airflow Docker files and pre-configure workspace/studio_config.json with airflow_enabled=false.",
    )
    args = parser.parse_args()

    if args.out.suffix.lower() == ".zip":
        out, count = export_ubuntu_zip(
            args.out,
            include_workspace=args.include_workspace,
            include_airflow=args.include_airflow,
        )
        print(f"Created Ubuntu ZIP    : {out} ({count} files, {out.stat().st_size:,} bytes)")
    else:
        out, count = export_ubuntu_tar(
            args.out,
            include_workspace=args.include_workspace,
            include_airflow=args.include_airflow,
        )
        print(f"Created Ubuntu archive: {out} ({count} files, {out.stat().st_size:,} bytes)")

    if args.zip and args.out.suffix.lower() != ".zip":
        zout = args.out.parent / "BluePrintStudio-ubuntu.zip"
        zout, zcount = export_ubuntu_zip(
            zout,
            include_workspace=args.include_workspace,
            include_airflow=args.include_airflow,
        )
        print(f"Created Ubuntu ZIP    : {zout} ({zcount} files, {zout.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()

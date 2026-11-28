#!/usr/bin/env python3
"""Package Blueprint Studio into a clean, Linux-ready archive for Ubuntu (Beelink)."""

from __future__ import annotations

import argparse
import io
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

EXCLUDE_PARTS = {"__pycache__", ".pytest_cache", ".venv", "venv", "dist", ".git"}
EXEC_FILES = {"setup_ubuntu.sh", "start_studio.sh", "run_studio.py", "export_ubuntu.py"}
LF_SUFFIXES = {".sh", ".py", ".md", ".txt", ".json", ".js", ".css", ".html"}


def should_skip(path: Path) -> bool:
    return any(part in EXCLUDE_PARTS for part in path.parts) or path.suffix in {".pyc", ".pyo"}


def export_ubuntu_archive(out_path: Path, include_workspace: bool = False) -> tuple[Path, int]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    roots = list(INCLUDE_PATHS)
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
                if should_skip(f):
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
    return out_path, count


def export_ubuntu_zip(out_path: Path, include_workspace: bool = False, skip_bat: bool = True) -> tuple[Path, int]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    roots = list(INCLUDE_PATHS)
    if include_workspace:
        roots.extend(["workspace/projects", "workspace/themes"])

    count = 0
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in roots:
            src = ROOT / rel
            if not src.exists():
                continue
            files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
            for f in files:
                if should_skip(f):
                    continue
                if skip_bat and f.suffix.lower() == ".bat":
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
    return out_path, count


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Ubuntu/Beelink archive (.tar.gz or .zip) of Blueprint Studio.")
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
        help="Also bundle saved workspace/projects and workspace/themes.",
    )
    args = parser.parse_args()
    if args.out.suffix.lower() == ".zip":
        out, count = export_ubuntu_zip(args.out, include_workspace=args.include_workspace)
    else:
        out, count = export_ubuntu_archive(args.out, include_workspace=args.include_workspace)
    print(f"Created Ubuntu package: {out} ({count} files, {out.stat().st_size:,} bytes)")
    if args.zip and args.out.suffix.lower() != ".zip":
        zout = args.out.parent / "BluePrintStudio-ubuntu.zip"
        zout, zcount = export_ubuntu_zip(zout, include_workspace=args.include_workspace)
        print(f"Created Ubuntu ZIP    : {zout} ({zcount} files, {zout.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()

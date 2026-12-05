"""Command-line interface for ``python -m blueprint_studio``."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .bind import apply_bindings
from .bundle import build_bundle_dir, build_bundle_zip
from .model import ALL_FORMATS, load_blueprint, load_theme, save_json
from .pipeline.codegen import generate_pipeline_code
from .pipeline.runner import run_pipeline
from .render import render_format
from .server import run_server
from .theme.extract import extract_theme_from_paths
from .theme.markdown import render_theme_markdown


def _parse_kv_params(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Invalid --param {item!r}: expected key=value")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _cmd_serve(args: argparse.Namespace) -> int:
    run_server(
        host=args.host,
        port=args.port,
        open_browser=bool(args.open),
        studio_dir=Path(args.studio_dir) if args.studio_dir else None,
        workspace_dir=Path(args.workspace_dir) if args.workspace_dir else None,
    )
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    bp_path = Path(args.blueprint).resolve()
    bp = load_blueprint(bp_path)
    if args.theme:
        bp["theme"] = load_theme(args.theme)

    overrides = _parse_kv_params(args.param)
    log: list[str] = []
    datasets = {}

    if not args.no_pipeline and (bp.get("pipeline") or {}).get("nodes"):
        res = run_pipeline(bp, params=overrides, base_dir=bp_path.parent)
        datasets = res.datasets
        log.extend(res.log)

    bound_bp = apply_bindings(bp, datasets=datasets, param_overrides=overrides, log=log)

    if args.formats:
        formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    else:
        formats = [f for f in ALL_FORMATS if (bound_bp.get("outputs") or {}).get(f, {}).get("enabled", True)]

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    for fmt in formats:
        if fmt not in ALL_FORMATS:
            raise ValueError(f"Unknown format {fmt!r}; expected one of {', '.join(ALL_FORMATS)}")
        written = render_format(fmt, bound_bp, out_dir, datasets=datasets, base_dir=bp_path.parent, log=log)
        print(f"Built {fmt:8s} -> {written}")

    for line in log:
        print(f"  {line}")
    return 0


def _cmd_theme_extract(args: argparse.Namespace) -> int:
    paths = [Path(p) for p in args.files]
    theme, report = extract_theme_from_paths(paths, name=args.name)
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = save_json(out_dir / "theme.json", theme)
    md_path = out_dir / "THEME.md"
    md_path.write_text(render_theme_markdown(theme), encoding="utf-8")
    print(f"Extracted theme '{theme['name']}' -> {json_path}")
    print(f"Theme specification -> {md_path}")
    for line in report:
        print(f"  - {line}")
    return 0


def _cmd_theme_md(args: argparse.Namespace) -> int:
    theme = load_theme(args.theme)
    md = render_theme_markdown(theme)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(f"Wrote {out_p}")
    else:
        print(md)
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    bp_path = Path(os.path.abspath(os.path.expanduser(args.blueprint)))
    bp = load_blueprint(bp_path)
    out_dir = Path(args.out).resolve()
    if args.zip:
        out_dir.mkdir(parents=True, exist_ok=True)
        zpath = out_dir / f"{bp['meta']['slug']}.zip"
        zpath.write_bytes(build_bundle_zip(bp, base_dir=bp_path.parent))
        print(f"Generated bundle zip -> {zpath}")
    else:
        bundle_root = build_bundle_dir(bp, out_dir, base_dir=bp_path.parent)
        print(f"Generated bundle directory -> {bundle_root}")
    return 0


def _cmd_pipeline(args: argparse.Namespace) -> int:
    bp_path = Path(args.blueprint).resolve()
    bp = load_blueprint(bp_path)
    code = generate_pipeline_code(bp)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(code, encoding="utf-8")
        print(f"Wrote pipeline code -> {out_p}")
    if args.code_only:
        if not args.out:
            print(code)
        return 0
    overrides = _parse_kv_params(args.param)
    res = run_pipeline(bp, params=overrides, base_dir=bp_path.parent)
    for line in res.log:
        print(line)
    for name, df in res.datasets.items():
        print(f"\nDataset '{name}' ({len(df)} rows x {len(df.columns)} cols):")
        print(df.head(10).to_string(index=False))
    return 0


def _cmd_agent(args: argparse.Namespace) -> int:
    """Forward to the machine-readable agent interface."""
    from .agent import main as agent_main

    return agent_main(args.agent_args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m blueprint_studio",
        description="Blueprint Studio Engine CLI",
    )
    parser.add_argument("--version", action="version", version=f"blueprint-studio {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # serve
    p_serve = sub.add_parser("serve", help="Start the Blueprint Studio HTTP server")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    p_serve.add_argument("--open", action="store_true", help="Open Studio UI in default browser")
    p_serve.add_argument("--studio-dir", default=None, help="Override path to studio/ directory")
    p_serve.add_argument("--workspace-dir", default=None, help="Override path to workspace/ directory")
    p_serve.set_defaults(func=_cmd_serve)

    # build
    p_build = sub.add_parser("build", help="Build deliverables from a blueprint.json")
    p_build.add_argument("blueprint", help="Path to *.blueprint.json")
    p_build.add_argument("--out", required=True, help="Output directory")
    p_build.add_argument(
        "--formats",
        default=None,
        help="Comma-separated formats (pdf,pptx,docx,xlsx,html,markdown)",
    )
    p_build.add_argument("--theme", default=None, help="Optional theme.json override")
    p_build.add_argument("--param", action="append", default=[], help="Parameter override (k=v)")
    p_build.add_argument("--no-pipeline", action="store_true", help="Skip ELT pipeline execution")
    p_build.set_defaults(func=_cmd_build)

    # theme
    p_theme = sub.add_parser("theme", help="Theme extraction and THEME.md generation")
    tsub = p_theme.add_subparsers(dest="theme_cmd", required=True)

    p_te = tsub.add_parser("extract", help="Extract a corporate theme from sample files")
    p_te.add_argument("files", nargs="+", help="Sample files (pptx/potx/docx/dotx/xlsx/xltx/pdf/html/css)")
    p_te.add_argument("--name", required=True, help="Theme name")
    p_te.add_argument("--out", required=True, help="Output directory for theme.json and THEME.md")
    p_te.set_defaults(func=_cmd_theme_extract)

    p_tm = tsub.add_parser("md", help="Render THEME.md from a theme.json")
    p_tm.add_argument("theme", help="Path to theme.json")
    p_tm.add_argument("--out", default=None, help="Write THEME.md to file instead of stdout")
    p_tm.set_defaults(func=_cmd_theme_md)

    # generate
    p_gen = sub.add_parser("generate", help="Generate a self-contained export bundle")
    p_gen.add_argument("blueprint", help="Path to *.blueprint.json")
    p_gen.add_argument("--out", required=True, help="Output directory")
    p_gen.add_argument("--zip", action="store_true", help="Write <slug>.zip instead of unpacked directory")
    p_gen.set_defaults(func=_cmd_generate)

    # pipeline
    p_pipe = sub.add_parser("pipeline", help="Generate and/or run the blueprint ELT pipeline")
    p_pipe.add_argument("blueprint", help="Path to *.blueprint.json")
    p_pipe.add_argument("--param", action="append", default=[], help="Parameter override (k=v)")
    p_pipe.add_argument("--code-only", action="store_true", help="Only print/write generated pipeline.py")
    p_pipe.add_argument("--out", default=None, help="Write generated pipeline.py to file")
    p_pipe.set_defaults(func=_cmd_pipeline)

    # agent
    p_agent = sub.add_parser(
        "agent",
        help="Machine-readable interface for agent callers (JSON on stdout)",
    )
    p_agent.add_argument(
        "agent_args",
        nargs=argparse.REMAINDER,
        help="Agent action and arguments; run 'agent describe --pretty' for the catalog.",
    )
    p_agent.set_defaults(func=_cmd_agent)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

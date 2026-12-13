"""Command-line interface for ``python -m blueprint_studio``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .agent import _validate_loaded
from .bind import apply_bindings
from .bundle import build_bundle_dir, build_bundle_zip
from .dataflow_infer import infer_dataflow
from .importer import import_figma_remote, import_local_file, resolve_figma_token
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


def _format_import_result(
    action: str,
    res: dict[str, object],
    *,
    workspace_dir: str | None,
    as_json: bool,
    pretty: bool,
) -> int:
    bp = res["blueprint"]
    bp_path = res.get("blueprintPath")
    ws_path = Path(workspace_dir or "workspace").expanduser().resolve()
    validation = _validate_loaded(bp, Path(str(bp_path)) if bp_path else None, base_dir=ws_path)
    payload = {
        "ok": bool(validation["ok"]),
        "action": action,
        "source": res["source"],
        "format": res["format"],
        "blueprintPath": bp_path,
        "reportPath": res.get("reportPath"),
        "counts": res["counts"],
        "report": res["report"],
        "fidelity": res.get("fidelity"),
        "savedSource": res.get("savedSource"),
        "validation": validation,
    }
    if not validation["ok"]:
        payload["error"] = {
            "type": "ValidationError",
            "message": "Imported blueprint failed validation.",
            "details": validation,
        }
    if as_json or pretty:
        print(json.dumps(payload, indent=2 if pretty else None, ensure_ascii=False))
        return 0 if payload["ok"] else 1

    print(f"Imported {res['source']} ({res['format']}) -> {bp_path}")
    print(f"Import report -> {res.get('reportPath')}")
    for line in res["report"]:
        print(f"  - {line}")
    if res.get("savedSource"):
        src_info = res["savedSource"]
        print(f"  - Data Flow source: {src_info['path']} ({src_info['kind']}, {src_info['rows']} row(s))")
    if validation["ok"]:
        print(f"Validation: ok ({len(validation['warnings'])} warning(s))")
    else:
        print(f"Validation: failed ({len(validation['errors'])} error(s))", file=sys.stderr)
        for err in validation["errors"]:
            print(f"  ! {err['code']}: {err['message']}", file=sys.stderr)
    return 0 if validation["ok"] else 1


def _cmd_import(args: argparse.Namespace) -> int:
    as_json = bool(args.json or args.pretty)
    try:
        res = import_local_file(
            args.file,
            out=args.out,
            workspace_dir=args.workspace,
            extract_corporate_theme=bool(args.extract_theme),
            theme=args.theme,
            include_reference=bool(args.reference),
            save_source=bool(args.save_source),
            figma_json=bool(args.figma_json),
            overwrite=bool(args.overwrite),
            write_output=True,
        )
        return _format_import_result(
            "import",
            res,
            workspace_dir=args.workspace,
            as_json=as_json,
            pretty=bool(args.pretty),
        )
    except Exception as exc:
        if as_json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "action": "import",
                        "error": {"type": exc.__class__.__name__, "message": str(exc)},
                    },
                    indent=2 if args.pretty else None,
                    ensure_ascii=False,
                )
            )
            return 1
        raise


def _cmd_figma_import(args: argparse.Namespace) -> int:
    as_json = bool(args.json or args.pretty)
    try:
        res = import_local_file(
            args.file,
            out=args.out,
            workspace_dir=args.workspace,
            extract_corporate_theme=bool(args.extract_theme),
            theme=args.theme,
            include_reference=bool(args.reference),
            figma_only=True,
            overwrite=bool(args.overwrite),
            write_output=True,
        )
        return _format_import_result(
            "figma import",
            res,
            workspace_dir=args.workspace,
            as_json=as_json,
            pretty=bool(args.pretty),
        )
    except Exception as exc:
        if as_json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "action": "figma import",
                        "error": {"type": exc.__class__.__name__, "message": str(exc)},
                    },
                    indent=2 if args.pretty else None,
                    ensure_ascii=False,
                )
            )
            return 1
        raise


def _cmd_figma_url(args: argparse.Namespace) -> int:
    as_json = bool(args.json or args.pretty)
    try:
        token = resolve_figma_token(
            token_env=args.token_env,
            token_stdin=bool(args.token_stdin),
        )
        res = import_figma_remote(
            args.url,
            token,
            out=args.out,
            workspace_dir=args.workspace,
            theme=args.theme,
            extract_corporate_theme=bool(args.extract_theme),
            include_reference=bool(args.reference),
            overwrite=bool(args.overwrite),
            write_output=True,
        )
        return _format_import_result(
            "figma url",
            res,
            workspace_dir=args.workspace,
            as_json=as_json,
            pretty=bool(args.pretty),
        )
    except Exception as exc:
        if as_json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "action": "figma url",
                        "error": {"type": exc.__class__.__name__, "message": str(exc)},
                    },
                    indent=2 if args.pretty else None,
                    ensure_ascii=False,
                )
            )
            return 1
        raise


def _cmd_infer_dataflow(args: argparse.Namespace) -> int:
    bp_path = Path(args.blueprint).expanduser().resolve()
    bp = load_blueprint(bp_path)
    base_dir = Path(args.base_dir).expanduser().resolve() if args.base_dir else bp_path.parent
    updated, report = infer_dataflow(
        bp,
        base_dir=base_dir,
        overwrite=bool(args.overwrite),
        link_metrics=not bool(args.no_metrics),
    )
    target = Path(args.out).expanduser().resolve() if args.out else bp_path
    save_json(target, updated)
    print(
        f"Inferred {len(report['publishedDatasets'])} dataset(s), "
        f"bound {len(report['boundCharts'])} chart(s), "
        f"{len(report['boundTables'])} table(s), "
        f"{len(report['boundKpis'])} KPI(s), "
        f"{len(report['linkedTextNumbers'])} text number(s) -> {target}",
    )
    return 0


def _add_import_output_flags(parser: argparse.ArgumentParser, *, ref_help: str) -> None:
    parser.add_argument(
        "--out",
        default=None,
        help="Output directory or *.blueprint.json file (default: work/import/<slug>/<slug>.blueprint.json)",
    )
    parser.add_argument(
        "--workspace",
        default="workspace",
        help="Workspace directory for _references/ and saved Data Flow sources (default: workspace)",
    )
    parser.add_argument(
        "--extract-theme",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Extract starter corporate theme from the source (default: enabled)",
    )
    parser.add_argument(
        "--theme",
        default=None,
        help="Optional theme.json override to apply instead of extracting a theme",
    )
    parser.add_argument(
        "--reference",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=ref_help,
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting an existing output *.blueprint.json",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit one machine-readable JSON object on stdout",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output (implies --json)",
    )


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

    # import
    p_imp = sub.add_parser(
        "import",
        help="Import a local document or Figma file into a staged blueprint",
        description=(
            "Import a local document (.pptx, .potx, .docx, .dotx, .xlsx, .xltx, .csv, "
            ".html, .htm, .pdf) or Figma file (.fig, .svg) into a staged "
            "*.blueprint.json and import-report.txt. For a Figma-exported .json file, "
            "pass --figma-json or use `figma import`."
        ),
        epilog=(
            "Examples:\n"
            "  python -m blueprint_studio import deck.pptx --reference\n"
            "  python -m blueprint_studio import budget.xlsx --save-source --out work/import/budget --json\n"
            "  python -m blueprint_studio import design.fig --reference --workspace workspace\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_imp.add_argument("file", help="Path to local document or Figma file")
    _add_import_output_flags(
        p_imp,
        ref_help=(
            "Attach non-exported source-reference images and fidelity diff under --workspace "
            "(default: disabled; pass --reference to enable)"
        ),
    )
    p_imp.add_argument(
        "--save-source",
        action="store_true",
        help="Save raw CSV/XLSX source under <workspace>/imports/<slug>/ and wire Extract + Publish",
    )
    p_imp.add_argument(
        "--figma-json",
        action="store_true",
        help="Treat a .json file explicitly as a Figma REST/decoded export",
    )
    p_imp.set_defaults(func=_cmd_import)

    # figma
    p_figma = sub.add_parser(
        "figma",
        help="Import Figma designs from local files (.fig/.svg/.json) or Figma URLs",
        description=(
            "Import local Figma files offline or fetch a Figma file by URL/key using a "
            "personal access token from FIGMA_TOKEN or stdin."
        ),
    )
    fsub = p_figma.add_subparsers(dest="figma_cmd", required=True)

    p_fi = fsub.add_parser(
        "import",
        help="Import a local .fig, .svg, or Figma-exported .json file (offline)",
        epilog=(
            "Examples:\n"
            "  python -m blueprint_studio figma import design.fig --reference\n"
            "  python -m blueprint_studio figma import artboard.svg --out work/import/artboard --json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_fi.add_argument("file", help="Path to local .fig, .svg, or Figma-exported .json")
    _add_import_output_flags(
        p_fi,
        ref_help=(
            "Attach single-frame .fig/.svg source reference and fidelity diff under --workspace "
            "(default: disabled; pass --reference to enable)"
        ),
    )
    p_fi.set_defaults(func=_cmd_figma_import)

    p_fu = fsub.add_parser(
        "url",
        help="Import a Figma file by URL/key (token from FIGMA_TOKEN env var or --token-stdin)",
        epilog=(
            "Examples:\n"
            "  FIGMA_TOKEN=figd_... python -m blueprint_studio figma url https://www.figma.com/design/<key>/Name --reference\n"
            "  printf '%s' \"$FIGMA_TOKEN\" | python -m blueprint_studio figma url <key> --token-stdin --json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_fu.add_argument("url", help="Figma file URL or file key")
    p_fu.add_argument(
        "--token-env",
        default="FIGMA_TOKEN",
        help="Environment variable containing the Figma personal access token (default: FIGMA_TOKEN)",
    )
    p_fu.add_argument(
        "--token-stdin",
        action="store_true",
        help="Read the Figma personal access token from stdin instead of an environment variable",
    )
    _add_import_output_flags(
        p_fu,
        ref_help=(
            "Attach per-frame Figma API source renders and fidelity diff under --workspace "
            "(default: disabled; pass --reference to enable)"
        ),
    )
    p_fu.set_defaults(func=_cmd_figma_url)

    # infer-dataflow
    p_inf = sub.add_parser(
        "infer-dataflow",
        help="Infer Data Flow items and bindings from slide charts, tables, KPIs, and numbers",
    )
    p_inf.add_argument("blueprint", help="Path to *.blueprint.json")
    p_inf.add_argument("--out", default=None, help="Output *.blueprint.json path (default: update input file)")
    p_inf.add_argument("--base-dir", default=None, help="Base directory containing data/ files")
    p_inf.add_argument("--overwrite", action="store_true", help="Replace existing bind links")
    p_inf.add_argument("--no-metrics", action="store_true", help="Skip creating metrics for text numbers")
    p_inf.set_defaults(func=_cmd_infer_dataflow)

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

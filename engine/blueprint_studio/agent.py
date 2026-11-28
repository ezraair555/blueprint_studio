"""Agent-facing interface for Blueprint Studio.

This module is the stable, machine-readable contract for agents that need to
inspect, validate, build, preview, theme-extract, bundle, or save a Blueprint
Studio project. It deliberately returns plain dictionaries and never prints;
the CLI wrapper is ``python -m blueprint_studio.agent``.

Examples
--------
    from blueprint_studio import agent

    agent.describe()
    agent.inspect("report.blueprint.json")
    agent.validate("report.blueprint.json")
    agent.build("report.blueprint.json", out="reports/latest",
                formats=["pdf", "html"], params={"report_period": "2026-10"})

CLI:
    PYTHONPATH=engine python -m blueprint_studio.agent describe --pretty
    PYTHONPATH=engine python -m blueprint_studio.agent validate report.blueprint.json
    PYTHONPATH=engine python -m blueprint_studio.agent build report.blueprint.json \
        --out reports/latest --formats pdf,html
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import SCHEMA_ID, __version__
from .bind import apply_bindings
from .bundle import build_bundle_dir, build_bundle_zip
from .governance import GovernanceError, build_checklist, build_tasks, load_constitution
from .model import (
    ALL_FORMATS,
    PRESETS,
    ROLE_FORMATS,
    capabilities,
    load_blueprint,
    load_theme,
    normalize_blueprint,
    save_json,
)
from .pipeline.runner import preview_datasets
from .pipeline.runner import run_pipeline as execute_pipeline
from .render import render_format
from .theme.extract import extract_theme_from_paths
from .theme.markdown import render_theme_markdown

NODE_TYPES = {"rect", "ellipse", "line", "text", "image", "icon", "kpi", "chart", "table", "note", "group", "frame"}
FRAME_ROLES = set(ROLE_FORMATS)
ACTION_NAMES = (
    "describe",
    "manifest",
    "inspect",
    "validate",
    "tasks",
    "checklist",
    "build",
    "pipeline",
    "theme_extract",
    "bundle",
    "save",
)


def _error(action: str, exc: BaseException, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "action": action,
        "error": {
            "type": exc.__class__.__name__,
            "message": str(exc),
        },
    }
    payload.update(extra)
    return payload


def _load_source(source: str | Path | dict[str, Any]) -> tuple[dict[str, Any], Path | None]:
    """Load a blueprint path or normalize an in-memory document."""
    if isinstance(source, dict):
        return normalize_blueprint(source), None
    path = Path(source).expanduser().resolve()
    return load_blueprint(path), path


def _base_dir(path: Path | None) -> Path:
    return path.parent if path is not None else Path.cwd()


def _walk_nodes(nodes: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        yield node
        if node.get("type") in {"group", "frame"}:
            yield from _walk_nodes(node.get("children") or [])


def _walk_frames(bp: dict[str, Any]) -> Iterable[dict[str, Any]]:
    for page in bp.get("pages") or []:
        for node in page.get("nodes") or []:
            if isinstance(node, dict) and node.get("type") == "frame":
                yield node


def _bind_nodes(bp: dict[str, Any]) -> Iterable[dict[str, Any]]:
    for page in bp.get("pages") or []:
        for node in page.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "frame":
                yield from _walk_nodes(node.get("children") or [])
            else:
                yield from _walk_nodes([node])


def _dataset_names(bp: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for node in (bp.get("pipeline") or {}).get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if node.get("kind") == "publish" and node.get("op") == "dataset" and node.get("name"):
            names.append(str(node["name"]))
    return names


def _blueprint_summary(bp: dict[str, Any]) -> dict[str, Any]:
    frames = list(_walk_frames(bp))
    nodes = list(_bind_nodes(bp))
    roles = Counter(str(f.get("role") or "slide") for f in frames)
    types = Counter(str(n.get("type") or "unknown") for n in nodes)
    bindings: list[dict[str, Any]] = []
    text_prompts: list[dict[str, Any]] = []
    for node in nodes:
        ai_text = node.get("aiText")
        if isinstance(ai_text, dict) and ai_text.get("enabled"):
            text_prompts.append(
                {
                    "node": node.get("id"),
                    "name": node.get("name"),
                    "prompt": ai_text.get("prompt", ""),
                    "context": ai_text.get("context", ""),
                    "target": ai_text.get("target", ""),
                    "criteria": ai_text.get("criteria", ""),
                }
            )
        bind = node.get("bind")
        if not isinstance(bind, dict) or not bind.get("dataset"):
            continue
        bindings.append(
            {
                "node": node.get("id"),
                "name": node.get("name"),
                "type": node.get("type"),
                "dataset": bind.get("dataset"),
                "column": bind.get("column"),
                "agg": bind.get("agg"),
                "format": bind.get("format"),
                "columns": bind.get("columns"),
                "categoryColumn": bind.get("categoryColumn"),
                "valueColumns": bind.get("valueColumns"),
                "limit": bind.get("limit"),
            }
        )
    return {
        "name": bp["meta"]["name"],
        "slug": bp["meta"]["slug"],
        "version": bp["meta"]["version"],
        "description": bp["meta"].get("description", ""),
        "pages": len(bp.get("pages") or []),
        "pageNames": [str(p.get("name") or "") for p in bp.get("pages") or []],
        "frames": len(frames),
        "roles": dict(sorted(roles.items())),
        "nodeCount": len(nodes),
        "nodeTypes": dict(sorted(types.items())),
        "datasets": _dataset_names(bp),
        "bindings": bindings,
        "aiTextPrompts": text_prompts,
        "params": [p.get("name") for p in bp.get("params") or []],
        "outputs": {k: bool((v or {}).get("enabled", True)) for k, v in (bp.get("outputs") or {}).items()},
        "pipeline": {
            "nodes": len((bp.get("pipeline") or {}).get("nodes") or []),
            "edges": len((bp.get("pipeline") or {}).get("edges") or []),
        },
    }


def _validate_loaded(bp: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def err(code: str, message: str, node: str | None = None) -> None:
        item = {"code": code, "message": message}
        if node:
            item["node"] = node
        errors.append(item)

    def warn(code: str, message: str, node: str | None = None) -> None:
        item = {"code": code, "message": message}
        if node:
            item["node"] = node
        warnings.append(item)

    if bp.get("schema") != SCHEMA_ID:
        warn("schema_mismatch", f"Expected schema {SCHEMA_ID!r}; got {bp.get('schema')!r}")
    if not bp.get("pages"):
        err("no_pages", "Blueprint has no pages.")
    frames = list(_walk_frames(bp))
    if not frames:
        err("no_frames", "Blueprint has no frame artboards; only frames are exported.")

    page_ids: set[str] = set()
    frame_ids: set[str] = set()
    for page in bp.get("pages") or []:
        pid = str(page.get("id") or "")
        if pid in page_ids:
            err("duplicate_page_id", f"Duplicate page id {pid!r}", pid)
        page_ids.add(pid)
        loose_ids: set[str] = set()
        for node in page.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "frame":
                fid = str(node.get("id") or "")
                if fid in frame_ids:
                    err("duplicate_frame_id", f"Duplicate frame id {fid!r}", fid)
                frame_ids.add(fid)
                local_ids: set[str] = set()
                for child in _walk_nodes([node]):
                    cid = str(child.get("id") or "")
                    if cid in local_ids:
                        err("duplicate_node_id", f"Duplicate node id {cid!r} in frame {fid!r}", cid)
                    local_ids.add(cid)
                    ntype = str(child.get("type") or "")
                    if ntype and ntype not in NODE_TYPES:
                        err("unknown_node_type", f"Unknown node type {ntype!r}", cid)
            else:
                for child in _walk_nodes([node]):
                    cid = str(child.get("id") or "")
                    if cid in loose_ids:
                        err("duplicate_node_id", f"Duplicate node id {cid!r} on page {pid!r}", cid)
                    loose_ids.add(cid)
                    ntype = str(child.get("type") or "")
                    if ntype and ntype not in NODE_TYPES:
                        err("unknown_node_type", f"Unknown node type {ntype!r}", cid)

    roles = Counter(str(f.get("role") or "slide") for f in frames)
    for role in roles:
        if role not in FRAME_ROLES:
            err("unknown_frame_role", f"Unknown frame role {role!r}")
    if bool((bp.get("outputs") or {}).get("pptx", {}).get("enabled", False)) and not roles.get("slide"):
        warn("pptx_without_slides", "PPTX is enabled but there are no slide frames; the renderer may fall back to pages.")

    pipe = bp.get("pipeline") or {}
    pipe_nodes = [n for n in (pipe.get("nodes") or []) if isinstance(n, dict)]
    node_by_id: dict[str, dict[str, Any]] = {}
    pipe_names: set[str] = set()
    publish_names: list[str] = []
    for node in pipe_nodes:
        nid = str(node.get("id") or "")
        name = str(node.get("name") or "")
        if nid in node_by_id:
            err("duplicate_pipeline_id", f"Duplicate pipeline node id {nid!r}", nid)
        node_by_id[nid] = node
        if name in pipe_names:
            err("duplicate_pipeline_name", f"Duplicate pipeline relation name {name!r}", nid)
        pipe_names.add(name)
        kind = str(node.get("kind") or "")
        op = str(node.get("op") or "")
        if kind not in {"extract", "transform", "quality", "load", "publish"}:
            err("unknown_pipeline_kind", f"Unknown pipeline kind {kind!r}", nid)
        if kind == "publish" and op == "dataset":
            publish_names.append(name)

    for edge in pipe.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        src, dst = str(edge.get("from") or ""), str(edge.get("to") or "")
        if src not in node_by_id:
            err("bad_edge_source", f"Edge source {src!r} is not a pipeline node.")
        if dst not in node_by_id:
            err("bad_edge_target", f"Edge target {dst!r} is not a pipeline node.")

    dataset_set = set(publish_names)
    bind_count = 0
    text_prompt_count = 0
    for node in _bind_nodes(bp):
        ai_text = node.get("aiText")
        if isinstance(ai_text, dict) and ai_text.get("enabled"):
            text_prompt_count += 1
            missing = [
                key
                for key in ("prompt", "context", "target", "criteria")
                if not str(ai_text.get(key) or "").strip()
            ]
            if missing:
                warn(
                    "incomplete_ai_text_prompt",
                    f"AI text layer {node.get('name') or node.get('id')!r} is missing: {', '.join(missing)}.",
                    str(node.get("id") or ""),
                )
        bind = node.get("bind")
        if not isinstance(bind, dict) or not bind.get("dataset"):
            continue
        bind_count += 1
        ds = str(bind["dataset"])
        if ds not in dataset_set:
            err("missing_bind_dataset", f"Node {node.get('id')!r} binds to unpublished dataset {ds!r}", str(node.get("id") or ""))

    if pipe_nodes:
        if not publish_names:
            warn("no_published_datasets", "Pipeline has nodes but no publish.dataset nodes.")
        for node in pipe_nodes:
            if node.get("kind") == "extract" and node.get("op") in {"csv", "parquet", "excel"}:
                cfg = node.get("config") or {}
                raw = cfg.get("path")
                if not raw or not isinstance(raw, str) or "${" in raw or "{{" in raw:
                    continue
                source_path = Path(raw)
                if not source_path.is_absolute():
                    source_path = _base_dir(path) / source_path
                if not source_path.exists():
                    warn(
                        "missing_source_file",
                        f"Extract {node.get('name')!r} source does not exist: {source_path}",
                        str(node.get("id") or ""),
                    )
            if node.get("kind") == "extract" and node.get("op") == "sql_db" and not capabilities().get("sqlalchemy"):
                warn("missing_sqlalchemy", "sql_db requires SQLAlchemy; use CSV/Parquet or install the driver.")
    else:
        warn("empty_pipeline", "Pipeline is empty; static values will be used.")

    return {
        "ok": not errors,
        "checked": {
            "pages": len(bp.get("pages") or []),
            "frames": len(frames),
            "pipelineNodes": len(pipe_nodes),
            "bindings": bind_count,
            "aiTextPrompts": text_prompt_count,
        },
        "errors": errors,
        "warnings": warnings,
    }


def describe() -> dict[str, Any]:
    """Return the agent-facing capability and action catalog."""
    return {
        "ok": True,
        "name": "blueprint_studio",
        "version": __version__,
        "schema": SCHEMA_ID,
        "capabilities": capabilities(),
        "formats": list(ALL_FORMATS),
        "roles": {k: sorted(v) for k, v in ROLE_FORMATS.items()},
        "presets": {k: list(v) for k, v in PRESETS.items()},
        "governance": {
            "constitutionEnv": "BLUEPRINT_STUDIO_CONSTITUTION",
            "artifacts": ["constitution.md", "spec.md", "tasks.md", "checklist.md", "bundle-manifest.json", "canvas.json"],
            "preflightGate": "bundle uses strict=True by default; pass strict=False or --allow-blocked to inspect a blocked bundle.",
        },
        "actions": {
            "describe": "Return this catalog.",
            "manifest": "Return a function-calling tool schema.",
            "inspect": "Summarize a blueprint without running it.",
            "validate": "Statically validate structure, pipelines, and bindings.",
            "tasks": "Generate dependency-ordered implementation tasks from the pipeline graph.",
            "checklist": "Run the cross-modal pre-flight gate.",
            "build": "Run the pipeline, bind data, and render requested formats.",
            "pipeline": "Run and preview the pipeline datasets.",
            "theme_extract": "Extract theme.json and THEME.md from sample documents.",
            "bundle": "Generate a self-contained bundle directory or zip.",
            "save": "Normalize and save a blueprint; optionally copy it into Studio projects.",
        },
    }


def manifest() -> dict[str, Any]:
    """Return a compact function-calling schema for the whole tool."""
    return {
        "name": "blueprint_studio",
        "description": "Inspect, validate, build, and bundle Blueprint Studio reports.",
        "input_schema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": list(ACTION_NAMES)},
                "blueprint": {"type": "string", "description": "Path to a *.blueprint.json, or an in-memory object for the Python API."},
                "out": {"type": "string", "description": "Output directory or saved blueprint path."},
                "formats": {"type": "array", "items": {"type": "string", "enum": list(ALL_FORMATS)}},
                "params": {"type": "object", "additionalProperties": True},
                "theme": {"type": "string", "description": "Optional theme.json override."},
                "run_pipeline": {"type": "boolean", "default": True},
                "preview_rows": {"type": "integer", "default": 10},
                "files": {"type": "array", "items": {"type": "string"}},
                "name": {"type": "string"},
                "zip": {"type": "boolean", "default": False},
                "studio_projects": {"type": "string", "description": "Optional Studio projects directory for save."},
                "constitution": {"type": "string", "description": "Optional path to a workspace constitution.md."},
                "strict": {"type": "boolean", "default": True, "description": "Refuse to export a bundle when the pre-flight checklist is blocked."},
            },
        },
        "examples": [
            {"action": "inspect", "blueprint": "report.blueprint.json"},
            {"action": "build", "blueprint": "report.blueprint.json", "out": "reports/latest", "formats": ["pdf", "html"]},
        ],
    }


def inspect(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    """Summarize a blueprint without running its pipeline."""
    try:
        bp, path = _load_source(source)
        summary = _blueprint_summary(bp)
        summary.update({"ok": True, "action": "inspect", "path": str(path) if path else None})
        return summary
    except Exception as exc:
        return _error("inspect", exc)


def validate(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    """Statically validate a blueprint and its pipeline/binding graph."""
    try:
        bp, path = _load_source(source)
        result = _validate_loaded(bp, path)
        result.update({"action": "validate", "path": str(path) if path else None})
        return result
    except Exception as exc:
        return _error("validate", exc)


def tasks(
    source: str | Path | dict[str, Any],
    *,
    constitution: str | Path | None = None,
) -> dict[str, Any]:
    """Generate dependency-ordered implementation tasks from the pipeline graph."""
    try:
        bp, path = _load_source(source)
        info = load_constitution(constitution)
        result = build_tasks(bp, constitution=info)
        return {
            "ok": True,
            "action": "tasks",
            "path": str(path) if path else None,
            "constitution": {
                "source": info.get("source"),
                "path": info.get("path"),
                "sha256": info.get("sha256"),
            },
            "tasks": result["tasks"],
            "phases": result["phases"],
            "counts": result["counts"],
            "markdown": result["markdown"],
        }
    except Exception as exc:
        return _error("tasks", exc)


def checklist(
    source: str | Path | dict[str, Any],
    *,
    constitution: str | Path | None = None,
) -> dict[str, Any]:
    """Run the cross-modal pre-flight checklist for a blueprint."""
    try:
        bp, path = _load_source(source)
        info = load_constitution(constitution)
        result = build_checklist(bp, constitution=info)
        return {
            "ok": True,
            "action": "checklist",
            "path": str(path) if path else None,
            "constitution": {
                "source": info.get("source"),
                "path": info.get("path"),
                "sha256": info.get("sha256"),
            },
            "status": result["status"],
            "summary": result["summary"],
            "checks": result["checks"],
            "blocked": result["blocked"],
            "warnings": result["warnings"],
            "markdown": result["markdown"],
        }
    except Exception as exc:
        return _error("checklist", exc)


def _normalize_formats(bp: dict[str, Any], formats: Sequence[str] | str | None) -> list[str]:
    if isinstance(formats, str):
        formats = [formats]
    if formats:
        out = [str(f).strip().lower() for f in formats if str(f).strip()]
    else:
        out = [f for f in ALL_FORMATS if (bp.get("outputs") or {}).get(f, {}).get("enabled", True)]
    unknown = [f for f in out if f not in ALL_FORMATS]
    if unknown:
        raise ValueError(f"Unknown formats: {', '.join(unknown)}; expected one of {', '.join(ALL_FORMATS)}")
    caps = capabilities()
    unavailable = [f for f in out if not caps.get(f, False)]
    if unavailable:
        raise RuntimeError(f"Unavailable renderer(s): {', '.join(unavailable)}")
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build(
    source: str | Path | dict[str, Any],
    *,
    out: str | Path,
    formats: Sequence[str] | str | None = None,
    params: dict[str, Any] | None = None,
    theme: str | Path | None = None,
    run_pipeline: bool = True,
) -> dict[str, Any]:
    """Run the pipeline, bind datasets, and render requested formats.

    Returns a structured result with absolute output paths, byte sizes, and
    SHA-256 hashes. It never prints; use the CLI for JSON on stdout.
    """
    try:
        bp, path = _load_source(source)
        if theme:
            bp["theme"] = load_theme(theme)
        validation = _validate_loaded(bp, path)
        if not validation["ok"]:
            return {
                "ok": False,
                "action": "build",
                "error": {
                    "type": "ValidationError",
                    "message": "Blueprint failed validation; fix errors before building.",
                    "details": validation,
                },
            }

        overrides = dict(params or {})
        requested = _normalize_formats(bp, formats)
        log: list[str] = []
        datasets: dict[str, Any] = {}
        if run_pipeline and (bp.get("pipeline") or {}).get("nodes"):
            pipe_res = execute_pipeline(bp, params=overrides, base_dir=_base_dir(path))
            datasets = pipe_res.datasets
            log.extend(pipe_res.log)
        elif (bp.get("pipeline") or {}).get("nodes"):
            log.append("Pipeline execution skipped; using static values.")
        else:
            log.append("Pipeline is empty; using static values.")

        bound = apply_bindings(bp, datasets=datasets, param_overrides=overrides, log=log)
        out_dir = Path(out).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

        outputs: list[dict[str, Any]] = []
        for fmt in requested:
            written = render_format(fmt, bound, out_dir, datasets=datasets, base_dir=_base_dir(path), log=log)
            outputs.append(
                {
                    "format": fmt,
                    "path": str(written.resolve()),
                    "bytes": written.stat().st_size,
                    "sha256": _sha256(written),
                }
            )

        return {
            "ok": True,
            "action": "build",
            "blueprint": _blueprint_summary(bp),
            "formats": requested,
            "outputs": outputs,
            "datasets": preview_datasets(datasets, preview_rows=0),
            "warnings": validation["warnings"],
            "log": log,
        }
    except Exception as exc:
        return _error("build", exc)


def pipeline(
    source: str | Path | dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    preview_rows: int = 10,
) -> dict[str, Any]:
    """Run the blueprint pipeline and return dataset previews."""
    try:
        bp, path = _load_source(source)
        if not (bp.get("pipeline") or {}).get("nodes"):
            return {
                "ok": True,
                "action": "pipeline",
                "datasets": {},
                "datasetCount": 0,
                "log": ["Pipeline is empty; nothing to run."],
            }
        res = execute_pipeline(bp, params=dict(params or {}), base_dir=_base_dir(path))
        preview = preview_datasets(res.datasets, preview_rows=int(preview_rows))
        return {
            "ok": True,
            "action": "pipeline",
            "datasets": preview,
            "datasetCount": len(preview),
            "log": res.log,
        }
    except Exception as exc:
        return _error("pipeline", exc)


def theme_extract(
    files: Sequence[str | Path] | str | Path,
    *,
    name: str,
    out: str | Path,
) -> dict[str, Any]:
    """Extract a corporate theme and write theme.json + THEME.md."""
    try:
        if isinstance(files, (str, Path)):
            files = [files]
        paths = [Path(f).expanduser().resolve() for f in files]
        if not paths:
            raise ValueError("Provide at least one sample file.")
        theme, report = extract_theme_from_paths(paths, name=name)
        out_dir = Path(out).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        theme_path = save_json(out_dir / "theme.json", theme)
        md_path = out_dir / "THEME.md"
        md_path.write_text(render_theme_markdown(theme), encoding="utf-8")
        return {
            "ok": True,
            "action": "theme_extract",
            "theme": theme,
            "themePath": str(theme_path.resolve()),
            "markdownPath": str(md_path.resolve()),
            "report": report,
        }
    except Exception as exc:
        return _error("theme_extract", exc)


def bundle(
    source: str | Path | dict[str, Any],
    *,
    out: str | Path,
    zip: bool = False,
    strict: bool = True,
    constitution: str | Path | None = None,
) -> dict[str, Any]:
    """Generate a self-contained bundle directory or zip.

    The workspace constitution, dependency-ordered ``tasks.md``, and
    ``checklist.md`` pre-flight gate are included by default. A blocked
    checklist raises a pre-flight error unless ``strict=False`` is explicit.
    """
    try:
        bp, _ = _load_source(source)
        info = load_constitution(constitution)
        preflight = build_checklist(bp, constitution=info)
        if strict and preflight["status"] == "blocked":
            return {
                "ok": False,
                "action": "bundle",
                "error": {
                    "type": GovernanceError.__name__,
                    "message": "Pre-flight checklist is blocked; resolve checklist.md before export.",
                    "details": {
                        "status": preflight["status"],
                        "summary": preflight["summary"],
                        "blocked": preflight["blocked"],
                    },
                },
                "checklist": preflight,
            }
        out_dir = Path(out).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        if zip:
            target = out_dir / f"{bp['meta']['slug']}.zip"
            target.write_bytes(build_bundle_zip(bp, constitution=info, strict=False))
        else:
            target = build_bundle_dir(bp, out_dir, constitution=info, strict=False)
        tasks_result = build_tasks(bp, constitution=info)
        return {
            "ok": True,
            "action": "bundle",
            "path": str(target.resolve()),
            "zip": bool(zip),
            "constitution": {
                "source": info.get("source"),
                "path": info.get("path"),
                "sha256": info.get("sha256"),
            },
            "tasks": tasks_result["counts"],
            "checklist": {
                "status": preflight["status"],
                "summary": preflight["summary"],
                "blocked": preflight["blocked"],
                "warnings": preflight["warnings"],
            },
            "manifestPath": None if zip else str((target / "bundle-manifest.json").resolve()),
            "manifestMember": f"{bp['meta']['slug']}/bundle-manifest.json" if zip else None,
        }
    except Exception as exc:
        return _error("bundle", exc)


def save(
    source: str | Path | dict[str, Any],
    *,
    out: str | Path,
    studio_projects: str | Path | None = None,
) -> dict[str, Any]:
    """Normalize and save a blueprint; optionally copy into Studio projects."""
    try:
        bp, _ = _load_source(source)
        target = Path(out).expanduser().resolve()
        save_json(target, bp)
        copied = None
        if studio_projects:
            studio = Path(studio_projects).expanduser().resolve()
            studio.mkdir(parents=True, exist_ok=True)
            copied = studio / f"{bp['meta']['slug']}.blueprint.json"
            save_json(copied, bp)
        return {
            "ok": True,
            "action": "save",
            "path": str(target),
            "studioProject": str(copied) if copied else None,
            "blueprint": _blueprint_summary(bp),
        }
    except Exception as exc:
        return _error("save", exc)


def run(action: str, **kwargs: Any) -> dict[str, Any]:
    """Dispatch a single agent action and return a structured result."""
    try:
        if action == "describe":
            return describe()
        if action == "manifest":
            return manifest()
        if action == "inspect":
            return inspect(kwargs["blueprint"])
        if action == "validate":
            return validate(kwargs["blueprint"])
        if action == "tasks":
            return tasks(kwargs["blueprint"], constitution=kwargs.get("constitution"))
        if action == "checklist":
            return checklist(kwargs["blueprint"], constitution=kwargs.get("constitution"))
        if action == "build":
            return build(
                kwargs["blueprint"],
                out=kwargs["out"],
                formats=kwargs.get("formats"),
                params=kwargs.get("params"),
                theme=kwargs.get("theme"),
                run_pipeline=bool(kwargs.get("run_pipeline", True)),
            )
        if action == "pipeline":
            return pipeline(
                kwargs["blueprint"],
                params=kwargs.get("params"),
                preview_rows=int(kwargs.get("preview_rows", 10)),
            )
        if action == "theme_extract":
            return theme_extract(kwargs["files"], name=kwargs["name"], out=kwargs["out"])
        if action == "bundle":
            return bundle(
                kwargs["blueprint"],
                out=kwargs["out"],
                zip=bool(kwargs.get("zip", False)),
                strict=bool(kwargs.get("strict", True)),
                constitution=kwargs.get("constitution"),
            )
        if action == "save":
            return save(
                kwargs["blueprint"],
                out=kwargs["out"],
                studio_projects=kwargs.get("studio_projects"),
            )
        raise ValueError(f"Unknown action {action!r}; expected one of {', '.join(ACTION_NAMES)}")
    except KeyError as exc:
        return _error(action, ValueError(f"Missing required argument: {exc.args[0]}"))
    except Exception as exc:
        return _error(action, exc)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _params_from_items(items: Sequence[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Invalid --param {item!r}: expected key=value")
        key, value = item.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m blueprint_studio.agent",
        description="Machine-readable Blueprint Studio agent interface.",
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    sub = parser.add_subparsers(dest="action", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--pretty",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Pretty-print JSON output.",
    )

    sub.add_parser("describe", parents=[common], help="Describe capabilities and actions.")
    sub.add_parser("manifest", parents=[common], help="Print the function-calling tool schema.")

    for name, help_text in (
        ("inspect", "Summarize a blueprint without running it."),
        ("validate", "Statically validate a blueprint."),
        ("tasks", "Generate dependency-ordered implementation tasks."),
        ("checklist", "Run the cross-modal pre-flight gate."),
    ):
        p = sub.add_parser(name, parents=[common], help=help_text)
        p.add_argument("blueprint", help="Path to *.blueprint.json")
        p.add_argument("--constitution", default=None, help="Optional constitution.md path")

    p_build = sub.add_parser("build", parents=[common], help="Run pipeline and render formats.")
    p_build.add_argument("blueprint", help="Path to *.blueprint.json")
    p_build.add_argument("--out", required=True, help="Output directory")
    p_build.add_argument("--formats", default=None, help="Comma-separated formats")
    p_build.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")
    p_build.add_argument("--theme", default=None, help="Optional theme.json override")
    p_build.add_argument("--no-pipeline", action="store_true", help="Do not execute the pipeline")

    p_pipe = sub.add_parser("pipeline", parents=[common], help="Run and preview pipeline datasets.")
    p_pipe.add_argument("blueprint", help="Path to *.blueprint.json")
    p_pipe.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")
    p_pipe.add_argument("--rows", type=int, default=10, help="Preview rows per dataset")

    p_theme = sub.add_parser("theme-extract", parents=[common], help="Extract theme.json + THEME.md.")
    p_theme.add_argument("files", nargs="+", help="Sample files")
    p_theme.add_argument("--name", required=True, help="Theme name")
    p_theme.add_argument("--out", required=True, help="Output directory")

    p_bundle = sub.add_parser("bundle", parents=[common], help="Generate a self-contained bundle.")
    p_bundle.add_argument("blueprint", help="Path to *.blueprint.json")
    p_bundle.add_argument("--out", required=True, help="Output directory")
    p_bundle.add_argument("--zip", action="store_true", help="Write a zip instead of a directory")
    p_bundle.add_argument("--constitution", default=None, help="Optional constitution.md path")
    p_bundle.add_argument("--allow-blocked", action="store_true", help="Export even when the checklist is blocked")

    p_save = sub.add_parser("save", parents=[common], help="Normalize and save a blueprint.")
    p_save.add_argument("blueprint", help="Path to *.blueprint.json")
    p_save.add_argument("--out", required=True, help="Destination *.blueprint.json")
    p_save.add_argument("--studio-projects", default=None, help="Optional Studio projects directory")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    action = str(args.action)
    try:
        if action in {"describe", "manifest"}:
            result = run(action)
        elif action in {"inspect", "validate", "tasks", "checklist"}:
            result = run(action, blueprint=args.blueprint, constitution=args.constitution)
        elif action == "build":
            result = run(
                action,
                blueprint=args.blueprint,
                out=args.out,
                formats=[f.strip() for f in args.formats.split(",") if f.strip()] if args.formats else None,
                params=_params_from_items(args.param),
                theme=args.theme,
                run_pipeline=not args.no_pipeline,
            )
        elif action == "pipeline":
            result = run(
                action,
                blueprint=args.blueprint,
                params=_params_from_items(args.param),
                preview_rows=args.rows,
            )
        elif action == "theme-extract":
            result = run("theme_extract", files=args.files, name=args.name, out=args.out)
        elif action == "bundle":
            result = run(
                action,
                blueprint=args.blueprint,
                out=args.out,
                zip=args.zip,
                strict=not args.allow_blocked,
                constitution=args.constitution,
            )
        elif action == "save":
            result = run(action, blueprint=args.blueprint, out=args.out, studio_projects=args.studio_projects)
        else:  # pragma: no cover - argparse enforces choices
            raise ValueError(f"Unknown action {action!r}")
    except Exception as exc:
        result = _error(action, exc)

    print(json.dumps(result, indent=2 if args.pretty else None, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

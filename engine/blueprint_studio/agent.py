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
from . import data_rules as data_rules_engine
from .bind import apply_bindings
from .blocks import insert_block, list_blocks, save_block
from .dataflow_infer import infer_dataflow as _infer_dataflow
from .bundle import build_bundle_dir, build_bundle_zip
from .governance import GovernanceError, build_checklist, build_tasks, load_constitution
from .importer import import_figma_remote, import_local_file, resolve_figma_token
from .intake import plan_intake as _plan_intake
from .intake import validate_intake as _validate_intake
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
from .library import capture_scenario, compare_scenarios, list_templates, load_template, save_template
from .metrics import compute_metrics, validate_metrics
from .pipeline.runner import dryrun_pipeline, preview_datasets, profile_datasets
from .pipeline.runner import run_pipeline as execute_pipeline
from .qa import run_document_qa
from .render import render_format
from .review import list_versions, set_review_status, snapshot_blueprint
from .theme.extract import extract_theme_from_paths
from .theme.markdown import render_theme_markdown
from .workflow import (
    apply_ai_answers as _apply_ai_answers,
)
from .workflow import (
    collect_ai_prompts as _collect_ai_prompts,
)
from .workflow import (
    prepare_workflow as _prepare_workflow,
)
from .workflow import (
    run_workflow as _run_workflow,
)
from .workflow import (
    verify_workflow as _verify_workflow,
)

NODE_TYPES = {"rect", "ellipse", "line", "text", "image", "icon", "kpi", "chart", "table", "note", "group", "frame"}
FRAME_ROLES = set(ROLE_FORMATS)
ACTION_NAMES = (
    "describe",
    "manifest",
    "brief_validate",
    "brief_plan",
    "inspect",
    "validate",
    "tasks",
    "checklist",
    "build",
    "pipeline",
    "pipeline_profile",
    "dryrun",
    "theme_extract",
    "bundle",
    "save",
    "workflow_prepare",
    "workflow_run",
    "ai_prompts",
    "ai_apply",
    "workflow_verify",
    "import",
    "figma_import",
    "figma_url",
    "metrics_validate",
    "metrics_compute",
    "qa",
    "snapshot",
    "versions",
    "review_status",
    "scenario_capture",
    "scenario_compare",
    "template_save",
    "template_list",
    "template_load",
    "blocks",
    "block_save",
    "block_insert",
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


def _validate_loaded(
    bp: dict[str, Any],
    path: Path | None = None,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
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
            if node.get("kind") == "extract" and node.get("op") in {"csv", "parquet", "excel", "duckdb"}:
                cfg = node.get("config") or {}
                raw = cfg.get("database") if node.get("op") == "duckdb" else cfg.get("path")
                if not raw or not isinstance(raw, str) or "${" in raw or "{{" in raw:
                    continue
                source_path = Path(raw)
                if not source_path.is_absolute():
                    root_dir = base_dir if base_dir is not None else _base_dir(path)
                    source_path = root_dir / source_path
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


def describe(workspace_dir: str | Path | None = None) -> dict[str, Any]:
    """Return the agent-facing capability and action catalog."""
    return {
        "ok": True,
        "name": "blueprint_studio",
        "version": __version__,
        "schema": SCHEMA_ID,
        "dataRules": data_rules_engine.read_data_rules(workspace_dir, create=False),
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
            "brief_validate": "Validate an optional intake.md brief (frontmatter, paths, formats, blocks) without building.",
            "brief_plan": "Validate an intake.md brief and return the ordered agent command plan.",
            "inspect": "Summarize a blueprint without running it.",
            "validate": "Statically validate structure, pipelines, and bindings.",
            "tasks": "Generate dependency-ordered implementation tasks from the pipeline graph.",
            "checklist": "Run the cross-modal pre-flight gate.",
            "build": "Run the pipeline, bind data, and render requested formats.",
            "pipeline": "Run and preview the pipeline datasets.",
            "pipeline_profile": "Run the pipeline and profile published datasets (dtypes, nulls, distincts, sample rows).",
            "theme_extract": "Extract theme.json and THEME.md from sample documents.",
            "bundle": "Generate a self-contained bundle directory or zip.",
            "save": "Normalize and save a blueprint; optionally copy it into Studio projects.",
            "workflow_prepare": "Prepare a reproducible workflow directory with prompts, runbook, and SHA-256 manifest.",
            "workflow_run": "Run a workflow (optional AI answers, pipeline, binding, render) and emit run_manifest.json.",
            "ai_prompts": "Collect all aiText.enabled writing prompts from a blueprint in document order.",
            "ai_apply": "Apply AI answers to existing aiText.enabled nodes without mutating layout or prompts.",
            "infer_dataflow": "Infer Data Flow extract/publish nodes from slide charts, tables, KPIs, and numbers and link bindings/metrics.",
            "workflow_verify": "Verify workflow_manifest.json and/or run_manifest.json SHA-256 digests.",
            "import": "Import a local document or Figma file (.pptx/.docx/.xlsx/.csv/.html/.pdf/.fig/.svg/.json) into an editable blueprint.",
            "figma_import": "Import a local .fig, .svg, or Figma-exported .json file into a blueprint.",
            "figma_url": "Import a Figma file by URL/key using a personal access token.",
            "metrics_validate": "Validate certified metric definitions and dataset columns.",
            "metrics_compute": "Compute certified metrics with lineage.",
            "qa": "Run structural, data, narrative, accessibility, and output QA.",
            "snapshot": "Save a versioned blueprint snapshot.",
            "versions": "List local blueprint version history.",
            "review_status": "Set draft/in_review/approved status with history.",
            "scenario_capture": "Capture parameters, dataset fingerprints, and metric values.",
            "scenario_compare": "Compare two captured scenarios.",
            "template_save": "Save a reusable frame template.",
            "template_list": "List reusable frame templates.",
            "template_load": "Load a reusable frame template.",
            "blocks": "List saved pipeline blocks (reusable source subgraphs).",
            "block_save": "Freeze selected pipeline nodes into a reusable block.",
            "block_insert": "Expand a saved block into a blueprint's pipeline.",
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
                "brief": {"type": "string", "description": "Path to an *.intake.md brief for brief_validate/brief_plan."},
                "out": {"type": "string", "description": "Output directory or saved blueprint path."},
                "formats": {"type": "array", "items": {"type": "string", "enum": list(ALL_FORMATS)}},
                "params": {"type": "object", "additionalProperties": True},
                "theme": {"type": "string", "description": "Optional theme.json override."},
                "run_pipeline": {"type": "boolean", "default": True},
                "preview_rows": {"type": "integer", "default": 10},
                "files": {"type": "array", "items": {"type": "string"}},
                "name": {"type": "string", "description": "Theme, scenario, or template name."},
                "zip": {"type": "boolean", "default": False},
                "studio_projects": {"type": "string", "description": "Optional Studio projects directory for save."},
                "constitution": {"type": "string", "description": "Optional path to a workspace constitution.md."},
                "strict": {"type": "boolean", "default": True, "description": "Refuse to export a bundle when the pre-flight checklist is blocked."},
                "answers": {"type": "object", "description": "AI answers payload or path for ai_apply."},
                "ai_answers": {"type": "object", "description": "Optional AI answers payload or path for workflow_run."},
                "path": {"type": "string", "description": "Workflow directory or manifest path for workflow_verify."},
                "base_dir": {"type": "string", "description": "Optional base directory for relative data/assets in workflow_run."},
                "file": {"type": "string", "description": "Local document or Figma file for import / figma_import."},
                "url": {"type": "string", "description": "Figma file URL or key for figma_url."},
                "token": {"type": "string", "description": "Optional Figma personal access token for figma_url (prefer FIGMA_TOKEN env or --token-stdin; never logged)."},
                "include_reference": {"type": "boolean", "default": False, "description": "Attach local source-reference images and fidelity report."},
                "extract_theme": {"type": "boolean", "default": True, "description": "Extract corporate theme from imported document."},
                "save_source": {"type": "boolean", "default": False, "description": "Save CSV/XLSX source into workspace/imports and wire Extract+Publish."},
                "figma_json": {"type": "boolean", "default": False, "description": "Treat .json input as a Figma export."},
                "overwrite": {"type": "boolean", "default": False, "description": "Allow replacing an existing staged blueprint."},
                "workspace_dir": {"type": "string", "description": "Workspace directory for versions/snapshots."},
                "message": {"type": "string", "description": "Version message."},
                "author": {"type": "string", "description": "Version author."},
                "version_id": {"type": "string", "description": "Version id to restore."},
                "status": {"type": "string", "enum": ["draft", "in_review", "approved"]},
                "reviewer": {"type": "string", "description": "Reviewer name."},
                "note": {"type": "string", "description": "Review note."},
                "description": {"type": "string", "description": "Template description."},
                "frame": {"type": "object", "description": "Frame object for template_save."},
                "template_id": {"type": "string", "description": "Template id."},
                "left": {"type": "string", "description": "Left scenario id."},
                "right": {"type": "string", "description": "Right scenario id."},
            },
        },
        "examples": [
            {"action": "inspect", "blueprint": "report.blueprint.json"},
            {"action": "build", "blueprint": "report.blueprint.json", "out": "reports/latest", "formats": ["pdf", "html"]},
        ],
    }


def inspect(
    source: str | Path | dict[str, Any],
    *,
    workspace_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Summarize a blueprint without running its pipeline."""
    try:
        bp, path = _load_source(source)
        summary = _blueprint_summary(bp)
        summary.update(
            {
                "ok": True,
                "action": "inspect",
                "path": str(path) if path else None,
                "dataRules": data_rules_engine.read_data_rules(workspace_dir, create=False),
            }
        )
        return summary
    except Exception as exc:
        return _error("inspect", exc)


def validate(
    source: str | Path | dict[str, Any],
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Statically validate a blueprint and its pipeline/binding graph."""
    try:
        bp, path = _load_source(source)
        result = _validate_loaded(bp, path, base_dir=base_dir)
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

        qa_report = run_document_qa(bp, datasets=datasets, outputs=outputs)
        metric_values = compute_metrics(bp, datasets)
        return {
            "ok": True,
            "action": "build",
            "blueprint": _blueprint_summary(bp),
            "formats": requested,
            "outputs": outputs,
            "datasets": preview_datasets(datasets, preview_rows=0),
            "warnings": validation["warnings"],
            "qa": qa_report,
            "metrics": metric_values,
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


def pipeline_profile(
    source: str | Path | dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
    sample_rows: int = 5,
    scan_rows: int = 100_000,
    max_columns: int = 200,
    workspace_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run the pipeline and profile each published dataset.

    Profiling executes the pipeline once and scans at most ``scan_rows`` rows per
    dataset, so it is a verification step, not a free schema peek.
    """
    try:
        bp, path = _load_source(source)
        root = Path(base_dir).expanduser().resolve() if base_dir is not None else _base_dir(path)
        if not (bp.get("pipeline") or {}).get("nodes"):
            return {
                "ok": True,
                "action": "pipeline_profile",
                "datasets": {},
                "datasetCount": 0,
                "totals": {"datasets": 0, "rows": 0, "columns": 0},
                "log": ["Pipeline is empty; nothing to profile."],
                "dataRules": data_rules_engine.read_data_rules(workspace_dir, create=False),
            }
        res = execute_pipeline(bp, params=dict(params or {}), base_dir=root)
        profiles = profile_datasets(
            res.datasets,
            max_sample_rows=int(sample_rows),
            max_scan_rows=int(scan_rows),
            max_columns=int(max_columns),
        )
        totals = {
            "datasets": len(profiles),
            "rows": sum(int(item.get("rowCount") or 0) for item in profiles.values()),
            "columns": sum(int(item.get("columnCount") or 0) for item in profiles.values()),
        }
        return {
            "ok": True,
            "action": "pipeline_profile",
            "datasets": profiles,
            "datasetCount": len(profiles),
            "totals": totals,
            "log": res.log,
            "dataRules": data_rules_engine.read_data_rules(workspace_dir, create=False),
        }
    except Exception as exc:
        return _error("pipeline_profile", exc)


def dryrun(
    source: str | Path | dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate pipeline SQL and schemas in dependency order without scanning data."""
    try:
        bp, path = _load_source(source)
        root = Path(base_dir).expanduser().resolve() if base_dir is not None else _base_dir(path)
        return dryrun_pipeline(bp, params=dict(params or {}), base_dir=root)
    except Exception as exc:
        return _error("dryrun", exc)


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
    base_dir: str | Path | None = None,
    workspace_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Generate a self-contained bundle directory or zip.

    The workspace constitution, dependency-ordered ``tasks.md``, and
    ``checklist.md`` pre-flight gate are included by default. A blocked
    checklist raises a pre-flight error unless ``strict=False`` is explicit.
    """
    try:
        bp, src_path = _load_source(source)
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
        effective_base = base_dir if base_dir is not None else (src_path.parent if src_path is not None else None)
        out_dir = Path(out).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        rules_markdown = data_rules_engine.read_data_rules(workspace_dir, create=False)["markdown"]
        if zip:
            target = out_dir / f"{bp['meta']['slug']}.zip"
            target.write_bytes(
                build_bundle_zip(
                    bp,
                    constitution=info,
                    strict=False,
                    base_dir=effective_base,
                    data_rules_markdown=rules_markdown,
                )
            )
        else:
            target = build_bundle_dir(
                bp,
                out_dir,
                constitution=info,
                strict=False,
                base_dir=effective_base,
                data_rules_markdown=rules_markdown,
            )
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


def workflow_prepare(
    source: str | Path | dict[str, Any],
    *,
    out: str | Path,
    constitution: str | Path | None = None,
    base_dir: str | Path | None = None,
    data_rules_markdown: str | None = None,
) -> dict[str, Any]:
    """Prepare a portable workflow directory with prompts, runbook, and manifest."""
    try:
        res = _prepare_workflow(
            source,
            out,
            constitution=constitution,
            base_dir=base_dir,
            data_rules_markdown=data_rules_markdown,
        )
        return {
            "ok": True,
            "action": "workflow_prepare",
            "path": res["path"],
            "files": res["files"],
            "prompts": res["prompts"],
            "sources": res["sources"],
            "sourceWarnings": res["sourceWarnings"],
            "manifest": res["manifest"],
        }
    except Exception as exc:
        return _error("workflow_prepare", exc)


def workflow_run(
    source: str | Path | dict[str, Any],
    *,
    out: str | Path | None = None,
    params: dict[str, Any] | None = None,
    formats: Sequence[str] | str | None = None,
    ai_answers: dict[str, Any] | str | Path | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run a blueprint workflow end-to-end and return outputs and run manifest."""
    try:
        res = _run_workflow(
            source,
            out_dir=out,
            params=params,
            formats=formats,
            ai_answers=ai_answers,
            base_dir=base_dir,
        )
        res["action"] = "workflow_run"
        if not res.get("ok") and "error" not in res:
            first_err = (res.get("errors") or [{}])[0]
            res["error"] = {
                "type": str(first_err.get("type") or "WorkflowError"),
                "message": str(first_err.get("message") or "Workflow run failed."),
            }
        return res
    except Exception as exc:
        return _error("workflow_run", exc)


def ai_prompts(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    """Collect all ``aiText.enabled`` prompts from a blueprint in document order."""
    try:
        bp, path = _load_source(source)
        prompts = _collect_ai_prompts(bp)
        return {
            "ok": True,
            "action": "ai_prompts",
            "path": str(path) if path else None,
            "count": len(prompts),
            "prompts": prompts,
        }
    except Exception as exc:
        return _error("ai_prompts", exc)


def ai_apply(
    source: str | Path | dict[str, Any],
    *,
    answers: dict[str, Any] | str | Path,
    out: str | Path | None = None,
) -> dict[str, Any]:
    """Apply AI answers to existing ``aiText.enabled`` nodes."""
    try:
        updated, report = _apply_ai_answers(source, answers)
        saved_path = None
        if out is not None:
            saved_path = str(save_json(Path(out).expanduser().resolve(), updated))
        return {
            "ok": True,
            "action": "ai_apply",
            "path": saved_path,
            "report": report,
            "blueprint": updated,
        }
    except Exception as exc:
        return _error("ai_apply", exc)


def workflow_verify(path: str | Path) -> dict[str, Any]:
    """Verify ``workflow_manifest.json`` and/or ``run_manifest.json`` SHA-256 digests."""
    try:
        res = _verify_workflow(path)
        res["action"] = "workflow_verify"
        return res
    except Exception as exc:
        return _error("workflow_verify", exc)


def brief_validate(
    brief: str | Path,
    *,
    workspace_dir: str | Path | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate an intake brief against the files and actions it names."""
    try:
        return _validate_intake(brief, workspace_dir=workspace_dir, base_dir=base_dir)
    except Exception as exc:
        return _error("brief_validate", exc)


def brief_plan(
    brief: str | Path,
    *,
    workspace_dir: str | Path | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate an intake brief and return the ordered agent command plan."""
    try:
        return _plan_intake(brief, workspace_dir=workspace_dir, base_dir=base_dir)
    except Exception as exc:
        return _error("brief_plan", exc)


def import_file(
    file: str | Path,
    *,
    out: str | Path | None = None,
    workspace_dir: str | Path | None = None,
    extract_theme: bool = True,
    theme: str | Path | None = None,
    include_reference: bool = False,
    save_source: bool = False,
    figma_json: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Import a local document or Figma file into an editable Blueprint."""
    try:
        res = import_local_file(
            file,
            out=out,
            workspace_dir=workspace_dir,
            extract_corporate_theme=extract_theme,
            theme=theme,
            include_reference=include_reference,
            save_source=save_source,
            figma_json=figma_json,
            overwrite=overwrite,
            write_output=(out is not None),
        )
        bp = res["blueprint"]
        ws_path = Path(workspace_dir or "workspace").expanduser().resolve()
        validation = _validate_loaded(bp, Path(res["blueprintPath"]) if res["blueprintPath"] else None, base_dir=ws_path)
        payload: dict[str, Any] = {
            "ok": bool(validation["ok"]),
            "action": "import",
            "source": res["source"],
            "format": res["format"],
            "blueprintPath": res["blueprintPath"],
            "reportPath": res["reportPath"],
            "report": res["report"],
            "counts": res["counts"],
            "fidelity": res["fidelity"],
            "savedSource": res["savedSource"],
            "validation": validation,
        }
        if not validation["ok"]:
            payload["error"] = {
                "type": "ValidationError",
                "message": "Imported blueprint failed validation.",
                "details": validation,
            }
        if out is None:
            payload["blueprint"] = bp
        return payload
    except Exception as exc:
        return _error("import", exc)


def figma_import(
    file: str | Path,
    *,
    token: str | None = None,
    out: str | Path | None = None,
    workspace_dir: str | Path | None = None,
    include_reference: bool = False,
    theme: str | Path | None = None,
    extract_theme: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Import a local Figma ``.fig``, ``.svg``, or exported ``.json`` file."""
    del token  # Never persist or log caller tokens.
    try:
        res = import_local_file(
            file,
            out=out,
            workspace_dir=workspace_dir,
            extract_corporate_theme=extract_theme,
            theme=theme,
            include_reference=include_reference,
            figma_only=True,
            overwrite=overwrite,
            write_output=(out is not None),
        )
        bp = res["blueprint"]
        ws_path = Path(workspace_dir or "workspace").expanduser().resolve()
        validation = _validate_loaded(bp, Path(res["blueprintPath"]) if res["blueprintPath"] else None, base_dir=ws_path)
        payload: dict[str, Any] = {
            "ok": bool(validation["ok"]),
            "action": "figma_import",
            "blueprint": bp,
            "report": res["report"],
            "source": res["source"],
            "format": res["format"],
            "counts": res["counts"],
            "fidelity": res["fidelity"],
            "validation": validation,
        }
        if not validation["ok"]:
            payload["error"] = {
                "type": "ValidationError",
                "message": "Imported Figma blueprint failed validation.",
                "details": validation,
            }
        if out is not None:
            payload["blueprintPath"] = res["blueprintPath"]
            payload["reportPath"] = res["reportPath"]
        return payload
    except Exception as exc:
        return _error("figma_import", exc)


def figma_url(
    url: str,
    token: str | None = None,
    *,
    token_env: str = "FIGMA_TOKEN",
    token_stdin: bool = False,
    out: str | Path | None = None,
    workspace_dir: str | Path | None = None,
    include_reference: bool = True,
    theme: str | Path | None = None,
    extract_theme: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Import a Figma file by URL/key using a personal access token."""
    try:
        resolved_token = resolve_figma_token(
            token_env=token_env,
            token_stdin=token_stdin,
            explicit_token=token,
        )
        res = import_figma_remote(
            url,
            resolved_token,
            out=out,
            workspace_dir=workspace_dir,
            theme=theme,
            extract_corporate_theme=extract_theme,
            include_reference=bool(include_reference and (workspace_dir is not None or out is not None)),
            overwrite=overwrite,
            write_output=(out is not None),
        )
        bp = res["blueprint"]
        ws_path = Path(workspace_dir or "workspace").expanduser().resolve()
        validation = _validate_loaded(bp, Path(res["blueprintPath"]) if res["blueprintPath"] else None, base_dir=ws_path)
        payload: dict[str, Any] = {
            "ok": bool(validation["ok"]),
            "action": "figma_url",
            "blueprint": bp,
            "report": res["report"],
            "source": res["source"],
            "counts": res["counts"],
            "fidelity": res["fidelity"],
            "validation": validation,
        }
        if not validation["ok"]:
            payload["error"] = {
                "type": "ValidationError",
                "message": "Imported Figma blueprint failed validation.",
                "details": validation,
            }
        if out is not None:
            payload["blueprintPath"] = res["blueprintPath"]
            payload["reportPath"] = res["reportPath"]
        return payload
    except Exception as exc:
        return _error("figma_url", exc)


def _datasets_for(source: str | Path | dict[str, Any], params: dict[str, Any] | None = None):
    bp, path = _load_source(source)
    datasets: dict[str, Any] = {}
    log: list[str] = []
    if (bp.get("pipeline") or {}).get("nodes"):
        res = execute_pipeline(bp, params=params or {}, base_dir=_base_dir(path))
        datasets = res.datasets
        log = res.log
    return bp, path, datasets, log


def metrics_validate(
    source: str | Path | dict[str, Any],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate metric definitions, optionally against produced datasets."""
    try:
        bp, _, datasets, log = _datasets_for(source, params)
        result = validate_metrics(bp, datasets)
        result.update({"ok": result["ok"], "action": "metrics_validate", "log": log})
        return result
    except Exception as exc:
        return _error("metrics_validate", exc)


def metrics_compute(
    source: str | Path | dict[str, Any],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute certified metrics and their lineage."""
    try:
        bp, _, datasets, log = _datasets_for(source, params)
        return {
            "ok": True,
            "action": "metrics_compute",
            "metrics": compute_metrics(bp, datasets),
            "validation": validate_metrics(bp, datasets),
            "log": log,
        }
    except Exception as exc:
        return _error("metrics_compute", exc)


def qa(
    source: str | Path | dict[str, Any],
    params: dict[str, Any] | None = None,
    out: str | Path | None = None,
) -> dict[str, Any]:
    """Run document QA against a blueprint and optional output directory."""
    try:
        bp, _, datasets, log = _datasets_for(source, params)
        outputs = []
        if out is not None:
            out_dir = Path(out).expanduser().resolve()
            if out_dir.is_dir():
                outputs = [{"path": str(p)} for p in sorted(out_dir.iterdir()) if p.is_file()]
        report = run_document_qa(bp, datasets=datasets, outputs=outputs)
        report.update({"action": "qa", "log": log})
        return report
    except Exception as exc:
        return _error("qa", exc)


def snapshot(
    source: str | Path | dict[str, Any],
    *,
    workspace_dir: str | Path,
    message: str = "",
    author: str = "",
) -> dict[str, Any]:
    """Save a versioned snapshot of a blueprint."""
    try:
        bp, _ = _load_source(source)
        record = snapshot_blueprint(bp, workspace_dir, message=message, author=author)
        return {"ok": True, "action": "snapshot", "version": record}
    except Exception as exc:
        return _error("snapshot", exc)


def versions(workspace_dir: str | Path, slug: str) -> dict[str, Any]:
    """List local version history for a blueprint slug."""
    try:
        return {
            "ok": True,
            "action": "versions",
            "slug": slug,
            "versions": list_versions(workspace_dir, slug),
        }
    except Exception as exc:
        return _error("versions", exc)


def review_status(
    source: str | Path | dict[str, Any],
    status: str,
    *,
    reviewer: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Set draft/in_review/approved status and preserve history."""
    try:
        bp, _ = _load_source(source)
        updated = set_review_status(bp, status, reviewer=reviewer, note=note)
        return {"ok": True, "action": "review_status", "blueprint": updated}
    except Exception as exc:
        return _error("review_status", exc)


def scenario_capture(
    source: str | Path | dict[str, Any],
    *,
    workspace_dir: str | Path,
    name: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Capture a reproducible scenario snapshot."""
    try:
        bp, _, datasets, log = _datasets_for(source, params)
        record = capture_scenario(bp, datasets, workspace_dir=workspace_dir, name=name, params=params)
        return {"ok": True, "action": "scenario_capture", "scenario": record, "log": log}
    except Exception as exc:
        return _error("scenario_capture", exc)


def scenario_compare(
    workspace_dir: str | Path,
    slug: str,
    left: str,
    right: str,
) -> dict[str, Any]:
    """Compare two captured scenarios."""
    try:
        result = compare_scenarios(workspace_dir, slug, left, right)
        result["action"] = "scenario_compare"
        return result
    except Exception as exc:
        return _error("scenario_compare", exc)


def template_save(
    workspace_dir: str | Path,
    name: str,
    frame: dict[str, Any],
    *,
    description: str = "",
) -> dict[str, Any]:
    """Save a reusable frame template."""
    try:
        record = save_template(workspace_dir, name, frame, description=description)
        return {"ok": True, "action": "template_save", "template": {k: v for k, v in record.items() if k != "frame"}}
    except Exception as exc:
        return _error("template_save", exc)


def template_list(workspace_dir: str | Path) -> dict[str, Any]:
    """List reusable frame templates."""
    try:
        return {"ok": True, "action": "template_list", "templates": list_templates(workspace_dir)}
    except Exception as exc:
        return _error("template_list", exc)


def template_load(workspace_dir: str | Path, template_id: str) -> dict[str, Any]:
    """Load a reusable frame template."""
    try:
        return {"ok": True, "action": "template_load", "template": load_template(workspace_dir, template_id)}
    except Exception as exc:
        return _error("template_load", exc)


def infer_dataflow(
    source: str | Path | dict[str, Any],
    *,
    out: str | Path | None = None,
    base_dir: str | Path | None = None,
    overwrite: bool = False,
    link_metrics: bool = True,
) -> dict[str, Any]:
    """Infer Data Flow nodes/edges and bind slide charts, tables, KPIs, and numbers."""
    try:
        bp, bp_path = _load_source(source)
        eff_base = Path(base_dir).expanduser().resolve() if base_dir is not None else _base_dir(bp_path)
        updated, report = _infer_dataflow(
            bp,
            base_dir=eff_base,
            overwrite=overwrite,
            link_metrics=link_metrics,
        )
        if out is not None:
            out_path = Path(out).expanduser().resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            save_json(out_path, updated)
        return {
            "ok": True,
            "action": "infer_dataflow",
            "blueprint": updated,
            "report": report,
            "out": str(Path(out).expanduser().resolve()) if out is not None else None,
        }
    except Exception as exc:
        return _error("infer_dataflow", exc)


def run(action: str, **kwargs: Any) -> dict[str, Any]:
    """Dispatch a single agent action and return a structured result."""
    try:
        if action == "describe":
            return describe(workspace_dir=kwargs.get("workspace_dir"))
        if action == "manifest":
            return manifest()
        if action == "brief_validate":
            return brief_validate(
                kwargs["brief"],
                workspace_dir=kwargs.get("workspace_dir"),
                base_dir=kwargs.get("base_dir"),
            )
        if action == "brief_plan":
            return brief_plan(
                kwargs["brief"],
                workspace_dir=kwargs.get("workspace_dir"),
                base_dir=kwargs.get("base_dir"),
            )
        if action == "inspect":
            return inspect(
                kwargs["blueprint"],
                workspace_dir=kwargs.get("workspace_dir"),
            )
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
        if action == "pipeline_profile":
            return pipeline_profile(
                kwargs["blueprint"],
                params=kwargs.get("params"),
                base_dir=kwargs.get("base_dir"),
                sample_rows=int(kwargs.get("sample_rows", 5)),
                scan_rows=int(kwargs.get("scan_rows", 100_000)),
                max_columns=int(kwargs.get("max_columns", 200)),
                workspace_dir=kwargs.get("workspace_dir"),
            )
        if action == "dryrun":
            return dryrun(
                kwargs["blueprint"],
                params=kwargs.get("params"),
                base_dir=kwargs.get("base_dir"),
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
                base_dir=kwargs.get("base_dir"),
                workspace_dir=kwargs.get("workspace_dir"),
            )
        if action == "save":
            return save(
                kwargs["blueprint"],
                out=kwargs["out"],
                studio_projects=kwargs.get("studio_projects"),
            )
        if action == "workflow_prepare":
            return workflow_prepare(
                kwargs["blueprint"],
                out=kwargs["out"],
                constitution=kwargs.get("constitution"),
                base_dir=kwargs.get("base_dir"),
                data_rules_markdown=kwargs.get("data_rules_markdown"),
            )
        if action == "workflow_run":
            return workflow_run(
                kwargs["blueprint"],
                out=kwargs.get("out"),
                params=kwargs.get("params"),
                formats=kwargs.get("formats"),
                ai_answers=kwargs.get("ai_answers"),
                base_dir=kwargs.get("base_dir"),
            )
        if action == "ai_prompts":
            return ai_prompts(kwargs["blueprint"])
        if action == "ai_apply":
            return ai_apply(
                kwargs["blueprint"],
                answers=kwargs["answers"],
                out=kwargs.get("out"),
            )
        if action == "workflow_verify":
            return workflow_verify(kwargs["path"])
        if action == "import":
            return import_file(
                kwargs["file"],
                out=kwargs.get("out"),
                workspace_dir=kwargs.get("workspace_dir"),
                extract_theme=bool(kwargs.get("extract_theme", True)),
                theme=kwargs.get("theme"),
                include_reference=bool(kwargs.get("include_reference", False)),
                save_source=bool(kwargs.get("save_source", False)),
                figma_json=bool(kwargs.get("figma_json", False)),
                overwrite=bool(kwargs.get("overwrite", False)),
            )
        if action == "figma_import":
            return figma_import(
                kwargs["file"],
                token=kwargs.get("token"),
                out=kwargs.get("out"),
                workspace_dir=kwargs.get("workspace_dir"),
                include_reference=bool(kwargs.get("include_reference", False)),
                theme=kwargs.get("theme"),
                extract_theme=bool(kwargs.get("extract_theme", True)),
                overwrite=bool(kwargs.get("overwrite", False)),
            )
        if action == "figma_url":
            return figma_url(
                kwargs["url"],
                kwargs.get("token"),
                token_env=str(kwargs.get("token_env") or "FIGMA_TOKEN"),
                token_stdin=bool(kwargs.get("token_stdin", False)),
                out=kwargs.get("out"),
                workspace_dir=kwargs.get("workspace_dir"),
                include_reference=bool(kwargs.get("include_reference", True)),
                theme=kwargs.get("theme"),
                extract_theme=bool(kwargs.get("extract_theme", True)),
                overwrite=bool(kwargs.get("overwrite", False)),
            )
        if action == "metrics_validate":
            return metrics_validate(kwargs["blueprint"], params=kwargs.get("params"))
        if action == "metrics_compute":
            return metrics_compute(kwargs["blueprint"], params=kwargs.get("params"))
        if action == "qa":
            return qa(kwargs["blueprint"], params=kwargs.get("params"), out=kwargs.get("out"))
        if action == "snapshot":
            return snapshot(
                kwargs["blueprint"],
                workspace_dir=kwargs["workspace_dir"],
                message=str(kwargs.get("message") or ""),
                author=str(kwargs.get("author") or ""),
            )
        if action == "versions":
            return versions(kwargs["workspace_dir"], kwargs["slug"])
        if action == "review_status":
            return review_status(
                kwargs["blueprint"],
                kwargs["status"],
                reviewer=str(kwargs.get("reviewer") or ""),
                note=str(kwargs.get("note") or ""),
            )
        if action == "scenario_capture":
            return scenario_capture(
                kwargs["blueprint"],
                workspace_dir=kwargs["workspace_dir"],
                name=str(kwargs.get("name") or ""),
                params=kwargs.get("params"),
            )
        if action == "scenario_compare":
            return scenario_compare(
                kwargs["workspace_dir"],
                kwargs["slug"],
                kwargs["left"],
                kwargs["right"],
            )
        if action == "template_save":
            return template_save(
                kwargs["workspace_dir"],
                str(kwargs.get("name") or ""),
                kwargs["frame"],
                description=str(kwargs.get("description") or ""),
            )
        if action == "template_list":
            return template_list(kwargs["workspace_dir"])
        if action == "template_load":
            return template_load(kwargs["workspace_dir"], kwargs["template_id"])
        if action == "blocks":
            return list_blocks(kwargs["workspace_dir"])
        if action == "block_save":
            bp, path = _load_source(kwargs["blueprint"])
            return save_block(
                bp,
                kwargs["node_ids"],
                kwargs["slug"],
                kwargs["workspace_dir"],
                name=kwargs.get("name"),
                description=kwargs.get("description", ""),
                base_dir=kwargs.get("base_dir") or (path.parent if path else None),
            )
        if action == "block_insert":
            bp, path = _load_source(kwargs["blueprint"])
            return insert_block(
                bp,
                kwargs["slug"],
                kwargs["workspace_dir"],
                after=kwargs.get("after"),
                base_dir=kwargs.get("base_dir") or (path.parent if path else None),
            )
        if action == "infer_dataflow":
            return infer_dataflow(
                kwargs["blueprint"],
                out=kwargs.get("out"),
                base_dir=kwargs.get("base_dir"),
                overwrite=bool(kwargs.get("overwrite", False)),
                link_metrics=bool(kwargs.get("link_metrics", True)),
            )
        if action == "airflow_profiles":
            from . import airflow as af
            ws = Path(kwargs.get("workspace_dir") or "workspace").resolve()
            return af.list_profiles(ws)
        if action == "airflow_validate":
            from . import airflow as af
            bp_obj = load_blueprint(kwargs["blueprint"])
            ws = Path(kwargs.get("workspace_dir") or "workspace").resolve()
            prof = af.get_profile(ws, kwargs.get("profile_id"))
            gen = af.generate_dag_code(bp_obj, prof)
            return {"ok": True, "action": "airflow_validate", "dag_id": gen["dag_id"], "schedule": gen["config"]["schedule"], "timezone": gen["config"]["timezone"], "ast_ok": True}
        if action == "airflow_bundle":
            from . import airflow as af
            bp_obj = load_blueprint(kwargs["blueprint"])
            ws = Path(kwargs.get("workspace_dir") or "workspace").resolve()
            return af.build_airflow_bundle(ws, bp_obj, profile_id=kwargs.get("profile_id"))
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
        ("brief-validate", "Validate an intake.md brief without building."),
        ("brief-plan", "Validate an intake.md brief and print the ordered command plan."),
    ):
        p = sub.add_parser(name, parents=[common], help=help_text)
        p.add_argument("brief", help="Path to an *.intake.md brief")
        p.add_argument("--workspace", default=None, help="Workspace directory (default: <brief dir>/workspace)")
        p.add_argument("--base-dir", default=None, help="Base directory for relative paths (default: brief directory)")
        p.set_defaults(action=name.replace("-", "_"))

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

    p_prof = sub.add_parser(
        "pipeline-profile", parents=[common], help="Run and profile published datasets."
    )
    p_prof.add_argument("blueprint", help="Path to *.blueprint.json")
    p_prof.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")
    p_prof.add_argument("--sample-rows", type=int, default=5, help="Sample rows per dataset (max 5)")
    p_prof.add_argument(
        "--scan-rows", type=int, default=100_000, help="Rows scanned per dataset (max 100000)"
    )
    p_prof.add_argument("--columns", type=int, default=200, help="Columns profiled per dataset (max 200)")
    p_prof.add_argument("--base-dir", default=None, help="Optional base directory for relative data/assets")
    p_prof.set_defaults(action="pipeline_profile")

    p_dry = sub.add_parser("dryrun", parents=[common], help="Validate pipeline SQL and schemas without scanning data.")
    p_dry.add_argument("blueprint", help="Path to *.blueprint.json")
    p_dry.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")
    p_dry.add_argument("--base-dir", default=None, help="Optional base directory for relative data/assets")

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
    p_bundle.add_argument("--base-dir", default=None, help="Optional source base directory for relative data/assets")

    p_save = sub.add_parser("save", parents=[common], help="Normalize and save a blueprint.")
    p_save.add_argument("blueprint", help="Path to *.blueprint.json")
    p_save.add_argument("--out", required=True, help="Destination *.blueprint.json")
    p_save.add_argument("--studio-projects", default=None, help="Optional Studio projects directory")

    p_wp = sub.add_parser(
        "workflow-prepare",
        aliases=["workflow_prepare"],
        parents=[common],
        help="Prepare a reproducible workflow directory.",
    )
    p_wp.add_argument("blueprint", help="Path to *.blueprint.json")
    p_wp.add_argument("--out", required=True, help="Workflow directory")
    p_wp.add_argument("--constitution", default=None, help="Optional constitution.md path")
    p_wp.add_argument("--base-dir", default=None, help="Optional source base directory for relative data/assets")

    p_wr = sub.add_parser(
        "workflow-run",
        aliases=["workflow_run"],
        parents=[common],
        help="Run a blueprint workflow and emit run_manifest.json.",
    )
    p_wr.add_argument("blueprint", help="Path to *.blueprint.json or workflow directory")
    p_wr.add_argument("--out", default=None, help="Output directory")
    p_wr.add_argument("--formats", default=None, help="Comma-separated formats")
    p_wr.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")
    p_wr.add_argument("--ai-answers", default=None, help="Optional path to ai_answers.json")
    p_wr.add_argument("--base-dir", default=None, help="Optional base directory for relative data/assets")

    p_ap = sub.add_parser(
        "ai-prompts",
        aliases=["ai_prompts"],
        parents=[common],
        help="Collect aiText.enabled prompts in document order.",
    )
    p_ap.add_argument("blueprint", help="Path to *.blueprint.json")

    p_aa = sub.add_parser(
        "ai-apply",
        aliases=["ai_apply"],
        parents=[common],
        help="Apply AI answers to existing aiText.enabled nodes.",
    )
    p_aa.add_argument("blueprint", help="Path to *.blueprint.json")
    p_aa.add_argument("--answers", required=True, help="Path to ai_answers.json")
    p_aa.add_argument("--out", default=None, help="Optional destination *.blueprint.json")

    p_wv = sub.add_parser(
        "workflow-verify",
        aliases=["workflow_verify"],
        parents=[common],
        help="Verify workflow_manifest.json and/or run_manifest.json.",
    )
    p_wv.add_argument("path", help="Workflow directory or manifest JSON path")

    p_imp = sub.add_parser(
        "import",
        parents=[common],
        help="Import a local document (.pptx/.docx/.xlsx/.csv/.html/.pdf) or Figma (.fig/.svg/.json) file.",
    )
    p_imp.add_argument("file", help="Path to source file")
    p_imp.add_argument("--out", default=None, help="Optional output directory or *.blueprint.json file path")
    p_imp.add_argument("--workspace", default="workspace", help="Workspace directory for references and saved sources")
    p_imp.add_argument(
        "--extract-theme",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Extract corporate theme from the source document (default: enabled)",
    )
    p_imp.add_argument("--theme", default=None, help="Optional theme.json override")
    p_imp.add_argument(
        "--reference",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Attach local source-reference images and fidelity diff under --workspace (default: disabled)",
    )
    p_imp.add_argument("--save-source", action="store_true", help="Save CSV/XLSX source under workspace/imports and wire Data Flow")
    p_imp.add_argument("--figma-json", action="store_true", help="Treat .json input explicitly as Figma REST/decoded JSON")
    p_imp.add_argument("--overwrite", action="store_true", help="Allow overwriting an existing output blueprint")

    p_fi = sub.add_parser(
        "figma-import",
        aliases=["figma_import"],
        parents=[common],
        help="Import a local .fig/.svg/.json Figma design.",
    )
    p_fi.add_argument("file", help="Path to .fig, .svg, or Figma-exported .json")
    p_fi.add_argument("--out", default=None, help="Optional output directory or *.blueprint.json file path")
    p_fi.add_argument("--workspace", default="workspace", help="Workspace directory for source references")
    p_fi.add_argument(
        "--reference",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Attach single-frame .fig/.svg source reference and fidelity diff (default: disabled)",
    )
    p_fi.add_argument("--theme", default=None, help="Optional theme.json override")
    p_fi.add_argument(
        "--extract-theme",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Derive theme from Figma colors/fonts (default: enabled)",
    )
    p_fi.add_argument("--overwrite", action="store_true", help="Allow overwriting an existing output blueprint")
    p_fi.add_argument("--token", default=None, help="Optional Figma token (ignored for local files; not stored)")

    p_fu = sub.add_parser(
        "figma-url",
        aliases=["figma_url"],
        parents=[common],
        help="Import a Figma file by URL/key (token from FIGMA_TOKEN env var or --token-stdin).",
    )
    p_fu.add_argument("url", help="Figma file URL or key")
    p_fu.add_argument("--token-env", default="FIGMA_TOKEN", help="Environment variable holding Figma token (default: FIGMA_TOKEN)")
    p_fu.add_argument("--token-stdin", action="store_true", help="Read Figma token from stdin")
    p_fu.add_argument("--token", default=None, help="Deprecated literal token fallback (prefer FIGMA_TOKEN env or --token-stdin)")
    p_fu.add_argument("--out", default=None, help="Optional output directory or *.blueprint.json file path")
    p_fu.add_argument("--workspace", default="workspace", help="Workspace directory for per-frame source references")
    p_fu.add_argument(
        "--reference",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Attach per-frame Figma source renders and fidelity diff under --workspace (default: disabled)",
    )
    p_fu.add_argument("--theme", default=None, help="Optional theme.json override")
    p_fu.add_argument(
        "--extract-theme",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Derive theme from Figma colors/fonts (default: enabled)",
    )
    p_fu.add_argument("--overwrite", action="store_true", help="Allow overwriting an existing output blueprint")

    p_mv = sub.add_parser("metrics-validate", aliases=["metrics_validate"], parents=[common], help="Validate metric definitions.")
    p_mv.add_argument("blueprint", help="Path to *.blueprint.json")
    p_mv.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")

    p_mc = sub.add_parser("metrics-compute", aliases=["metrics_compute"], parents=[common], help="Compute certified metrics.")
    p_mc.add_argument("blueprint", help="Path to *.blueprint.json")
    p_mc.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")

    p_qa = sub.add_parser("qa", parents=[common], help="Run document QA.")
    p_qa.add_argument("blueprint", help="Path to *.blueprint.json")
    p_qa.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")
    p_qa.add_argument("--out", default=None, help="Optional output directory to check")

    p_snap = sub.add_parser("snapshot", parents=[common], help="Save a versioned blueprint snapshot.")
    p_snap.add_argument("blueprint", help="Path to *.blueprint.json")
    p_snap.add_argument("--workspace", required=True, help="Workspace directory")
    p_snap.add_argument("--message", default="", help="Version message")
    p_snap.add_argument("--author", default="", help="Version author")

    p_vers = sub.add_parser("versions", parents=[common], help="List blueprint version history.")
    p_vers.add_argument("slug", help="Blueprint slug")
    p_vers.add_argument("--workspace", required=True, help="Workspace directory")

    p_rev = sub.add_parser("review-status", aliases=["review_status"], parents=[common], help="Set review status.")
    p_rev.add_argument("blueprint", help="Path to *.blueprint.json")
    p_rev.add_argument("status", choices=["draft", "in_review", "approved"], help="Review status")
    p_rev.add_argument("--reviewer", default="", help="Reviewer name")
    p_rev.add_argument("--note", default="", help="Review note")

    p_sc = sub.add_parser("scenario-capture", aliases=["scenario_capture"], parents=[common], help="Capture a scenario.")
    p_sc.add_argument("blueprint", help="Path to *.blueprint.json")
    p_sc.add_argument("--workspace", required=True, help="Workspace directory")
    p_sc.add_argument("--name", required=True, help="Scenario name")
    p_sc.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")

    p_scmp = sub.add_parser("scenario-compare", aliases=["scenario_compare"], parents=[common], help="Compare scenarios.")
    p_scmp.add_argument("slug", help="Blueprint slug")
    p_scmp.add_argument("left", help="Left scenario id")
    p_scmp.add_argument("right", help="Right scenario id")
    p_scmp.add_argument("--workspace", required=True, help="Workspace directory")

    p_ts = sub.add_parser("template-save", aliases=["template_save"], parents=[common], help="Save a frame template.")
    p_ts.add_argument("frame", help="Path to frame JSON")
    p_ts.add_argument("--workspace", required=True, help="Workspace directory")
    p_ts.add_argument("--name", required=True, help="Template name")
    p_ts.add_argument("--description", default="", help="Template description")

    p_tl = sub.add_parser("template-list", aliases=["template_list"], parents=[common], help="List frame templates.")
    p_tl.add_argument("--workspace", required=True, help="Workspace directory")

    p_tload = sub.add_parser("template-load", aliases=["template_load"], parents=[common], help="Load a frame template.")
    p_tload.add_argument("template_id", help="Template id")
    p_tload.add_argument("--workspace", required=True, help="Workspace directory")

    p_blocks = sub.add_parser("blocks", parents=[common], help="List saved pipeline blocks.")
    p_blocks.add_argument("--workspace", required=True, help="Workspace directory")

    p_bsave = sub.add_parser("block-save", aliases=["block_save"], parents=[common], help="Save selected pipeline nodes as a block.")
    p_bsave.add_argument("blueprint", help="Path to *.blueprint.json")
    p_bsave.add_argument("--nodes", required=True, help="Comma-separated pipeline node ids")
    p_bsave.add_argument("--slug", required=True, help="Block slug")
    p_bsave.add_argument("--workspace", required=True, help="Workspace directory")
    p_bsave.add_argument("--name", default=None, help="Display name")
    p_bsave.add_argument("--description", default="", help="Block description")
    p_bsave.add_argument("--base-dir", default=None, help="Base directory for relative data paths")

    p_bins = sub.add_parser("block-insert", aliases=["block_insert"], parents=[common], help="Insert a saved block into a blueprint.")
    p_bins.add_argument("blueprint", help="Path to *.blueprint.json")
    p_bins.add_argument("slug", help="Block slug")
    p_bins.add_argument("--workspace", required=True, help="Workspace directory")
    p_bins.add_argument("--after", default=None, help="Existing node id to wire the block's input from")
    p_bins.add_argument("--base-dir", default=None, help="Base directory for relative data paths")
    p_bins.add_argument("--out", default=None, help="Write the updated blueprint here")

    p_inf = sub.add_parser("infer-dataflow", aliases=["infer_dataflow"], parents=[common], help="Infer Data Flow items and bindings from slide charts, tables, KPIs, and numbers.")
    p_inf.add_argument("blueprint", help="Path to *.blueprint.json")
    p_inf.add_argument("--out", default=None, help="Write the updated blueprint here")
    p_inf.add_argument("--base-dir", default=None, help="Base directory containing data/ files")
    p_inf.add_argument("--overwrite", action="store_true", help="Replace existing bind links")
    p_inf.add_argument("--no-metrics", action="store_true", help="Skip adding certified metrics for slide text numbers")
    p_inf.set_defaults(action="infer_dataflow")

    p_afp = sub.add_parser("airflow-profiles", aliases=["airflow_profiles"], parents=[common], help="List configured Airflow profiles (secrets masked).")
    p_afp.add_argument("--workspace", default="workspace", help="Workspace directory")
    p_afp.set_defaults(action="airflow_profiles")

    p_afv = sub.add_parser("airflow-validate", aliases=["airflow_validate"], parents=[common], help="Generate and AST-validate the Airflow DAG for a blueprint.")
    p_afv.add_argument("blueprint", help="Path to *.blueprint.json")
    p_afv.add_argument("--workspace", default="workspace", help="Workspace directory")
    p_afv.add_argument("--profile", default=None, help="Airflow profile ID")
    p_afv.set_defaults(action="airflow_validate")

    p_afb = sub.add_parser("airflow-bundle", aliases=["airflow_bundle"], parents=[common], help="Build a portable Airflow bundle ZIP for a blueprint.")
    p_afb.add_argument("blueprint", help="Path to *.blueprint.json")
    p_afb.add_argument("--workspace", default="workspace", help="Workspace directory")
    p_afb.add_argument("--profile", default=None, help="Airflow profile ID")
    p_afb.set_defaults(action="airflow_bundle")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    action = str(args.action)
    try:
        if action in {"describe", "manifest"}:
            result = run(
                action,
                workspace_dir=getattr(args, "workspace", None),
            )
        elif action in {"brief-validate", "brief_validate"}:
            result = run(
                "brief_validate",
                brief=args.brief,
                workspace_dir=args.workspace,
                base_dir=args.base_dir,
            )
        elif action in {"brief-plan", "brief_plan"}:
            result = run(
                "brief_plan",
                brief=args.brief,
                workspace_dir=args.workspace,
                base_dir=args.base_dir,
            )
        elif action in {"inspect", "validate", "tasks", "checklist"}:
            result = run(
                action,
                blueprint=args.blueprint,
                constitution=args.constitution,
                workspace_dir=getattr(args, "workspace", None),
            )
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
        elif action in {"pipeline-profile", "pipeline_profile"}:
            result = run(
                "pipeline_profile",
                blueprint=args.blueprint,
                params=_params_from_items(args.param),
                base_dir=args.base_dir,
                sample_rows=args.sample_rows,
                scan_rows=args.scan_rows,
                max_columns=args.columns,
                workspace_dir=getattr(args, "workspace", None),
            )
        elif action == "dryrun":
            result = run(
                action,
                blueprint=args.blueprint,
                params=_params_from_items(args.param),
                base_dir=args.base_dir,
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
                base_dir=args.base_dir,
            )
        elif action == "save":
            result = run(action, blueprint=args.blueprint, out=args.out, studio_projects=args.studio_projects)
        elif action in {"workflow-prepare", "workflow_prepare"}:
            result = run(
                "workflow_prepare",
                blueprint=args.blueprint,
                out=args.out,
                constitution=args.constitution,
                base_dir=args.base_dir,
            )
        elif action in {"workflow-run", "workflow_run"}:
            result = run(
                "workflow_run",
                blueprint=args.blueprint,
                out=args.out,
                formats=[f.strip() for f in args.formats.split(",") if f.strip()] if args.formats else None,
                params=_params_from_items(args.param),
                ai_answers=args.ai_answers,
                base_dir=args.base_dir,
            )
        elif action in {"ai-prompts", "ai_prompts"}:
            result = run("ai_prompts", blueprint=args.blueprint)
        elif action in {"ai-apply", "ai_apply"}:
            result = run("ai_apply", blueprint=args.blueprint, answers=args.answers, out=args.out)
        elif action in {"workflow-verify", "workflow_verify"}:
            result = run("workflow_verify", path=args.path)
        elif action == "import":
            result = run(
                "import",
                file=args.file,
                out=args.out,
                workspace_dir=args.workspace,
                extract_theme=args.extract_theme,
                theme=args.theme,
                include_reference=args.reference,
                save_source=args.save_source,
                figma_json=args.figma_json,
                overwrite=args.overwrite,
            )
        elif action in {"figma-import", "figma_import"}:
            result = run(
                "figma_import",
                file=args.file,
                token=args.token,
                out=args.out,
                workspace_dir=args.workspace,
                include_reference=args.reference,
                theme=args.theme,
                extract_theme=args.extract_theme,
                overwrite=args.overwrite,
            )
        elif action in {"figma-url", "figma_url"}:
            result = run(
                "figma_url",
                url=args.url,
                token=args.token,
                token_env=args.token_env,
                token_stdin=args.token_stdin,
                out=args.out,
                workspace_dir=args.workspace,
                include_reference=args.reference,
                theme=args.theme,
                extract_theme=args.extract_theme,
                overwrite=args.overwrite,
            )
        elif action in {"metrics-validate", "metrics_validate"}:
            result = run("metrics_validate", blueprint=args.blueprint, params=_params_from_items(args.param))
        elif action in {"metrics-compute", "metrics_compute"}:
            result = run("metrics_compute", blueprint=args.blueprint, params=_params_from_items(args.param))
        elif action == "qa":
            result = run("qa", blueprint=args.blueprint, params=_params_from_items(args.param), out=args.out)
        elif action == "snapshot":
            result = run(
                "snapshot",
                blueprint=args.blueprint,
                workspace_dir=args.workspace,
                message=args.message,
                author=args.author,
            )
        elif action == "versions":
            result = run("versions", workspace_dir=args.workspace, slug=args.slug)
        elif action in {"review-status", "review_status"}:
            result = run(
                "review_status",
                blueprint=args.blueprint,
                status=args.status,
                reviewer=args.reviewer,
                note=args.note,
            )
        elif action in {"scenario-capture", "scenario_capture"}:
            result = run(
                "scenario_capture",
                blueprint=args.blueprint,
                workspace_dir=args.workspace,
                name=args.name,
                params=_params_from_items(args.param),
            )
        elif action in {"scenario-compare", "scenario_compare"}:
            result = run(
                "scenario_compare",
                workspace_dir=args.workspace,
                slug=args.slug,
                left=args.left,
                right=args.right,
            )
        elif action in {"template-save", "template_save"}:
            result = run(
                "template_save",
                workspace_dir=args.workspace,
                name=args.name,
                frame=json.loads(Path(args.frame).read_text(encoding="utf-8")),
                description=args.description,
            )
        elif action in {"template-list", "template_list"}:
            result = run("template_list", workspace_dir=args.workspace)
        elif action in {"template-load", "template_load"}:
            result = run("template_load", workspace_dir=args.workspace, template_id=args.template_id)
        elif action == "blocks":
            result = run("blocks", workspace_dir=args.workspace)
        elif action in {"block-save", "block_save"}:
            result = run(
                "block_save",
                blueprint=args.blueprint,
                node_ids=[n.strip() for n in str(args.nodes).split(",") if n.strip()],
                slug=args.slug,
                workspace_dir=args.workspace,
                name=args.name,
                description=args.description,
                base_dir=args.base_dir,
            )
        elif action in {"block-insert", "block_insert"}:
            result = run(
                "block_insert",
                blueprint=args.blueprint,
                slug=args.slug,
                workspace_dir=args.workspace,
                after=args.after,
                base_dir=args.base_dir,
            )
            if result.get("ok") and args.out and result.get("blueprint"):
                Path(args.out).write_text(
                    json.dumps(result.pop("blueprint"), indent=2) + "\n", encoding="utf-8"
                )
        elif action in {"infer-dataflow", "infer_dataflow"}:
            result = run(
                "infer_dataflow",
                blueprint=args.blueprint,
                out=args.out,
                base_dir=args.base_dir,
                overwrite=bool(args.overwrite),
                link_metrics=not bool(args.no_metrics),
            )
            if result.get("ok") and not args.out and result.get("blueprint"):
                result.pop("blueprint", None)
            elif result.get("ok") and args.out:
                result.pop("blueprint", None)
        elif action in {"airflow-profiles", "airflow_profiles"}:
            result = run("airflow_profiles", workspace_dir=args.workspace)
        elif action in {"airflow-validate", "airflow_validate"}:
            result = run("airflow_validate", blueprint=args.blueprint, workspace_dir=args.workspace, profile_id=args.profile)
        elif action in {"airflow-bundle", "airflow_bundle"}:
            result = run("airflow_bundle", blueprint=args.blueprint, workspace_dir=args.workspace, profile_id=args.profile)
        else:  # pragma: no cover - argparse enforces choices
            raise ValueError(f"Unknown action {action!r}")
    except Exception as exc:
        result = _error(action, exc)

    print(json.dumps(result, indent=2 if args.pretty else None, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

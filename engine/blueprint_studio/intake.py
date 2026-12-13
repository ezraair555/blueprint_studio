"""Intake briefs: optional Markdown + YAML frontmatter for Blueprint Studio.

An intake brief is a human-authored ``*.intake.md`` file that names the source
document, theme inputs, data sources, pipeline parameters, and requested
outputs for one report. It is *not* a new build engine: it is a checked
specification that resolves to the existing agent actions, so a person or an
assistant can run the same stages the Studio runs.

The module is deliberately side-effect free. ``validate_intake`` reads the
brief and the files it references; ``plan_intake`` additionally returns an
ordered ``argv`` plan for ``python -m blueprint_studio.agent``. Nothing is
imported, built, or written.

CLI:
    python -m blueprint_studio.agent brief-validate report.intake.md --pretty
    python -m blueprint_studio.agent brief-plan report.intake.md --pretty
"""

from __future__ import annotations

import re
import shlex
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from .model import ALL_FORMATS, slugify

INTAKE_SCHEMA_ID = "blueprint-studio/intake/1"
SOURCE_KINDS = frozenset({"auto", "office", "pdf", "html", "figma_file", "figma_url"})
THEME_MODES = frozenset({"extract", "existing", "none"})
KNOWN_KEYS = frozenset(
    {
        "schema",
        "project_slug",
        "blueprint",
        "source_import",
        "theme",
        "pipeline",
        "outputs",
        "workflow",
        "workspace",
        "notes",
    }
)

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")
_HTTP_PREFIXES = ("http://", "https://")


def _jsonable(value: Any) -> Any:
    """Convert YAML scalars into JSON-safe values (dates, paths, mappings)."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a brief into ``(frontmatter, body)`` and validate the delimiters."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(
            "intake brief must start with a YAML frontmatter block delimited by '---'"
        )
    closing = None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() in {"---", "..."}:
            closing = index
            break
    if closing is None:
        raise ValueError("frontmatter is missing its closing '---'")
    raw = "\n".join(lines[1:closing])
    body = "\n".join(lines[closing + 1 :]).lstrip("\n")
    loaded = yaml.safe_load(raw) if raw.strip() else {}
    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise TypeError("frontmatter must be a YAML mapping (key: value), not a list or scalar")
    return _jsonable(loaded), body


def load_intake(path: str | Path) -> dict[str, Any]:
    """Read an intake brief from disk. Raises on unreadable or malformed input."""
    brief_path = Path(path).expanduser().resolve()
    if not brief_path.exists():
        raise FileNotFoundError(f"intake brief not found: {brief_path}")
    if brief_path.is_dir():
        raise IsADirectoryError(f"intake brief is a directory: {brief_path}")
    text = brief_path.read_text(encoding="utf-8")
    frontmatter, body = split_frontmatter(text)
    return {"path": brief_path, "frontmatter": frontmatter, "body": body}


def _as_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _resolve(base: Path, value: Any) -> Path:
    raw = Path(str(value)).expanduser()
    return (raw if raw.is_absolute() else base / raw).resolve()


def _check(
    checks: list[dict[str, Any]],
    check_id: str,
    status: str,
    message: str,
    **extra: Any,
) -> None:
    item: dict[str, Any] = {"id": check_id, "status": status, "message": message}
    item.update(extra)
    checks.append(item)


def _walk_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        found: list[str] = []
        for item in value.values():
            found.extend(_walk_strings(item))
        return found
    if isinstance(value, (list, tuple)):
        found = []
        for item in value:
            found.extend(_walk_strings(item))
        return found
    return []


def _collect_placeholders(frontmatter: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for text in _walk_strings(frontmatter):
        names.update(_PLACEHOLDER_RE.findall(text))
    return names


def _step_status(requires: list[Path]) -> tuple[str, list[str]]:
    missing = [str(path) for path in requires if not path.exists()]
    return ("ready" if not missing else "waiting"), missing


def _agent_argv(*parts: str) -> list[str]:
    return ["-m", "blueprint_studio.agent", *parts]


def _step(
    step_id: str,
    action: str,
    argv: list[str],
    *,
    requires: list[Path] | None = None,
    produces: list[Path] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    status, missing = _step_status(list(requires or []))
    entry: dict[str, Any] = {
        "id": step_id,
        "action": action,
        "argv": argv,
        "command": "PYTHONPATH=engine python " + shlex.join(argv),
        "env": {"PYTHONPATH": "engine"},
        "status": status,
        "requires": [str(p) for p in (requires or [])],
        "produces": [str(p) for p in (produces or [])],
    }
    if missing:
        entry["waitingOn"] = missing
    if note:
        entry["note"] = note
    return entry


def validate_intake(
    path: str | Path,
    *,
    workspace_dir: str | Path | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate an intake brief against the files and actions it names."""
    action = "brief_validate"
    try:
        loaded = load_intake(path)
    except Exception as exc:  # noqa: BLE001 - contract: one JSON envelope, never a traceback
        return {
            "ok": False,
            "action": action,
            "error": {"type": exc.__class__.__name__, "message": str(exc)},
            "errors": [str(exc)],
            "warnings": [],
            "checks": [],
        }

    brief_path: Path = loaded["path"]
    frontmatter: dict[str, Any] = loaded["frontmatter"]
    body: str = loaded["body"]
    base = Path(base_dir).expanduser().resolve() if base_dir is not None else brief_path.parent

    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    def record(status: str, check_id: str, message: str, **extra: Any) -> None:
        _check(checks, check_id, status, message, **extra)
        if status == "error":
            errors.append(message)
        elif status == "warning":
            warnings.append(message)

    # Schema and unknown keys
    schema = frontmatter.get("schema")
    if schema is None:
        record("warning", "schema", f"no schema key; expected {INTAKE_SCHEMA_ID}")
    elif str(schema) != INTAKE_SCHEMA_ID:
        record("error", "schema", f"unsupported schema {schema!r}; expected {INTAKE_SCHEMA_ID}")
    else:
        record("ok", "schema", INTAKE_SCHEMA_ID)

    unknown = sorted(set(frontmatter) - KNOWN_KEYS)
    if unknown:
        record("warning", "keys", "unknown frontmatter keys: " + ", ".join(unknown), keys=unknown)

    # Project slug
    raw_slug = frontmatter.get("project_slug")
    if not raw_slug:
        record("error", "project_slug", "project_slug is required")
        project_slug = ""
    else:
        project_slug = str(raw_slug)
        cleaned = slugify(project_slug, default="")
        if not cleaned:
            record("error", "project_slug", f"project_slug {project_slug!r} does not produce a usable slug")
        elif cleaned != project_slug:
            record(
                "warning",
                "project_slug",
                f"project_slug will be normalized to {cleaned!r}",
                normalized=cleaned,
            )
        else:
            record("ok", "project_slug", project_slug)

    # Workspace root
    workspace_value = workspace_dir if workspace_dir is not None else frontmatter.get("workspace")
    workspace = (
        Path(str(workspace_value)).expanduser().resolve()
        if workspace_value not in (None, "")
        else (base / "workspace").resolve()
    )

    # Source design: an existing blueprint or one imported document
    blueprint_value = frontmatter.get("blueprint")
    source = frontmatter.get("source_import") or {}
    if source and not isinstance(source, dict):
        record("error", "source_import", "source_import must be a mapping")
        source = {}

    blueprint_path: Path | None = None
    blueprint_predicted = False
    if blueprint_value:
        blueprint_path = _resolve(base, blueprint_value)
        if blueprint_path.exists():
            record("ok", "blueprint", f"existing blueprint: {blueprint_path}")
        else:
            record("error", "blueprint", f"blueprint not found: {blueprint_path}")

    source_path: Path | None = None
    source_url: str | None = None
    source_kind = str(source.get("kind") or "auto").lower()
    if source:
        if source_kind not in SOURCE_KINDS:
            record("error", "source_import.kind", f"unsupported kind {source_kind!r}")
        raw_source = source.get("path") or source.get("url")
        if not raw_source:
            record("error", "source_import", "source_import requires path (or url for figma_url)")
        elif source_kind == "figma_url" or str(raw_source).startswith(_HTTP_PREFIXES):
            source_url = str(raw_source)
            record("ok", "source_import", f"remote source: {raw_source}")
        else:
            source_path = _resolve(base, raw_source)
            if source_path.exists():
                record("ok", "source_import", f"source: {source_path}")
            else:
                record("error", "source_import", f"source not found: {source_path}")
    if blueprint_path is None and source_path is None and not source:
        record("error", "inputs", "provide blueprint (existing design) or source_import (document to import)")
    if blueprint_path is not None and source:
        record("warning", "inputs", "blueprint is set; source_import is ignored")

    # Theme
    theme = frontmatter.get("theme") or {}
    if theme and not isinstance(theme, dict):
        record("error", "theme", "theme must be a mapping")
        theme = {}
    theme_mode = str(theme.get("mode") or ("extract" if theme.get("sources") else "none")).lower()
    theme_sources: list[Path] = []
    theme_path: Path | None = None
    theme_out: Path | None = None
    if theme and theme_mode not in THEME_MODES:
        record("error", "theme.mode", f"unsupported mode {theme_mode!r}")
    elif theme_mode == "existing":
        raw_theme = theme.get("path")
        if not raw_theme:
            record("error", "theme.path", "theme.mode=existing requires theme.path")
        else:
            theme_path = _resolve(base, raw_theme)
            if theme_path.exists():
                record("ok", "theme.path", str(theme_path))
            else:
                record("error", "theme.path", f"theme not found: {theme_path}")
    elif theme_mode == "extract":
        for item in _as_list(theme.get("sources")):
            candidate = _resolve(base, item)
            theme_sources.append(candidate)
            if candidate.exists():
                record("ok", "theme.sources", str(candidate))
            else:
                record("error", "theme.sources", f"theme source not found: {candidate}")
        if not theme_sources:
            record("error", "theme.sources", "theme.mode=extract requires at least one source")
        theme_name = str(theme.get("name") or project_slug or "theme")
        theme_out = (
            _resolve(base, theme["out_dir"])
            if theme.get("out_dir")
            else (workspace / "themes" / slugify(theme_name, default="theme")).resolve()
        )
        if not theme.get("out_dir"):
            record("warning", "theme.out_dir", f"theme.out_dir defaults to {theme_out}")

    # Pipeline sources, params, and saved blocks
    pipeline = frontmatter.get("pipeline") or {}
    if pipeline and not isinstance(pipeline, dict):
        record("error", "pipeline", "pipeline must be a mapping")
        pipeline = {}
    params = pipeline.get("params") or {}
    if params and not isinstance(params, dict):
        record("error", "pipeline.params", "pipeline.params must be a mapping")
        params = {}
    elif any(isinstance(v, (dict, list, tuple)) for v in params.values()):
        record("warning", "pipeline.params", "pipeline.params values should be scalars")

    pipeline_sources: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    raw_sources = pipeline.get("sources") or []
    if raw_sources and not isinstance(raw_sources, list):
        record("error", "pipeline.sources", "pipeline.sources must be a list")
        raw_sources = []
    for index, item in enumerate(raw_sources, start=1):
        if not isinstance(item, dict):
            record("error", "pipeline.sources", f"source #{index} must be a mapping")
            continue
        source_id = str(item.get("id") or "").strip()
        if not source_id:
            record("error", "pipeline.sources", f"source #{index} is missing id")
            continue
        if source_id in seen_ids:
            record("error", "pipeline.sources", f"duplicate source id {source_id!r}")
            continue
        seen_ids.add(source_id)
        raw_path = item.get("path")
        if not raw_path:
            record("error", "pipeline.sources", f"source {source_id!r} is missing path")
            continue
        resolved = _resolve(base, raw_path)
        pipeline_sources.append({"id": source_id, "path": str(resolved), "exists": resolved.exists()})
        if resolved.exists():
            record("ok", "pipeline.sources", f"{source_id}: {resolved}")
        else:
            record("error", "pipeline.sources", f"source {source_id!r} not found: {resolved}")

    saved_blocks: list[dict[str, Any]] = []
    for slug_value in _as_list(pipeline.get("saved_blocks")):
        slug = slugify(str(slug_value), default="")
        if not slug:
            record("error", "pipeline.saved_blocks", f"invalid saved block name {slug_value!r}")
            continue
        block_path = (workspace / "blocks" / slug / "block.json").resolve()
        found = block_path.exists()
        saved_blocks.append({"slug": slug, "path": str(block_path), "found": found})
        if found:
            record("ok", "pipeline.saved_blocks", f"{slug}: {block_path}")
        else:
            record(
                "error",
                "pipeline.saved_blocks",
                f"saved block {slug!r} not found at {block_path}",
            )

    # Outputs
    outputs = frontmatter.get("outputs") or {}
    if outputs and not isinstance(outputs, dict):
        record("error", "outputs", "outputs must be a mapping")
        outputs = {}
    out_dir = (
        _resolve(base, outputs["out_dir"])
        if outputs.get("out_dir")
        else (base / "dist" / (slugify(project_slug, default="report") or "report")).resolve()
    )
    if not outputs.get("out_dir"):
        record("warning", "outputs.out_dir", f"outputs.out_dir defaults to {out_dir}")
    formats: list[str] = []
    for raw_format in _as_list(outputs.get("formats")):
        fmt = str(raw_format).strip().lower()
        if not fmt:
            continue
        if fmt not in ALL_FORMATS:
            record("error", "outputs.formats", f"unsupported format {fmt!r}; expected one of {', '.join(ALL_FORMATS)}")
            continue
        if fmt not in formats:
            formats.append(fmt)
    if not formats:
        record("warning", "outputs.formats", "no output formats listed; the blueprint defaults apply")

    pptx_template: Path | None = None
    if outputs.get("pptx_template"):
        pptx_template = _resolve(base, outputs["pptx_template"])
        if pptx_template.exists():
            record("ok", "outputs.pptx_template", str(pptx_template))
        else:
            record("error", "outputs.pptx_template", f"template not found: {pptx_template}")

    # Workflow directory and constitution
    workflow = frontmatter.get("workflow") or {}
    if workflow and not isinstance(workflow, dict):
        record("error", "workflow", "workflow must be a mapping")
        workflow = {}
    workflow_dir = (
        _resolve(base, workflow["out_dir"])
        if workflow.get("out_dir")
        else (base / "workflow" / (slugify(project_slug, default="report") or "report")).resolve()
    )
    constitution: Path | None = None
    if workflow.get("constitution"):
        constitution = _resolve(base, workflow["constitution"])
        if constitution.exists():
            record("ok", "workflow.constitution", str(constitution))
        else:
            record("error", "workflow.constitution", f"constitution not found: {constitution}")

    # Placeholders must resolve from pipeline.params
    missing_params = sorted(_collect_placeholders(frontmatter) - set(params))
    if missing_params:
        record(
            "warning",
            "pipeline.params",
            "placeholders without a declared param: " + ", ".join(missing_params),
            missing=missing_params,
        )

    # Body
    headings = [line.strip("# ").strip() for line in body.splitlines() if line.strip().startswith("#")]
    if len(body.strip()) < 40:
        record("warning", "body", "brief body is short; add scope, bindings, and acceptance notes")
    else:
        record("ok", "body", f"{len(body.strip())} characters, {len(headings)} headings")

    # Predicted blueprint path when the first stage is an import
    if blueprint_path is None and source_path is not None:
        import_out = (
            _resolve(base, source["out_dir"])
            if source.get("out_dir")
            else (base / "work" / "import" / (slugify(project_slug, default="import") or "import")).resolve()
        )
        blueprint_path = (import_out / f"{slugify(source_path.stem, default='import')}.blueprint.json").resolve()
        blueprint_predicted = True
    elif blueprint_path is None and source and str(source.get("path") or source.get("url") or "").startswith(_HTTP_PREFIXES):
        import_out = (base / "work" / "import" / (slugify(project_slug, default="import") or "import")).resolve()
        blueprint_path = (import_out / f"{slugify(project_slug, default='import')}.blueprint.json").resolve()
        blueprint_predicted = True

    resolved = {
        "brief": str(brief_path),
        "base_dir": str(base),
        "workspace": str(workspace),
        "project_slug": project_slug,
        "blueprint": str(blueprint_path) if blueprint_path is not None else None,
        "blueprintPredicted": blueprint_predicted,
        "source": {
            "kind": source_kind,
            "path": str(source_path) if source_path is not None else None,
            "url": source_url,
            "reference": bool(source.get("reference", False)),
        }
        if source
        else None,
        "theme": {
            "mode": theme_mode,
            "path": str(theme_path) if theme_path is not None else None,
            "sources": [str(p) for p in theme_sources],
            "outDir": str(theme_out) if theme_out is not None else None,
        }
        if theme
        else None,
        "pipeline": {"params": params, "sources": pipeline_sources, "savedBlocks": saved_blocks},
        "outputs": {
            "outDir": str(out_dir),
            "formats": formats,
            "pptxTemplate": str(pptx_template) if pptx_template is not None else None,
            "strictChecklist": outputs.get("strict_checklist", True) is not False,
        },
        "workflow": {
            "outDir": str(workflow_dir),
            "constitution": str(constitution) if constitution is not None else None,
        },
    }

    return {
        "ok": not errors,
        "action": action,
        "schema": INTAKE_SCHEMA_ID,
        "frontmatter": frontmatter,
        "body": {"characters": len(body.strip()), "headings": headings},
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "resolved": resolved,
    }


def plan_intake(
    path: str | Path,
    *,
    workspace_dir: str | Path | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate a brief and return the ordered agent command plan."""
    result = validate_intake(path, workspace_dir=workspace_dir, base_dir=base_dir)
    result["action"] = "brief_plan"
    if not result.get("resolved"):
        result["plan"] = {"steps": []}
        return result

    resolved = result["resolved"]
    bp = Path(resolved["blueprint"]) if resolved.get("blueprint") else None
    steps: list[dict[str, Any]] = []
    explicit_blueprint = bool((result.get("frontmatter") or {}).get("blueprint"))

    source = resolved.get("source") or {}
    if explicit_blueprint:
        source = {}
    if source.get("kind") == "figma_url" and bp is not None:
        url = source.get("url") or source.get("path")
        if not url:
            url = (result.get("frontmatter", {}).get("source_import") or {}).get("url")
        steps.append(
            _step(
                "figma_url",
                "figma_url",
                _agent_argv(
                    "figma-url",
                    str(url),
                    "--out",
                    str(bp.parent),
                    "--workspace",
                    resolved["workspace"],
                    "--token-env",
                    "FIGMA_TOKEN",
                ),
                produces=[bp],
                note="Reads FIGMA_TOKEN from the environment or --token-stdin; the token is never stored.",
            )
        )
    elif source.get("path") and bp is not None:
        import_out = bp.parent
        if source.get("kind") == "figma_file":
            argv = _agent_argv("figma-import", str(source["path"]), "--out", str(import_out), "--workspace", resolved["workspace"])
        else:
            argv = _agent_argv("import", str(source["path"]), "--out", str(import_out), "--workspace", resolved["workspace"])
            if source.get("reference"):
                argv.append("--reference")
        steps.append(
            _step(
                "import",
                "import",
                argv,
                requires=[Path(str(source["path"]))],
                produces=[bp],
                note="Import writes the blueprint; later steps read the path returned here.",
            )
        )

    theme = resolved.get("theme") or {}
    if theme.get("mode") == "extract" and theme.get("sources"):
        theme_out = Path(theme["outDir"])
        theme_name = None
        front_theme = (result.get("frontmatter") or {}).get("theme") or {}
        if isinstance(front_theme, dict):
            theme_name = front_theme.get("name")
        steps.append(
            _step(
                "theme_extract",
                "theme_extract",
                _agent_argv(
                    "theme-extract",
                    *[str(p) for p in theme["sources"]],
                    "--name",
                    str(theme_name or resolved["project_slug"] or "theme"),
                    "--out",
                    str(theme_out),
                ),
                requires=[Path(str(p)) for p in theme["sources"]],
                produces=[theme_out / "theme.json", theme_out / "THEME.md"],
                note="Writes theme.json/THEME.md for handoff; import already embeds its extracted theme.",
            )
        )

    if bp is not None:
        checks_requires = [bp]
        steps.append(_step("validate", "validate", _agent_argv("validate", str(bp)), requires=checks_requires))
        if resolved["outputs"].get("strictChecklist", True):
            steps.append(_step("checklist", "checklist", _agent_argv("checklist", str(bp)), requires=checks_requires))

        prepare_argv = _agent_argv("workflow-prepare", str(bp), "--out", resolved["workflow"]["outDir"])
        prepare_argv.extend(["--base-dir", resolved["base_dir"]])
        if resolved["workflow"].get("constitution"):
            prepare_argv.extend(["--constitution", str(resolved["workflow"]["constitution"])])
        steps.append(
            _step(
                "workflow_prepare",
                "workflow_prepare",
                prepare_argv,
                requires=checks_requires,
                produces=[Path(resolved["workflow"]["outDir"]) / "workflow_manifest.json"],
            )
        )

        workflow_dir = Path(resolved["workflow"]["outDir"])
        run_argv = _agent_argv("workflow-run", str(workflow_dir), "--out", resolved["outputs"]["outDir"])
        if resolved["outputs"].get("formats"):
            run_argv.extend(["--formats", ",".join(resolved["outputs"]["formats"])])
        for key, value in (resolved["pipeline"].get("params") or {}).items():
            if isinstance(value, (str, int, float, bool)):
                run_argv.extend(["--param", f"{key}={value}"])
        steps.append(
            _step(
                "workflow_run",
                "workflow_run",
                run_argv,
                requires=[workflow_dir / "workflow.json"],
                produces=[Path(resolved["outputs"]["outDir"])],
            )
        )
        steps.append(
            _step(
                "workflow_verify",
                "workflow_verify",
                _agent_argv("workflow-verify", str(workflow_dir)),
                requires=[workflow_dir / "workflow_manifest.json"],
            )
        )

    result["plan"] = {
        "blueprint": str(bp) if bp is not None else None,
        "blueprintPredicted": bool(resolved.get("blueprintPredicted")),
        "steps": steps,
    }
    return result

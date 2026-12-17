"""Reproducible local document workflow engine for Blueprint Studio.

Provides plain-dictionary functions for:
- collecting AI text prompts from a blueprint in document order,
- applying AI answers safely without mutating layout or inventing text,
- preparing self-contained workflow directories with manifests and runbooks,
- running workflows end-to-end (AI answers -> pipeline -> binding -> render -> manifest),
- verifying workflow and run manifests against on-disk SHA-256 digests.

CLI:
    python -m blueprint_studio.workflow prepare <blueprint> --out <dir>
    python -m blueprint_studio.workflow run <source> [--out <dir>] [--ai-answers <path>]
    python -m blueprint_studio.workflow prompts <blueprint>
    python -m blueprint_studio.workflow apply <blueprint> --answers <path> [--out <path>]
    python -m blueprint_studio.workflow verify <dir>
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import urllib.parse
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__
from . import data_rules as data_rules_engine
from .bind import apply_bindings
from .bundle import REQUIREMENTS_TXT, _iter_package_files, generate_artifacts
from .governance import load_constitution
from .intents import visual_intent_status
from .metrics import compute_metrics, metric_prompt_context, normalize_metrics, validate_metrics
from .model import (
    ALL_FORMATS,
    capabilities,
    load_blueprint,
    normalize_blueprint,
    normalize_hex,
    save_json,
    slugify,
)
from .pipeline.runner import run_pipeline
from .qa import run_document_qa
from .render import render_format

WORKFLOW_SCHEMA_ID = "blueprint-studio/workflow/1"
WORKFLOW_MANIFEST_SCHEMA_ID = "blueprint-studio/workflow-manifest/1"
RUN_MANIFEST_SCHEMA_ID = "blueprint-studio/run-manifest/1"
AI_PROMPTS_SCHEMA_ID = "blueprint-studio/ai-prompts/1"
AI_TEXT_NODE_TYPES = frozenset({"text", "rect", "ellipse", "note"})
_FILE_EXTRACT_OPS = frozenset({"csv", "parquet", "excel", "json"})
_RESERVED_WORKFLOW_FILES = frozenset(
    {
        "blueprint.json",
        "theme.json",
        "requirements.txt",
        "pipeline.py",
        "build_all.py",
        "BLUEPRINT.md",
        "spec.md",
        "THEME.md",
        "README.md",
        "constitution.md",
        "tasks.md",
        "checklist.md",
        "canvas.json",
        "bundle-manifest.json",
        "ai_prompts.json",
        "ai_answers.template.json",
        "AGENT_RUNBOOK.md",
        "verify_workflow.py",
        "workflow.json",
        "workflow_manifest.json",
    }
)
_NL = chr(10)
_BS = chr(92)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_json(obj: Any) -> str:
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _sha256_bytes(canonical.encode("utf-8"))


_SECRET_KEY_FRAGMENTS = ("password", "passwd", "secret", "api_key", "apikey", "access_token", "auth_token", "refresh_token", "private_key")


def redact_secrets(obj: Any) -> Any:
    """Return a deep copy with sensitive credential fields redacted for portable bundles."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(frag in kl for frag in _SECRET_KEY_FRAGMENTS) and isinstance(v, str) and v and not v.startswith(("env:", "${", "{{")):
                out[k] = "***REDACTED***"
            elif kl in ("dsn", "connection", "connection_string", "url") and isinstance(v, str) and "://" in v and "@" in v:
                # Redact user:pass@ in connection URLs
                scheme, rest = v.split("://", 1)
                if "@" in rest:
                    _, host_part = rest.split("@", 1)
                    out[k] = f"{scheme}://***REDACTED***@{host_part}"
                else:
                    out[k] = v
            else:
                out[k] = redact_secrets(v)
        return out
    if isinstance(obj, list):
        return [redact_secrets(item) for item in obj]
    return obj


def rebuild_workflow_manifest(workflow_dir: str | Path) -> dict[str, Any]:
    """Recompute SHA-256 file inventory in workflow_manifest.json after bundle staging."""
    root = Path(workflow_dir).resolve()
    mpath = root / "workflow_manifest.json"
    if mpath.exists():
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    else:
        manifest = {
            "schema": WORKFLOW_MANIFEST_SCHEMA_ID,
            "kind": "workflow",
            "slug": root.name,
            "engineVersion": __version__,
            "createdAt": _utc_now(),
        }
    manifest["files"] = _inventory_directory(root, exclude={"workflow_manifest.json"})
    mpath.write_text(_dump_json(manifest), encoding="utf-8")
    return manifest


def _dump_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + _NL


def _load_blueprint_source(source: str | Path | dict[str, Any]) -> tuple[dict[str, Any], Path | None]:
    """Load a blueprint from a dict, ``*.blueprint.json`` path, or workflow dir."""
    if isinstance(source, dict):
        return normalize_blueprint(source), None
    raw_path = Path(os.path.abspath(os.path.expanduser(str(source))))
    if raw_path.is_dir():
        candidate = raw_path / "blueprint.json"
        if not candidate.is_file():
            raise FileNotFoundError(f"No blueprint.json found in directory: {raw_path}")
        return load_blueprint(candidate), candidate
    if not raw_path.is_file():
        raise FileNotFoundError(f"Blueprint file not found: {raw_path}")
    return load_blueprint(raw_path), raw_path


def _sanitize_http_url(url: str) -> str:
    """Strip credentials, query string, and fragment from a URL before logging/warning."""
    try:
        parsed = urllib.parse.urlsplit(url)
        if not parsed.scheme or not parsed.hostname:
            return ""
        host = parsed.hostname
        if parsed.port is not None:
            host = f"{host}:{parsed.port}"
        return f"{parsed.scheme}://{host}{parsed.path}"
    except ValueError:
        return ""


def collect_blueprint_sources(
    blueprint: dict[str, Any],
    base_dir: str | Path | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Collect local file dependencies and portability warnings from a blueprint.

    Scans:
    - Pipeline ``extract`` ops ``csv``, ``parquet``, ``excel``, ``json`` (``config.path``)
    - Image/icon node ``src`` and ``theme.logo.src`` when not data URLs
    - ``http_json`` and ``sql_db`` extract ops (recorded as warnings; credentials are never copied)

    Paths are resolved lexically via ``os.path.abspath`` (not ``Path.resolve()``) so
    existing symlinks inside ``base_dir`` (such as ``workspace/data``) remain usable.
    """
    bp = blueprint if isinstance(blueprint, dict) else {}
    base_str = os.path.abspath(os.path.expanduser(str(base_dir))) if base_dir is not None else None
    deps: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_rel: set[str] = set()

    def _collect_path(raw_path: Any, kind: str, label: str, *, require_path: bool) -> None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            if require_path:
                warnings.append(f"{label}: missing file path; skipped.")
            return
        raw_str = raw_path.strip()
        lowered = raw_str.lower()
        if lowered.startswith("data:"):
            return
        if lowered.startswith(("http://", "https://")):
            safe_url = _sanitize_http_url(raw_str)
            url_note = f" ({safe_url})" if safe_url else ""
            warnings.append(f"{label}: remote URL{url_note} is not bundled for offline reproducibility.")
            return
        if "${" in raw_str or "{{" in raw_str:
            warnings.append(f"{label}: parameterized path {raw_str!r} cannot be bundled statically; skipped.")
            return
        if "\x00" in raw_str:
            warnings.append(f"{label}: invalid path containing null byte; skipped.")
            return
        if base_str is None:
            warnings.append(f"{label}: no source base directory provided for {raw_str!r}; not copied.")
            return

        cand_str = os.path.abspath(raw_str if os.path.isabs(raw_str) else os.path.join(base_str, raw_str))
        try:
            inside = os.path.commonpath([base_str, cand_str]) == base_str
        except ValueError:
            inside = False
        if not inside or cand_str == base_str:
            warnings.append(f"{label}: path {raw_str!r} is outside source base directory; not copied.")
            return
        if not os.path.isfile(cand_str):
            warnings.append(f"{label}: file not found at {raw_str!r}; not copied.")
            return

        rel_path = Path(os.path.relpath(cand_str, base_str)).as_posix()
        if rel_path in _RESERVED_WORKFLOW_FILES or rel_path.startswith("blueprint_studio/"):
            warnings.append(f"{label}: relative path {rel_path!r} conflicts with generated workflow files; skipped.")
            return
        if rel_path in seen_rel:
            return
        seen_rel.add(rel_path)

        cand_path = Path(cand_str)
        deps.append(
            {
                "sourcePath": cand_str,
                "path": rel_path,
                "kind": kind,
                "bytes": cand_path.stat().st_size,
                "sha256": _sha256_file(cand_path),
            }
        )

    for node in (bp.get("pipeline") or {}).get("nodes") or []:
        if not isinstance(node, dict) or node.get("kind") != "extract":
            continue
        op = str(node.get("op") or "").strip().lower()
        name = str(node.get("name") or node.get("id") or op)
        label = f"Pipeline extract {name!r} ({op})"
        cfg = node.get("config") if isinstance(node.get("config"), dict) else {}
        if op in _FILE_EXTRACT_OPS:
            _collect_path(cfg.get("path"), op, label, require_path=True)
        elif op == "duckdb":
            _collect_path(cfg.get("database"), op, label, require_path=True)
        elif op == "http_json":
            safe_url = _sanitize_http_url(str(cfg.get("url") or "").strip())
            url_note = f" ({safe_url})" if safe_url else ""
            warnings.append(
                f"{label}: external http_json source{url_note} is not bundled; network access is required at run time."
            )
        elif op == "sql_db":
            warnings.append(
                f"{label}: external sql_db source is not bundled; connection strings and credentials are not copied."
            )

    def _walk_asset_nodes(nodes: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            ntype = str(node.get("type") or "").strip().lower()
            if ntype in ("image", "icon"):
                yield node
            if isinstance(node.get("children"), list):
                yield from _walk_asset_nodes(node["children"])

    for page in bp.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for node in _walk_asset_nodes(page.get("nodes") or []):
            ntype = str(node.get("type") or "").strip().lower()
            name = str(node.get("name") or node.get("id") or ntype)
            _collect_path(node.get("src"), ntype, f"{ntype.capitalize()} node {name!r}", require_path=False)

    theme = bp.get("theme")
    if isinstance(theme, dict):
        logo = theme.get("logo")
        if isinstance(logo, dict):
            _collect_path(logo.get("src"), "logo", "Theme logo", require_path=False)

    for ext_src in (bp.get("external_sources") or bp.get("externalSources") or []):
        if isinstance(ext_src, dict) and ext_src.get("path"):
            _collect_path(
                ext_src.get("path"),
                "script",
                f"External source {ext_src.get('id') or ext_src.get('path')}",
                require_path=True,
            )

    return deps, warnings


def _iter_prompt_nodes(
    blueprint: dict[str, Any],
) -> Iterable[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]]:
    """Yield ``(page, frame_or_none, node)`` for every eligible ``aiText.enabled`` node in document order."""

    def _walk(
        page: dict[str, Any],
        frame: dict[str, Any] | None,
        nodes: Iterable[dict[str, Any]],
    ) -> Iterable[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]]:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            ntype = str(node.get("type") or "")
            if ntype == "group":
                yield from _walk(page, frame, node.get("children") or [])
                continue
            if ntype in AI_TEXT_NODE_TYPES:
                ai_text = node.get("aiText")
                if isinstance(ai_text, dict) and bool(ai_text.get("enabled")):
                    yield page, frame, node

    for page in blueprint.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for node in page.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "frame":
                yield from _walk(page, node, node.get("children") or [])
            else:
                yield from _walk(page, None, [node])


def _iter_visual_prompt_nodes(
    blueprint: dict[str, Any],
) -> Iterable[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]]:
    """Yield image/chart nodes whose intent needs AI-generated visuals."""

    def _walk(
        page: dict[str, Any],
        frame: dict[str, Any] | None,
        nodes: Iterable[dict[str, Any]],
    ) -> Iterable[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]]:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "group":
                yield from _walk(page, frame, node.get("children") or [])
                continue
            if visual_intent_status(node) == "ai":
                yield page, frame, node

    for page in blueprint.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for node in page.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "frame":
                yield from _walk(page, node, node.get("children") or [])
            else:
                yield from _walk(page, None, [node])


def _visual_prompt_record(
    page: dict[str, Any],
    frame: dict[str, Any] | None,
    node: dict[str, Any],
    metric_context: list[dict[str, Any]],
    allowed_values: list[float],
) -> dict[str, Any]:
    """Build an AI work-queue entry for a visual generation intent."""
    node_id = str(node.get("id") or "")
    node_type = str(node.get("type") or "image")
    name = str(node.get("name") or node_id)
    return {
        "page_id": str(page.get("id") or ""),
        "page_name": str(page.get("name") or ""),
        "frame_id": str(frame.get("id") or "") if frame is not None else None,
        "frame_name": str(frame.get("name") or "") if frame is not None else "",
        "node_id": node_id,
        "node_type": node_type,
        "name": name,
        "kind": "visual",
        "output_type": "image",
        "prompt": str(node.get("intent") or ""),
        "context": (
            f"Generate a replacement {node_type} for {name!r} on "
            f"{page.get('name') or 'the page'}. Preserve its current geometry "
            f"({node.get('x', 0)}, {node.get('y', 0)}, {node.get('w', 0)}×{node.get('h', 0)})."
        ),
        "target": "A replacement image or native chart that fulfills the intent.",
        "criteria": (
            "Do not change the page layout or node geometry. Write a generated "
            "image to assets/ and return its relative path as image_path, or "
            "return a chart object with chartType and data. Cite any data used."
        ),
        "fallback_text": "",
        "asset_path": f"assets/{node_id}.png",
        "metrics": metric_context,
        "allowedValues": sorted(set(allowed_values)),
        "citationsRequired": False,
    }


def _parse_answer_items(answers: dict[str, Any] | str | Path) -> dict[str, dict[str, Any]]:
    """Return full answer objects keyed by node id for visual answer fields."""
    raw = answers
    if isinstance(raw, (str, Path)):
        raw_path = Path(raw).expanduser().resolve()
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    items: dict[str, dict[str, Any]] = {}
    if isinstance(raw.get("answers"), list):
        for item in raw["answers"]:
            if not isinstance(item, dict):
                continue
            nid = str(item.get("node_id") or item.get("nodeId") or "").strip()
            if nid:
                items[nid] = item
    else:
        for key, value in raw.items():
            nid = str(key).strip()
            if nid and isinstance(value, dict):
                items[nid] = value
    return items


def collect_ai_prompts(
    blueprint: str | Path | dict[str, Any],
    datasets: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Collect all ``aiText.enabled`` prompts in document order.

    When ``datasets`` are supplied, prompts also carry certified metric values,
    lineage, and allowed numeric values so downstream agents can write grounded
    narratives with citations.
    """
    bp, _ = _load_blueprint_source(blueprint)
    metric_context = metric_prompt_context(bp, datasets)
    allowed_values: list[float] = []
    for metric in metric_context:
        computed = metric.get("computed") or {}
        value = computed.get("value")
        if isinstance(value, (int, float)):
            allowed_values.append(float(value))
        for key in ("target", "warnBelow", "warnAbove"):
            try:
                if metric.get(key) is not None:
                    allowed_values.append(float(metric[key]))
            except (TypeError, ValueError):
                pass
    prompts: list[dict[str, Any]] = []
    for page, frame, node in _iter_prompt_nodes(bp):
        ai_text = node.get("aiText") or {}
        citations_required = bool(ai_text.get("citationsRequired", bool(metric_context)))
        prompts.append(
            {
                "page_id": str(page.get("id") or ""),
                "page_name": str(page.get("name") or ""),
                "frame_id": str(frame.get("id") or "") if frame is not None else None,
                "frame_name": str(frame.get("name") or "") if frame is not None else "",
                "node_id": str(node.get("id") or ""),
                "node_type": str(node.get("type") or ""),
                "name": str(node.get("name") or node.get("id") or ""),
                "kind": "text",
                "output_type": "text",
                "prompt": str(ai_text.get("prompt") or ""),
                "context": str(ai_text.get("context") or ""),
                "target": str(ai_text.get("target") or ""),
                "criteria": str(ai_text.get("criteria") or ""),
                "fallback_text": str(node.get("text") or ""),
                "metrics": metric_context,
                "allowedValues": sorted(set(allowed_values)),
                "citationsRequired": citations_required,
            }
        )
    for page, frame, node in _iter_visual_prompt_nodes(bp):
        prompts.append(_visual_prompt_record(page, frame, node, metric_context, allowed_values))
    return prompts


def _parse_answers_payload(
    answers: dict[str, Any] | str | Path,
) -> tuple[dict[str, Any], list[str], dict[str, list[str]]]:
    """Normalize ``answers`` into ``({node_id: text}, duplicate_ids, citations)``."""
    raw = answers
    if isinstance(raw, (str, Path)):
        raw_path = Path(raw).expanduser().resolve()
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError("AI answers must be a JSON object.")

    mapping: dict[str, Any] = {}
    citations: dict[str, list[str]] = {}
    duplicates: list[str] = []
    seen_dups: set[str] = set()

    def _citations(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(v) for v in value if str(v).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    if "answers" in raw and isinstance(raw["answers"], list):
        for idx, item in enumerate(raw["answers"]):
            if not isinstance(item, dict):
                raise TypeError(f"Answer entry at index {idx} must be an object.")
            nid = str(item.get("node_id") or item.get("nodeId") or "").strip()
            if not nid:
                raise ValueError(f"Answer entry at index {idx} is missing 'node_id'.")
            if nid in mapping and nid not in seen_dups:
                duplicates.append(nid)
                seen_dups.add(nid)
            mapping[nid] = item.get("text")
            citations[nid] = _citations(item.get("citations"))
    else:
        for k, v in raw.items():
            nid = str(k).strip()
            if not nid:
                continue
            if isinstance(v, dict) and "text" in v:
                mapping[nid] = v.get("text")
                citations[nid] = _citations(v.get("citations"))
            else:
                mapping[nid] = v
                citations[nid] = []
    return mapping, duplicates, citations


def apply_ai_answers(
    blueprint: str | Path | dict[str, Any],
    answers: dict[str, Any] | str | Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply AI answers to existing ``aiText.enabled`` nodes without mutating prompts or layout."""
    bp, _ = _load_blueprint_source(blueprint)
    updated = copy.deepcopy(bp)
    answer_map, duplicate_ids, citations_map = _parse_answers_payload(answers)
    answer_items = _parse_answer_items(answers)

    nodes_by_id: dict[str, list[dict[str, Any]]] = {}
    visual_nodes_by_id: dict[str, list[dict[str, Any]]] = {}
    visual_node_ids: set[str] = set()
    prompt_order: list[str] = []
    blueprint_duplicate_ids: list[str] = []

    def _register(node: dict[str, Any], *, visual: bool) -> None:
        nid = str(node.get("id") or "")
        store = visual_nodes_by_id if visual else nodes_by_id
        if nid not in store:
            store[nid] = []
            if nid not in prompt_order:
                prompt_order.append(nid)
        elif nid not in blueprint_duplicate_ids:
            blueprint_duplicate_ids.append(nid)
        store[nid].append(node)
        if visual:
            visual_node_ids.add(nid)

    for _page, _frame, node in _iter_prompt_nodes(updated):
        _register(node, visual=False)
    for _page, _frame, node in _iter_visual_prompt_nodes(updated):
        _register(node, visual=True)

    all_duplicates = list(duplicate_ids)
    for nid in blueprint_duplicate_ids:
        if nid not in all_duplicates:
            all_duplicates.append(nid)

    known_ids = set(nodes_by_id) | set(visual_nodes_by_id)
    unknown_ids: list[str] = [nid for nid in answer_map if nid not in known_ids]
    applied_ids: list[str] = []
    skipped_empty: list[str] = []
    unanswered_ids: list[str] = []
    applied_pairs: list[list[Any]] = []
    missing_citations: list[str] = []
    applied_at = _utc_now()

    def _looks_like_visual_ref(value: Any) -> bool:
        if not isinstance(value, str):
            return False
        candidate = value.strip()
        if not candidate:
            return False
        lowered = candidate.lower()
        return (
            lowered.startswith(("http://", "https://", "data:image/"))
            or lowered.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"))
        )

    for nid in prompt_order:
        if nid in visual_node_ids:
            item = answer_items.get(nid) or {}
            raw_val = answer_map.get(nid)
            src = str(
                item.get("src")
                or item.get("image_path")
                or item.get("image")
                or item.get("path")
                or ""
            ).strip()
            if not src and _looks_like_visual_ref(raw_val):
                src = str(raw_val).strip()
            chart = item.get("chart") if isinstance(item.get("chart"), dict) else None
            if not src and chart is None:
                skipped_empty.append(nid)
                unanswered_ids.append(nid)
                continue
            citations = citations_map.get(nid) or []
            item_citations = item.get("citations")
            if isinstance(item_citations, list):
                citations = [str(value) for value in item_citations if str(value).strip()]
            elif isinstance(item_citations, str) and item_citations.strip():
                citations = [item_citations.strip()]
            for target_node in visual_nodes_by_id[nid]:
                original_intent = str(target_node.get("intent") or "")
                if chart is not None:
                    target_node["type"] = "chart"
                    for field in (
                        "chartType",
                        "data",
                        "text",
                        "showLegend",
                        "showValues",
                        "yMin",
                        "yMax",
                        "fontFamily",
                    ):
                        if field in chart:
                            target_node[field] = chart[field]
                    target_node.setdefault("chartType", "column")
                    target_node.setdefault("data", {"categories": [], "series": []})
                else:
                    target_node["type"] = "image"
                    target_node["src"] = src
                    target_node.setdefault("fit", "contain")
                target_node["intent"] = ""
                target_node["intentStatus"] = "applied"
                target_node["intentAppliedAt"] = applied_at
                target_node["aiVisual"] = {
                    "prompt": original_intent or str(item.get("prompt") or ""),
                    "answer": src or "chart",
                    "citations": citations,
                }
            applied_ids.append(nid)
            applied_pairs.append([nid, src or "chart", citations])
            continue

        if nid not in answer_map:
            unanswered_ids.append(nid)
            continue
        raw_val = answer_map[nid]
        if raw_val is None or not isinstance(raw_val, str) or not raw_val.strip():
            skipped_empty.append(nid)
            unanswered_ids.append(nid)
            continue
        citations = citations_map.get(nid) or []
        for target_node in nodes_by_id[nid]:
            target_node["text"] = raw_val
            ai = target_node.get("aiText") if isinstance(target_node.get("aiText"), dict) else {}
            ai["citations"] = citations
            target_node["aiText"] = ai
            if ai.get("citationsRequired") and not citations:
                missing_citations.append(nid)
        applied_ids.append(nid)
        applied_pairs.append([nid, raw_val, citations])

    applied_pairs.sort(key=lambda pair: pair[0])
    answers_sha256 = _sha256_json(applied_pairs)

    meta = updated.setdefault("meta", {})
    meta["aiAppliedAt"] = applied_at
    meta["aiAnswersSha256"] = answers_sha256

    report = {
        "applied": applied_ids,
        "applied_count": len(applied_ids),
        "skipped_empty": skipped_empty,
        "unanswered_ids": unanswered_ids,
        "unknown_ids": unknown_ids,
        "duplicate_ids": all_duplicates,
        "total_prompts": len(prompt_order),
        "missing_citations": missing_citations,
        "aiAppliedAt": applied_at,
        "aiAnswersSha256": answers_sha256,
    }
    return updated, report


_TOKEN_COLOR_PRIORITY: tuple[str, ...] = (
    "primary",
    "secondary",
    "text",
    "textMuted",
    "background",
    "surface",
    "border",
    "accent1",
    "accent2",
    "accent3",
    "accent4",
    "accent5",
    "accent6",
    "success",
    "warning",
    "danger",
    "hyperlink",
    "dark1",
    "dark2",
    "light1",
    "light2",
)
_TOKENIZABLE_NODE_FIELDS: tuple[str, ...] = (
    "fill",
    "stroke",
    "color",
    "headerFill",
    "headerColor",
)


def map_colors_to_tokens(blueprint: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Replace exact hex colors matching the active theme palette with ``token:<key>``.

    Scans ``fill``, ``stroke``, ``color``, ``headerFill``, ``headerColor``, and
    chart series ``color`` across all pages, frames, groups, and child layers.
    Returns ``(updated_blueprint, report)`` without mutating the input dict.
    """
    updated = normalize_blueprint(copy.deepcopy(blueprint))
    palette = (updated.get("theme") or {}).get("colors") or {}

    ordered_keys: list[str] = [k for k in _TOKEN_COLOR_PRIORITY if k in palette]
    ordered_keys.extend(k for k in palette if k not in ordered_keys)

    hex_to_token: dict[str, str] = {}
    for key in ordered_keys:
        hx = normalize_hex(palette.get(key))
        if hx and hx not in hex_to_token:
            hex_to_token[hx] = str(key)

    replaced = 0
    nodes_touched = 0
    by_token: dict[str, int] = {}

    def _maybe_tokenize(val: Any) -> str | None:
        if not isinstance(val, str) or val.startswith("token:"):
            return None
        hx = normalize_hex(val)
        if not hx:
            return None
        token_key = hex_to_token.get(hx)
        if not token_key:
            return None
        return token_key

    def _walk(nodes: Iterable[dict[str, Any]]) -> None:
        nonlocal replaced, nodes_touched
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            touched = False
            for field in _TOKENIZABLE_NODE_FIELDS:
                if field in node:
                    token_key = _maybe_tokenize(node.get(field))
                    if token_key is not None:
                        node[field] = f"token:{token_key}"
                        replaced += 1
                        by_token[token_key] = by_token.get(token_key, 0) + 1
                        touched = True
            data = node.get("data")
            if isinstance(data, dict) and isinstance(data.get("series"), list):
                for series_item in data["series"]:
                    if isinstance(series_item, dict) and "color" in series_item:
                        token_key = _maybe_tokenize(series_item.get("color"))
                        if token_key is not None:
                            series_item["color"] = f"token:{token_key}"
                            replaced += 1
                            by_token[token_key] = by_token.get(token_key, 0) + 1
                            touched = True
            if touched:
                nodes_touched += 1
            if isinstance(node.get("children"), list):
                _walk(node["children"])

    for page in updated.get("pages") or []:
        if isinstance(page, dict):
            _walk(page.get("nodes") or [])

    report = {
        "replaced": replaced,
        "byToken": dict(sorted(by_token.items())),
        "nodesTouched": nodes_touched,
    }
    return updated, report


def _published_dataset_names(bp: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for node in (bp.get("pipeline") or {}).get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if node.get("kind") == "publish" and node.get("op") == "dataset" and node.get("name"):
            names.append(str(node["name"]))
    return names


def generate_agent_runbook(
    blueprint: dict[str, Any],
    prompts: list[dict[str, Any]],
    data_rules_markdown: str = "",
) -> str:
    """Generate ``AGENT_RUNBOOK.md`` guiding a downstream agent through the workflow."""
    bp = normalize_blueprint(blueprint)
    meta = bp["meta"]
    slug = meta["slug"]
    datasets = _published_dataset_names(bp)
    params = bp.get("params") or []
    enabled_formats = [fmt for fmt in ALL_FORMATS if (bp["outputs"].get(fmt) or {}).get("enabled", True)]
    rules_text = str(data_rules_markdown or "").strip()
    if rules_text.startswith("# "):
        rules_text = rules_text.split("\n", 1)[1].lstrip() if "\n" in rules_text else ""
    if not rules_text:
        rules_text = "_No global data rules were provided._"

    dataset_lines = _NL.join(f"- `{name}`" for name in datasets) if datasets else "- _(No published datasets; static layout)_"
    param_lines = (
        _NL.join(
            f"- `{p['name']}` (`{p.get('type', 'string')}`, default `{p.get('default', '')}`): {p.get('description', '')}"
            for p in params
        )
        if params
        else "- _(No custom parameters)_"
    )

    return f"""# Agent Runbook — {meta["name"]}

- **Slug**: `{slug}`
- **Version**: `{meta.get("version", "1.0.0")}`
- **Engine**: `blueprint-studio {__version__}`
- **Enabled Formats**: {', '.join(f'`{f}`' for f in enabled_formats) or '_(none)_'}
- **AI Prompts**: `{len(prompts)}` (text answers and visual generations)

## Core Contract

1. **`blueprint.json` is the source of truth.** Design, Data Flow, and Theme are one unified model inside `blueprint.json`. All other files (`spec.md`, `BLUEPRINT.md`, `THEME.md`, `pipeline.py`, `build_all.py`) are deterministic derivatives.
2. **`pipeline.py` supplies data support; `build_all.py` renders documents.** Run the data pipeline to inspect real published datasets before writing narrative text, then let `build_all.py` bind data and render deliverables.
3. **`ai_prompts.json` is the AI work queue.** `BLUEPRINT.md` / `spec.md` also contain **AI Text Box Instructions** and any **AI Visual Generation Queue**. Review every prompt entry (`prompt`, `context`, `target`, `criteria`, `metrics`, `allowedValues`, and `fallback_text`), then write grounded answers into `ai_answers.json` (starting from `ai_answers.template.json`). For `output_type: text`, fill `text` and include a `citations` array of metric ids used. For `output_type: image`, generate the requested visual, save it under `assets/`, and fill `image_path` (or supply a `chart` object with `chartType` and `data`). Build with:
   ```bash
   python build_all.py --ai-answers ai_answers.json
   ```
4. **Never invent numbers.** Every figure must come from the published datasets, certified metrics, or declared parameters. Preserve layout, theme tokens, and frame geometry; do not alter coordinates or styling to make prose fit. If required data is missing, keep missing data visible and state it explicitly rather than guessing. The QA gate warns on unsupported numeric claims and missing citations.
5. **Verify every artifact.** Confirm integrity with either:
   ```bash
   python -m blueprint_studio.workflow verify .
   ```
   or the standalone verifier generated in this directory:
   ```bash
   python verify_workflow.py
   ```

## Published Datasets

{dataset_lines}

## Parameters

{param_lines}

## Step-by-Step Execution

```bash
# 1. Install dependencies (if not already in the environment)
pip install -r requirements.txt

# 2. Verify the prepared workflow directory before starting
python verify_workflow.py

# 3. Inspect published data from the ELT pipeline
python pipeline.py

# 4. Copy the template and write grounded answers for ai_prompts.json
# macOS/Linux:
cp ai_answers.template.json ai_answers.json
# Windows PowerShell:
Copy-Item ai_answers.template.json ai_answers.json
# Edit ai_answers.json for each node_id in ai_prompts.json:
# - text prompts: fill text and citations
# - visual prompts: fill image_path (or a chart object) and citations

# 5. Apply AI answers, bind pipeline datasets, render outputs, and write output/run_manifest.json
python build_all.py --ai-answers ai_answers.json

# 6. Verify both workflow_manifest.json and output/run_manifest.json
python -m blueprint_studio.workflow verify .
```

## Governance & Quality Gates

- Read `constitution.md` and `checklist.md` before delivering final outputs.
- Do not overwrite or delete `workflow_manifest.json` or `output/run_manifest.json`.
- Only update `text` for `aiText.enabled` nodes and `src`/chart data for visual-intent nodes via `ai_answers.json`; never edit layout geometry or theme tokens unless explicitly instructed.

## Global Data Rules

{rules_text}
"""


def generate_verify_workflow_py() -> str:
    """Generate a standalone ``verify_workflow.py`` script for a workflow directory."""
    return '''"""Verify workflow_manifest.json and run_manifest.json digests in this directory."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from blueprint_studio.workflow import verify_workflow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify workflow and run manifests.")
    parser.add_argument("path", nargs="?", default=str(ROOT), help="Workflow directory or manifest JSON path")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    args = parser.parse_args(argv)
    result = verify_workflow(args.path)
    print(json.dumps(result, indent=2 if args.pretty else None, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _inventory_directory(root: Path, *, exclude: set[str] | None = None) -> dict[str, dict[str, Any]]:
    excluded = exclude or set()
    entries: dict[str, dict[str, Any]] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
            continue
        rel = p.relative_to(root).as_posix()
        if rel in excluded:
            continue
        entries[rel] = {
            "sha256": _sha256_file(p),
            "bytes": p.stat().st_size,
        }
    return entries


def prepare_workflow(
    blueprint: str | Path | dict[str, Any],
    out_dir: str | Path,
    *,
    constitution: dict[str, Any] | str | Path | None = None,
    base_dir: str | Path | None = None,
    data_rules_markdown: str | None = None,
) -> dict[str, Any]:
    """Build a portable workflow directory with vendored engine, prompts, runbook, and manifest."""
    bp, src_path = _load_blueprint_source(blueprint)
    slug = slugify(bp["meta"]["slug"])
    root = Path(out_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    rules_text = (
        data_rules_markdown
        if data_rules_markdown is not None
        else data_rules_engine.read_data_rules(
            data_rules_engine.default_workspace_dir(), create=False
        )["markdown"]
    )

    source_base = (
        Path(os.path.abspath(os.path.expanduser(str(base_dir))))
        if base_dir is not None
        else (src_path.parent if src_path is not None else Path(os.path.abspath(str(Path.cwd()))))
    )
    raw_deps, source_warnings = collect_blueprint_sources(bp, source_base)

    copied_sources: list[dict[str, Any]] = []
    for dep in raw_deps:
        rel = dep["path"]
        src_file = Path(dep["sourcePath"])
        dst_file = root / Path(rel)
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        if os.path.abspath(str(src_file)) != os.path.abspath(str(dst_file)):
            shutil.copy2(src_file, dst_file)
        copied_sources.append(
            {
                "path": rel,
                "kind": dep["kind"],
                "bytes": dst_file.stat().st_size,
                "sha256": _sha256_file(dst_file),
            }
        )

    info = constitution if isinstance(constitution, dict) else load_constitution(constitution)
    artifacts = generate_artifacts(
        bp,
        include_governance=True,
        constitution=info,
        sources=copied_sources,
        source_warnings=source_warnings,
        data_rules_markdown=rules_text,
    )

    text_files: dict[str, str] = {}
    for fname, content in artifacts.items():
        (root / fname).write_text(content, encoding="utf-8")
        text_files[fname] = content

    bp_text = _dump_json(bp)
    theme_text = _dump_json(bp["theme"])
    (root / "blueprint.json").write_text(bp_text, encoding="utf-8")
    (root / "theme.json").write_text(theme_text, encoding="utf-8")
    (root / "requirements.txt").write_text(REQUIREMENTS_TXT, encoding="utf-8")
    text_files["blueprint.json"] = bp_text
    text_files["theme.json"] = theme_text
    text_files["requirements.txt"] = REQUIREMENTS_TXT

    for src, rel in _iter_package_files():
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    prompt_datasets: dict[str, Any] | None = None
    pipeline_nodes = (bp.get("pipeline") or {}).get("nodes") or []
    has_side_effect_load = any(
        isinstance(n, dict) and n.get("kind") == "load" for n in pipeline_nodes
    )
    has_external_extract = any(
        isinstance(n, dict)
        and n.get("kind") == "extract"
        and n.get("op") in {"http_json", "sql_db"}
        for n in pipeline_nodes
    )
    if pipeline_nodes and not has_side_effect_load and not has_external_extract:
        try:
            prompt_base = src_path.parent if src_path is not None else root
            prompt_datasets = run_pipeline(bp, params={}, base_dir=prompt_base).datasets
        except Exception:
            prompt_datasets = None
    prompts = collect_ai_prompts(bp, prompt_datasets)
    prompts_payload = {
        "schema": AI_PROMPTS_SCHEMA_ID,
        "slug": slug,
        "count": len(prompts),
        "prompts": prompts,
    }
    prompts_text = _dump_json(prompts_payload)
    (root / "ai_prompts.json").write_text(prompts_text, encoding="utf-8")
    text_files["ai_prompts.json"] = prompts_text

    template_answers: list[dict[str, Any]] = []
    for prompt in prompts:
        if prompt.get("output_type") == "image":
            template_answers.append(
                {
                    "node_id": prompt["node_id"],
                    "text": "",
                    "image_path": "",
                    "chart": None,
                    "citations": [],
                }
            )
        else:
            template_answers.append(
                {"node_id": prompt["node_id"], "text": "", "citations": []}
            )
    template_payload = {"answers": template_answers}
    template_text = _dump_json(template_payload)
    (root / "ai_answers.template.json").write_text(template_text, encoding="utf-8")
    text_files["ai_answers.template.json"] = template_text

    runbook_text = generate_agent_runbook(bp, prompts, rules_text)
    (root / "AGENT_RUNBOOK.md").write_text(runbook_text, encoding="utf-8")
    text_files["AGENT_RUNBOOK.md"] = runbook_text

    verify_script = generate_verify_workflow_py()
    (root / "verify_workflow.py").write_text(verify_script, encoding="utf-8")
    text_files["verify_workflow.py"] = verify_script

    created_at = _utc_now()
    enabled_formats = [fmt for fmt in ALL_FORMATS if (bp["outputs"].get(fmt) or {}).get("enabled", True)]
    workflow_meta = {
        "schema": WORKFLOW_SCHEMA_ID,
        "slug": slug,
        "name": bp["meta"]["name"],
        "version": bp["meta"].get("version", "1.0.0"),
        "engineVersion": __version__,
        "blueprintSha256": _sha256_bytes(bp_text.encode("utf-8")),
        "themeSha256": _sha256_bytes(theme_text.encode("utf-8")),
        "formats": enabled_formats,
        "parameters": bp.get("params") or [],
        "dataRulesSha256": hashlib.sha256(rules_text.encode("utf-8")).hexdigest(),
        "promptCount": len(prompts),
        "sources": copied_sources,
        "sourceWarnings": source_warnings,
        "createdAt": created_at,
    }
    workflow_text = _dump_json(workflow_meta)
    (root / "workflow.json").write_text(workflow_text, encoding="utf-8")
    text_files["workflow.json"] = workflow_text

    metrics_payload = {
        "schema": "blueprint-studio/metrics/1",
        "slug": slug,
        "definitions": normalize_metrics(bp),
        "computed": compute_metrics(bp, prompt_datasets or {}),
        "validation": validate_metrics(bp, prompt_datasets),
    }
    metrics_text = _dump_json(metrics_payload)
    (root / "metrics.json").write_text(metrics_text, encoding="utf-8")
    text_files["metrics.json"] = metrics_text

    qa_payload = run_document_qa(bp, datasets=prompt_datasets)
    qa_text = _dump_json(qa_payload)
    (root / "qa_report.json").write_text(qa_text, encoding="utf-8")
    text_files["qa_report.json"] = qa_text

    manifest = {
        "schema": WORKFLOW_MANIFEST_SCHEMA_ID,
        "kind": "workflow",
        "slug": slug,
        "engineVersion": __version__,
        "createdAt": created_at,
        "sources": copied_sources,
        "sourceWarnings": source_warnings,
        "dataRulesSha256": workflow_meta["dataRulesSha256"],
        "files": _inventory_directory(root, exclude={"workflow_manifest.json"}),
    }
    # Ensure copied blueprint.json in portable bundle has raw secrets redacted
    bp_file = root / "blueprint.json"
    if bp_file.exists():
        try:
            redacted_bp = redact_secrets(json.loads(bp_file.read_text(encoding="utf-8")))
            bp_file.write_text(_dump_json(redacted_bp), encoding="utf-8")
            manifest["files"] = _inventory_directory(root, exclude={"workflow_manifest.json"})
        except Exception:
            pass
    manifest_text = _dump_json(manifest)
    (root / "workflow_manifest.json").write_text(manifest_text, encoding="utf-8")
    text_files["workflow_manifest.json"] = manifest_text

    return {
        "ok": True,
        "path": str(root),
        "files": text_files,
        "prompts": prompts,
        "sources": copied_sources,
        "sourceWarnings": source_warnings,
        "manifest": manifest,
    }


def _resolve_formats(bp: dict[str, Any], formats: Sequence[str] | str | None) -> list[str]:
    if isinstance(formats, str):
        raw_list = [f.strip().lower() for f in formats.split(",") if f.strip()]
    elif formats is not None:
        raw_list = [str(f).strip().lower() for f in formats if str(f).strip()]
    else:
        raw_list = [f for f in ALL_FORMATS if (bp.get("outputs") or {}).get(f, {}).get("enabled", True)]

    deduped: list[str] = []
    seen: set[str] = set()
    for fmt in raw_list:
        if fmt not in ALL_FORMATS:
            raise ValueError(f"Unknown format: {fmt!r}; expected one of {', '.join(ALL_FORMATS)}")
        if fmt not in seen:
            seen.add(fmt)
            deduped.append(fmt)

    caps = capabilities()
    unavailable = [fmt for fmt in deduped if not caps.get(fmt, False)]
    if unavailable:
        raise RuntimeError(f"Unavailable renderer(s): {', '.join(unavailable)}")
    return deduped


def run_workflow(
    source: str | Path | dict[str, Any],
    out_dir: str | Path | None = None,
    *,
    params: dict[str, Any] | None = None,
    formats: Sequence[str] | str | None = None,
    ai_answers: dict[str, Any] | str | Path | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run a blueprint workflow end-to-end without requiring the Studio server."""
    log: list[str] = []
    errors: list[dict[str, str]] = []
    outputs: list[dict[str, Any]] = []
    dataset_summaries: dict[str, dict[str, Any]] = {}
    ai_report: dict[str, Any] | None = None

    try:
        bp, src_path = _load_blueprint_source(source)
        slug = slugify(bp["meta"]["slug"])
        effective_base = (
            Path(os.path.abspath(os.path.expanduser(str(base_dir))))
            if base_dir is not None
            else (src_path.parent if src_path is not None else Path(os.path.abspath(str(Path.cwd()))))
        )
        if out_dir is not None:
            effective_out = Path(out_dir).expanduser().resolve()
        elif src_path is not None:
            effective_out = (src_path.parent / "output").resolve()
        else:
            effective_out = (Path.cwd() / "output" / slug).resolve()

        bp_input_sha256 = _sha256_json(bp)
        theme_input_sha256 = _sha256_json(bp.get("theme") or {})

        if ai_answers is not None:
            bp, ai_report = apply_ai_answers(bp, ai_answers)
            log.append(
                f"[ai] applied {ai_report['applied_count']}/{ai_report['total_prompts']} answers"
                + (f" (unknown: {len(ai_report['unknown_ids'])})" if ai_report["unknown_ids"] else "")
            )

        overrides = dict(params or {})
        requested_formats = _resolve_formats(bp, formats)

        effective_out.mkdir(parents=True, exist_ok=True)
        resolved_bp_path = save_json(effective_out / "resolved_blueprint.json", bp).resolve()
        files_manifest: dict[str, dict[str, Any]] = {
            "resolved_blueprint.json": {
                "sha256": _sha256_file(resolved_bp_path),
                "bytes": resolved_bp_path.stat().st_size,
            }
        }

        datasets: dict[str, Any] = {}
        if (bp.get("pipeline") or {}).get("nodes"):
            pipe_res = run_pipeline(bp, params=overrides, base_dir=effective_base)
            datasets = pipe_res.datasets
            log.extend(pipe_res.log)
        else:
            log.append("Pipeline is empty; using static values.")

        metric_values = compute_metrics(bp, datasets)
        metric_validation = validate_metrics(bp, datasets)
        qa_report = run_document_qa(bp, datasets=datasets)

        for ds_name, df in datasets.items():
            dataset_summaries[str(ds_name)] = {
                "rows": len(df),
                "columns": [str(c) for c in list(df.columns)],
            }

        bound_bp = apply_bindings(bp, datasets=datasets, param_overrides=overrides, log=log)

        for fmt in requested_formats:
            written = render_format(
                fmt,
                bound_bp,
                effective_out,
                datasets=datasets,
                base_dir=effective_base,
                log=log,
            )
            resolved = written.resolve()
            rel_path = resolved.relative_to(effective_out).as_posix()
            digest = _sha256_file(resolved)
            size = resolved.stat().st_size
            outputs.append(
                {
                    "format": fmt,
                    "file": resolved.name,
                    "relPath": rel_path,
                    "path": str(resolved),
                    "bytes": size,
                    "sha256": digest,
                }
            )
            files_manifest[rel_path] = {"sha256": digest, "bytes": size}

        ran_at = _utc_now()
        run_manifest = {
            "schema": RUN_MANIFEST_SCHEMA_ID,
            "kind": "run",
            "slug": slug,
            "engineVersion": __version__,
            "ranAt": ran_at,
            "ok": True,
            "inputs": {
                "source": str(src_path) if src_path is not None else None,
                "blueprintSha256": bp_input_sha256,
                "themeSha256": theme_input_sha256,
                "aiAnswersSha256": ai_report["aiAnswersSha256"] if ai_report else None,
                "params": overrides,
                "formats": requested_formats,
            },
            "aiReport": ai_report,
            "metrics": metric_values,
            "metricValidation": metric_validation,
            "qa": qa_report,
            "datasets": dataset_summaries,
            "outputs": outputs,
            "files": files_manifest,
            "log": log,
            "errors": errors,
        }
        manifest_path = save_json(effective_out / "run_manifest.json", run_manifest)
        metrics_out = {
            "schema": "blueprint-studio/metrics/1",
            "slug": slug,
            "definitions": normalize_metrics(bp),
            "computed": metric_values,
            "validation": metric_validation,
        }
        metrics_path = save_json(effective_out / "metrics.json", metrics_out)
        qa_path = save_json(effective_out / "qa_report.json", qa_report)
        files_manifest["metrics.json"] = {
            "sha256": _sha256_file(metrics_path),
            "bytes": metrics_path.stat().st_size,
        }
        files_manifest["qa_report.json"] = {
            "sha256": _sha256_file(qa_path),
            "bytes": qa_path.stat().st_size,
        }
        run_manifest["files"] = files_manifest
        save_json(effective_out / "run_manifest.json", run_manifest)
        return {
            "ok": True,
            "path": str(effective_out),
            "manifestPath": str(manifest_path.resolve()),
            "outputs": outputs,
            "datasets": dataset_summaries,
            "aiReport": ai_report,
            "metrics": metric_values,
            "qa": qa_report,
            "manifest": run_manifest,
            "log": log,
            "errors": errors,
        }
    except Exception as exc:
        errors.append({"type": exc.__class__.__name__, "message": str(exc)})
        return {
            "ok": False,
            "path": str(Path(out_dir).expanduser().resolve()) if out_dir is not None else None,
            "manifestPath": None,
            "outputs": outputs,
            "datasets": dataset_summaries,
            "aiReport": ai_report,
            "manifest": None,
            "log": log,
            "errors": errors,
        }


def _safe_manifest_member(base_dir: Path, rel_path: str) -> Path | None:
    """Resolve ``base_dir / rel_path`` strictly inside ``base_dir``."""
    if not rel_path or rel_path.startswith(("/", _BS)):
        return None
    parts = Path(rel_path).parts
    if any(p in ("", "..") for p in parts):
        return None
    base_res = base_dir.resolve()
    try:
        cand = base_res.joinpath(*parts).resolve()
    except OSError:
        return None
    if cand == base_res or base_res in cand.parents:
        return cand
    return None


def _verify_single_manifest(
    manifest_path: Path,
    root_dir: Path,
) -> tuple[list[str], list[str], list[str]]:
    checked: list[str] = []
    missing: list[str] = []
    changed: list[str] = []

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = manifest_path.parent.resolve()
    prefix = ""
    try:
        rel_parent = base_dir.relative_to(root_dir.resolve()).as_posix()
        if rel_parent and rel_parent != ".":
            prefix = f"{rel_parent}/"
    except ValueError:
        prefix = ""

    file_entries: dict[str, str] = {}
    if isinstance(data.get("files"), dict):
        for rel, meta in data["files"].items():
            if isinstance(meta, dict) and isinstance(meta.get("sha256"), str):
                file_entries[str(rel)] = meta["sha256"]
            elif isinstance(meta, str):
                file_entries[str(rel)] = meta
    elif isinstance(data.get("outputs"), list):
        for item in data["outputs"]:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("relPath") or item.get("file") or "")
            digest = item.get("sha256")
            if rel and isinstance(digest, str):
                file_entries[rel] = digest

    inconsistent_sources: set[str] = set()
    if isinstance(data.get("sources"), list):
        for item in data["sources"]:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("path") or "")
            digest = item.get("sha256")
            if not rel or not isinstance(digest, str):
                continue
            if rel in file_entries:
                if file_entries[rel] != digest:
                    inconsistent_sources.add(rel)
            else:
                file_entries[rel] = digest

    for rel, expected_sha in sorted(file_entries.items()):
        display_name = f"{prefix}{rel}"
        target = _safe_manifest_member(base_dir, rel)
        if target is None or not target.is_file():
            missing.append(display_name)
            continue
        actual_sha = _sha256_file(target)
        if rel in inconsistent_sources or actual_sha != expected_sha:
            changed.append(display_name)
        else:
            checked.append(display_name)

    return checked, missing, changed


def verify_workflow(path: str | Path) -> dict[str, Any]:
    """Verify recorded SHA-256 digests in ``workflow_manifest.json`` and/or ``run_manifest.json``."""
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return {
            "ok": False,
            "path": str(target),
            "manifests": [],
            "checked": [],
            "missing": [str(target)],
            "changed": [],
        }

    manifests: list[Path] = []
    root_dir = target.parent if target.is_file() else target
    if target.is_file():
        manifests.append(target)
    else:
        for candidate in (
            target / "workflow_manifest.json",
            target / "run_manifest.json",
            target / "output" / "run_manifest.json",
        ):
            if candidate.is_file():
                manifests.append(candidate)

    if not manifests:
        return {
            "ok": False,
            "path": str(target),
            "manifests": [],
            "checked": [],
            "missing": ["workflow_manifest.json", "run_manifest.json"],
            "changed": [],
        }

    checked: list[str] = []
    missing: list[str] = []
    changed: list[str] = []
    manifest_names: list[str] = []

    for mpath in manifests:
        try:
            rel_m = mpath.relative_to(root_dir).as_posix()
        except ValueError:
            rel_m = mpath.name
        manifest_names.append(rel_m)
        try:
            c, m, ch = _verify_single_manifest(mpath, root_dir)
            checked.extend(c)
            missing.extend(m)
            changed.extend(ch)
        except (OSError, ValueError, KeyError):
            changed.append(rel_m)

    ok = len(missing) == 0 and len(changed) == 0 and len(checked) > 0
    return {
        "ok": ok,
        "path": str(target),
        "manifests": manifest_names,
        "checked": checked,
        "missing": missing,
        "changed": changed,
    }


def _parse_kv_params(items: Sequence[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Invalid --param {item!r}: expected key=value")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m blueprint_studio.workflow",
        description="Reproducible Blueprint Studio workflow CLI (JSON output).",
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    sub = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--pretty", action="store_true", default=argparse.SUPPRESS, help="Pretty-print JSON output.")

    p_prep = sub.add_parser("prepare", parents=[common], help="Prepare a portable workflow directory.")
    p_prep.add_argument("blueprint", help="Path to *.blueprint.json")
    p_prep.add_argument("--out", required=True, help="Workflow output directory")
    p_prep.add_argument("--constitution", default=None, help="Optional constitution.md path")
    p_prep.add_argument("--base-dir", default=None, help="Optional source base directory for relative data/assets")

    p_run = sub.add_parser("run", parents=[common], help="Run a workflow and render outputs.")
    p_run.add_argument("source", help="Path to *.blueprint.json or workflow directory")
    p_run.add_argument("--out", default=None, help="Output directory for deliverables and run_manifest.json")
    p_run.add_argument("--formats", default=None, help="Comma-separated formats")
    p_run.add_argument("--param", action="append", default=[], help="Parameter override (key=value)")
    p_run.add_argument("--ai-answers", default=None, help="Optional path to ai_answers.json")
    p_run.add_argument("--base-dir", default=None, help="Optional base directory for relative data/assets")

    p_prompts = sub.add_parser("prompts", parents=[common], help="Collect AI text prompts from a blueprint.")
    p_prompts.add_argument("blueprint", help="Path to *.blueprint.json")

    p_apply = sub.add_parser("apply", parents=[common], help="Apply AI answers to a blueprint.")
    p_apply.add_argument("blueprint", help="Path to *.blueprint.json")
    p_apply.add_argument("--answers", required=True, help="Path to ai_answers.json")
    p_apply.add_argument("--out", default=None, help="Optional output path to save updated blueprint JSON")

    p_verify = sub.add_parser("verify", parents=[common], help="Verify workflow and/or run manifests.")
    p_verify.add_argument("path", help="Workflow directory or manifest JSON path")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = str(args.command)
    try:
        if cmd == "prepare":
            result = prepare_workflow(
                args.blueprint,
                args.out,
                constitution=args.constitution,
                base_dir=args.base_dir,
            )
        elif cmd == "run":
            result = run_workflow(
                args.source,
                out_dir=args.out,
                params=_parse_kv_params(args.param),
                formats=args.formats,
                ai_answers=args.ai_answers,
                base_dir=args.base_dir,
            )
        elif cmd == "prompts":
            prompts = collect_ai_prompts(args.blueprint)
            result = {"ok": True, "count": len(prompts), "prompts": prompts}
        elif cmd == "apply":
            updated, report = apply_ai_answers(args.blueprint, args.answers)
            saved_path = None
            if args.out:
                saved_path = str(save_json(Path(args.out).expanduser().resolve(), updated))
            result = {"ok": True, "path": saved_path, "report": report, "blueprint": updated}
        elif cmd == "verify":
            result = verify_workflow(args.path)
        else:  # pragma: no cover
            raise ValueError(f"Unknown command: {cmd!r}")
    except Exception as exc:
        result = {"ok": False, "command": cmd, "error": {"type": exc.__class__.__name__, "message": str(exc)}}

    print(json.dumps(result, indent=2 if getattr(args, "pretty", False) else None, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

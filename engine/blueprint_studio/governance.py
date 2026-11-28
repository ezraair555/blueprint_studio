"""Spec Kit-inspired governance artifacts for Blueprint Studio bundles.

The goal is deliberately narrow: keep the visual, data, and Markdown surfaces
synchronized while adding a small amount of deterministic governance around
exports.  This module does not introduce a conversational state machine or a
separate planning phase.  It emits:

* a workspace ``constitution.md`` reference;
* dependency-ordered ``tasks.md`` derived from the pipeline graph;
* a pre-flight ``checklist.md`` that blocks ambiguous handoffs.

The public functions are pure (apart from reading the constitution file) and
return plain dictionaries or strings so they can be used by the agent API,
the HTTP server, and tests.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import SCHEMA_ID
from .model import flatten_nodes

CONSTITUTION_FILENAME = "constitution.md"
CONSTITUTION_ENV = "BLUEPRINT_STUDIO_CONSTITUTION"
FALLBACK_CONSTITUTION = """# Blueprint Studio Workspace Constitution

> This is a built-in fallback because no `constitution.md` was found.

1. `blueprint.json` is the source of truth; generated files are derivatives.
2. Never invent data. Missing data must be visible and called out.
3. Every data-bearing KPI, table, or chart binds to a published dataset.
4. Builds are deterministic, local-first, and do not ship secrets.
5. Every change needs a regression test and a passing pre-flight checklist.
"""

DATA_WIDGET_TYPES = {"kpi", "chart", "table"}
PIPELINE_TERMINALS = {"load", "publish"}


class GovernanceError(ValueError):
    """Raised when governance artifacts cannot be derived safely."""


def _repo_root() -> Path:
    # engine/blueprint_studio/governance.py -> repo root
    return Path(__file__).resolve().parents[2]


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _title_from_markdown(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return "Workspace Constitution"


def _version_from_markdown(text: str) -> str:
    match = re.search(r"\*\*Version:\*\*\s*([0-9][^\s·|]*)", text)
    return match.group(1) if match else "1.0.0"


def _candidate_paths(explicit: str | Path | None = None) -> list[tuple[Path, str]]:
    candidates: list[tuple[Path, str]] = []
    if explicit:
        candidates.append((Path(explicit).expanduser(), "explicit"))
    env_path = os.environ.get(CONSTITUTION_ENV)
    if env_path:
        candidates.append((Path(env_path).expanduser(), "environment"))
    candidates.extend(
        [
            (Path.cwd() / CONSTITUTION_FILENAME, "working-directory"),
            (_repo_root() / CONSTITUTION_FILENAME, "repository"),
            (Path.home() / ".config" / "blueprint_studio" / CONSTITUTION_FILENAME, "user-config"),
        ]
    )
    return candidates


def load_constitution(path: str | Path | None = None) -> dict[str, Any]:
    """Load the workspace constitution, or a documented built-in fallback.

    Resolution order: explicit path, ``BLUEPRINT_STUDIO_CONSTITUTION``, current
    working directory, repository root, then user config.  An explicitly
    requested path that does not exist is an error rather than a silent
    fallback.
    """

    seen: set[Path] = set()
    for candidate, source in _candidate_paths(path):
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if not resolved.is_file():
            if source in {"explicit", "environment"}:
                raise GovernanceError(f"Constitution file not found: {resolved}")
            continue
        text = resolved.read_text(encoding="utf-8").strip() + "\n"
        return {
            "text": text,
            "path": str(resolved),
            "source": source,
            "title": _title_from_markdown(text),
            "version": _version_from_markdown(text),
            "sha256": _sha256_text(text),
        }

    text = FALLBACK_CONSTITUTION.strip() + "\n"
    return {
        "text": text,
        "path": None,
        "source": "builtin-fallback",
        "title": _title_from_markdown(text),
        "version": "1.0.0",
        "sha256": _sha256_text(text),
    }


def constitution_header(info: dict[str, Any]) -> str:
    """Return the one-line constitution reference used at the top of specs."""

    source = info.get("source", "unknown")
    digest = str(info.get("sha256", ""))[:12]
    version = info.get("version", "1.0.0")
    label = "Workspace Constitution"
    if info.get("title"):
        label = str(info["title"])
    return (
        f"> **{label} v{version}** — [constitution.md](./constitution.md) "
        f"(`sha256:{digest}`, source: `{source}`). This bundle is governed by "
        "the workspace constitution; project-specific rules may add constraints "
        "but must not weaken it."
    )


def _walk_nodes(nodes: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        yield node
        if node.get("type") in {"group", "frame"}:
            yield from _walk_nodes(node.get("children") or [])


def _walk_frames(blueprint: dict[str, Any]) -> Iterable[tuple[dict[str, Any], dict[str, Any]]]:
    for page in blueprint.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for node in page.get("nodes") or []:
            if isinstance(node, dict) and node.get("type") == "frame":
                yield page, node


def _frame_nodes(frame: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        n
        for n in flatten_nodes(frame.get("children") or [], include_hidden=True, include_notes=True)
        if isinstance(n, dict)
    ]


def _published_datasets(blueprint: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for node in (blueprint.get("pipeline") or {}).get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if node.get("kind") == "publish" and node.get("op") == "dataset" and node.get("name"):
            out.append(str(node["name"]))
    return out


def _all_strings(value: Any, *, path: str = "") -> Iterable[tuple[str, str]]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _all_strings(child, path=f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            yield from _all_strings(child, path=f"{path}[{idx}]")
    elif isinstance(value, str):
        yield path, value


def _pipeline_graph(blueprint: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, list[str]], dict[str, int]]:
    nodes = [
        n
        for n in (blueprint.get("pipeline") or {}).get("nodes") or []
        if isinstance(n, dict)
    ]
    by_id: dict[str, dict[str, Any]] = {}
    for idx, node in enumerate(nodes):
        nid = str(node.get("id") or "")
        if not nid:
            raise GovernanceError("Pipeline node is missing an id.")
        if nid in by_id:
            raise GovernanceError(f"Duplicate pipeline node id {nid!r}.")
        by_id[nid] = node
    adjacency: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {nid: 0 for nid in by_id}
    for edge in (blueprint.get("pipeline") or {}).get("edges") or []:
        if not isinstance(edge, dict):
            continue
        src, dst = str(edge.get("from") or ""), str(edge.get("to") or "")
        if src not in by_id:
            raise GovernanceError(f"Edge source {src!r} is not a pipeline node.")
        if dst not in by_id:
            raise GovernanceError(f"Edge target {dst!r} is not a pipeline node.")
        adjacency[src].append(dst)
        indegree[dst] += 1
    return nodes, adjacency, indegree


def topological_order(blueprint: dict[str, Any]) -> list[str]:
    """Return pipeline node ids in dependency order; raise on a cycle."""

    nodes, adjacency, indegree = _pipeline_graph(blueprint)
    position = {str(node.get("id")): idx for idx, node in enumerate(nodes)}
    ready = [nid for nid in indegree if indegree[nid] == 0]
    ready.sort(key=position.get)
    ordered: list[str] = []
    while ready:
        nid = ready.pop(0)
        ordered.append(nid)
        for dst in adjacency.get(nid, []):
            indegree[dst] -= 1
            if indegree[dst] == 0:
                ready.append(dst)
        ready.sort(key=position.get)
    if len(ordered) != len(nodes):
        raise GovernanceError("Pipeline graph contains a cycle; tasks cannot be dependency ordered.")
    return ordered


def _node_description(node: dict[str, Any]) -> str:
    name = str(node.get("name") or node.get("id") or "pipeline node")
    kind = str(node.get("kind") or "?")
    op = str(node.get("op") or "?")
    config = node.get("config") or {}
    details: list[str] = []
    for key in ("path", "table", "format", "sql"):
        value = config.get(key)
        if isinstance(value, str) and value.strip():
            compact = " ".join(value.strip().split())
            if len(compact) > 100:
                compact = compact[:97] + "..."
            details.append(f"{key}=`{compact}`")
    suffix = f" ({'; '.join(details)})" if details else ""
    return f"Implement `{name}` as `{kind}.{op}`{suffix}."


def build_tasks(blueprint: dict[str, Any], *, constitution: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build dependency-ordered implementation tasks from the pipeline graph."""

    nodes, adjacency, indegree = _pipeline_graph(blueprint)
    order = topological_order(blueprint)
    by_id = {str(n.get("id")): n for n in nodes}
    task_by_node: dict[str, str] = {}
    tasks: list[dict[str, Any]] = []

    def add(
        *,
        phase: str,
        title: str,
        description: str,
        depends_on: list[str] | None = None,
        parallel: bool = False,
        node: str | None = None,
        dataset: str | None = None,
    ) -> dict[str, Any]:
        task = {
            "id": f"T{len(tasks) + 1:03d}",
            "phase": phase,
            "title": title,
            "description": description,
            "depends_on": depends_on or [],
            "parallel": bool(parallel),
            "node": node,
            "dataset": dataset,
        }
        tasks.append(task)
        if node:
            task_by_node[node] = task["id"]
        return task

    add(
        phase="Phase 1 — Setup",
        title="Resolve the workspace constitution and validate the blueprint",
        description=(
            "Confirm `constitution.md`, validate the blueprint, and stop on "
            "structural errors before generating implementation work."
        ),
    )

    phase_for_kind = {
        "extract": "Phase 2 — Foundations",
        "transform": "Phase 2 — Foundations",
        "quality": "Phase 2 — Foundations",
        "load": "Phase 3 — Data Contracts",
        "publish": "Phase 3 — Data Contracts",
    }
    for nid in order:
        node = by_id[nid]
        kind = str(node.get("kind") or "")
        deps = [
            task_by_node[src]
            for src in sorted(adjacency, key=lambda k: order.index(k))
            if nid in adjacency.get(src, []) and src in task_by_node
        ]
        dataset = str(node.get("name")) if kind == "publish" and node.get("op") == "dataset" else None
        node_name = str(node.get("name") or nid)
        add(
            phase=phase_for_kind.get(kind, "Phase 2 — Foundations"),
            title=f"{node_name} — {kind}.{node.get('op', '')}",
            description=_node_description(node),
            depends_on=deps,
            parallel=indegree.get(nid, 0) == 0,
            node=nid,
            dataset=dataset,
        )

    dataset_task = {
        str(task["dataset"]): str(task["id"])
        for task in tasks
        if task.get("dataset")
    }
    frame_tasks: list[str] = []
    for page_idx, (page, frame) in enumerate(_walk_frames(blueprint), start=1):
        children = _frame_nodes(frame)
        bindings = [
            str(child["bind"].get("dataset"))
            for child in children
            if isinstance(child.get("bind"), dict) and child["bind"].get("dataset")
        ]
        deps = sorted({dataset_task[d] for d in bindings if d in dataset_task})
        page_name = str(page.get("name") or f"Page {page_idx}")
        frame_name = str(frame.get("name") or f"Frame {page_idx}")
        task = add(
            phase="Phase 4 — Canvas & UI",
            title=f"Implement frame — {frame_name}",
            description=(
                f"Build **{frame_name}** on **{page_name}** "
                f"({int(frame.get('w', 0))}×{int(frame.get('h', 0))}px, "
                f"role `{frame.get('role', 'slide')}`) with {len(children)} layers."
            ),
            depends_on=deps,
            parallel=True,
            node=str(frame.get("id") or ""),
        )
        frame_tasks.append(str(task["id"]))

    build_task = add(
        phase="Phase 5 — Integration & Polish",
        title="Build all enabled output formats",
        description=(
            "Run the pipeline, bind every dataset, render the enabled formats, "
            "and verify file presence and page counts."
        ),
        depends_on=[task_by_node[nid] for nid in order] + frame_tasks,
    )
    add(
        phase="Phase 5 — Integration & Polish",
        title="Pass the pre-flight checklist and package the bundle",
        description=(
            "Resolve every blocker in `checklist.md`, then emit the zip or "
            "directory bundle with `bundle-manifest.json`."
        ),
        depends_on=[str(build_task["id"])],
    )

    phase_order = [
        "Phase 1 — Setup",
        "Phase 2 — Foundations",
        "Phase 3 — Data Contracts",
        "Phase 4 — Canvas & UI",
        "Phase 5 — Integration & Polish",
    ]
    phase_tasks: dict[str, list[dict[str, Any]]] = {name: [] for name in phase_order}
    for task in tasks:
        phase_tasks.setdefault(str(task["phase"]), []).append(task)
    phases: list[dict[str, Any]] = [
        {"name": name, "tasks": phase_tasks[name]}
        for name in phase_order
        if phase_tasks.get(name)
    ]

    markdown = _render_tasks_markdown(blueprint, tasks, phases, constitution=constitution)
    return {
        "tasks": tasks,
        "phases": phases,
        "counts": {
            "total": len(tasks),
            "parallel": sum(1 for task in tasks if task["parallel"]),
            "pipelineNodes": len(nodes),
            "frames": len(frame_tasks),
        },
        "markdown": markdown,
    }


def _render_tasks_markdown(
    blueprint: dict[str, Any],
    tasks: list[dict[str, Any]],
    phases: list[dict[str, Any]],
    *,
    constitution: dict[str, Any] | None = None,
) -> str:
    meta = blueprint.get("meta") or {}
    lines = [
        f"# Implementation Tasks — {meta.get('name', 'Blueprint Studio project')}",
        "",
        (
            "> Generated deterministically from `blueprint.json` and the pipeline "
            "topological sort. Keep IDs stable for this revision. `[P]` marks work "
            "that can run in parallel with other tasks in the same phase."
        ),
        "",
    ]
    if constitution:
        lines.extend([constitution_header(constitution), ""])
    lines.extend(
        [
            (
                f"- **Slug**: `{meta.get('slug', 'blueprint')}` · "
                f"**Version**: `{meta.get('version', '1.0.0')}`"
            ),
            f"- **Tasks**: {len(tasks)} · **Phases**: {len(phases)}",
            "",
            "## Phase map",
            "",
        ]
    )
    for phase in phases:
        lines.append(f"- **{phase['name']}** — {len(phase['tasks'])} task(s)")
    lines.append("")
    for phase in phases:
        lines.extend([f"## {phase['name']}", ""])
        for task in phase["tasks"]:
            marker = " **[P]**" if task["parallel"] else ""
            lines.append(f"- [ ] **{task['id']}**{marker} — {task['title']}")
            lines.append(f"  - {task['description']}")
            deps = ", ".join(f"`{d}`" for d in task["depends_on"]) or "—"
            lines.append(f"  - Depends on: {deps}")
            if task.get("node"):
                lines.append(f"  - Blueprint node: `{task['node']}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _check(check_id: str, area: str, title: str, status: str, details: str = "", location: str = "") -> dict[str, Any]:
    return {
        "id": check_id,
        "area": area,
        "title": title,
        "status": status,
        "details": details,
        "location": location,
    }


def _static_payload(node: dict[str, Any]) -> bool:
    for key in ("text", "value", "data", "rows", "columns"):
        if key in node:
            value = node[key]
            if (
                key == "text"
                and node.get("type") in DATA_WIDGET_TYPES
                and str(value).strip() in {"", "0", "0.0"}
            ):
                continue
            if value not in (None, "", [], {}):
                return True
    return False


def _reachable_to_terminal(
    nid: str,
    adjacency: dict[str, list[str]],
    terminals: set[str],
    memo: dict[str, bool],
    visiting: set[str],
) -> bool:
    if nid in terminals:
        return True
    if nid in memo:
        return memo[nid]
    if nid in visiting:
        return False
    visiting.add(nid)
    result = any(_reachable_to_terminal(dst, adjacency, terminals, memo, visiting) for dst in adjacency.get(nid, []))
    visiting.discard(nid)
    memo[nid] = result
    return result


def build_checklist(blueprint: dict[str, Any], *, constitution: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the cross-modal pre-flight gate and return structured results."""

    checks: list[dict[str, Any]] = []
    constitution = constitution or load_constitution()
    checks.append(
        _check(
            "C001",
            "Constitution",
            "Workspace constitution is present",
            "pass" if constitution.get("source") != "builtin-fallback" else "warn",
            f"Loaded from {constitution.get('path') or 'built-in fallback'} "
            f"({constitution.get('source')}).",
            str(constitution.get("path") or ""),
        )
    )
    checks.append(
        _check(
            "C002",
            "Schema",
            "Blueprint schema is current",
            "pass" if blueprint.get("schema") == SCHEMA_ID else "warn",
            f"Expected `{SCHEMA_ID}`; got `{blueprint.get('schema')}`.",
        )
    )

    frames = list(_walk_frames(blueprint))
    checks.append(
        _check(
            "C003",
            "Canvas",
            "At least one exportable frame exists",
            "pass" if frames else "fail",
            f"{len(frames)} frame(s) found.",
        )
    )
    empty_frames = [
        f"{page.get('name')} / {frame.get('name')}"
        for page, frame in frames
        if not _frame_nodes(frame)
    ]
    checks.append(
        _check(
            "C004",
            "Canvas",
            "Every frame has layers",
            "pass" if not empty_frames else "fail",
            "All frames have at least one layer." if not empty_frames else f"Empty frame(s): {', '.join(empty_frames)}.",
        )
    )

    marker_locations: list[str] = []
    for key, value in _all_strings(blueprint):
        if "[NEEDS CLARIFICATION]" in value:
            marker_locations.append(key)
    checks.append(
        _check(
            "C005",
            "Specification",
            "No unresolved clarification markers",
            "pass" if not marker_locations else "fail",
            "No markers found." if not marker_locations else f"Markers in: {', '.join(marker_locations[:8])}.",
        )
    )

    published = set(_published_datasets(blueprint))
    all_nodes = [
        node
        for page in blueprint.get("pages") or []
        for node in _walk_nodes(page.get("nodes") or [])
    ]
    binding_nodes = [
        node
        for node in all_nodes
        if isinstance(node.get("bind"), dict) and node["bind"].get("dataset")
    ]
    missing_bind_datasets = [
        f"{node.get('id')} -> {node['bind'].get('dataset')}"
        for node in binding_nodes
        if str(node["bind"].get("dataset")) not in published
    ]
    checks.append(
        _check(
            "C006",
            "Bindings",
            "Every binding targets a published dataset",
            "pass" if not missing_bind_datasets else "fail",
            "All bindings resolve." if not missing_bind_datasets else f"Unresolved: {', '.join(missing_bind_datasets)}.",
        )
    )

    unbound_widgets = [
        f"{node.get('id')} ({node.get('type')}: {node.get('name') or 'unnamed'})"
        for node in all_nodes
        if node.get("type") in DATA_WIDGET_TYPES
        and not (isinstance(node.get("bind"), dict) and node["bind"].get("dataset"))
        and not _static_payload(node)
    ]
    checks.append(
        _check(
            "C007",
            "Bindings",
            "Every data-bearing widget has data or a binding",
            "pass" if not unbound_widgets else "fail",
            "All KPI/table/chart widgets are wired." if not unbound_widgets else f"Unwired: {', '.join(unbound_widgets)}.",
        )
    )

    pipe_nodes = [
        n
        for n in (blueprint.get("pipeline") or {}).get("nodes") or []
        if isinstance(n, dict)
    ]
    if not pipe_nodes:
        checks.append(
            _check(
                "C008",
                "Pipeline",
                "Pipeline graph is connected",
                "warn",
                "No pipeline nodes; static values are allowed but less auditable.",
            )
        )
    else:
        try:
            _nodes, adjacency, indegree = _pipeline_graph(blueprint)
            node_ids = {str(n.get("id")) for n in pipe_nodes}
            terminals = {
                str(n.get("id"))
                for n in pipe_nodes
                if str(n.get("kind") or "") in PIPELINE_TERMINALS
            }
            dead = sorted(nid for nid in node_ids if not _reachable_to_terminal(nid, adjacency, terminals, {}, set()))
            orphan_terminals = sorted(nid for nid in terminals if indegree.get(nid, 0) == 0)
        except GovernanceError as exc:
            checks.append(_check("C008", "Pipeline", "Pipeline graph is connected", "fail", str(exc)))
        else:
            problems = []
            if dead:
                problems.append(f"dead-end node(s): {', '.join(dead)}")
            if orphan_terminals:
                problems.append(f"terminal(s) without upstream input: {', '.join(orphan_terminals)}")
            checks.append(
                _check(
                    "C008",
                    "Pipeline",
                    "Pipeline graph is connected",
                    "pass" if not problems else "fail",
                    "Every pipeline node reaches a load/publish terminal." if not problems else "; ".join(problems) + ".",
                )
            )

    bound_datasets = {str(node["bind"].get("dataset")) for node in binding_nodes}
    unused = sorted(published - bound_datasets)
    checks.append(
        _check(
            "C009",
            "Pipeline",
            "Published datasets are used",
            "pass" if not unused else "warn",
            "All published datasets are bound." if not unused else f"Unused dataset(s): {', '.join(unused)}.",
        )
    )

    try:
        topological_order(blueprint)
        cycle_error = ""
    except GovernanceError as exc:
        cycle_error = str(exc)
    checks.append(
        _check(
            "C010",
            "Pipeline",
            "Pipeline graph is acyclic",
            "pass" if not cycle_error else "fail",
            cycle_error or "Topological sort completed.",
        )
    )

    fail_count = sum(1 for check in checks if check["status"] == "fail")
    warn_count = sum(1 for check in checks if check["status"] == "warn")
    return {
        "status": "blocked" if fail_count else "ready",
        "checks": checks,
        "summary": {
            "pass": sum(1 for check in checks if check["status"] == "pass"),
            "warn": warn_count,
            "fail": fail_count,
            "total": len(checks),
        },
        "blocked": [check for check in checks if check["status"] == "fail"],
        "warnings": [check for check in checks if check["status"] == "warn"],
        "markdown": _render_checklist_markdown(blueprint, checks, fail_count, warn_count),
    }


def _render_checklist_markdown(
    blueprint: dict[str, Any],
    checks: list[dict[str, Any]],
    fail_count: int,
    warn_count: int,
) -> str:
    meta = blueprint.get("meta") or {}
    status = "BLOCKED" if fail_count else ("READY WITH WARNINGS" if warn_count else "READY")
    lines = [
        f"# Pre-Flight Checklist — {meta.get('name', 'Blueprint Studio project')}",
        "",
        (
            f"> **Status: {status}** · {len(checks)} checks · "
            f"{fail_count} blocker(s) · {warn_count} warning(s)"
        ),
        "",
        (
            "This checklist is the hard gate before an agent or developer implements "
            "the bundle. Resolve every unchecked item first."
        ),
        "",
    ]
    for check in checks:
        mark = "x" if check["status"] in {"pass", "warn"} else " "
        suffix = " ⚠️" if check["status"] == "warn" else (" ❌" if check["status"] == "fail" else "")
        lines.append(f"- [{mark}] **{check['id']}** {check['title']}{suffix}")
        if check.get("details"):
            lines.append(f"  - {check['details']}")
        if check.get("location"):
            lines.append(f"  - Location: `{check['location']}`")
    if fail_count:
        lines.extend(["", "## Blocked items", ""])
        for check in checks:
            if check["status"] == "fail":
                lines.append(f"- **{check['id']}** {check['title']}: {check['details']}")
    lines.extend(
        [
            "",
            "## How to use this gate",
            "",
            "1. Fix every unchecked item, then regenerate the bundle.",
            "2. Do not hand a blocked bundle to a coding agent as ready work.",
            "3. Keep the checklist with the bundle so the next reviewer can audit it.",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def canvas_state(blueprint: dict[str, Any]) -> dict[str, Any]:
    """Return the portable visual-layout state for a bundle."""

    return {
        "schema": "blueprint-studio/canvas/1",
        "meta": blueprint.get("meta") or {},
        "theme": blueprint.get("theme") or {},
        "params": blueprint.get("params") or [],
        "pages": blueprint.get("pages") or [],
        "components": blueprint.get("components") or [],
        "outputs": blueprint.get("outputs") or {},
    }

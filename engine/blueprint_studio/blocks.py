"""Reusable pipeline blocks ("saved sources") for Blueprint Studio.

A block is a self-contained subgraph — extract -> transform -> publish — that can
be inserted into any blueprint's pipeline as a unit. Stored under
``workspace/blocks/<slug>/block.json`` plus optional ``data/`` assets.

Design notes:
- Node ids inside a block are local (``b1``, ``b2``…) and remapped on insert.
- Insertion never renames existing nodes; a name collision aborts instead of
  silently breaking downstream SQL that references the old relation.
- Pipeline paths resolve from the blueprint's parent, so block assets are copied
  to ``<blueprint parent>/data/<slug>/`` and config paths rewritten to match.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .model import slugify

BLOCK_SCHEMA = "blueprint-studio/block/1"
PARAM_RE = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")
ID_RE = re.compile(r"^p(\d+)$")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def blocks_root(workspace_dir: str | Path) -> Path:
    return Path(workspace_dir).expanduser().resolve() / "blocks"


def _block_dir(workspace_dir: str | Path, slug: str) -> Path:
    return blocks_root(workspace_dir) / slugify(slug)


def _err(action: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "action": action, "error": {"code": code, "message": message}}
    out.update(extra)
    return out


def load_block(workspace_dir: str | Path, slug: str) -> dict[str, Any]:
    path = _block_dir(workspace_dir, slug) / "block.json"
    if not path.exists():
        raise FileNotFoundError(f"block not found: {slug} ({path})")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"invalid block document in {path}: expected JSON object")
    if doc.get("schema") != BLOCK_SCHEMA:
        raise ValueError(f"unsupported block schema: {doc.get('schema')!r}")
    if not isinstance(doc.get("nodes"), list) or not doc["nodes"]:
        raise ValueError(f"block {slug!r} has no nodes")
    return doc


def list_blocks(workspace_dir: str | Path) -> dict[str, Any]:
    root = blocks_root(workspace_dir)
    items: list[dict[str, Any]] = []
    if root.exists():
        for path in sorted(root.glob("*/block.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(doc, dict) or doc.get("schema") != BLOCK_SCHEMA:
                continue
            items.append(
                {
                    "slug": doc.get("slug") or path.parent.name,
                    "name": doc.get("name") or path.parent.name,
                    "description": doc.get("description") or "",
                    "params": [p.get("name") for p in doc.get("params") or [] if isinstance(p, dict)],
                    "outputs": [o.get("name") for o in doc.get("outputs") or [] if isinstance(o, dict)],
                    "nodeCount": len(doc.get("nodes") or []),
                    "updated": doc.get("updated") or "",
                    "path": str(path),
                }
            )
    return {"ok": True, "action": "blocks", "count": len(items), "blocks": items}


def save_block(
    blueprint: dict[str, Any],
    node_ids: list[str],
    slug: str,
    workspace_dir: str | Path,
    *,
    name: str | None = None,
    description: str = "",
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Freeze selected pipeline nodes into a reusable block."""
    pipe = blueprint.get("pipeline") or {}
    nodes = [n for n in pipe.get("nodes") or [] if isinstance(n, dict)]
    edges = [e for e in pipe.get("edges") or [] if isinstance(e, dict)]
    wanted = list(dict.fromkeys(str(i) for i in node_ids))
    chosen = [n for n in nodes if str(n.get("id")) in wanted]
    if not chosen:
        return _err("block_save", "no_nodes", "No matching pipeline nodes were selected.")
    if len(chosen) != len(wanted):
        found = {str(n.get("id")) for n in chosen}
        return _err("block_save", "unknown_node", "Some selected node ids do not exist.", missing=[i for i in wanted if i not in found])

    publishes = [n for n in chosen if n.get("kind") == "publish"]
    if not publishes:
        return _err("block_save", "no_output", "A block needs at least one publish node to expose a dataset.")

    local_ids = {str(n.get("id")): f"b{i + 1}" for i, n in enumerate(chosen)}
    local_nodes: list[dict[str, Any]] = []
    for node in chosen:
        local = copy.deepcopy(node)
        local.pop("block", None)
        local["id"] = local_ids[str(node.get("id"))]
        local_nodes.append(local)

    local_edges = []
    for edge in edges:
        src, dst = str(edge.get("from")), str(edge.get("to"))
        if src in local_ids and dst in local_ids:
            local_edges.append({"id": f"be{len(local_edges) + 1}", "from": local_ids[src], "to": local_ids[dst]})

    declared = {str(p.get("name")) for p in blueprint.get("params") or [] if isinstance(p, dict)}
    used: list[str] = []
    warnings: list[dict[str, Any]] = []
    for node in local_nodes:
        blob = json.dumps(node.get("config") or {})
        for param in PARAM_RE.findall(blob):
            if param not in used:
                used.append(param)
            if param not in declared:
                warnings.append({"code": "undeclared_param", "param": param, "node": node.get("id")})

    block_params: list[dict[str, Any]] = []
    seen_params: set[str] = set()
    for p in blueprint.get("params") or []:
        if not isinstance(p, dict):
            continue
        pname = str(p.get("name") or "")
        if pname in used and pname not in seen_params:
            seen_params.add(pname)
            block_params.append(dict(p))

    target = _block_dir(workspace_dir, slug)
    target.mkdir(parents=True, exist_ok=True)
    data_dir = target / "data"
    base = Path(base_dir).expanduser().resolve() if base_dir else None
    copied: list[str] = []
    for node in local_nodes:
        config = node.get("config") or {}
        value = config.get("path")
        if not (isinstance(value, str) and value.startswith("data/")):
            continue
        if base is None:
            warnings.append({"code": "missing_asset", "path": value, "node": node.get("id")})
            continue
        src = (base / value).resolve()
        if not src.is_relative_to(base):
            warnings.append({"code": "invalid_asset_path", "path": value, "node": node.get("id")})
            continue
        if not src.is_file():
            warnings.append({"code": "missing_asset", "path": value, "node": node.get("id")})
            continue
        data_dir.mkdir(parents=True, exist_ok=True)
        dest = data_dir / src.name
        if src != dest.resolve():
            shutil.copy2(src, dest)
        config["path"] = f"data/{src.name}"
        copied.append(src.name)

    doc = {
        "schema": BLOCK_SCHEMA,
        "slug": slugify(slug),
        "name": name or slugify(slug).replace("_", " ").title(),
        "description": description or "",
        "updated": _now(),
        "source": {"blueprint": (blueprint.get("meta") or {}).get("slug", ""), "savedAt": _now()},
        "params": block_params,
        "nodes": local_nodes,
        "edges": local_edges,
        "outputs": [
            {
                "name": n.get("name"),
                "columns": list(
                    (n.get("config") or {}).get("columns")
                    or next(
                        (
                            (src_n.get("config") or {}).get("columns")
                            for src_n in local_nodes
                            if isinstance((src_n.get("config") or {}).get("columns"), list)
                            and (src_n.get("config") or {}).get("columns")
                        ),
                        [],
                    )
                ),
            }
            for n in publishes
        ],
    }
    (target / "block.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "action": "block_save",
        "slug": doc["slug"],
        "path": str(target / "block.json"),
        "nodes": len(local_nodes),
        "edges": len(local_edges),
        "outputs": [o["name"] for o in doc["outputs"]],
        "params": [p.get("name") for p in block_params],
        "assets": copied,
        "warnings": warnings,
    }


def _next_id_factory(nodes: list[dict[str, Any]]):
    highest = 0
    for node in nodes:
        match = ID_RE.match(str(node.get("id") or ""))
        if match:
            highest = max(highest, int(match.group(1)))
    counter = {"n": highest}

    def make() -> str:
        counter["n"] += 1
        return f"p{counter['n']}"

    return make


def insert_block(
    blueprint: dict[str, Any],
    slug: str,
    workspace_dir: str | Path,
    *,
    after: str | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Expand a saved block into the blueprint's pipeline (idempotent by output)."""
    try:
        block = load_block(workspace_dir, slug)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        return _err("block_insert", "load_failed", str(exc))

    bp = copy.deepcopy(blueprint)
    pipe = bp.get("pipeline")
    if not isinstance(pipe, dict):
        pipe = {"engine": "duckdb", "nodes": [], "edges": []}
        bp["pipeline"] = pipe
    nodes = pipe.get("nodes")
    if not isinstance(nodes, list):
        nodes = []
        pipe["nodes"] = nodes
    edges = pipe.get("edges")
    if not isinstance(edges, list):
        edges = []
        pipe["edges"] = edges

    existing_names = {str(n.get("name")) for n in nodes if isinstance(n, dict)}
    published = {str(n.get("name")) for n in nodes if isinstance(n, dict) and n.get("kind") == "publish"}
    outputs = [str(o.get("name")) for o in block.get("outputs") or [] if isinstance(o, dict)]
    if published & set(outputs):
        return {
            "ok": True,
            "action": "block_insert",
            "slug": slugify(slug),
            "inserted": None,
            "reason": "already_present",
            "blueprint": bp,
            "warnings": [],
        }

    new_names = [str(n.get("name")) for n in block["nodes"]]
    collisions = sorted(existing_names & set(new_names))
    if collisions:
        return _err(
            "block_insert",
            "name_collision",
            "Relation names already exist in this flow; rename them or the block first.",
            names=collisions,
        )

    make_id = _next_id_factory(nodes)
    id_map: dict[str, str] = {}
    for node in block["nodes"]:
        id_map[str(node.get("id"))] = make_id()

    after_node = next((n for n in nodes if str(n.get("id")) == str(after)), None) if after else None
    if after_node:
        after_x = after_node.get("x")
        after_y = after_node.get("y")
        base_x = int(after_x if after_x is not None else 60) + 260
        base_y = int(after_y if after_y is not None else 60)
    else:
        base_x = max([int(n.get("x") or 0) for n in nodes], default=0) + 260
        base_y = 60

    added_nodes: list[dict[str, Any]] = []
    for index, node in enumerate(block["nodes"]):
        local = copy.deepcopy(node)
        local["id"] = id_map[str(node.get("id"))]
        local["x"] = base_x + index * 260
        local["y"] = base_y
        local["block"] = block["slug"]
        added_nodes.append(local)
    nodes.extend(added_nodes)

    used_edge_ids = {str(e.get("id")) for e in edges}

    def add_edge(src: str, dst: str) -> None:
        seq = len(used_edge_ids) + 1
        while f"e{seq}" in used_edge_ids:
            seq += 1
        edge_id = f"e{seq}"
        used_edge_ids.add(edge_id)
        edges.append({"id": edge_id, "from": src, "to": dst})

    added_edges = 0
    for edge in block.get("edges") or []:
        src, dst = str(edge.get("from")), str(edge.get("to"))
        if src in id_map and dst in id_map:
            add_edge(id_map[src], id_map[dst])
            added_edges += 1

    warnings: list[dict[str, Any]] = []
    roots = [n for n in block["nodes"] if not any(str(e.get("to")) == str(n.get("id")) for e in block.get("edges") or [])]
    if after_node:
        if len(roots) == 1:
            add_edge(str(after_node.get("id")), id_map[str(roots[0].get("id"))])
            added_edges += 1
        else:
            warnings.append({"code": "ambiguous_root", "roots": [str(r.get("id")) for r in roots]})
    elif after:
        warnings.append({"code": "unknown_after_node", "after": str(after)})

    if not isinstance(bp.get("params"), list):
        bp["params"] = []
    declared = {str(p.get("name")): p for p in bp["params"] if isinstance(p, dict)}
    params_added: list[str] = []
    for param in block.get("params") or []:
        if not isinstance(param, dict):
            continue
        pname = str(param.get("name"))
        if pname not in declared:
            bp["params"].append(dict(param))
            declared[pname] = param
            params_added.append(pname)
        elif str(declared[pname].get("type")) != str(param.get("type")):
            warnings.append({"code": "param_type_mismatch", "param": pname})

    base = Path(base_dir).expanduser().resolve() if base_dir else None
    copied: list[str] = []
    block_data = _block_dir(workspace_dir, slug) / "data"
    for node in added_nodes:
        config = node.get("config") or {}
        value = config.get("path")
        if not (isinstance(value, str) and value.startswith("data/") and base):
            continue
        src = block_data / Path(value).name
        if not src.is_file():
            warnings.append({"code": "missing_asset", "path": value, "node": node.get("id")})
            continue
        dest_dir = base / "data" / block["slug"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        config["path"] = f"data/{block['slug']}/{src.name}"
        copied.append(src.name)

    return {
        "ok": True,
        "action": "block_insert",
        "slug": block["slug"],
        "inserted": {
            "nodes": [{"id": n["id"], "name": n.get("name"), "kind": n.get("kind"), "op": n.get("op")} for n in added_nodes],
            "edges": added_edges,
            "outputs": outputs,
        },
        "paramsAdded": params_added,
        "assets": copied,
        "warnings": warnings,
        "blueprint": bp,
    }

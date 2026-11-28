"""In-process execution and preview formatting for generated pipelines."""

from __future__ import annotations

import copy
import datetime as _dt
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .codegen import generate_pipeline_code


@dataclass
class PipelineResult:
    """Result returned by ``run_pipeline``."""

    datasets: dict[str, Any] = field(default_factory=dict)
    code: str = ""
    log: list[str] = field(default_factory=list)


def _json_scalar(val: Any) -> Any:
    """Convert pandas/numpy/datetime scalars to clean JSON-compatible values."""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, str)):
        return val
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return None
        return val
    if isinstance(val, (_dt.datetime, _dt.date)):
        return val.isoformat()
    # numpy/pandas scalar handling without hard dependency at import time
    item = getattr(val, "item", None)
    if callable(item):
        try:
            return _json_scalar(item())
        except Exception:
            pass
    # pandas NA / NaT
    try:
        import pandas as pd

        if pd.isna(val):
            return None
    except Exception:
        pass
    return str(val)


def preview_datasets(
    datasets: dict[str, Any],
    preview_rows: int = 50,
) -> dict[str, dict[str, Any]]:
    """Convert ``dict[str, DataFrame]`` into API preview payloads (SCHEMA §4)."""
    limit = max(0, int(preview_rows))
    out: dict[str, dict[str, Any]] = {}
    for name, df in (datasets or {}).items():
        cols = [str(c) for c in list(df.columns)]
        row_count = int(len(df))
        head_df = df.head(limit)
        rows = [[_json_scalar(v) for v in row] for row in head_df.itertuples(index=False, name=None)]
        out[str(name)] = {
            "columns": cols,
            "rows": rows,
            "rowCount": row_count,
        }
    return out


def run_pipeline(
    blueprint: dict[str, Any],
    params: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
) -> PipelineResult:
    """Generate and execute ``pipeline.py`` in-process, returning datasets & logs."""
    code = generate_pipeline_code(blueprint)
    pipe_nodes = (blueprint.get("pipeline") or {}).get("nodes") or []
    log: list[str] = []
    if not pipe_nodes:
        log.append("Pipeline is empty; skipped execution.")
        return PipelineResult(datasets={}, code=code, log=log)

    namespace: dict[str, Any] = {"__name__": "blueprint_pipeline"}
    exec(compile(code, "<pipeline.py>", "exec"), namespace)
    run_fn = namespace["run"]
    root = Path(base_dir) if base_dir is not None else Path.cwd()
    datasets = run_fn(params=params or {}, base_dir=root, log=log)
    return PipelineResult(datasets=datasets, code=code, log=log)


def preview_node(
    blueprint: dict[str, Any],
    node_id: str,
    params: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
    preview_rows: int = 50,
) -> dict[str, Any]:
    """Execute only the target node and its upstream dependencies for a preview.

    A temporary ``publish.dataset`` node is appended so the generated pipeline
    returns the target relation, even when the target itself is an extract or
    transform node. Load/write nodes are rejected because previewing them would
    produce side effects.
    """
    pipe = (blueprint or {}).get("pipeline") or {}
    raw_nodes = list(pipe.get("nodes") or [])
    raw_edges = list(pipe.get("edges") or [])
    target = next((n for n in raw_nodes if str(n.get("id")) == str(node_id)), None)
    if target is None:
        raise ValueError(f"Unknown pipeline node: {node_id!r}")
    if str(target.get("kind") or "") == "load":
        raise ValueError("Load/write nodes cannot be previewed without producing side effects.")

    node_ids = {str(n.get("id")) for n in raw_nodes}
    target_id = str(target.get("id"))
    keep: set[str] = set()
    stack = [target_id]
    while stack:
        current = stack.pop()
        if current in keep or current not in node_ids:
            continue
        keep.add(current)
        stack.extend(
            str(edge.get("from"))
            for edge in raw_edges
            if str(edge.get("to")) == current and edge.get("from") is not None
        )

    nodes = [copy.deepcopy(n) for n in raw_nodes if str(n.get("id")) in keep]
    edges = [
        copy.deepcopy(e)
        for e in raw_edges
        if str(e.get("from")) in keep and str(e.get("to")) in keep
    ]
    if any(str(n.get("kind") or "") == "load" for n in nodes):
        raise ValueError("Preview would execute a load/write node; remove it from the selected path first.")
    names = {str(n.get("name") or "") for n in nodes}
    synthetic_name = "__preview_result__"
    suffix = 2
    while synthetic_name in names:
        synthetic_name = f"__preview_result_{suffix}__"
        suffix += 1
    synthetic_id = "__preview_node__"
    suffix = 2
    while synthetic_id in node_ids:
        synthetic_id = f"__preview_node_{suffix}__"
        suffix += 1
    nodes.append(
        {
            "id": synthetic_id,
            "kind": "publish",
            "op": "dataset",
            "name": synthetic_name,
            "x": 0,
            "y": 0,
            "config": {},
        }
    )
    edges.append({"id": "__preview_edge__", "from": target_id, "to": synthetic_id})

    preview_blueprint = copy.deepcopy(blueprint)
    preview_blueprint["pipeline"] = {
        **pipe,
        "nodes": nodes,
        "edges": edges,
    }
    result = run_pipeline(
        preview_blueprint,
        params=params,
        base_dir=base_dir,
    )
    if synthetic_name not in result.datasets:
        raise RuntimeError(f"Preview did not produce a relation for {target.get('name')!r}")
    preview = preview_datasets(
        {synthetic_name: result.datasets[synthetic_name]},
        preview_rows=preview_rows,
    )[synthetic_name]
    return {
        "node": {
            "id": target_id,
            "name": str(target.get("name") or target_id),
            "kind": str(target.get("kind") or ""),
            "op": str(target.get("op") or ""),
        },
        "preview": preview,
        "log": result.log,
    }

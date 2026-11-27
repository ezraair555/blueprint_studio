"""In-process execution and preview formatting for generated pipelines."""

from __future__ import annotations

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

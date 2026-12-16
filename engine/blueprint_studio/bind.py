"""Apply pipeline datasets to bound KPI, table, and chart nodes (SCHEMA §1.4)."""

from __future__ import annotations

import copy
import math
from typing import Any

from .model import substitute_blueprint_texts


def _is_missing(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return True
    try:
        import pandas as pd

        if pd.isna(val):
            return True
    except Exception:
        pass
    return False


def _format_value(val: Any, fmt_spec: str | None) -> str:
    if _is_missing(val):
        return "—"
    if not fmt_spec:
        if isinstance(val, float) and val.is_integer():
            return f"{int(val):,}"
        return str(val)
    spec = str(fmt_spec).strip()
    try:
        if "{" in spec and "}" in spec:
            return spec.format(val)
        return format(val, spec)
    except Exception:
        return str(val)


def _aggregate_series(df: Any, column: str | None, agg: str) -> Any:
    agg = (agg or "first").strip().lower()
    if agg == "count":
        if column and column in df.columns:
            return int(df[column].notna().sum())
        return int(len(df))
    if not column or column not in df.columns:
        if len(df.columns) == 0:
            return None
        column = str(df.columns[0])
    s = df[column].dropna()
    if len(s) == 0:
        return None
    if agg == "sum":
        return float(s.sum())
    if agg in ("avg", "mean"):
        return float(s.mean())
    if agg == "min":
        val = s.min()
        return val.item() if hasattr(val, "item") else val
    if agg == "max":
        val = s.max()
        return val.item() if hasattr(val, "item") else val
    if agg == "last":
        val = s.iloc[-1]
        return val.item() if hasattr(val, "item") else val
    # default: first
    val = s.iloc[0]
    return val.item() if hasattr(val, "item") else val


def _clean_cell(val: Any) -> Any:
    if _is_missing(val):
        return ""
    if hasattr(val, "item"):
        try:
            val = val.item()
        except Exception:
            pass
    if isinstance(val, float):
        if val.is_integer():
            return int(val)
        return round(val, 4)
    return val


def _bind_node(
    node: dict[str, Any],
    datasets: dict[str, Any],
    log: list[str],
    metrics: list[dict[str, Any]] | None = None,
) -> None:
    if node.get("type") == "group":
        for child in node.get("children") or []:
            _bind_node(child, datasets, log, metrics)
        return

    bind = node.get("bind")
    if not isinstance(bind, dict):
        return

    if bind.get("metric"):
        metric = next(
            (m for m in (metrics or []) if str(m.get("id") or "") == str(bind.get("metric"))),
            None,
        )
        if metric is not None:
            ds_name = str(metric.get("dataset") or bind.get("dataset") or "")
            df = datasets.get(ds_name)
            if df is None:
                log.append(f"[bind] metric {metric.get('id')!r} dataset {ds_name!r} not found; keeping static data")
                return
            col = metric.get("column") or None
            agg = str(metric.get("agg") or "first")
            fmt = metric.get("format")
            val = _aggregate_series(df, col, agg)
            node["text"] = _format_value(val, fmt)
            log.append(
                f"[bind] metric {metric.get('id')!r} <- {ds_name}.{col or '*'} ({agg}) = {node['text']}"
            )
            return
        log.append(f"[bind] metric {bind.get('metric')!r} not found; falling back to dataset binding")

    if not bind.get("dataset"):
        return

    ds_name = str(bind["dataset"])
    if ds_name not in datasets:
        log.append(f"[bind] dataset {ds_name!r} not found for node {node.get('id')!r}; keeping static data")
        return

    df = datasets[ds_name]
    ntype = node.get("type")

    if ntype in ("kpi", "text", "rect", "ellipse", "note"):
        col = bind.get("column")
        agg = str(bind.get("agg") or "first")
        fmt = bind.get("format")
        val = _aggregate_series(df, col, agg)
        node["text"] = _format_value(val, fmt)
        if ntype == "kpi":
            node["value"] = val
        log.append(f"[bind] {ntype} {node.get('name')!r} <- {ds_name}.{col or '*'} ({agg}) = {node['text']}")

    elif ntype == "table":
        req_cols = bind.get("columns")
        if isinstance(req_cols, list) and req_cols:
            cols = [c for c in req_cols if c in df.columns]
        else:
            cols = [str(c) for c in list(df.columns)]
        limit = int(bind.get("limit") or 25)
        sub = df[cols].head(limit) if cols else df.head(limit)
        node["columns"] = [str(c) for c in sub.columns]
        node["rows"] = [
            [_clean_cell(v) for v in row] for row in sub.itertuples(index=False, name=None)
        ]
        log.append(f"[bind] table {node.get('name')!r} <- {ds_name} ({len(node['rows'])} rows)")

    elif ntype == "chart":
        cat_col = bind.get("categoryColumn")
        val_cols = bind.get("valueColumns") or []
        if not cat_col and len(df.columns) > 0:
            cat_col = str(df.columns[0])
        if not val_cols:
            val_cols = [str(c) for c in df.columns if str(c) != cat_col]
        limit = int(bind.get("limit") or 100)
        sub = df.head(limit)

        categories = (
            [str(_clean_cell(v)) for v in sub[cat_col].tolist()]
            if cat_col and cat_col in sub.columns
            else [str(i + 1) for i in range(len(sub))]
        )

        # Preserve existing explicit colors by series name or index
        old_series = (node.get("data") or {}).get("series") or []
        old_colors_by_name = {
            str(s.get("name")): s.get("color")
            for s in old_series
            if isinstance(s, dict) and s.get("color")
        }

        new_series = []
        for idx, vc in enumerate(val_cols):
            if vc not in sub.columns:
                continue
            vals: list[float] = []
            for v in sub[vc].tolist():
                if _is_missing(v):
                    vals.append(0.0)
                else:
                    try:
                        vals.append(float(v))
                    except Exception:
                        vals.append(0.0)
            color = old_colors_by_name.get(vc)
            if color is None and idx < len(old_series) and isinstance(old_series[idx], dict):
                color = old_series[idx].get("color")
            new_series.append({"name": str(vc), "values": vals, "color": color})

        node["data"] = {"categories": categories, "series": new_series}
        log.append(
            f"[bind] chart {node.get('name')!r} <- {ds_name} ({len(categories)} categories, {len(new_series)} series)"
        )


def apply_bindings(
    blueprint: dict[str, Any],
    datasets: dict[str, Any] | None = None,
    param_overrides: dict[str, Any] | None = None,
    log: list[str] | None = None,
) -> dict[str, Any]:
    """Bind pipeline datasets to nodes and resolve ``{{...}}`` text templates."""
    run_log = log if log is not None else []
    bp = copy.deepcopy(blueprint)
    if datasets:
        metrics = bp.get("metrics") if isinstance(bp.get("metrics"), list) else []
        for page in bp.get("pages") or []:
            for node in page.get("nodes") or []:
                if node.get("type") == "frame":
                    for child in node.get("children") or []:
                        _bind_node(child, datasets, run_log, metrics)
                else:
                    _bind_node(node, datasets, run_log, metrics)
    return substitute_blueprint_texts(bp, overrides=param_overrides)

"""Apply pipeline datasets to bound KPI, table, chart, and text nodes (SCHEMA §1.4).

Supports both wide and tidy-long datasets via declarative bindings:
  * source / dataset: published dataset name
  * filter: {column: value_or_list} with ${param} / {{param}} resolution ("All"/"*" = wildcard)
  * period: shorthand filter on a period/month column
  * measure / column: column to aggregate (or weight_column for weighted_mean)
  * aggregate / agg: sum | mean | avg | weighted_mean | latest | first | last | min | max | count | median
  * format: format string (e.g. "${:,.0f}") OR dict {"type": "percent"|"currency"|"number", "decimals": 1}
  * fallback: "error" | "keep" | "placeholder" (default "keep" unless strict=True or explicitly "error")
  * Narrative text {placeholder} interpolation from bound dataset rows/aggregates
  * Tidy-long multi-series charts via series_col / group_by + x/category + y/measure
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

from .model import build_param_map, substitute_blueprint_texts, substitute_text
from .render.gaps import GAP_LABEL, as_number

_NARRATIVE_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_.-]+)\}")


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


def _format_value(val: Any, fmt_spec: Any) -> str:
    if _is_missing(val):
        return "—"
    if isinstance(fmt_spec, dict):
        ftype = str(fmt_spec.get("type") or "number").strip().lower()
        dec = int(fmt_spec.get("decimals", 1 if ftype == "percent" else 0))
        try:
            num = float(val)
        except (TypeError, ValueError):
            return str(val)
        if ftype == "percent":
            pct_val = num * 100.0 if abs(num) <= 1.0 and not fmt_spec.get("already_percent") else num
            return f"{pct_val:,.{dec}f}%"
        if ftype == "currency":
            sym = str(fmt_spec.get("symbol") or "$")
            return f"{sym}{num:,.{dec}f}"
        return f"{num:,.{dec}f}"
    if not fmt_spec:
        if isinstance(val, float):
            return f"{val:,.2f}" if not val.is_integer() else f"{int(val):,}"
        if isinstance(val, int) and not isinstance(val, bool):
            return f"{val:,}"
        return str(val)
    spec = str(fmt_spec).strip()
    try:
        if "{" in spec and "}" in spec:
            return spec.format(val)
        return format(val, spec)
    except Exception:
        return str(val)


def _filter_dataframe(
    df: Any,
    filter_spec: dict[str, Any] | None = None,
    *,
    period: Any = None,
    param_map: dict[str, Any] | None = None,
) -> Any:
    """Filter a pandas DataFrame by declarative filter dict and optional period."""
    if df is None:
        return None
    pmap = param_map or {}
    out = df
    clauses: dict[str, Any] = {}
    if isinstance(filter_spec, dict):
        clauses.update(filter_spec)
    if period is not None and str(period).strip():
        pcol = next((c for c in ("period", "report_month", "month", "quarter", "date") if c in out.columns), None)
        if pcol and pcol not in clauses:
            clauses[pcol] = period
    if not clauses or len(out) == 0:
        return out
    mask = None
    for col, raw_val in clauses.items():
        if col not in out.columns:
            return out.iloc[0:0]
        if isinstance(raw_val, list):
            resolved = [substitute_text(v, pmap) if isinstance(v, str) else v for v in raw_val]
            if any(str(v).strip().lower() in ("all", "*") for v in resolved):
                continue
            str_set = {str(v) for v in resolved}
            col_mask = out[col].isin(resolved) | out[col].astype(str).isin(str_set)
        else:
            val = substitute_text(raw_val, pmap) if isinstance(raw_val, str) else raw_val
            if val is None or str(val).strip().lower() in ("all", "*", ""):
                continue
            col_mask = (out[col] == val) | (out[col].astype(str) == str(val))
        mask = col_mask if mask is None else (mask & col_mask)
    return out[mask] if mask is not None else out


def _aggregate_series(
    df: Any,
    column: str | None,
    agg: str,
    *,
    weight_column: str | None = None,
    order_column: str | None = None,
) -> Any:
    if df is None or len(df) == 0:
        return None
    agg_l = (agg or "first").strip().lower()
    if agg_l == "count":
        return int(len(df)) if not column else int(df[column].dropna().count()) if column in df.columns else int(len(df))
    if not column or column not in df.columns:
        column = df.columns[0]
    s = df[column].dropna()
    if len(s) == 0:
        return None
    if agg_l == "weighted_mean":
        wcol = weight_column or next((c for c in ("weight", "headcount", "count", "shares", "volume") if c in df.columns and c != column), None)
        if wcol and wcol in df.columns:
            sub = df[[column, wcol]].dropna()
            if len(sub) > 0:
                wsum = float(sub[wcol].astype(float).sum())
                if wsum != 0.0:
                    return float((sub[column].astype(float) * sub[wcol].astype(float)).sum() / wsum)
        return float(s.astype(float).mean())
    if agg_l == "latest":
        ocol = order_column or next((c for c in ("period", "date", "report_month", "month", "timestamp") if c in df.columns), None)
        if ocol and ocol in df.columns:
            ordered = df.dropna(subset=[column]).sort_values(ocol)
            if len(ordered) > 0:
                return ordered[column].iloc[-1]
        return s.iloc[-1]
    if agg_l == "first":
        return s.iloc[0]
    if agg_l == "last":
        return s.iloc[-1]
    if agg_l == "sum":
        return float(s.sum())
    if agg_l in ("mean", "avg"):
        return float(s.mean())
    if agg_l == "min":
        return s.min()
    if agg_l == "max":
        return s.max()
    if agg_l == "median":
        return float(s.median())
    return s.iloc[0]


def _clean_cell(val: Any) -> Any:
    if _is_missing(val):
        return ""
    if hasattr(val, "item"):
        try:
            val = val.item()
        except Exception:
            pass
    if isinstance(val, float):
        return round(val, 4) if not val.is_integer() else int(val)
    return val


def _handle_missing_binding(
    node: dict[str, Any],
    bind: dict[str, Any],
    reason: str,
    log: list[str],
    *,
    strict: bool,
) -> None:
    fallback = str(bind.get("fallback") or ("error" if strict else "keep")).strip().lower()
    if fallback == "error":
        raise ValueError(f"[bind] {reason} (node={node.get('id')!r}, fallback='error')")
    if fallback == "placeholder":
        placeholder = str(bind.get("placeholder") or "—")
        node["text"] = placeholder
        log.append(f"[bind] {reason}; wrote placeholder {placeholder!r}")
    else:
        log.append(f"[bind] {reason}; keeping static data")


def _bind_narrative_text(
    node: dict[str, Any],
    df: Any,
    bind: dict[str, Any],
    param_map: dict[str, Any],
    log: list[str],
    *,
    strict: bool,
) -> bool:
    """Resolve {placeholder} tokens inside a text node from bound dataset values."""
    template = str(bind.get("template") or node.get("text") or "")
    placeholders_spec = bind.get("placeholders") if isinstance(bind.get("placeholders"), dict) else {}
    tokens = _NARRATIVE_PLACEHOLDER_RE.findall(template)
    if not tokens and not placeholders_spec:
        return False
    resolved: dict[str, str] = {}
    for tok in set(tokens) | set(placeholders_spec.keys()):
        if tok in placeholders_spec and isinstance(placeholders_spec[tok], dict):
            ps = placeholders_spec[tok]
            sub_df = _filter_dataframe(df, ps.get("filter"), period=ps.get("period"), param_map=param_map)
            col = ps.get("measure") or ps.get("column") or "value"
            agg = str(ps.get("aggregate") or ps.get("agg") or "first")
            val = _aggregate_series(sub_df, col, agg, weight_column=ps.get("weight_column"))
            if _is_missing(val):
                _handle_missing_binding(node, bind, f"placeholder {{{tok}}} produced no value", log, strict=strict)
                return True
            resolved[tok] = _format_value(val, ps.get("format"))
        elif df is not None and len(df) > 0 and tok in df.columns:
            s = df[tok].dropna()
            val = s.iloc[0] if len(s) > 0 else None
            resolved[tok] = _format_value(val, bind.get("format"))
        elif df is not None and len(df) > 0 and "metric" in df.columns and "value" in df.columns:
            sub = df[df["metric"].astype(str) == tok]
            if len(sub) > 0:
                resolved[tok] = _format_value(sub["value"].iloc[0], bind.get("format"))
        elif tok in param_map and param_map[tok] is not None:
            resolved[tok] = str(param_map[tok])
    if not resolved:
        return False
    node["text"] = _NARRATIVE_PLACEHOLDER_RE.sub(lambda m: resolved.get(m.group(1), m.group(0)), template)
    log.append(f"[bind] narrative {node.get('name')!r} resolved {sorted(resolved.keys())}")
    return True


def _bind_node(
    node: dict[str, Any],
    datasets: dict[str, Any],
    log: list[str],
    metrics: dict[str, dict[str, Any]] | None = None,
    *,
    param_map: dict[str, Any] | None = None,
    strict: bool = False,
) -> None:
    if node.get("type") == "group":
        for child in node.get("children") or []:
            _bind_node(child, datasets, log, metrics, param_map=param_map, strict=strict)
        return
    bind = node.get("bind")
    if not isinstance(bind, dict):
        return
    pmap = param_map or {}
    if bind.get("metric") and metrics:
        metric = metrics.get(str(bind["metric"]))
        if metric:
            ds_name = str(metric.get("dataset") or "")
            df = datasets.get(ds_name)
            if df is None:
                _handle_missing_binding(node, bind, f"metric {metric.get('id')!r} dataset {ds_name!r} not found", log, strict=strict)
                return
            df = _filter_dataframe(df, metric.get("filter") or bind.get("filter"), period=metric.get("period") or bind.get("period"), param_map=pmap)
            col = metric.get("measure") or metric.get("column") or None
            agg = str(metric.get("aggregate") or metric.get("agg") or "first")
            fmt = metric.get("format") or bind.get("format")
            val = _aggregate_series(df, col, agg, weight_column=metric.get("weight_column"))
            if _is_missing(val):
                _handle_missing_binding(node, bind, f"metric {metric.get('id')!r} returned empty", log, strict=strict)
                return
            node["text"] = _format_value(val, fmt)
            if node.get("type") == "kpi":
                node["value"] = val
            log.append(f"[bind] metric {metric.get('id')!r} <- {ds_name}.{col or '*'} ({agg}) = {node['text']}")
            return
        log.append(f"[bind] metric {bind.get('metric')!r} not found; falling back to dataset binding")
    ds_ref = bind.get("dataset") or bind.get("source")
    if not ds_ref:
        return
    ds_name = str(ds_ref)
    if ds_name not in datasets:
        _handle_missing_binding(node, bind, f"dataset {ds_name!r} not found", log, strict=strict)
        return
    df = _filter_dataframe(datasets[ds_name], bind.get("filter"), period=bind.get("period"), param_map=pmap)
    if df is None or len(df) == 0:
        _handle_missing_binding(node, bind, f"dataset {ds_name!r} produced 0 rows after filter", log, strict=strict)
        return
    ntype = node.get("type")
    if ntype in ("kpi", "text", "rect", "ellipse", "note"):
        if ntype in ("text", "note", "rect") and (bind.get("placeholders") or bind.get("template") or (not bind.get("column") and not bind.get("measure") and _NARRATIVE_PLACEHOLDER_RE.search(str(node.get("text") or "")))):
            if _bind_narrative_text(node, df, bind, pmap, log, strict=strict):
                return
        col = bind.get("measure") or bind.get("column")
        agg = str(bind.get("aggregate") or bind.get("agg") or "first")
        fmt = bind.get("format")
        val = _aggregate_series(df, col, agg, weight_column=bind.get("weight_column"))
        if _is_missing(val):
            _handle_missing_binding(node, bind, f"{ds_name}.{col or '*'} aggregated to missing", log, strict=strict)
            return
        node["text"] = _format_value(val, fmt)
        if ntype == "kpi":
            node["value"] = val
        log.append(f"[bind] {ntype} {node.get('name')!r} <- {ds_name}.{col or '*'} ({agg}) = {node['text']}")
    elif ntype == "table":
        req_cols = bind.get("columns")
        if isinstance(req_cols, list) and req_cols:
            cols = [c for c in req_cols if c in df.columns] or list(df.columns)
        else:
            cols = list(df.columns)
        limit = int(bind.get("limit") or 50)
        sub = df[cols].head(limit)
        node["columns"] = [str(c) for c in cols]
        node["rows"] = [[_clean_cell(v) for v in row] for row in sub.itertuples(index=False, name=None)]
        log.append(f"[bind] table {node.get('name')!r} <- {ds_name} ({len(node['rows'])} rows x {len(cols)} cols)")
    elif ntype == "chart":
        if bind.get("chartType"):
            node["chartType"] = str(bind["chartType"])
        x_col = bind.get("x") or bind.get("category") or bind.get("categoryColumn")
        if not x_col or x_col not in df.columns:
            x_col = df.columns[0]
        series_col = bind.get("series_col") or bind.get("group_by")
        y_measure = bind.get("measure") or bind.get("y") or bind.get("value_col")
        if series_col and series_col in df.columns:
            val_col = y_measure if (isinstance(y_measure, str) and y_measure in df.columns) else ("value" if "value" in df.columns else next((c for c in df.columns if c not in (x_col, series_col)), None))
            if val_col and val_col in df.columns:
                agg_fn = str(bind.get("aggregate") or bind.get("agg") or "sum").lower()
                if agg_fn == "avg":
                    agg_fn = "mean"
                piv = df.pivot_table(index=x_col, columns=series_col, values=val_col, aggfunc=agg_fn, sort=False)
                cats = [str(_clean_cell(v)) for v in piv.index.tolist()]
                # A gap stays None so renderers draw a break, never a zero bar.
                ser = [{"name": str(s), "values": [None if _is_missing(v) else as_number(v) for v in piv[s].tolist()]} for s in piv.columns]
                node["categories"] = cats
                node["series"] = ser
                node["data"] = {"categories": cats, "series": ser}
                log.append(f"[bind] tidy chart {node.get('name')!r} <- {ds_name} ({len(cats)} cats, {len(ser)} series)")
                return
        y_spec = bind.get("y") or bind.get("series") or bind.get("valueColumns") or bind.get("measure")
        if isinstance(y_spec, str):
            y_cols = [y_spec]
        elif isinstance(y_spec, list):
            y_cols = [str(c) for c in y_spec]
        else:
            y_cols = [c for c in df.columns if c != x_col]
        y_cols = [c for c in y_cols if c in df.columns] or [c for c in df.columns if c != x_col][:1]
        limit = int(bind.get("limit") or 50)
        sub = df.head(limit)
        cats = [str(_clean_cell(v)) for v in sub[x_col].tolist()]
        series = []
        for yc in y_cols:
            vals = []
            for v in sub[yc].tolist():
                # Missing or unparseable stays None (a visible gap), never 0.0.
                vals.append(None if _is_missing(v) else as_number(v))
            series.append({"name": str(yc), "values": vals})
        node["categories"] = cats
        node["series"] = series
        node["data"] = {"categories": cats, "series": series}
        log.append(f"[bind] chart {node.get('name')!r} <- {ds_name} ({len(cats)} cats, {len(series)} series)")


def apply_bindings(
    blueprint: dict[str, Any],
    datasets: dict[str, Any],
    *,
    param_overrides: dict[str, Any] | None = None,
    log: list[str] | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Return a deep copy of blueprint with bound nodes populated from datasets."""
    bp = copy.deepcopy(blueprint)
    run_log = log if log is not None else []
    pmap = build_param_map(bp, param_overrides)
    metrics = {str(m.get("id")): m for m in (bp.get("metrics") or []) if isinstance(m, dict) and m.get("id")}
    if datasets or strict:
        for page in bp.get("pages") or []:
            for node in page.get("nodes") or []:
                if node.get("type") == "frame":
                    for child in node.get("children") or []:
                        _bind_node(child, datasets or {}, run_log, metrics, param_map=pmap, strict=strict)
                else:
                    _bind_node(node, datasets or {}, run_log, metrics, param_map=pmap, strict=strict)
    return substitute_blueprint_texts(bp, overrides=param_overrides)

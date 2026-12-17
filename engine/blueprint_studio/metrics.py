"""Certified metric definitions, computation, and lineage for Blueprint Studio.

Metrics are declared once in ``blueprint["metrics"]`` and can be bound to KPI
nodes with ``bind.metric``. Every computed value carries lineage back to the
published dataset, producing pipeline node, formula, owner, and refresh policy.
"""

from __future__ import annotations

from typing import Any

from .bind import _aggregate_series, _filter_dataframe, _format_value
from .model import build_param_map

VALID_AGGS = frozenset({"sum", "avg", "mean", "count", "min", "max", "first", "last"})
REQUIRED_METRIC_FIELDS = ("id", "label", "dataset", "agg", "format", "owner", "formula", "source", "refresh")


def normalize_metrics(blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a normalized list of metric definitions from a blueprint."""
    raw = blueprint.get("metrics") if isinstance(blueprint, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        metric = dict(item)
        metric["id"] = str(metric.get("id") or "").strip()
        metric["label"] = str(metric.get("label") or metric["id"])
        metric["dataset"] = str(metric.get("dataset") or "")
        metric["column"] = str(metric.get("column") or "")
        metric["agg"] = str(metric.get("agg") or "first").lower()
        metric["format"] = metric.get("format") if isinstance(metric.get("format"), dict) else str(metric.get("format") or "")
        metric["filter"] = metric.get("filter") if isinstance(metric.get("filter"), dict) else {}
        metric["period"] = metric.get("period")
        metric["weight_column"] = metric.get("weight_column")
        metric["owner"] = str(metric.get("owner") or "")
        metric["formula"] = str(metric.get("formula") or "")
        metric["source"] = str(metric.get("source") or "")
        metric["refresh"] = str(metric.get("refresh") or "")
        out.append(metric)
    return out


def _published_nodes(blueprint: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for node in (blueprint.get("pipeline") or {}).get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if node.get("kind") == "publish" and node.get("op") == "dataset":
            out[str(node.get("name") or "")] = node
    return out


def _lineage_for(blueprint: dict[str, Any], metric: dict[str, Any]) -> dict[str, Any]:
    node = _published_nodes(blueprint).get(str(metric.get("dataset") or ""))
    lineage = {
        "dataset": metric.get("dataset"),
        "column": metric.get("column"),
        "agg": metric.get("agg"),
        "formula": metric.get("formula"),
        "source": metric.get("source"),
        "owner": metric.get("owner"),
        "refresh": metric.get("refresh"),
    }
    if node is not None:
        lineage["pipelineNode"] = {
            "id": node.get("id"),
            "name": node.get("name"),
            "kind": node.get("kind"),
            "op": node.get("op"),
            "config": node.get("config") or {},
        }
    return lineage


def validate_metrics(
    blueprint: dict[str, Any],
    datasets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate metric definitions and, when supplied, their dataset columns."""
    metrics = normalize_metrics(blueprint)
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    seen: set[str] = set()
    published = _published_nodes(blueprint)

    for metric in metrics:
        mid = metric["id"]
        if not mid:
            errors.append({"code": "missing_id", "message": "Metric is missing an id."})
            continue
        if mid in seen:
            errors.append({"code": "duplicate_id", "metric": mid, "message": f"Duplicate metric id {mid!r}."})
        seen.add(mid)
        for field in REQUIRED_METRIC_FIELDS:
            if not str(metric.get(field) or "").strip():
                warnings.append(
                    {"code": f"missing_{field}", "metric": mid, "message": f"Metric {mid!r} has no {field}."}
                )
        agg = str(metric.get("agg") or "first").lower()
        if agg not in VALID_AGGS:
            errors.append({"code": "bad_agg", "metric": mid, "message": f"Metric {mid!r} has invalid agg {agg!r}."})
        ds_name = metric["dataset"]
        if ds_name and ds_name not in published:
            warnings.append(
                {
                    "code": "unpublished_dataset",
                    "metric": mid,
                    "message": f"Metric {mid!r} references unpublished dataset {ds_name!r}.",
                }
            )
        if datasets is not None and ds_name:
            if ds_name not in datasets:
                errors.append(
                    {"code": "missing_dataset", "metric": mid, "message": f"Dataset {ds_name!r} was not produced."}
                )
            else:
                df = datasets[ds_name]
                column = metric["column"]
                if agg != "count" and column and column not in df.columns:
                    errors.append(
                        {
                            "code": "missing_column",
                            "metric": mid,
                            "message": f"Column {column!r} is absent from dataset {ds_name!r}.",
                        }
                    )
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "count": len(metrics),
        "metrics": metrics,
    }


def compute_metrics(
    blueprint: dict[str, Any],
    datasets: dict[str, Any],
    *,
    param_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute every metric and return values, status, and lineage."""
    results: dict[str, Any] = {}
    for metric in normalize_metrics(blueprint):
        mid = metric["id"]
        if not mid:
            continue
        ds_name = metric["dataset"]
        df = datasets.get(ds_name)
        lineage = _lineage_for(blueprint, metric)
        if df is None:
            results[mid] = {
                "id": mid,
                "label": metric["label"],
                "value": None,
                "formatted": "—",
                "status": "missing",
                "lineage": lineage,
            }
            continue
        pmap = build_param_map(blueprint, param_overrides)
        filtered_df = _filter_dataframe(df, metric.get("filter"), period=metric.get("period"), param_map=pmap)
        value = _aggregate_series(
            filtered_df,
            metric.get("measure") or metric["column"] or None,
            metric.get("aggregate") or metric["agg"],
            weight_column=metric.get("weight_column"),
        )
        formatted = _format_value(value, metric["format"])
        status = "ok"
        try:
            numeric = float(value)
            if metric.get("warnBelow") is not None and numeric < float(metric["warnBelow"]):
                status = "warn"
            if metric.get("warnAbove") is not None and numeric > float(metric["warnAbove"]):
                status = "warn"
        except (TypeError, ValueError):
            pass
        results[mid] = {
            "id": mid,
            "label": metric["label"],
            "value": value,
            "formatted": formatted,
            "status": status,
            "target": metric.get("target"),
            "lineage": lineage,
        }
    return results


def metric_prompt_context(
    blueprint: dict[str, Any],
    datasets: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return metric definitions with optional computed values for AI prompts."""
    computed = compute_metrics(blueprint, datasets or {})
    context: list[dict[str, Any]] = []
    for metric in normalize_metrics(blueprint):
        entry = dict(metric)
        if metric["id"] in computed:
            entry["computed"] = computed[metric["id"]]
        context.append(entry)
    return context

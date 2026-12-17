"""Scenario comparison and reusable design template libraries.

Both features are local, file-based, and stored under the workspace so they
travel with the same governance model as blueprints and workflows.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .metrics import compute_metrics
from .model import normalize_blueprint, slugify
from .workspace_lock import workspace_lock, write_json_atomic


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dataset_fingerprint(df: Any) -> dict[str, Any]:
    try:
        payload = df.to_json(orient="split", date_format="iso", default_handler=str)
    except Exception:
        payload = str(df)
    return {
        "rows": len(df),
        "columns": [str(c) for c in list(df.columns)],
        "sha256": _sha256_text(payload),
    }


def _scenario_dir(workspace_dir: str | Path, slug: str) -> Path:
    root = Path(workspace_dir).expanduser().resolve()
    target = (root / "scenarios" / slugify(slug)).resolve()
    if root not in target.parents:
        raise ValueError("Invalid scenario path.")
    return target


def capture_scenario(
    blueprint: dict[str, Any],
    datasets: dict[str, Any],
    *,
    workspace_dir: str | Path,
    name: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Capture parameters, dataset fingerprints, and metric values for comparison."""
    bp = normalize_blueprint(blueprint)
    slug = slugify(bp["meta"]["slug"])
    label = str(name or "").strip()
    if not label:
        raise ValueError("Scenario name is required.")
    directory = _scenario_dir(workspace_dir, slug)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    scenario_id = f"{stamp}_{slugify(label)[:24]}"
    record = {
        "schema": "blueprint-studio/scenario/1",
        "id": scenario_id,
        "slug": slug,
        "name": label,
        "createdAt": _utc_now(),
        "blueprintSha256": _sha256_text(json.dumps(bp, sort_keys=True, ensure_ascii=False)),
        "params": dict(params or {}),
        "datasets": {str(k): _dataset_fingerprint(v) for k, v in (datasets or {}).items()},
        "metrics": compute_metrics(bp, datasets or {}),
    }
    path = directory / f"{scenario_id}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return record


def list_scenarios(workspace_dir: str | Path, slug: str) -> list[dict[str, Any]]:
    directory = _scenario_dir(workspace_dir, slug)
    if not directory.is_dir():
        return []
    out = []
    for path in directory.glob("*.json"):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return sorted(out, key=lambda item: str(item.get("createdAt") or ""), reverse=True)


def compare_scenarios(
    workspace_dir: str | Path,
    slug: str,
    left_id: str,
    right_id: str,
) -> dict[str, Any]:
    """Compare two captured scenarios and return metric/parameter/dataset deltas."""
    scenarios = {s.get("id"): s for s in list_scenarios(workspace_dir, slug)}
    if left_id not in scenarios or right_id not in scenarios:
        raise FileNotFoundError("Both scenario ids must exist for this blueprint.")
    left, right = scenarios[left_id], scenarios[right_id]
    metric_ids = sorted(set(left.get("metrics") or {}) | set(right.get("metrics") or {}))
    metric_diff: dict[str, Any] = {}
    for mid in metric_ids:
        lval = (left.get("metrics") or {}).get(mid, {}).get("value")
        rval = (right.get("metrics") or {}).get(mid, {}).get("value")
        delta = None
        pct = None
        try:
            if lval is not None and rval is not None:
                delta = float(rval) - float(lval)
                if float(lval) != 0:
                    pct = delta / abs(float(lval))
        except (TypeError, ValueError):
            pass
        metric_diff[mid] = {
            "label": (right.get("metrics") or {}).get(mid, {}).get("label")
            or (left.get("metrics") or {}).get(mid, {}).get("label")
            or mid,
            "left": lval,
            "right": rval,
            "delta": delta,
            "pctChange": pct,
            "leftFormatted": (left.get("metrics") or {}).get(mid, {}).get("formatted"),
            "rightFormatted": (right.get("metrics") or {}).get(mid, {}).get("formatted"),
        }
    param_keys = sorted(set(left.get("params") or {}) | set(right.get("params") or {}))
    param_diff = {
        key: {"left": (left.get("params") or {}).get(key), "right": (right.get("params") or {}).get(key)}
        for key in param_keys
        if (left.get("params") or {}).get(key) != (right.get("params") or {}).get(key)
    }
    dataset_keys = sorted(set(left.get("datasets") or {}) | set(right.get("datasets") or {}))
    dataset_diff = {
        key: {"left": (left.get("datasets") or {}).get(key), "right": (right.get("datasets") or {}).get(key)}
        for key in dataset_keys
        if (left.get("datasets") or {}).get(key) != (right.get("datasets") or {}).get(key)
    }
    return {
        "ok": True,
        "slug": slug,
        "left": {"id": left_id, "name": left.get("name"), "createdAt": left.get("createdAt")},
        "right": {"id": right_id, "name": right.get("name"), "createdAt": right.get("createdAt")},
        "metrics": metric_diff,
        "params": param_diff,
        "datasets": dataset_diff,
    }


def _templates_dir(workspace_dir: str | Path) -> Path:
    root = Path(workspace_dir).expanduser().resolve()
    target = (root / "templates").resolve()
    if root not in target.parents:
        raise ValueError("Invalid template path.")
    return target


def save_template(
    workspace_dir: str | Path,
    name: str,
    frame: dict[str, Any],
    *,
    description: str = "",
) -> dict[str, Any]:
    """Save a reusable frame template and return its index record."""
    label = str(name or "").strip()
    if not label:
        raise ValueError("Template name is required.")
    if not isinstance(frame, dict) or frame.get("type") != "frame":
        raise ValueError("Template must be a frame object.")
    directory = _templates_dir(workspace_dir)
    directory.mkdir(parents=True, exist_ok=True)
    template_id = slugify(label)
    record = {
        "id": template_id,
        "name": label,
        "description": str(description or ""),
        "createdAt": _utc_now(),
        "frame": copy.deepcopy(frame),
    }
    # The exists()-scan and the write must be one critical section, or two
    # saving the same label both pick the same suffix and one overwrites the other.
    with workspace_lock(directory):
        path = directory / f"{template_id}.json"
        suffix = 2
        while path.exists():
            record["id"] = f"{template_id}_{suffix}"
            path = directory / f"{record['id']}.json"
            suffix += 1
        write_json_atomic(path, record)
    return record


def list_templates(workspace_dir: str | Path) -> list[dict[str, Any]]:
    directory = _templates_dir(workspace_dir)
    if not directory.is_dir():
        return []
    out = []
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            out.append({k: v for k, v in data.items() if k != "frame"})
        except (OSError, json.JSONDecodeError):
            continue
    return sorted(out, key=lambda item: str(item.get("createdAt") or ""), reverse=True)


def load_template(workspace_dir: str | Path, template_id: str) -> dict[str, Any]:
    directory = _templates_dir(workspace_dir)
    safe_id = slugify(template_id)
    path = (directory / f"{safe_id}.json").resolve()
    if path.parent != directory or not path.is_file():
        raise FileNotFoundError(f"Template {template_id!r} not found.")
    return json.loads(path.read_text(encoding="utf-8"))

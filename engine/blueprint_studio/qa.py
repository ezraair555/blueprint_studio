"""Document quality assurance for Blueprint Studio.

Runs structural, data, narrative, accessibility, and output checks so a build
is not merely attractive but trustworthy and reproducible.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .metrics import compute_metrics, validate_metrics
from .model import relative_luminance, resolve_color

_NUM_RE = re.compile(r"(?<![\w.])[-+]?\$?\d[\d,]*(?:\.\d+)?%?")
_YEAR_RE = re.compile(r"^(?:19|20|21)\d{2}$")


def _walk(nodes: Iterable[dict[str, Any]], page: dict[str, Any], frame: dict[str, Any] | None = None):
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        yield page, frame, node
        if isinstance(node.get("children"), list):
            yield from _walk(node.get("children") or [], page, frame)


def _iter_nodes(bp: dict[str, Any]):
    for page in bp.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for node in page.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "frame":
                yield from _walk(node.get("children") or [], page, node)
            else:
                yield page, None, node


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _contrast(fg: str | None, bg: str | None) -> float | None:
    if not fg or not bg:
        return None
    try:
        l1 = relative_luminance(fg)
        l2 = relative_luminance(bg)
    except Exception:
        return None
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _allowed_numbers(bp: dict[str, Any], datasets: dict[str, Any] | None) -> set[float]:
    values: set[float] = set()
    for metric in bp.get("metrics") or []:
        if not isinstance(metric, dict):
            continue
        for key in ("target", "warnBelow", "warnAbove"):
            try:
                if metric.get(key) is not None:
                    values.add(float(metric[key]))
            except (TypeError, ValueError):
                pass
    for param in bp.get("params") or []:
        if isinstance(param, dict):
            try:
                values.add(float(param.get("default")))
            except (TypeError, ValueError):
                pass
    if datasets:
        computed = compute_metrics(bp, datasets)
        for item in computed.values():
            try:
                if item.get("value") is not None:
                    values.add(float(item["value"]))
            except (TypeError, ValueError):
                pass
        for df in datasets.values():
            try:
                for col in list(df.columns)[:50]:
                    series = df[col].dropna().head(1000)
                    for val in series:
                        try:
                            values.add(float(val))
                        except (TypeError, ValueError):
                            continue
            except Exception:
                continue
    return values


def _number_is_allowed(number: float, allowed: set[float]) -> bool:
    if not allowed:
        return True
    for candidate in allowed:
        if math.isclose(number, candidate, rel_tol=0.01, abs_tol=0.01):
            return True
    return False


def run_document_qa(
    blueprint: dict[str, Any],
    datasets: dict[str, Any] | None = None,
    outputs: list[dict[str, Any]] | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run structural, data, narrative, accessibility, and output checks."""
    checks: list[dict[str, Any]] = []

    def add(severity: str, cid: str, message: str, **extra: Any) -> None:
        item = {"id": cid, "severity": severity, "message": message}
        item.update(extra)
        checks.append(item)

    frames = [
        (page, node)
        for page in blueprint.get("pages") or []
        for node in page.get("nodes") or []
        if isinstance(node, dict) and node.get("type") == "frame"
    ]
    if not frames:
        add("error", "no_frames", "Blueprint has no frame artboards; nothing will export.")

    for page, frame in frames:
        children = frame.get("children") or []
        if not children:
            add("warn", "empty_frame", f"Frame {frame.get('name')!r} is empty.", node=frame.get("id"))
        fw, fh = _num(frame.get("w"), 1), _num(frame.get("h"), 1)
        for _, _, node in _walk(children, page, frame):
            nid = node.get("id")
            x, y = _num(node.get("x")), _num(node.get("y"))
            w, h = _num(node.get("w")), _num(node.get("h"))
            if x < 0 or y < 0 or x + w > fw + 1 or y + h > fh + 1:
                add(
                    "warn",
                    "node_outside_frame",
                    f"Layer {node.get('name') or nid!r} extends beyond frame {frame.get('name')!r}.",
                    node=nid,
                )
            ntype = node.get("type")
            if ntype in {"text", "rect", "ellipse", "note"}:
                text = str(node.get("text") or "")
                if text:
                    font_size = _num(node.get("fontSize"), 16.0)
                    line_height = _num(node.get("lineHeight"), 1.25)
                    chars_per_line = max(1.0, w / max(1.0, font_size * 0.55))
                    lines = sum(max(1, math.ceil(len(line) / chars_per_line)) for line in text.splitlines())
                    needed = lines * font_size * line_height
                    if h > 0 and needed > h * 1.35:
                        add(
                            "warn",
                            "text_overflow_risk",
                            f"Layer {node.get('name') or nid!r} may overflow its text box ({lines} lines).",
                            node=nid,
                        )
                    if font_size < 12:
                        add(
                            "warn",
                            "small_text",
                            f"Layer {node.get('name') or nid!r} uses {font_size:.1f}px text (<9pt).",
                            node=nid,
                        )
                    fg = resolve_color(node.get("color") or "token:text", blueprint.get("theme") or {})
                    bg = resolve_color(node.get("fill") or "token:background", blueprint.get("theme") or {})
                    ratio = _contrast(fg, bg)
                    if ratio is not None and ratio < 4.5:
                        add(
                            "warn",
                            "low_contrast",
                            f"Layer {node.get('name') or nid!r} contrast is {ratio:.2f}:1 (<4.5:1).",
                            node=nid,
                        )
            if ntype == "table":
                rows = node.get("rows") or []
                font_size = _num(node.get("fontSize"), 13.33)
                row_h = max(18.0, font_size * 1.5 + 8.0)
                available = max(0.0, h - 28.0)
                if rows and len(rows) * row_h > available * 1.25:
                    add(
                        "warn",
                        "table_clipping_risk",
                        f"Table {node.get('name') or nid!r} has {len(rows)} rows that may clip in {h:.0f}px.",
                        node=nid,
                    )
            if ntype in {"image", "icon"} and not str(node.get("name") or "").strip():
                add("warn", "missing_alt_text", "Image/icon has no descriptive name.", node=nid)

    for _, _, node in _iter_nodes(blueprint):
        ntype = node.get("type")
        bind = node.get("bind") if isinstance(node.get("bind"), dict) else {}
        if ntype in {"kpi", "table", "chart"}:
            if not bind.get("dataset") and not bind.get("metric"):
                add(
                    "warn",
                    "unbound_data_widget",
                    f"{ntype} {node.get('name') or node.get('id')!r} has no dataset binding.",
                    node=node.get("id"),
                )
            ds_name = bind.get("dataset")
            if ds_name and datasets is not None and ds_name not in datasets:
                add(
                    "error",
                    "missing_dataset",
                    f"Bound dataset {ds_name!r} was not produced.",
                    node=node.get("id"),
                )
        ai = node.get("aiText") if isinstance(node.get("aiText"), dict) else {}
        if ai.get("enabled"):
            if not str(node.get("text") or "").strip():
                add(
                    "warn",
                    "ai_fallback_empty",
                    f"AI-enabled layer {node.get('name') or node.get('id')!r} has no fallback text.",
                    node=node.get("id"),
                )
            if ai.get("citationsRequired") and not ai.get("citations"):
                add(
                    "warn",
                    "missing_citations",
                    f"AI-enabled layer {node.get('name') or node.get('id')!r} has no citations.",
                    node=node.get("id"),
                )

    metric_report = validate_metrics(blueprint, datasets)
    for err in metric_report["errors"]:
        add("error", f"metric_{err['code']}", err["message"], metric=err.get("metric"))
    for warn in metric_report["warnings"]:
        add("warn", f"metric_{warn['code']}", warn["message"], metric=warn.get("metric"))

    if datasets is not None:
        for name, df in datasets.items():
            try:
                if len(df) == 0:
                    add("warn", "empty_dataset", f"Published dataset {name!r} is empty.", dataset=name)
            except Exception:
                add("warn", "invalid_dataset", f"Published dataset {name!r} is not readable.", dataset=name)
        allowed = _allowed_numbers(blueprint, datasets)
        for _, _, node in _iter_nodes(blueprint):
            ai = node.get("aiText") if isinstance(node.get("aiText"), dict) else {}
            if not ai.get("enabled"):
                continue
            text = str(node.get("text") or "")
            for match in _NUM_RE.finditer(text):
                raw = match.group(0)
                if _YEAR_RE.match(raw.strip("$%")):
                    continue
                cleaned = raw.replace("$", "").replace(",", "").replace("%", "")
                try:
                    number = float(cleaned)
                except ValueError:
                    continue
                if not _number_is_allowed(number, allowed):
                    add(
                        "warn",
                        "unsupported_numeric_claim",
                        f"AI text {node.get('name') or node.get('id')!r} contains {raw!r}, which is not in the certified values.",
                        node=node.get("id"),
                    )

    if outputs:
        for out in outputs:
            raw_path = out.get("path") if isinstance(out, dict) else None
            if not raw_path:
                continue
            path = Path(raw_path)
            if not path.is_file() or path.stat().st_size == 0:
                add("error", "missing_output", f"Output file is missing or empty: {path.name}.")

    errors = sum(1 for c in checks if c["severity"] == "error")
    warnings = sum(1 for c in checks if c["severity"] == "warn")
    score = max(0, 100 - errors * 12 - warnings * 3)
    status = "fail" if errors else ("warn" if warnings else "pass")
    return {
        "ok": errors == 0,
        "status": status,
        "score": score,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }

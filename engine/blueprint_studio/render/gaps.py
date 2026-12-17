"""Honest handling of missing chart values.

A missing measurement and a measured zero are different facts. Before this
module, ``bind.py`` coerced every gap to ``0.0`` and the renderers re-applied
``float(v or 0)``, so a missing cell rendered as a real bar of height zero and
a gap in a line chart silently pulled the trend toward zero.

The rule here is narrow and deliberately blunt:

* A value that is ``None`` or a non-finite float is a **gap**.
* A gap contributes nothing to axis scaling.
* A gap is **not** drawn: no bar, no slice, no line vertex, no point.
* A gap is **visible**: an em dash replaces the printed value wherever labels
  are shown, and a line/area chart breaks its stroke across the gap instead of
  bridging it.

Nothing here invents a number. Callers that genuinely want zero fill must do it
explicitly, on purpose, at the source.
"""

from __future__ import annotations

import math
from typing import Any

#: Rendered in place of a missing numeric label.
GAP_LABEL = "\u2014"


def is_gap(value: Any) -> bool:
    """True when ``value`` represents a missing measurement rather than a number."""
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, int):
        return False
    try:
        f = float(value)
    except (TypeError, ValueError):
        return True
    return math.isnan(f) or math.isinf(f)


def as_number(value: Any) -> float | None:
    """Return ``value`` as a finite float, or ``None`` when it is not a number.

    ``None`` means "not a usable measurement", which is broader than
    :func:`is_gap`: a boolean is not a gap (it is *present*), but it is also not
    a measurement, so it maps to ``None`` here rather than silently becoming
    0.0/1.0 and charting a boolean column as if it were a magnitude.
    """
    if is_gap(value) or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def finite_values(values: Any) -> list[float]:
    """The finite entries of ``values``, in order, with gaps dropped."""
    out: list[float] = []
    for v in values or []:
        f = as_number(v)
        if f is not None:
            out.append(f)
    return out


def axis_bounds(values: Any) -> tuple[float, float]:
    """``(min, max)`` over the finite entries, always including zero.

    Falls back to a unit span when every entry is a gap, so a fully empty
    series still produces a drawable axis instead of dividing by zero.
    """
    finite = finite_values(values)
    if not finite:
        return 0.0, 1.0
    return min(0.0, min(finite)), max(finite)


def label_for(value: Any, fmt: Any) -> str:
    """Format ``value`` with ``fmt``, or return :data:`GAP_LABEL` for a gap."""
    f = as_number(value)
    if f is None:
        return GAP_LABEL
    return fmt(f)


def segments(values: Any) -> list[list[tuple[int, float]]]:
    """Split ``values`` into runs of consecutive present points.

    Each run is a ``[(index, value), ...]`` list. A line or area chart draws one
    polyline per run, which leaves a real break where data is missing.
    """
    runs: list[list[tuple[int, float]]] = []
    current: list[tuple[int, float]] = []
    for idx, raw in enumerate(values or []):
        f = as_number(raw)
        if f is None:
            if current:
                runs.append(current)
                current = []
            continue
        current.append((idx, f))
    if current:
        runs.append(current)
    return runs


def fmt_delta(value: Any) -> str:
    """Format a KPI delta value without leaking nan / inf text.

    Returns an empty string for absent values (None or blank),
    GAP_LABEL for non-finite numbers or literal nan/inf strings,
    and the cleaned string otherwise.
    """
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value):
            return GAP_LABEL
        return f"{value:g}"
    s = str(value).strip()
    if not s:
        return ""
    if s.lower() in {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}:
        return GAP_LABEL
    return s

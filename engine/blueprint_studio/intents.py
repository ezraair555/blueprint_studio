"""Deterministic build-time handling for supported AI/Developer Intent notes.

The ``intent`` field is exported to ``BLUEPRINT.md`` for humans and agents. A
build cannot execute arbitrary natural language, but it can honor a small set
of explicit, repeatable instructions. Unsupported intents are left untouched
and reported in the build log rather than silently ignored.
"""

from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any

_FONT_RE = re.compile(
    r"\bfont(?:\s+family)?(?:\s+on\s+this\s+page)?\s*(?:to|as|is|:)\s*([A-Za-z][A-Za-z0-9 .+&-]*?)"
    r"(?=\s+and\b|\s+with\b|[,;.]|$)",
    re.IGNORECASE,
)
_SIZE_RE = re.compile(
    r"\b(?:font\s*size|size)\s*(?:to|of|is|:)?\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_CHART_RE = re.compile(
    r"\breplace\s+(?:this\s+)?chart\s+with\s+(?:a\s+)?(?:new\s+)?chart\s+"
    r"(?:of|on|for)\s+(.+?)(?:\s+(?:from|for)\s+(\d{4})\s*[-–]\s*(\d{4}))?\s*[.!]?\s*$",
    re.IGNORECASE,
)

_TEXT_TYPES = {"text", "rect", "ellipse", "note"}
_CPI_DATA = Path(__file__).resolve().parent / "data" / "philadelphia_cpi.json"
_VISUAL_TYPES = {"image", "chart"}


def is_deterministic_chart_topic(topic: str) -> bool:
    """Return True when the built-in chart generator can satisfy ``topic``."""
    lowered = str(topic or "").lower()
    return "cpi" in lowered and "philadelphia" in lowered


def visual_intent_status(node: dict[str, Any]) -> str:
    """Classify an image/chart intent for UI, markdown, and agent queues.

    ``build`` means the deterministic Build handler can apply the intent;
    ``ai`` means the node needs an AI-generated visual; ``applied`` means a
    previous build already replaced it; empty means no visual intent.
    """
    if not isinstance(node, dict) or str(node.get("type") or "") not in _VISUAL_TYPES:
        return ""
    if str(node.get("intentStatus") or "").lower() == "applied":
        return "applied"
    intent = str(node.get("intent") or "").strip()
    if not intent:
        return ""
    match = _CHART_RE.search(intent)
    if match and is_deterministic_chart_topic(match.group(1)):
        return "build"
    return "ai"


def _walk(nodes: list[dict[str, Any]]):
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        yield node
        yield from _walk(node.get("children") or [])


def _canonical_family(family: str) -> str:
    cleaned = " ".join(str(family or "").split()).strip()
    if cleaned.lower() in {"century gothic", "century new gothic"}:
        return "Century New Gothic"
    return cleaned


def _font_size_fits(node: dict[str, Any], size: float) -> bool:
    text = str(node.get("text") or "")
    if not text:
        return True
    width = max(1.0, float(node.get("w") or 0))
    height = max(1.0, float(node.get("h") or 0))
    chars_per_line = max(1, int(width / max(1.0, size * 0.52)))
    lines = 0
    for paragraph in text.split("\n"):
        lines += max(1, math.ceil(len(paragraph) / chars_per_line))
    needed = lines * size * 1.25 + 4
    return needed <= height + 1


def _apply_font_instruction(
    frame: dict[str, Any],
    instruction: str,
) -> tuple[bool, int, int]:
    """Apply family page-wide; apply size only where the existing box fits it."""
    family_match = _FONT_RE.search(instruction)
    size_match = _SIZE_RE.search(instruction)
    if not family_match and not size_match:
        return False, 0, 0
    family = _canonical_family(family_match.group(1)) if family_match else None
    size = float(size_match.group(1)) if size_match else None
    changed = False
    size_applied = 0
    size_skipped = 0
    for node in _walk(frame.get("children") or []):
        if node.get("type") not in _TEXT_TYPES:
            continue
        if family:
            node["fontFamily"] = family
            changed = True
        if size is not None:
            if _font_size_fits(node, size):
                node["fontSize"] = size
                size_applied += 1
                changed = True
            else:
                size_skipped += 1
    return changed, size_applied, size_skipped


def _fit_text_boxes_to_font(frame: dict[str, Any], log: list[str]) -> None:
    """Shrink text only when a font-family change would otherwise clip it."""
    try:
        from .render.pdfwriter import resolve_pdf_font, wrap_text
    except Exception:
        return

    reduced = 0
    for node in _walk(frame.get("children") or []):
        if node.get("type") not in _TEXT_TYPES:
            continue
        text = str(node.get("text") or "")
        if not text:
            continue
        original = float(node.get("fontSize") or 15)
        size = original
        family = str(node.get("fontFamily") or "Calibri")
        pdf_font = resolve_pdf_font(
            family,
            bold=int(node.get("fontWeight") or 400) >= 600,
            italic=bool(node.get("italic")),
        )
        max_width_pt = max(4.0, (float(node.get("w") or 0) - 4) * 0.75)
        height = max(1.0, float(node.get("h") or 0))
        while size > 8:
            size_pt = size * 0.75
            lines = wrap_text(text, pdf_font, size_pt, max_width_pt)
            needed = len(lines) * size * 1.25 + 4
            if needed <= height + 1:
                break
            size -= 0.5
        if size < original:
            node["fontSize"] = max(8, round(size * 2) / 2)
            reduced += 1
    if reduced:
        log.append(
            f"[intents] Reduced font size on {reduced} text box(es) to prevent clipping "
            "after the family change; positions were preserved."
        )


def _load_cpi_observations() -> dict[str, Any]:
    try:
        return json.loads(_CPI_DATA.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _replace_chart(
    node: dict[str, Any],
    topic: str,
    start_year: int | None,
    end_year: int | None,
    log: list[str],
    *,
    font_family: str | None = None,
) -> bool:
    if not is_deterministic_chart_topic(topic):
        log.append(f"[intents] Unsupported chart replacement {topic!r}; left unchanged.")
        return False
    payload = _load_cpi_observations()
    observations = payload.get("observations") or []
    if not observations:
        log.append("[intents] Philadelphia CPI data is unavailable; chart left unchanged.")
        return False
    start = start_year or min(int(item["year"]) for item in observations)
    end = end_year or max(int(item["year"]) for item in observations)
    selected = [item for item in observations if start <= int(item["year"]) <= end]
    if not selected:
        log.append(f"[intents] No CPI observations for {start}–{end}; chart left unchanged.")
        return False
    by_year: dict[int, list[float]] = {}
    for item in selected:
        by_year.setdefault(int(item["year"]), []).append(float(item["value"]))
    categories = [str(year) for year in sorted(by_year)]
    values = [round(sum(by_year[year]) / len(by_year[year]), 1) for year in sorted(by_year)]
    y_min = max(0, math.floor((min(values) - 5) / 20) * 20)
    y_max = math.ceil((max(values) + 5) / 20) * 20
    replacement = {
        "id": node.get("id"),
        "type": "chart",
        "name": f"Philadelphia CPI-U ({start}–{end})",
        "x": node.get("x", 0),
        "y": node.get("y", 0),
        "w": node.get("w", 600),
        "h": node.get("h", 340),
        "fill": node.get("fill", "token:background"),
        "stroke": node.get("stroke", "token:border"),
        "radius": node.get("radius", 8),
        "text": f"Philadelphia CPI-U ({start}–{end})",
        "chartType": "line",
        "showLegend": False,
        "showValues": True,
        "fontFamily": font_family,
        "yMin": y_min,
        "yMax": y_max,
        "data": {
            "categories": categories,
            "series": [
                {
                    "name": "Annual avg CPI-U (1982–84=100)",
                    "values": values,
                    "color": "#C8102E",
                }
            ],
        },
        "intent": "",
        "intentStatus": "applied",
        "source": "U.S. Bureau of Labor Statistics, series CUURS12BSA0",
    }
    node.clear()
    node.update(replacement)
    log.append(
        f"[intents] Replaced chart with Philadelphia CPI-U {start}–{end} "
        f"({len(categories)} annual averages; BLS CUURS12BSA0)."
    )
    return True


def _update_cpi_source_note(frame: dict[str, Any]) -> None:
    """Replace the old chart source and give the note enough room to render."""
    for candidate in _walk(frame.get("children") or []):
        if candidate.get("type") != "text":
            continue
        if not str(candidate.get("text") or "").strip().lower().startswith("source:"):
            continue
        candidate["text"] = "Source: U.S. Bureau of Labor Statistics, series CUURS12BSA0."
        candidate["name"] = "Source: BLS CPI-U"
        candidate["w"] = max(float(candidate.get("w") or 0), 600)
        candidate["h"] = max(float(candidate.get("h") or 0), 20)
        if candidate.get("fontSize"):
            candidate["fontSize"] = min(float(candidate["fontSize"]), 10)


def _apply_chart_instruction(
    frame: dict[str, Any],
    instruction: str,
    log: list[str],
    *,
    target: dict[str, Any] | None = None,
) -> bool:
    match = _CHART_RE.search(instruction.strip())
    if not match:
        return False
    topic = match.group(1).strip()
    start = int(match.group(2)) if match.group(2) else None
    end = int(match.group(3)) if match.group(3) else None
    font_family = next(
        (
            str(node.get("fontFamily"))
            for node in _walk(frame.get("children") or [])
            if node.get("type") in _TEXT_TYPES and node.get("fontFamily")
        ),
        None,
    )
    replaced = False
    if target is not None and target.get("type") in {"image", "chart"}:
        replaced = _replace_chart(target, topic, start, end, log, font_family=font_family)
    else:
        for node in _walk(frame.get("children") or []):
            if node.get("type") in {"image", "chart"}:
                replaced = _replace_chart(node, topic, start, end, log, font_family=font_family)
                break
    if replaced:
        _update_cpi_source_note(frame)
    return replaced
    log.append("[intents] Chart replacement requested but no chart/image object was found.")
    return False


def _apply_visual_intents_in_place(
    blueprint: dict[str, Any],
    log: list[str],
) -> list[dict[str, Any]]:
    """Apply supported visual intents in place and report each one."""
    report: list[dict[str, Any]] = []
    for page in blueprint.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for frame in page.get("nodes") or []:
            if not isinstance(frame, dict) or frame.get("type") != "frame":
                continue

            # Frame-level and sticky-note instructions target the first visual.
            frame_instructions: list[str] = []
            if frame.get("intent"):
                frame_instructions.append(str(frame.get("intent") or ""))
            for node in _walk(frame.get("children") or []):
                if node.get("type") == "note":
                    if node.get("text"):
                        frame_instructions.append(str(node.get("text") or ""))
                    if node.get("intent"):
                        frame_instructions.append(str(node.get("intent") or ""))
            for instruction in frame_instructions:
                if not _CHART_RE.search(instruction.strip()):
                    continue
                target = next(
                    (
                        node
                        for node in _walk(frame.get("children") or [])
                        if node.get("type") in _VISUAL_TYPES
                    ),
                    None,
                )
                target_id = str(target.get("id") or "") if target is not None else ""
                applied = _apply_chart_instruction(frame, instruction, log)
                report.append(
                    {
                        "node_id": target_id,
                        "kind": "visual",
                        "status": "applied" if applied else "needs_ai",
                        "message": (
                            "Visual intent applied by Build."
                            if applied
                            else "Visual intent needs AI generation or supported data."
                        ),
                    }
                )

            for node in _walk(frame.get("children") or []):
                if node.get("type") not in _VISUAL_TYPES:
                    continue
                instruction = str(node.get("intent") or "").strip()
                if not instruction:
                    continue
                match = _CHART_RE.search(instruction)
                if match:
                    applied = _replace_chart(
                        node,
                        match.group(1).strip(),
                        int(match.group(2)) if match.group(2) else None,
                        int(match.group(3)) if match.group(3) else None,
                        log,
                        font_family=next(
                            (
                                str(candidate.get("fontFamily"))
                                for candidate in _walk(frame.get("children") or [])
                                if candidate.get("type") in _TEXT_TYPES and candidate.get("fontFamily")
                            ),
                            None,
                        ),
                    )
                    if applied:
                        _update_cpi_source_note(frame)
                    report.append(
                        {
                            "node_id": str(node.get("id") or ""),
                            "kind": "visual",
                            "status": "applied" if applied else "needs_ai",
                            "message": (
                                "Visual intent applied by Build."
                                if applied
                                else "Visual intent needs AI generation or supported data."
                            ),
                        }
                    )
                else:
                    report.append(
                        {
                            "node_id": str(node.get("id") or ""),
                            "kind": "visual",
                            "status": "needs_ai",
                            "message": "Visual intent queued for the AI workflow.",
                        }
                    )
    return report


def apply_visual_intents(
    blueprint: dict[str, Any],
    *,
    log: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return a copy with deterministic visual intents applied, plus a report."""
    run_log = log if log is not None else []
    result = copy.deepcopy(blueprint)
    report = _apply_visual_intents_in_place(result, run_log)
    return result, report



def apply_build_intents(
    blueprint: dict[str, Any],
    *,
    log: list[str] | None = None,
) -> dict[str, Any]:
    """Return a copy of ``blueprint`` with supported intent notes applied.

    Supported instructions are intentionally narrow and deterministic:
    ``update the font ... to X and make font size N`` and
    ``replace chart with a chart of CPI for Philadelphia from YYYY-YYYY``.
    Unsupported text remains in ``intent`` for the agent workflow and is noted
    in the build log.
    """
    run_log = log if log is not None else []
    result = copy.deepcopy(blueprint)
    for page in result.get("pages") or []:
        for frame in page.get("nodes") or []:
            if not isinstance(frame, dict) or frame.get("type") != "frame":
                continue
            font_instruction_applied = False
            frame_instructions: list[str] = []
            if frame.get("intent"):
                frame_instructions.append(str(frame.get("intent") or ""))
            for node in _walk(frame.get("children") or []):
                if node.get("type") == "note":
                    if node.get("text"):
                        frame_instructions.append(str(node.get("text") or ""))
                    if node.get("intent"):
                        frame_instructions.append(str(node.get("intent") or ""))
            for instruction in frame_instructions:
                if _FONT_RE.search(instruction) or _SIZE_RE.search(instruction):
                    changed, applied, skipped = _apply_font_instruction(frame, instruction)
                    if changed:
                        font_instruction_applied = True
                        run_log.append("[intents] Applied page font instruction.")
                    if skipped:
                        size_match = _SIZE_RE.search(instruction)
                        size_text = size_match.group(1) if size_match else "requested"
                        run_log.append(
                            f"[intents] Font size {size_text} skipped for {skipped} text box(es) "
                            "that would overflow; reflow them manually."
                        )

            for node in _walk(frame.get("children") or []):
                instruction = str(node.get("intent") or "")
                if not instruction:
                    continue
                if _FONT_RE.search(instruction) or _SIZE_RE.search(instruction):
                    changed, applied, skipped = _apply_font_instruction(frame, instruction)
                    if changed:
                        font_instruction_applied = True
                        run_log.append("[intents] Applied layer font instruction.")
                    if skipped:
                        size_match = _SIZE_RE.search(instruction)
                        size_text = size_match.group(1) if size_match else "requested"
                        run_log.append(
                            f"[intents] Font size {size_text} skipped for {skipped} text box(es) "
                            "that would overflow; reflow them manually."
                        )
            if font_instruction_applied:
                _fit_text_boxes_to_font(frame, run_log)
    _apply_visual_intents_in_place(result, run_log)
    return result

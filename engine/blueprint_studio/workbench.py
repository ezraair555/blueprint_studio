"""Workbench — template-first intake, AI data wiring, executable blueprints.

The Workbench keeps the artifact a team already ships as the layout of record,
extracts every dynamic element into a *slot*, wires each slot to a data source,
and bakes the results back into the editable blueprint so the existing renderers
produce the final document.

Contract: ``blueprint-studio/workbench/1``. See ``docs/WORKBENCH.md``.

Everything here is deterministic and side-effect scoped to
``workspace/blueprints/<slug>/``.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import pprint
import re
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import yaml

from .importer import import_document
from .model import build_param_map, normalize_blueprint, normalize_theme, resolve_chart_palette, slugify, substitute_blueprint_texts
from .theme.extract import extract_theme

WORKBENCH_SCHEMA = "blueprint-studio/workbench/1"
EMU_PER_PX = 9525.0
PT_TO_PX = 96.0 / 72.0
SLOT_KINDS = ("metric", "text", "visual", "table")
SLOT_STATUSES = ("unlinked", "linked", "ignored")
PREFIX = {"metric": "m", "text": "t", "visual": "v", "table": "tb"}
MAX_SLOTS = 400
SOURCE_EXTS = {".pptx", ".potx", ".docx", ".dotx", ".xlsx", ".xltx", ".pdf"}


# --------------------------------------------------------------------------- util
def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _pretty(name: str) -> str:
    stem = Path(str(name or "Untitled")).stem
    return re.sub(r"[_\-.]+", " ", stem).strip().title() or "Untitled"


def project_dir(workspace_dir: str | Path, slug: str) -> Path:
    return Path(workspace_dir).resolve() / "blueprints" / slugify(slug)


def _rel(workspace_dir: str | Path, path: Path) -> str:
    base = Path(workspace_dir).resolve()
    try:
        return path.resolve().relative_to(base).as_posix()
    except Exception:
        return str(path)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


# ------------------------------------------------------------------ number parsing
_NUM_BODY = re.compile(r"^-?\d+(?:\.\d+)?$")


def parse_number(text: str) -> tuple[float, str] | None:
    """Parse a display number into ``(value, format)``.

    Handles ``$1,284,000``, ``25.1%``, ``(1,234)``, ``1.28M``, ``−3.4%``.
    Returns ``None`` when the string is not purely numeric.
    """
    raw = " ".join(str(text or "").split())
    if not raw or len(raw) > 40:
        return None
    t = raw.replace("\u2212", "-").replace("\u2013", "-").replace("\u00a0", " ")
    negative = False
    if t.startswith("(") and t.endswith(")"):
        negative = True
        t = t[1:-1].strip()
    fmt = "number"
    if t.endswith("%"):
        fmt = "percent"
        t = t[:-1].strip()
    cur = re.match(r"^([$€£¥])\s*(.+)$", t)
    if cur:
        fmt = "currency"
        t = cur.group(2).strip()
    t = t.replace(",", "").replace(" ", "")
    mult = 1.0
    if t and t[-1].lower() in {"k", "m", "b"}:
        mult = {"k": 1e3, "m": 1e6, "b": 1e9}[t[-1].lower()]
        t = t[:-1]
    if not _NUM_BODY.match(t):
        return None
    try:
        value = float(t) * mult
    except ValueError:
        return None
    if negative:
        value = -value
    return (value, fmt)


def format_number(value: Any, fmt: str = "number") -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "" if value is None else str(value)
    if fmt == "percent":
        return f"{num:,.1f}%"
    if fmt == "currency":
        sign = "-" if num < 0 else ""
        return f"{sign}${abs(num):,.0f}"
    if abs(num - round(num)) < 1e-9:
        return f"{int(round(num)):,}"
    return f"{num:,.2f}"


def _bind_format_spec(fmt: str | None) -> str:
    """Convert Workbench format names into Blueprint Studio bind.py format specs."""
    f = str(fmt or "number").strip().lower()
    if "{" in f and "}" in f:
        return f
    if f == "currency":
        return "$" + "{:,.0f}"
    if f == "percent":
        return "{:,.1f}%"
    return "{:,.0f}"


def _theme_chart_color(theme: dict[str, Any] | None, index: int = 0) -> str:
    if isinstance(theme, dict):
        try:
            palette = resolve_chart_palette(theme)
            if palette:
                return str(palette[index % len(palette)])
        except Exception:
            pass
        colors = theme.get("colors") or {}
        for k in ("accent2", "secondary", "primary"):
            if isinstance(colors.get(k), str) and colors[k].startswith("#"):
                return colors[k]
    return "#2D6E8E"


def _safe_ident(name: str, fallback: str = "dataset") -> str:
    out = re.sub(r"[^a-zA-Z0-9_]+", "_", str(name or "").strip()).strip("_").lower()
    if not out or out[0].isdigit():
        out = f"{fallback}_{out}" if out else fallback
    return out


def _classify_text(text: str) -> tuple[str, dict[str, Any]] | None:
    compact = " ".join(str(text or "").split())
    if not compact:
        return None
    parsed = parse_number(compact)
    if parsed is not None:
        return ("metric", {"numeric": parsed[0], "format": parsed[1]})
    if len(compact) < 8:
        return None
    return ("text", {"chars": len(compact)})


# --------------------------------------------------------------------- slot factory
def _slot(seq: dict[str, int], page: int, kind: str, *, name: str, legacy: str,
          bbox: dict[str, Any], meta: dict[str, Any] | None = None,
          page_label: str | None = None) -> dict[str, Any]:
    seq[kind] = seq.get(kind, 0) + 1
    sid = f"s{page:02d}_{PREFIX[kind]}{seq[kind]:02d}"
    return {
        "id": sid,
        "kind": kind,
        "page": page,
        "page_label": page_label or f"Page {page}",
        "name": (name or kind).strip()[:80],
        "placeholder": "{{ " + sid + " }}",
        "legacy_value": str(legacy or "")[:400],
        "bbox": bbox,
        "status": "unlinked",
        "pipeline_fn": "",
        "artifact_path": "",
        "node_id": "",
        "page_id": "",
        "dataset": "",
        "extract_node_id": "",
        "publish_node_id": "",
        "binding": {},
        "meta": meta or {},
    }


def _bbox(x: float, y: float, w: float, h: float) -> dict[str, int]:
    return {
        "x": max(0, int(round(x))),
        "y": max(0, int(round(y))),
        "w": max(0, int(round(w))),
        "h": max(0, int(round(h))),
    }


# ------------------------------------------------------------------- PPTX extraction
def _slots_from_pptx(raw: bytes) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(io.BytesIO(raw))
    width = max(320, round((prs.slide_width or 12192000) / EMU_PER_PX))
    height = max(200, round((prs.slide_height or 6858000) / EMU_PER_PX))
    slots: list[dict[str, Any]] = []

    for page, slide in enumerate(prs.slides, start=1):
        seq: dict[str, int] = {}
        text_shapes: list[dict[str, Any]] = []
        page_slots: list[dict[str, Any]] = []

        def walk(shapes: Any, ox: float = 0.0, oy: float = 0.0) -> None:
            for shp in shapes:
                x = (shp.left or 0) / EMU_PER_PX + ox
                y = (shp.top or 0) / EMU_PER_PX + oy
                w = (shp.width or 0) / EMU_PER_PX
                h = (shp.height or 0) / EMU_PER_PX
                try:
                    stype = shp.shape_type
                except Exception:
                    stype = None
                if stype == MSO_SHAPE_TYPE.GROUP:
                    walk(getattr(shp, "shapes", []), x, y)
                    continue
                if w < 6 or h < 6:
                    continue
                name = str(getattr(shp, "name", "") or "")
                xml = ""
                try:
                    xml = shp.element.xml
                except Exception:
                    pass
                lowered = xml.lower()
                is_ole = (
                    stype in (
                        getattr(MSO_SHAPE_TYPE, "EMBEDDED_OLE_OBJECT", -1),
                        getattr(MSO_SHAPE_TYPE, "LINKED_OLE_OBJECT", -1),
                    )
                    or "oleobj" in lowered
                    or "think-cell" in name.lower()
                )
                has_table = bool(getattr(shp, "has_table", False))
                has_chart = bool(getattr(shp, "has_chart", False))

                if is_ole:
                    slots.append(_slot(seq, page, "visual", name=name or "Embedded object",
                                       legacy="embedded object (think-cell/OLE)",
                                       bbox=_bbox(x, y, w, h),
                                       meta={"ole": True, "shape_id": getattr(shp, "shape_id", None), "shape_name": name},
                                       page_label=f"Slide {page}"))
                    continue
                if has_chart:
                    slots.append(_slot(seq, page, "visual", name=name or "Chart",
                                       legacy="chart", bbox=_bbox(x, y, w, h),
                                       meta={"chart": True, "shape_id": getattr(shp, "shape_id", None), "shape_name": name},
                                       page_label=f"Slide {page}"))
                    continue
                if has_table:
                    tbl = shp.table
                    rows = [[" ".join(str(c.text or "").split()) for c in r.cells] for r in tbl.rows]
                    cols = max((len(r) for r in rows), default=0)
                    slots.append(_slot(seq, page, "table", name=name or "Table",
                                       legacy=f"{len(rows)}×{cols} table",
                                       bbox=_bbox(x, y, w, h),
                                       meta={"rows": len(rows), "cols": cols,
                                             "preview": rows[:5],
                                             "shape_id": getattr(shp, "shape_id", None), "shape_name": name},
                                       page_label=f"Slide {page}"))
                    continue
                if stype == MSO_SHAPE_TYPE.PICTURE:
                    slots.append(_slot(seq, page, "visual", name=name or "Picture",
                                       legacy="image", bbox=_bbox(x, y, w, h),
                                       meta={"image": True, "shape_id": getattr(shp, "shape_id", None), "shape_name": name},
                                       page_label=f"Slide {page}"))
                    continue
                tf = getattr(shp, "text_frame", None)
                text = ""
                if tf is not None:
                    try:
                        text = str(tf.text or "")
                    except Exception:
                        text = ""
                if not text.strip():
                    continue
                clean = " ".join(text.split())
                text_shapes.append({"text": clean,
                                    "bbox": _bbox(x, y, w, h),
                                    "bold": bool(getattr(tf.paragraphs[0].runs[0].font, "bold", False))
                                    if tf is not None and getattr(tf, "paragraphs", None) and tf.paragraphs
                                    and getattr(tf.paragraphs[0], "runs", None) else False})
                verdict = _classify_text(text)
                if verdict is None:
                    continue
                kind, meta = verdict
                meta = dict(meta)
                meta["shape_id"] = getattr(shp, "shape_id", None)
                meta["shape_name"] = name
                legacy = " ".join(text.split())[:400]
                page_slots.append(_slot(seq, page, kind, name=name or legacy[:40],
                                        legacy=legacy, bbox=_bbox(x, y, w, h), meta=meta,
                                        page_label=f"Slide {page}"))

        walk(slide.shapes)
        _assign_metric_labels(page_slots, text_shapes)
        slots.extend(page_slots)

    return slots, {"width": width, "height": height, "pages": len(prs.slides)}


def _assign_metric_labels(page_slots: list[dict[str, Any]],
                           text_shapes: list[dict[str, Any]]) -> None:
    """Attach the nearest label-shaped text above/left of each metric slot."""
    for slot in page_slots:
        if slot["kind"] != "metric":
            continue
        b = slot["bbox"]
        best = None
        best_score = 1e9
        for shape in text_shapes:
            text = str(shape.get("text") or "").strip()
            if not text or len(text) > 64 or parse_number(text) is not None:
                continue
            o = shape["bbox"]
            h_overlap = min(b["x"] + b["w"], o["x"] + o["w"]) - max(b["x"], o["x"])
            above_gap = b["y"] - (o["y"] + o["h"])
            left_gap = b["x"] - (o["x"] + o["w"])
            if h_overlap > 0.25 * min(max(b["w"], 1), max(o["w"], 1)) and -14 <= above_gap <= 90:
                score = max(0.0, above_gap) + abs((b["x"] + b["w"] / 2) - (o["x"] + o["w"] / 2)) * 0.2
            elif -12 <= left_gap <= 120 and abs((b["y"] + b["h"] / 2) - (o["y"] + o["h"] / 2)) < 0.6 * max(b["h"], 1):
                score = max(0.0, left_gap) + 20
            else:
                continue
            if score < best_score:
                best_score = score
                best = text
        if best:
            slot["meta"]["label"] = best[:120]
            if re.match(r"^(textbox|shape|placeholder|rectangle|picture)\b", slot["name"], re.I):
                slot["name"] = best[:80]
            # The label itself is static chrome, not a dynamic text block.
            for other in page_slots:
                if (other["kind"] == "text"
                        and str(other.get("legacy_value") or "").strip() == best.strip()):
                    other["status"] = "ignored"
                    other["meta"]["role"] = "metric_label"


# ------------------------------------------------------------------- XLSX extraction
def _slots_from_xlsx(raw: bytes) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(raw), data_only=False)
    slots: list[dict[str, Any]] = []
    for page, ws in enumerate(wb.worksheets, start=1):
        seq: dict[str, int] = {}
        max_row = ws.max_row or 0
        max_col = ws.max_column or 0
        if max_row < 2 or max_col < 2:
            continue
        rows: list[list[str]] = []
        for r in ws.iter_rows(min_row=1, max_row=min(max_row, 25), max_col=min(max_col, 20)):
            rows.append(["" if c.value is None else str(c.value) for c in r])
        slots.append(_slot(seq, page, "table", name=f"{ws.title} table",
                           legacy=f"{max_row}×{max_col} sheet range",
                           bbox=_bbox(0, 0, min(max_col, 26) * 64, min(max_row, 60) * 20),
                           meta={"sheet": ws.title, "rows": max_row, "cols": max_col,
                                 "preview": rows[:6]},
                           page_label=f"Sheet {ws.title}"))
        # Isolated headline numbers in the first block become metric slots.
        for row in ws.iter_rows(min_row=1, max_row=min(max_row, 6), max_col=min(max_col, 12)):
            for cell in row:
                if not isinstance(cell.value, (int, float)):
                    continue
                fmt_code = str(cell.number_format or "")
                if "%" not in fmt_code and "$" not in fmt_code:
                    continue
                if cell.row > 2:
                    continue
                kind_fmt = "percent" if "%" in fmt_code else "currency"
                slots.append(_slot(seq, page, "metric", name=f"{ws.title}!{cell.coordinate}",
                                   legacy=format_number(cell.value, kind_fmt),
                                   bbox=_bbox((cell.column - 1) * 64, (cell.row - 1) * 20, 64, 20),
                                   meta={"numeric": float(cell.value), "format": kind_fmt,
                                         "cell": cell.coordinate, "sheet": ws.title},
                                   page_label=f"Sheet {ws.title}"))
    return slots, {"sheets": len(wb.worksheets)}


# ------------------------------------------------------------------- DOCX extraction
def _slots_from_docx(raw: bytes) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from docx import Document
    from docx.shared import Emu

    doc = Document(io.BytesIO(raw))
    section = doc.sections[0] if doc.sections else None
    page_w = round((section.page_width or 7772400) / EMU_PER_PX) if section else 816
    page_h = round((section.page_height or 10058400) / EMU_PER_PX) if section else 1056
    left = round((section.left_margin or 914400) / EMU_PER_PX) if section else 72
    right = round((section.right_margin or 914400) / EMU_PER_PX) if section else 72
    content_w = max(120, page_w - left - right)
    y = 72.0
    seq: dict[str, int] = {}
    slots: list[dict[str, Any]] = []

    for p_idx, para in enumerate(doc.paragraphs):
        text = " ".join(str(para.text or "").split())
        if not text:
            continue
        style = str(getattr(getattr(para, "style", None), "name", "") or "")
        size = 26 if style.lower().startswith("title") else (20 if style.lower().startswith("heading") else 13)
        est_h = max(size * 1.6, 18)
        verdict = _classify_text(text)
        if verdict:
            kind, meta = verdict
            meta = dict(meta)
            meta["paragraph_index"] = p_idx
            slots.append(_slot(seq, 1, kind, name=style or text[:40], legacy=text[:400],
                               bbox=_bbox(left, y, content_w, est_h), meta=meta,
                               page_label="Document"))
        if style.lower().startswith(("bullet", "list")):
            y += est_h * 2
        else:
            y += est_h + 6
        if y > page_h - 72:
            y = 72.0

    for t_idx, table in enumerate(doc.tables):
        rows = [[(" ".join(str(c.text or "").split())) for c in r.cells] for r in table.rows]
        cols = max((len(r) for r in rows), default=0)
        slots.append(_slot(seq, 1, "table", name="Table",
                           legacy=f"{len(rows)}×{cols} table",
                           bbox=_bbox(left, 72, content_w, max(24, len(rows) * 22)),
                           meta={"rows": len(rows), "cols": cols, "preview": rows[:5], "table_index": t_idx},
                           page_label="Document"))

    for rel in getattr(doc.part, "rels", {}).values():
        if "image" in str(getattr(rel, "reltype", "")):
            slots.append(_slot(seq, 1, "visual", name="Inline image", legacy="image",
                               bbox=_bbox(left, 72, content_w * 0.6, 220),
                               meta={"image": True}, page_label="Document"))
    return slots, {"width": page_w, "height": page_h}


# -------------------------------------------------------------------- PDF extraction
def _slots_from_pdf(raw: bytes) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return [], {"error": "pypdfium2 not installed"}

    from .importer import _pdf_object_bounds, _pdf_text_records

    pdf = pdfium.PdfDocument(raw)
    text_type = int(getattr(pdfium.raw, "FPDF_PAGEOBJ_TEXT", 1))
    image_type = int(getattr(pdfium.raw, "FPDF_PAGEOBJ_IMAGE", 3))
    slots: list[dict[str, Any]] = []
    sizes: list[dict[str, Any]] = []

    for page_idx, page in enumerate(pdf, start=1):
        pw_pt, ph_pt = (float(v) for v in page.get_size())
        pw = max(320, round(pw_pt * PT_TO_PX))
        ph = max(240, round(ph_pt * PT_TO_PX))
        sizes.append({"width": pw, "height": ph})
        seq: dict[str, int] = {}
        try:
            textpage = page.get_textpage()
            records = _pdf_text_records(page, textpage, text_type)
        except Exception:
            records = []
        for rec in records:
            text = " ".join(str(rec.get("text") or "").split())
            verdict = _classify_text(text)
            if verdict is None:
                continue
            kind, meta = verdict
            left, bottom, right, top = rec["bounds"]
            slots.append(_slot(seq, page_idx, kind,
                               name=("Heading" if rec.get("bold") else kind.title()),
                               legacy=text[:400],
                               bbox=_bbox(left * PT_TO_PX, (ph_pt - top) * PT_TO_PX,
                                          (right - left) * PT_TO_PX,
                                          (top - bottom) * PT_TO_PX),
                               meta={**meta, "font_size": round(float(rec.get("font_size") or 0), 1)},
                               page_label=f"Page {page_idx}"))
        try:
            for obj in page.get_objects(filter=[image_type], max_depth=6):
                bounds = _pdf_object_bounds(obj)
                if bounds is None:
                    continue
                left, bottom, right, top = bounds
                if (right - left) * (top - bottom) < 400:
                    continue
                slots.append(_slot(seq, page_idx, "visual", name="Image",
                                   legacy="image",
                                   bbox=_bbox(left * PT_TO_PX, (ph_pt - top) * PT_TO_PX,
                                              (right - left) * PT_TO_PX,
                                              (top - bottom) * PT_TO_PX),
                                   meta={"image": True}, page_label=f"Page {page_idx}"))
        except Exception:
            pass

    return slots, {"pages": len(pdf), "sizes": sizes}


def extract_slots(name: str, raw: bytes) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ext = Path(str(name)).suffix.lower()
    if ext in (".pptx", ".potx"):
        slots, info = _slots_from_pptx(raw)
    elif ext in (".xlsx", ".xltx"):
        slots, info = _slots_from_xlsx(raw)
    elif ext in (".docx", ".dotx"):
        slots, info = _slots_from_docx(raw)
    elif ext == ".pdf":
        slots, info = _slots_from_pdf(raw)
    else:
        raise ValueError(f"Unsupported workbench source: {ext or name!r}")
    # Stable, human-sortable order; cap runaway decks.
    slots.sort(key=lambda s: (s["page"], s["bbox"]["y"], s["bbox"]["x"]))
    return slots[:MAX_SLOTS], info


# ------------------------------------------------------------- slot ↔ node tagging
def _frame_children(page: dict[str, Any]):
    """Yield ``(node, ox, oy)`` with frame-local coordinates for page nodes."""
    def walk(nodes: Any, ox: float, oy: float):
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            yield node, ox, oy
            if node.get("children"):
                if node.get("type") == "frame":
                    yield from walk(node["children"], 0.0, 0.0)
                else:
                    yield from walk(node["children"],
                                    ox + float(node.get("x") or 0),
                                    oy + float(node.get("y") or 0))

    for node in page.get("nodes") or []:
        if node.get("type") == "frame":
            yield from walk(node.get("children") or [], 0.0, 0.0)
        else:
            yield node, float(node.get("x") or 0), float(node.get("y") or 0)


def tag_nodes(blueprint: dict[str, Any], slots: list[dict[str, Any]]) -> int:
    """Attach ``workbenchSlotId`` to the blueprint node each slot came from."""
    pages = blueprint.get("pages") or []
    used: set[str] = set()
    tagged = 0
    for slot in slots:
        page_no = int(slot.get("page") or 1)
        page = pages[page_no - 1] if 0 < page_no <= len(pages) else None
        if page is None:
            continue
        b = slot["bbox"]
        best = None
        best_score = 1e9
        for node, ox, oy in _frame_children(page):
            if node.get("id") in used or node.get("type") in ("frame", "group"):
                continue
            nx, ny = ox + float(node.get("x") or 0), oy + float(node.get("y") or 0)
            nw, nh = float(node.get("w") or 0), float(node.get("h") or 0)
            inter_w = max(0.0, min(nx + nw, b["x"] + b["w"]) - max(nx, b["x"]))
            inter_h = max(0.0, min(ny + nh, b["y"] + b["h"]) - max(ny, b["y"]))
            inter = inter_w * inter_h
            union = nw * nh + b["w"] * b["h"] - inter
            iou = inter / union if union > 0 else 0.0
            dist = abs(nx - b["x"]) + abs(ny - b["y"]) + abs(nw - b["w"]) + abs(nh - b["h"])
            score = dist - iou * 200
            if score < best_score:
                best_score = score
                best = node
        if best is None:
            continue
        if best_score < 90:
            best["workbenchSlotId"] = slot["id"]
            slot["node_id"] = str(best.get("id") or "")
            slot["page_id"] = str(page.get("id") or "")
            used.add(best.get("id"))
            tagged += 1
    return tagged


# --------------------------------------------------------------------- manifest I/O
def manifest_path(workspace_dir: str | Path, slug: str) -> Path:
    return project_dir(workspace_dir, slug) / "manifest.json"


def load_manifest(workspace_dir: str | Path, slug: str) -> dict[str, Any]:
    path = manifest_path(workspace_dir, slug)
    if not path.exists():
        raise FileNotFoundError(f"workbench project not found: {slug}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != WORKBENCH_SCHEMA:
        raise ValueError(f"not a {WORKBENCH_SCHEMA} manifest: {path}")
    return data


def save_manifest(workspace_dir: str | Path, manifest: dict[str, Any]) -> Path:
    manifest["updated_at"] = _now()
    root = project_dir(workspace_dir, manifest["project_id"])
    root.mkdir(parents=True, exist_ok=True)
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def list_projects(workspace_dir: str | Path) -> list[dict[str, Any]]:
    base = Path(workspace_dir).resolve() / "blueprints"
    if not base.exists():
        return []
    out: list[dict[str, Any]] = []
    for mpath in sorted(base.glob("*/manifest.json")):
        try:
            data = json.loads(mpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("schema") != WORKBENCH_SCHEMA:
            continue
        out.append({
            "project_id": data.get("project_id") or mpath.parent.name,
            "name": data.get("name") or mpath.parent.name,
            "status": data.get("status") or "ingested",
            "slot_count": len(data.get("slots") or []),
            "linked_count": sum(1 for s in data.get("slots") or [] if s.get("status") == "linked"),
            "updated_at": data.get("updated_at"),
            "source_kind": data.get("source_kind"),
        })
    return out


# ------------------------------------------------------------------------- ingest
def ingest_template(
    workspace_dir: str | Path,
    name: str,
    raw: bytes,
    *,
    project_id: str | None = None,
    name_hint: str | None = None,
) -> dict[str, Any]:
    """Parse an upload into slots + theme + blueprint + manifest."""
    ext = Path(str(name)).suffix.lower()
    if ext not in SOURCE_EXTS:
        raise ValueError(f"Workbench accepts {', '.join(sorted(SOURCE_EXTS))} — got {ext or name!r}")
    if not raw:
        raise ValueError("Empty upload")

    slug = slugify(project_id or Path(str(name)).stem or "workbench_project")
    root = project_dir(workspace_dir, slug)
    (root / "source").mkdir(parents=True, exist_ok=True)
    (root / "template").mkdir(parents=True, exist_ok=True)
    (root / "artifacts").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(parents=True, exist_ok=True)

    source_file = root / "source" / Path(str(name)).name
    source_file.write_bytes(raw)
    template_file = root / "template" / f"template_master{ext}"
    template_file.write_bytes(raw)  # byte-identical; never mutated

    slots, info = extract_slots(name, raw)

    theme_report: list[str] = []
    theme: dict[str, Any] = {}
    try:
        theme, theme_report = extract_theme([(Path(str(name)).name, raw)], name=_pretty(name_hint or name))
    except Exception as exc:  # a theme is optional; never block intake
        theme_report = [f"Theme extraction skipped: {exc}"]
        theme = {}
    # Stage 4 (optional theming): preserve extracted theme reference on disk, but never stamp
    # an extracted logo over the imported document layout during intake.
    if isinstance(theme, dict) and theme.get("logo"):
        theme = dict(theme)
        theme.pop("logo", None)
    norm_theme = normalize_theme(theme) if theme else normalize_theme({"name": _pretty(name_hint or name)})
    theme_path = root / "theme.yaml"
    theme_path.write_text(
        yaml.safe_dump(norm_theme, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    bp, import_report = import_document(Path(str(name)).name, raw, extract_corporate_theme=False)
    bp["theme"] = norm_theme
    bp.setdefault("meta", {})["name"] = bp["meta"].get("name") or _pretty(name_hint or name)
    bp["meta"]["slug"] = slug
    bp["meta"]["workbench"] = {"schema": WORKBENCH_SCHEMA, "project_id": slug}
    tagged = tag_nodes(bp, slots)
    blueprint_file = root / "blueprint.json"
    blueprint_file.write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")

    (root / "template" / "template_master.json").write_text(
        json.dumps({
            "schema": WORKBENCH_SCHEMA,
            "source": _rel(workspace_dir, source_file),
            "kind": ext.lstrip("."),
            "page_info": info,
            "slots": slots,
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    manifest: dict[str, Any] = {
        "schema": WORKBENCH_SCHEMA,
        "project_id": slug,
        "name": _pretty(name_hint or name),
        "source_artifact": _rel(workspace_dir, source_file),
        "source_kind": ext.lstrip("."),
        "source_sha256": _sha256(raw),
        "status": "ingested",
        "created_at": _now(),
        "updated_at": _now(),
        "page_info": info,
        "files": {
            "template": _rel(workspace_dir, template_file),
            "blueprint": _rel(workspace_dir, blueprint_file),
            "pipeline": _rel(workspace_dir, root / "pipeline.py"),
            "theme": _rel(workspace_dir, theme_path),
            "markdown": _rel(workspace_dir, root / "blueprint.md"),
            "manifest": _rel(workspace_dir, root / "manifest.json"),
        },
        "slots": slots,
        "data_sources": [],
        "wiring": {"generated_at": None, "mode": None, "linked": 0, "unlinked": len(slots)},
        "report": {
            "slots": len(slots),
            "tagged_nodes": tagged,
            "theme": theme_report[:40],
            "import": import_report[:40],
        },
    }
    save_manifest(workspace_dir, manifest)
    return manifest


# ------------------------------------------------------------------ data profiling
def _profile_dataframe(df: Any, table_name: str) -> dict[str, Any]:
    import pandas as pd

    columns = []
    for col in list(df.columns)[:80]:
        dtype = str(df[col].dtype)
        if pd.api.types.is_numeric_dtype(df[col]):
            kind = "DOUBLE"
        elif pd.api.types.is_datetime64_any_dtype(df[col]):
            kind = "TIMESTAMP"
        else:
            kind = "VARCHAR"
        columns.append({"name": str(col), "type": kind})
    sample = [
        [("" if v is None else str(v)) for v in row]
        for row in df.head(5).itertuples(index=False, name=None)
    ]
    return {"name": table_name, "rows": int(len(df)), "columns": columns, "sample": sample}


def profile_data_source(workspace_dir: str | Path, source: str | Path) -> dict[str, Any]:
    """Profile a local CSV / Parquet / Excel / DuckDB / SQL-DDL file."""
    path = Path(source)
    if not path.is_absolute():
        path = Path(workspace_dir).resolve() / path
    if not path.exists():
        raise FileNotFoundError(f"data source not found: {path}")
    ext = path.suffix.lower()
    import pandas as pd

    tables: list[dict[str, Any]] = []
    if ext in (".csv", ".tsv"):
        sep = "\t" if ext == ".tsv" else ","
        df = pd.read_csv(path, sep=sep)
        tables.append(_profile_dataframe(df, path.stem))
        kind = "csv"
    elif ext == ".parquet":
        df = pd.read_parquet(path)
        tables.append(_profile_dataframe(df, path.stem))
        kind = "parquet"
    elif ext in (".xlsx", ".xlsm", ".xltx"):
        book = pd.read_excel(path, sheet_name=None)
        for sheet, df in book.items():
            tables.append(_profile_dataframe(df, str(sheet)))
        kind = "excel"
    elif ext in (".duckdb", ".db"):
        import duckdb
        from .pipeline import safety as _safety

        con = duckdb.connect(
            str(path),
            read_only=True,
            config=_safety.harden_file_connection_kwargs(),
        )
        try:
            names = [r[0] for r in con.execute("SHOW TABLES").fetchall()]
            for table in names[:40]:
                try:
                    df = con.execute(f'SELECT * FROM "{table}" LIMIT 5000').df()
                    tables.append(_profile_dataframe(df, str(table)))
                except Exception:
                    continue
        finally:
            con.close()
        kind = "duckdb"
    elif ext in (".sql", ".ddl"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in re.finditer(r"create\s+table\s+(?:if\s+not\s+exists\s+)?([\w.\"]+)\s*\((.*?)\)\s*;",
                                 text, re.I | re.S):
            table = match.group(1).strip('"').split(".")[-1]
            columns = []
            for line in match.group(2).split(","):
                token = line.strip().split()
                if len(token) >= 2 and token[0].lower() not in ("primary", "foreign", "constraint", "unique"):
                    columns.append({"name": token[0].strip('"'), "type": token[1].upper()})
            if columns:
                tables.append({"name": table, "rows": None, "columns": columns, "sample": []})
        kind = "sql-schema"
    else:
        raise ValueError(f"Unsupported data source: {ext or path.name}")

    return {
        "id": f"ds_{hashlib.sha256(str(path).encode('utf-8')).hexdigest()[:8]}",
        "name": path.name,
        "kind": kind,
        "path": _rel(workspace_dir, path),
        "abs_path": str(path),
        "tables": tables,
        "profiled_at": _now(),
    }


# ------------------------------------------------------------------- slot matching
_STOP = {"the", "of", "and", "for", "to", "in", "on", "a", "an", "total", "value", "current", "period"}


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t and t not in _STOP]


def _label_for(slot: dict[str, Any], slots: list[dict[str, Any]]) -> str:
    """Best-effort human label: explicit extraction label, else nearest text slot."""
    if slot.get("kind") != "metric":
        return str(slot.get("name") or "")
    explicit = str(slot.get("meta", {}).get("label") or "").strip()
    if explicit:
        return explicit
    b = slot["bbox"]
    best, best_d = None, 1e9
    for other in slots:
        if other is slot or other.get("kind") != "text" or other.get("page") != slot.get("page"):
            continue
        o = other["bbox"]
        dx = b["x"] - (o["x"] + o["w"])
        dy = abs((o["y"] + o["h"] / 2) - (b["y"] + b["h"] / 2))
        if dx < -80 or dy > 120:
            continue
        d = max(0, dx) + dy
        if d < best_d:
            best_d, best = d, other
    if best:
        return f"{best.get('name') or ''} {best.get('legacy_value') or ''}".strip()[:120]
    return str(slot.get("name") or "")


def _series_for(df: Any, column: str, period_col: str | None) -> Any:
    import pandas as pd

    if period_col and period_col in df.columns:
        try:
            s = df.copy()
            s["__p"] = pd.to_datetime(s[period_col], errors="coerce")
            if s["__p"].notna().any():
                s = s.sort_values("__p")
        except Exception:
            pass
        return s[column].dropna()
    return df[column].dropna()


def _choose_agg(legacy: float | None, series: Any) -> str:
    """Pick the aggregation that reproduces the number already in the deck."""
    if len(series) == 0:
        return "last"
    candidates = {
        "last": float(series.iloc[-1]),
        "first": float(series.iloc[0]),
        "sum": float(series.sum()),
        "mean": float(series.mean()),
        "max": float(series.max()),
        "min": float(series.min()),
    }
    if legacy is None:
        return "last"
    scale = max(abs(legacy), 1.0)
    return min(candidates, key=lambda k: abs(candidates[k] - legacy) / scale)


def _match_column(label: str, slot: dict[str, Any], tables: list[dict[str, Any]],
                  frames: dict[str, Any] | None = None) -> dict[str, Any] | None:
    legacy = slot.get("meta", {}).get("numeric")
    label_tokens = set(_tokens(label))
    best = None
    best_score = 0.0
    for table in tables:
        columns = [c["name"] for c in table.get("columns") or []]
        period_col = next((c for c in columns if re.search(r"(period|date|month|year|quarter|week)", c, re.I)), None)
        numeric_cols = [
            c["name"] for c in table.get("columns") or []
            if str(c.get("type", "")).upper() in ("DOUBLE", "BIGINT", "INTEGER", "FLOAT", "DECIMAL", "REAL", "NUMERIC")
        ]
        for col in numeric_cols:
            col_tokens = set(_tokens(col))
            ratio = SequenceMatcher(None, label.lower(), col.lower()).ratio()
            overlap = len(label_tokens & col_tokens) / max(len(label_tokens | col_tokens), 1)
            score = 0.55 * ratio + 0.45 * overlap
            if legacy is not None:
                try:
                    frame = (frames or {}).get(table.get("name"))
                    series = (_series_for(frame, col, period_col) if frame is not None
                              else _series_for_table(table, col, period_col))
                    if len(series):
                        aggs = [float(series.iloc[-1]), float(series.sum()),
                                float(series.mean()), float(series.max())]
                        if any(abs(v - legacy) / max(abs(legacy), 1.0) < 0.02 for v in aggs):
                            score += 0.55
                except Exception:
                    pass
            if score > best_score:
                best_score = score
                best = {"table": table.get("name"), "column": col, "period": period_col,
                        "score": round(score, 3)}
    return best if best_score >= 0.42 else None


def _series_for_table(table: dict[str, Any], column: str, period_col: str | None) -> Any:
    """Rebuild a column series from the profile sample when full data is absent."""
    import pandas as pd

    sample = table.get("sample") or []
    cols = [c["name"] for c in table.get("columns") or []]
    if not sample or column not in cols:
        return pd.Series(dtype="float64")
    df = pd.DataFrame(sample, columns=cols)
    return _series_for(df, column, period_col)


# --------------------------------------------------------------------- code emission
PIPELINE_HEADER = '''"""Generated by Blueprint Studio Workbench — project {slug}.

Slot pipeline: one function per slot, standalone (pandas + duckdb only).
Charts use plotnine when installed, matplotlib otherwise.
Tables use great_tables when installed, pandas/HTML otherwise.

    python pipeline.py --list
    python pipeline.py --slot {first_slot}
    python pipeline.py --all

Edit SLOT_SPECS below to change a source, column, or aggregation. The Studio
re-reads this file on every Test & Verify Slot / Build.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)

try:  # optional
    import duckdb
except Exception:  # pragma: no cover
    duckdb = None


SLOT_SPECS = {specs}


def resolve_source(path):
    p = Path(path)
    if p.is_absolute():
        return p
    return (ROOT / p).resolve()


def load_source(path, table=None, params=None):
    raw_path = str(path or "").strip()
    if raw_path.startswith("dataflow://"):
        ds_name = raw_path[len("dataflow://"):].strip() or str(table or "")
        # Try executing the live Data Flow DAG from blueprint.json with current params
        bp_file = ROOT / "blueprint.json"
        if bp_file.exists():
            try:
                import sys as _sys
                for cand in (ROOT.parent.parent.parent / "engine", ROOT.parent.parent / "engine"):
                    if cand.exists() and str(cand) not in _sys.path:
                        _sys.path.insert(0, str(cand))
                from blueprint_studio.pipeline.runner import run_pipeline as _run_pipe
                bp_obj = json.loads(bp_file.read_text(encoding="utf-8"))
                ws_base = ROOT.parent.parent if ROOT.parent.name == "blueprints" else ROOT
                res = _run_pipe(bp_obj, params=params or {}, base_dir=ws_base)
                if ds_name in res.datasets:
                    return res.datasets[ds_name].copy()
            except Exception:
                pass
        cached = ROOT / "data" / f"_df_{ds_name}.csv"
        if cached.exists():
            return pd.read_csv(cached)
        raise ValueError(f"Data Flow dataset not found: {ds_name}")
    p = resolve_source(path)
    ext = p.suffix.lower()
    if ext in ("{dot_csv}", "{dot_tsv}"):
        return pd.read_csv(p, sep="\\t" if ext == "{dot_tsv}" else ",")
    if ext == "{dot_parquet}":
        return pd.read_parquet(p)
    if ext in ("{dot_xlsx}", "{dot_xltx}", "{dot_xlsm}"):
        return pd.read_excel(p, sheet_name=table or 0)
    if ext in ("{dot_duckdb}", "{dot_db}"):
        if duckdb is None:
            raise RuntimeError("duckdb is not installed")
        con = duckdb.connect(str(p), read_only=True)
        try:
            return con.execute(f'SELECT * FROM "{table}"'.format(table=table or "")).df()
        finally:
            con.close()
    raise ValueError(f"Unsupported source: {p}")


def _series(df, column, period):
    if period and period in df.columns:
        try:
            s = df.copy()
            s["__p"] = pd.to_datetime(s[period], errors="coerce")
            if s["__p"].notna().any():
                s = s.sort_values("__p")
        except Exception:
            pass
        return s[column].dropna()
    return df[column].dropna()


def _aggregate(series, agg):
    if len(series) == 0:
        return None
    agg = (agg or "last").lower()
    if agg == "sum":
        return float(series.sum())
    if agg == "mean":
        return float(series.mean())
    if agg == "max":
        return float(series.max())
    if agg == "min":
        return float(series.min())
    if agg == "count":
        return int(series.count())
    if agg == "first":
        return float(series.iloc[0])
    return float(series.iloc[-1])


def _fmt(value, fmt):
    if value is None:
        return ""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if fmt == "percent":
        return f"{num:,.1f}%"
    if fmt == "currency":
        sign = "-" if num < 0 else ""
        return f"{sign}${abs(num):,.0f}"
    if abs(num - round(num)) < 1e-9:
        return f"{int(round(num)):,}"
    return f"{num:,.2f}"


def _detect_period_col(df, hint=None):
    import re as _re
    if hint and hint in df.columns:
        return hint
    for c in df.columns:
        if _re.search(r"(period|date|month|year|quarter|week)", str(c), _re.I):
            return c
    return None


def _filter_period(df, period_col, params):
    if not params or not len(df):
        return df
    col = _detect_period_col(df, period_col)
    if not col:
        return df
    cutoff = str(params.get("report_period") or params.get("period") or params.get("as_of_date") or params.get("end_date") or "").strip()
    if not cutoff:
        return df
    try:
        s_dt = pd.to_datetime(df[col], errors="coerce")
        c_dt = pd.to_datetime(cutoff, errors="coerce")
        if pd.notna(c_dt) and s_dt.notna().any():
            if len(cutoff) == 7 and cutoff[4] == "-":
                end_dt = c_dt + pd.offsets.MonthEnd(0)
                return df[s_dt <= end_dt]
            return df[s_dt <= c_dt]
    except Exception:
        pass
    return df[df[col].astype(str) <= cutoff]


def _sub_params(text, params):
    import datetime as _dt
    import re as _re
    s = str(text or "")
    if "{{" not in s:
        return s
    eff = dict(params or {})
    eff.setdefault("today", _dt.date.today().isoformat())
    return _re.sub(
        "\\{\\{\\s*([a-zA-Z0-9_.-]+)\\s*\\}\\}",
        lambda m: str(eff[m.group(1)]) if m.group(1) in eff and eff[m.group(1)] is not None else m.group(0),
        s,
    )


def slot_value(slot_id, params=None):
    spec = SLOT_SPECS.get(slot_id)
    if spec is None:
        raise KeyError(f"unknown slot: {slot_id}")
    params = params or {}
    if spec["kind"] == "metric":
        df = _filter_period(load_source(spec["source"], spec.get("table"), params), spec.get("period"), params)
        series = _series(df, spec["column"], spec.get("period"))
        value = _aggregate(series, spec.get("agg"))
        return {"ok": True, "slot": slot_id, "kind": "metric",
                "value": value, "format": spec.get("format", "number"),
                "display": _fmt(value, spec.get("format", "number")),
                "params": params,
                "source": {"table": spec.get("table"), "column": spec["column"],
                           "agg": spec.get("agg"), "rows": int(len(df))}}
    if spec["kind"] == "table":
        df = _filter_period(load_source(spec["source"], spec.get("table"), params), spec.get("period"), params)
        req_cols = [c for c in (spec.get("columns") or []) if c in df.columns]
        if req_cols:
            df = df[req_cols]
        limit = int(spec.get("limit") or 25)
        sub = df.head(limit)
        out = ARTIFACTS / f"{slot_id}.csv"
        sub.to_csv(out, index=False)
        return {"ok": True, "slot": slot_id, "kind": "table",
                "columns": [str(c) for c in sub.columns],
                "rows": [[("" if pd.isna(v) else v) for v in row]
                         for row in sub.itertuples(index=False, name=None)],
                "params": params,
                "artifact": str(out.relative_to(ROOT))}
    if spec["kind"] == "visual":
        df = _filter_period(load_source(spec["source"], spec.get("table"), params), spec.get("period"), params)
        cat = spec.get("category")
        val = spec.get("column")
        limit = int(spec.get("limit") or 24)
        sub = df.head(limit)
        categories = [str(v) for v in sub[cat].tolist()] if cat and cat in sub.columns else [str(i + 1) for i in range(len(sub))]
        values = [float(v) for v in pd.to_numeric(sub[val], errors="coerce").fillna(0.0).tolist()] if val in sub.columns else []
        out = ARTIFACTS / f"{slot_id}.png"
        _render_chart(categories, values, spec, out)
        return {"ok": True, "slot": slot_id, "kind": "visual",
                "params": params,
                "artifact": str(out.relative_to(ROOT)),
                "chart": {"categories": categories,
                          "series": [{"name": spec.get("series_name") or val or "value", "values": values}]}}
    if spec["kind"] == "text":
        if spec.get("parts") and not spec.get("text"):
            chunks = []
            for part in spec["parts"]:
                ref = slot_value(part["slot"], params)
                chunk = str(part.get("template") or "{display}").format(
                    display=ref.get("display") or _fmt(ref.get("value"), ref.get("format")))
                chunks.append(chunk)
            text = "; ".join(chunks)
            if text and not text.endswith("."):
                text += "."
        else:
            text = spec.get("text") or ""
        text = _sub_params(text, params)
        return {"ok": True, "slot": slot_id, "kind": "text", "value": text, "display": text}
    raise ValueError(f"unsupported slot kind: {spec['kind']}")


def _render_chart(categories, values, spec, out):
    width = max(2.0, float(spec.get("w") or 480) / 96.0)
    height = max(1.5, float(spec.get("h") or 300) / 96.0)
    color = spec.get("color") or "#2D6E8E"
    ctype = str(spec.get("chart_type") or "bar").strip().lower()
    title = str(spec.get("title") or spec.get("series_name") or "").strip()
    try:
        from plotnine import aes, coord_flip, geom_area, geom_col, geom_line, geom_point, ggplot, labs, theme_minimal
        frame = pd.DataFrame({"category": categories, "value": values})
        base = ggplot(frame, aes(x="category", y="value", group=1))
        if ctype == "line":
            layer = geom_line(color=color, size=1.4) + geom_point(color=color, size=2.4)
        elif ctype == "area":
            layer = geom_area(fill=color, alpha=0.32) + geom_line(color=color, size=1.2)
        elif ctype == "barh":
            layer = geom_col(fill=color) + coord_flip()
        else:
            layer = geom_col(fill=color)
        plot = base + layer + labs(x=None, y=None, title=title or None) + theme_minimal()
        plot.save(out, width=width, height=height, dpi=144, verbose=False)
        return
    except Exception:
        pass
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(width, height), dpi=144)
    fig.patch.set_facecolor(spec.get("bg") or "#FFFFFF")
    ax.set_facecolor(spec.get("bg") or "#FFFFFF")
    if ctype == "line":
        ax.plot(categories, values, color=color, linewidth=2.2, marker="o", markersize=5)
    elif ctype == "area":
        xs = list(range(len(categories)))
        ax.fill_between(xs, values, color=color, alpha=0.28)
        ax.plot(xs, values, color=color, linewidth=2.0)
        ax.set_xticks(xs)
        ax.set_xticklabels(categories)
    elif ctype == "barh":
        ax.barh(categories, values, color=color)
    else:
        ax.bar(categories, values, color=color)
    if title:
        ax.set_title(title, fontsize=10, fontweight="bold", loc="left", pad=8)
    ax.grid(axis="y" if ctype != "barh" else "x", linestyle="--", alpha=0.25)
    ax.spines[["top", "right"]].set_visible(False)
    if len(categories) > 6 and ctype != "barh":
        plt.xticks(rotation=25, ha="right", fontsize=8)
    fig.tight_layout()
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)


def run_all(params=None):
    return {sid: slot_value(sid, params) for sid in SLOT_SPECS}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Workbench slot pipeline")
    ap.add_argument("--slot")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--params", default="", help="JSON parameter map")
    ap.add_argument("--param", action="append", default=[], help="Override key=value")
    args = ap.parse_args(argv)
    params = {}
    if args.params:
        try:
            loaded = json.loads(args.params)
            if isinstance(loaded, dict):
                params.update(loaded)
        except Exception:
            pass
    for item in args.param or []:
        if "=" in item:
            k, v = item.split("=", 1)
            params[k.strip()] = v.strip()
    if args.list:
        print(json.dumps(SLOT_SPECS, indent=2))
        return 0
    if args.slot:
        print(json.dumps(slot_value(args.slot, params)))
        return 0
    print(json.dumps(run_all(params)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _emit_pipeline(manifest: dict[str, Any], specs: dict[str, dict[str, Any]]) -> str:
    """Substitute the generator tokens. The body is plain Python, never .format()."""
    first = next(iter(specs), "s01_m01")
    text = PIPELINE_HEADER
    for token, value in {
        "{slug}": manifest["project_id"],
        "{first_slot}": first,
        "{specs}": pprint.pformat(specs, width=100, sort_dicts=False),
        "{dot_csv}": ".csv", "{dot_tsv}": ".tsv", "{dot_parquet}": ".parquet",
        "{dot_xlsx}": ".xlsx", "{dot_xltx}": ".xltx", "{dot_xlsm}": ".xlsm",
        "{dot_duckdb}": ".duckdb", "{dot_db}": ".db",
    }.items():
        text = text.replace(token, value)
    return text


def _wiring_prompt(manifest: dict[str, Any], profile: dict[str, Any] | None) -> str:
    slot_rows = [
        {
            "id": s["id"], "kind": s["kind"], "page": s["page"],
            "label": _label_for(s, manifest["slots"]),
            "legacy_value": s["legacy_value"], "meta": s.get("meta"),
        }
        for s in manifest["slots"]
    ]
    return textwrap.dedent(f"""\
        # Workbench wiring prompt — {manifest['name']}

        You are wiring a document template to a data source. Return JSON only:
        `{{"answers": [{{"slot_id": "...", "text": "..."}}]}}` for `text` slots and nothing else.
        Metric, table, and visual slots are wired by the engine from column matches.

        ## Template inventory
        ```json
        {json.dumps(slot_rows, indent=2, ensure_ascii=False)}
        ```

        ## Data schema
        ```json
        {json.dumps(profile or {}, indent=2, ensure_ascii=False)}
        ```

        ## Rules
        - Write in the voice of the deck: short action titles, no hedging, no bullet glyphs.
        - Every number must come from the schema. Never invent a figure.
        - One sentence per text slot. Lead with the finding, not the method.
        """)


def generate_wiring(
    workspace_dir: str | Path,
    slug: str,
    *,
    data_source: str | None = None,
    answers: dict[str, Any] | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Attach a data source and emit ``pipeline.py`` with one function per slot."""
    manifest = load_manifest(workspace_dir, slug)
    root = project_dir(workspace_dir, slug)

    profile = None
    if data_source:
        if str(data_source).strip().startswith("dataflow://"):
            df_res = profile_dataflow_datasets(workspace_dir, slug)
            manifest = df_res["manifest"]
            profile = next(
                (d for d in (manifest.get("data_sources") or []) if d.get("path") == str(data_source).strip()),
                None,
            )
        else:
            source_path = Path(data_source)
            if not source_path.is_absolute():
                source_path = Path(workspace_dir).resolve() / data_source
            profile = profile_data_source(workspace_dir, source_path)
            existing = [d for d in manifest.get("data_sources") or [] if d.get("path") != profile["path"]]
            manifest["data_sources"] = (existing + [profile])[-8:]

    tables = (profile or {}).get("tables") or []
    if not tables:
        for ds in manifest.get("data_sources") or []:
            tables.extend(ds.get("tables") or [])

    ds_paths: dict[str, str] = {}
    if profile:
        for table in profile.get("tables") or []:
            ds_paths[str(table.get("name"))] = str(profile.get("path") or "")
    for ds in manifest.get("data_sources") or []:
        for table in ds.get("tables") or []:
            ds_paths.setdefault(str(table.get("name")), str(ds.get("path") or ""))
    frames: dict[str, Any] = {}
    for tname, tpath in ds_paths.items():
        frame = _load_table_frame(workspace_dir, tpath, tname)
        if frame is not None:
            frames[tname] = frame

    bp_path = root / "blueprint.json"
    bp_theme: dict[str, Any] = {}
    if bp_path.exists():
        try:
            bp_theme = (json.loads(bp_path.read_text(encoding="utf-8")).get("theme") or {})
        except Exception:
            bp_theme = {}
    visual_idx = 0
    specs: dict[str, dict[str, Any]] = {}
    linked = 0
    unanswered: list[str] = []

    for slot in manifest["slots"]:
        if slot.get("status") == "ignored":
            slot["pipeline_fn"] = ""
            continue
        kind = slot["kind"]
        base = {
            "kind": kind,
            "w": slot["bbox"]["w"],
            "h": slot["bbox"]["h"],
        }
        if kind == "metric":
            if not tables:
                unanswered.append(slot["id"])
                continue
            label = _label_for(slot, manifest["slots"])
            match = _match_column(label, slot, tables, frames)
            if not match:
                unanswered.append(slot["id"])
                slot["status"] = "unlinked"
                continue
            ds_path = (ds_paths.get(str(match.get("table")))
                       or (profile or {}).get("path")
                       or (manifest.get("data_sources") or [{}])[-1].get("path"))
            if not ds_path:
                unanswered.append(slot["id"])
                continue
            # Prefer a source path that actually contains the matched table.
            table = next((t for t in tables if t.get("name") == match["table"]), None)
            frame = _load_table_frame(workspace_dir, ds_path, match["table"])
            if frame is not None and match["column"] in getattr(frame, "columns", []):
                series = _series_for(frame, match["column"], match["period"])
            else:
                series = _series_for_table(table, match["column"], match["period"]) if table else None
            agg = _choose_agg(slot.get("meta", {}).get("numeric"), series) if series is not None else "last"
            specs[slot["id"]] = {
                **base,
                "source": _source_for_table(manifest, match["table"], ds_path),
                "table": match["table"],
                "column": match["column"],
                "period": match["period"],
                "agg": agg,
                "format": slot.get("meta", {}).get("format") or "number",
                "label": label[:120],
                "match_score": match["score"],
            }
            slot["status"] = "linked"
            slot["pipeline_fn"] = f"slot_{slot['id']}"
            linked += 1

        elif kind == "text":
            if slot.get("meta", {}).get("role") == "metric_label":
                slot["status"] = "ignored"
                continue
            answered = ""
            if answers:
                answered = str((answers.get(slot["id"]) or {}).get("text")
                               if isinstance(answers.get(slot["id"]), dict)
                               else answers.get(slot["id"]) or "").strip()
            specs[slot["id"]] = {**base, "parts": [], "text": answered[:1200],
                                 "source": "",
                                 "generated": "answer" if answered else "derived"}
            slot["status"] = "linked"
            slot["pipeline_fn"] = f"slot_{slot['id']}"
            linked += 1

        elif kind == "table":
            if not tables:
                unanswered.append(slot["id"])
                continue
            table = tables[0]
            ds_path = (profile or {}).get("path") or (manifest.get("data_sources") or [{}])[-1].get("path")
            specs[slot["id"]] = {
                **base,
                "source": _source_for_table(manifest, table.get("name"), ds_path),
                "table": table.get("name"),
                "limit": min(40, max(6, int(table.get("rows") or 12))),
            }
            slot["status"] = "linked"
            slot["pipeline_fn"] = f"slot_{slot['id']}"
            linked += 1

        elif kind == "visual":
            if not tables:
                unanswered.append(slot["id"])
                continue
            table = tables[0]
            cols = [c for c in table.get("columns") or []]
            cat = next((c["name"] for c in cols if str(c.get("type")) == "VARCHAR"), None)
            val = next((c["name"] for c in cols if str(c.get("type")) in ("DOUBLE", "BIGINT", "INTEGER", "FLOAT")), None)
            if not val:
                unanswered.append(slot["id"])
                continue
            ds_path = (profile or {}).get("path") or (manifest.get("data_sources") or [{}])[-1].get("path")
            specs[slot["id"]] = {
                **base,
                "source": _source_for_table(manifest, table.get("name"), ds_path),
                "table": table.get("name"),
                "category": cat,
                "column": val,
                "series_name": val,
                "chart_type": "bar",
                "color": _theme_chart_color(bp_theme, visual_idx),
                "bg": (bp_theme.get("colors") or {}).get("background") or "#FFFFFF",
                "limit": 24,
            }
            slot["status"] = "linked"
            slot["pipeline_fn"] = f"slot_{slot['id']}"
            linked += 1
            visual_idx += 1

    # Text slots are created before metrics are known; distribute facts now.
    _distribute_parts(manifest["slots"], specs, _compose_parts(specs))

    pipeline_text = _emit_pipeline(manifest, specs)
    pipeline_path = root / "pipeline.py"
    pipeline_path.write_text(pipeline_text, encoding="utf-8")
    (root / "wiring_prompt.md").write_text(_wiring_prompt(manifest, profile), encoding="utf-8")

    manifest["status"] = "wired" if specs else "ingested"
    manifest["wiring"] = {
        "generated_at": _now(),
        "mode": mode or ("answers" if answers else "heuristic"),
        "linked": linked,
        "unlinked": len(unanswered),
        "specs": len(specs),
        "data_source": (profile or {}).get("path"),
    }
    bp = _sync_blueprint_dataflow(workspace_dir, manifest, specs)
    save_manifest(workspace_dir, manifest)
    return {
        "ok": True,
        "action": "workbench_wiring",
        "project_id": slug,
        "manifest": manifest,
        "blueprint": bp,
        "pipeline": {"path": _rel(workspace_dir, pipeline_path), "code": pipeline_text,
                     "slots": len(specs)},
        "linked": linked,
        "unlinked": unanswered,
        "prompt": _rel(workspace_dir, root / "wiring_prompt.md"),
    }


def _project_relative(manifest: dict[str, Any], path: str | None) -> str:
    """Rewrite a workspace-relative path as project-relative (pipeline.py lives there)."""
    raw = str(path or "")
    prefix = f"blueprints/{manifest['project_id']}/"
    return raw[len(prefix):] if raw.startswith(prefix) else raw


def _source_for_table(manifest: dict[str, Any], table_name: str | None, fallback: str) -> str:
    for ds in manifest.get("data_sources") or []:
        if any(t.get("name") == table_name for t in ds.get("tables") or []):
            return _project_relative(manifest, ds.get("path"))
    return _project_relative(manifest, fallback)


def _load_table_frame(workspace_dir: str | Path, ds_path: str | None,
                      table_name: str | None) -> Any:
    """Load the real dataframe for a table (file or dataflow://<dataset>)."""
    import pandas as pd

    if not ds_path:
        return None
    raw_s = str(ds_path).strip()
    if raw_s.startswith("dataflow://"):
        dname = raw_s[len("dataflow://"):].strip() or str(table_name or "")
        # Locate cached CSV under workspace/blueprints/*/data/_df_<dname>.csv if available
        bp_base = Path(workspace_dir).resolve() / "blueprints"
        for cand in sorted(bp_base.glob(f"*/data/_df_{dname}.csv")):
            try:
                return pd.read_csv(cand)
            except Exception:
                pass
        return None
    path = Path(workspace_dir).resolve() / raw_s
    if not path.exists():
        return None
    ext = path.suffix.lower()
    try:
        if ext in (".csv", ".tsv"):
            return pd.read_csv(path, sep="\t" if ext == ".tsv" else ",")
        if ext == ".parquet":
            return pd.read_parquet(path)
        if ext in (".xlsx", ".xlsm", ".xltx"):
            return pd.read_excel(path, sheet_name=table_name or 0)
        if ext in (".duckdb", ".db"):
            import duckdb

            con = duckdb.connect(str(path), read_only=True)
            try:
                return con.execute(f'SELECT * FROM "{table_name}"').df()
            finally:
                con.close()
    except Exception:
        return None
    return None


def profile_dataflow_datasets(
    workspace_dir: str | Path,
    slug: str,
    *,
    blueprint: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the blueprint's Data Flow pipeline and profile every published dataset for Workbench linking."""
    from .pipeline.runner import run_pipeline

    manifest = load_manifest(workspace_dir, slug)
    root = project_dir(workspace_dir, slug)
    bp_path = root / "blueprint.json"
    if isinstance(blueprint, dict):
        bp = normalize_blueprint(blueprint)
        bp_path.write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")
    elif bp_path.exists():
        bp = normalize_blueprint(json.loads(bp_path.read_text(encoding="utf-8")))
    else:
        return {"ok": True, "datasets": [], "manifest": manifest}

    pipe_nodes = (bp.get("pipeline") or {}).get("nodes") or []
    pub_nodes = [n for n in pipe_nodes if n.get("op") == "dataset" and n.get("name")]
    if not pub_nodes:
        return {"ok": True, "datasets": [], "manifest": manifest}

    eff_params = _effective_params(manifest, params)
    datasets_map: dict[str, Any] = {}
    run_error = ""
    try:
        res = run_pipeline(bp, params=eff_params, base_dir=Path(workspace_dir).resolve())
        datasets_map = res.datasets or {}
    except Exception as exc:
        run_error = str(exc)

    (root / "data").mkdir(parents=True, exist_ok=True)
    df_sources: list[dict[str, Any]] = []
    for pub in pub_nodes:
        dname = str(pub.get("name") or "").strip()
        if not dname:
            continue
        ds_path = f"dataflow://{dname}"
        df = datasets_map.get(dname)
        if df is not None:
            table_prof = _profile_dataframe(df, dname)
            try:
                df.to_csv(root / "data" / f"_df_{dname}.csv", index=False)
            except Exception:
                pass
        else:
            table_prof = {"name": dname, "rows": None, "columns": [], "sample": []}
        df_sources.append({
            "id": f"df_{_safe_ident(dname, 'ds')}",
            "name": f"{dname} (Data Flow)",
            "kind": "dataflow",
            "dataset": dname,
            "publish_node_id": str(pub.get("id") or ""),
            "path": ds_path,
            "tables": [table_prof],
            "profiled_at": _now(),
        })

    # Keep file sources + refresh Data Flow dataset entries cleanly
    file_sources = [d for d in (manifest.get("data_sources") or []) if str(d.get("kind") or "") != "dataflow"]
    manifest["data_sources"] = file_sources + df_sources
    manifest["params"] = _ensure_workbench_params(workspace_dir, manifest, bp.get("params"))
    save_manifest(workspace_dir, manifest)
    return {
        "ok": True,
        "action": "workbench_dataflow_datasets",
        "project_id": slug,
        "datasets": df_sources,
        "warning": run_error or None,
        "manifest": manifest,
    }


def attach_data_source(workspace_dir: str | Path, slug: str, name: str, raw: bytes) -> dict[str, Any]:
    """Store an uploaded data source inside the project and profile it."""
    manifest = load_manifest(workspace_dir, slug)
    root = project_dir(workspace_dir, slug)
    (root / "data").mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(str(name)).name) or "data.csv"
    target = root / "data" / safe_name
    target.write_bytes(raw)
    profile = profile_data_source(workspace_dir, target)
    manifest["data_sources"] = [
        d for d in manifest.get("data_sources") or [] if d.get("path") != profile["path"]
    ][-3:] + [profile]
    save_manifest(workspace_dir, manifest)
    return profile


def _compose_parts(specs: dict[str, Any]) -> list[dict[str, str]]:
    """Metric-referencing fragments a text slot can render at runtime."""
    parts: list[dict[str, str]] = []
    for sid, spec in specs.items():
        if spec.get("kind") != "metric":
            continue
        label = re.sub(r"\s+", " ", str(spec.get("label") or spec.get("column") or "")).strip()
        if not label:
            continue
        fmt = spec.get("format") or "number"
        if fmt == "percent":
            template = f"{label} held at {{display}}"
        elif fmt == "currency":
            template = f"{label} came in at {{display}}"
        else:
            template = f"{label} was {{display}}"
        parts.append({"slot": sid, "template": template})
        if len(parts) >= 4:
            break
    return parts


def _distribute_parts(slots: list[dict[str, Any]], specs: dict[str, Any],
                      parts: list[dict[str, str]]) -> None:
    """Give the first narrative slot the full headline, later slots one fact each."""
    text_slots = [s for s in slots if s["kind"] == "text" and s["id"] in specs]
    for index, slot in enumerate(text_slots):
        if not parts:
            specs[slot["id"]]["parts"] = []
            continue
        if index == 0:
            specs[slot["id"]]["parts"] = parts
        elif len(parts) > 1:
            specs[slot["id"]]["parts"] = [parts[min(index - 1, len(parts) - 1)]]
        else:
            specs[slot["id"]]["parts"] = parts


# ------------------------------------------------------- Blueprint + Data Flow sync
def _extract_op_for_kind(kind: str) -> str:
    k = str(kind or "").strip().lower()
    if k == "parquet":
        return "parquet"
    if k == "excel":
        return "excel"
    if k == "duckdb":
        return "duckdb"
    return "csv"


def _iter_bp_nodes_with_page(bp: dict[str, Any]):
    """Yield (page, node) for every node in the blueprint."""
    def walk(page: dict[str, Any], nodes: Any):
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            yield page, node
            if node.get("children"):
                yield from walk(page, node["children"])

    for page in bp.get("pages") or []:
        yield from walk(page, page.get("nodes") or [])


def _latest_period_value(workspace_dir: str | Path, manifest: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return (period_col, latest_period_str) from attached data sources, if any."""
    for ds in manifest.get("data_sources") or []:
        ds_path = ds.get("path")
        for tbl in ds.get("tables") or []:
            cols = [c["name"] for c in tbl.get("columns") or []]
            pcol = next((c for c in cols if re.search(r"(period|date|month|year|quarter|week)", c, re.I)), None)
            if not pcol:
                continue
            frame = _load_table_frame(workspace_dir, ds_path, tbl.get("name"))
            if frame is not None and pcol in getattr(frame, "columns", []):
                vals = [str(v).strip() for v in frame[pcol].dropna().tolist() if str(v).strip()]
                if vals:
                    vals.sort()
                    return pcol, vals[-1]
            sample = tbl.get("sample") or []
            if sample and pcol in cols:
                idx = cols.index(pcol)
                vals = sorted(str(r[idx]).strip() for r in sample if idx < len(r) and str(r[idx]).strip())
                if vals:
                    return pcol, vals[-1]
    return None, None


def _ensure_workbench_params(workspace_dir: str | Path, manifest: dict[str, Any],
                             bp_params: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Merge manifest.params and blueprint.params, seeding report_period + as_of_date when missing."""
    existing = list(manifest.get("params") or bp_params or [])
    by_name: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for item in existing:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        name = str(item["name"]).strip()
        if name in by_name:
            continue
        entry = {
            "name": name,
            "type": str(item.get("type") or "string"),
            "default": "" if item.get("default") is None else str(item.get("default")),
            "description": str(item.get("description") or ""),
        }
        by_name[name] = entry
        ordered.append(entry)

    pcol, latest = _latest_period_value(workspace_dir, manifest)
    if "report_period" not in by_name:
        entry = {
            "name": "report_period",
            "type": "string",
            "default": latest or datetime.now(timezone.utc).strftime("%Y-%m"),
            "description": f"Reporting cutoff ({pcol or 'period'} <= report_period)",
        }
        by_name["report_period"] = entry
        ordered.insert(0, entry)
    elif latest and not by_name["report_period"]["default"]:
        by_name["report_period"]["default"] = latest

    if "as_of_date" not in by_name:
        entry = {
            "name": "as_of_date",
            "type": "date",
            "default": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "description": "Publication as-of date",
        }
        by_name["as_of_date"] = entry
        ordered.append(entry)

    manifest["params"] = ordered
    return ordered


def _effective_params(manifest: dict[str, Any], overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in manifest.get("params") or []:
        if isinstance(p, dict) and p.get("name"):
            out[str(p["name"])] = "" if p.get("default") is None else str(p.get("default"))
    for k, v in (overrides or {}).items():
        if k and v is not None:
            out[str(k)] = str(v)
    return out


def update_params(workspace_dir: str | Path, slug: str,
                  params: list[dict[str, Any]] | dict[str, Any]) -> dict[str, Any]:
    """Persist parameter updates into both manifest.json and blueprint.json."""
    manifest = load_manifest(workspace_dir, slug)
    root = project_dir(workspace_dir, slug)
    bp_path = root / "blueprint.json"
    bp = json.loads(bp_path.read_text(encoding="utf-8")) if bp_path.exists() else {}

    if isinstance(params, dict):
        cur = _ensure_workbench_params(workspace_dir, manifest, bp.get("params"))
        by_name = {p["name"]: p for p in cur}
        for k, v in params.items():
            name = re.sub(r"[^a-zA-Z0-9_]+", "_", str(k).strip()).strip("_")
            if not name:
                continue
            if name in by_name:
                by_name[name]["default"] = "" if v is None else str(v)
            else:
                entry = {"name": name, "type": "string", "default": "" if v is None else str(v), "description": ""}
                cur.append(entry)
                by_name[name] = entry
        norm_params = cur
    else:
        norm_params = []
        seen: set[str] = set()
        for item in params or []:
            if not isinstance(item, dict):
                continue
            name = re.sub(r"[^a-zA-Z0-9_]+", "_", str(item.get("name") or "").strip()).strip("_")
            if not name or name in seen:
                continue
            seen.add(name)
            norm_params.append({
                "name": name,
                "type": str(item.get("type") or "string"),
                "default": "" if item.get("default") is None else str(item.get("default")),
                "description": str(item.get("description") or ""),
            })

    manifest["params"] = norm_params
    if bp:
        bp["params"] = norm_params
        bp_path.write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")
    save_manifest(workspace_dir, manifest)
    return {
        "ok": True,
        "action": "workbench_params",
        "project_id": slug,
        "params": norm_params,
        "manifest": manifest,
        "blueprint": bp or None,
    }


def _specs_from_manifest(manifest: dict[str, Any], theme: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Rebuild SLOT_SPECS cleanly from each slot's stored binding dict."""
    specs: dict[str, dict[str, Any]] = {}
    visual_idx = 0
    for slot in manifest.get("slots") or []:
        if slot.get("status") != "linked":
            continue
        kind = slot.get("kind") or "text"
        b = slot.get("binding") or {}
        base = {
            "kind": kind,
            "w": int((slot.get("bbox") or {}).get("w") or 480),
            "h": int((slot.get("bbox") or {}).get("h") or 260),
        }
        if kind == "metric":
            col = str(b.get("column") or "").strip()
            src = str(b.get("source") or "").strip()
            if not col or not src:
                continue
            specs[slot["id"]] = {
                **base,
                "source": src,
                "table": str(b.get("table") or ""),
                "column": col,
                "period": b.get("period"),
                "agg": str(b.get("agg") or "last"),
                "format": str(b.get("format") or slot.get("meta", {}).get("format") or "number"),
                "label": str(slot.get("name") or col)[:120],
            }
        elif kind == "table":
            src = str(b.get("source") or "").strip()
            if not src:
                continue
            specs[slot["id"]] = {
                **base,
                "source": src,
                "table": str(b.get("table") or ""),
                "columns": list(b.get("columns") or []),
                "limit": int(b.get("limit") or 25),
            }
        elif kind == "visual":
            src = str(b.get("source") or "").strip()
            col = str(b.get("column") or "").strip()
            if not src or not col:
                continue
            specs[slot["id"]] = {
                **base,
                "source": src,
                "table": str(b.get("table") or ""),
                "category": b.get("category"),
                "column": col,
                "series_name": str(b.get("series_name") or slot.get("name") or col),
                "chart_type": str(b.get("chart_type") or "bar"),
                "color": str(b.get("color") or _theme_chart_color(theme, visual_idx)),
                "bg": str((theme or {}).get("colors", {}).get("background") or "#FFFFFF"),
                "limit": int(b.get("limit") or 24),
            }
            visual_idx += 1
        elif kind == "text":
            specs[slot["id"]] = {
                **base,
                "parts": list(b.get("parts") or []),
                "text": str(b.get("text") or ""),
                "source": "",
                "generated": "answer" if b.get("text") else "derived",
            }
    parts = _compose_parts(specs)
    for slot in manifest.get("slots") or []:
        sid = slot["id"]
        if slot.get("kind") == "text" and sid in specs and not specs[sid].get("text"):
            specs[sid]["parts"] = parts
    return specs


def _sync_blueprint_dataflow(
    workspace_dir: str | Path,
    manifest: dict[str, Any],
    specs: dict[str, dict[str, Any]],
    *,
    theme_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Hydrate blueprint.json with REAL Data Flow ELT nodes, green canvas bind
    links, native aiText prompts, and metrics governance entries.
    """
    slug = manifest["project_id"]
    root = project_dir(workspace_dir, slug)
    bp_path = root / "blueprint.json"
    if bp_path.exists():
        bp = json.loads(bp_path.read_text(encoding="utf-8"))
    else:
        bp = normalize_blueprint({"meta": {"name": manifest.get("name") or slug, "slug": slug}})

    if isinstance(theme_override, dict) and theme_override:
        bp["theme"] = normalize_theme(theme_override)
        (root / "theme.yaml").write_text(
            yaml.safe_dump(bp["theme"], sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    elif bp.get("theme"):
        bp["theme"] = normalize_theme(bp["theme"])

    existing_pipe = bp.get("pipeline") or {"engine": "duckdb", "nodes": [], "edges": []}
    keep_nodes = [n for n in (existing_pipe.get("nodes") or []) if not str(n.get("id") or "").startswith("wb_")]
    keep_edges = [e for e in (existing_pipe.get("edges") or []) if not str(e.get("id") or "").startswith("wb_")]

    wb_nodes: list[dict[str, Any]] = []
    wb_edges: list[dict[str, Any]] = []
    table_to_dataset: dict[str, dict[str, str]] = {}
    used_ds_names: set[str] = {str(n.get("name") or "") for n in keep_nodes if n.get("op") == "dataset"}

    y_cursor = 60
    edge_seq = 0
    for ds_idx, ds in enumerate(manifest.get("data_sources") or []):
        ds_kind = str(ds.get("kind") or "csv").lower()
        if ds_kind in ("sql-schema", "dataflow"):
            if ds_kind == "dataflow":
                dname = str(ds.get("dataset") or "").strip()
                if dname:
                    table_to_dataset.setdefault(dname, {
                        "dataset": dname,
                        "extract_id": "",
                        "publish_id": str(ds.get("publish_node_id") or ""),
                    })
            continue
        ds_path = str(ds.get("path") or "").strip()
        if not ds_path:
            continue
        op = _extract_op_for_kind(ds_kind)
        tables = ds.get("tables") or [{"name": Path(ds_path).stem}]
        for tbl in tables:
            tname = str(tbl.get("name") or Path(ds_path).stem)
            ds_ident = _safe_ident(tname, "dataset")
            if ds_ident in used_ds_names and tname not in table_to_dataset:
                ds_ident = f"{ds_ident}_{ds_idx + 1}"
            used_ds_names.add(ds_ident)
            ext_id = f"wb_ext_{ds_ident}"
            pub_id = f"wb_pub_{ds_ident}"
            ext_cfg: dict[str, Any] = {"path": ds_path}
            if op == "csv":
                ext_cfg.update({"delimiter": "\t" if ds_path.lower().endswith(".tsv") else ",", "header": True})
            elif op == "excel":
                ext_cfg["sheet"] = tname
            elif op == "duckdb":
                ext_cfg["table"] = tname

            tbl_cols = [c["name"] for c in (tbl.get("columns") or [])]
            tbl_period = next((c for c in tbl_cols if re.search(r"(period|date|month|year|quarter|week)", c, re.I)), None)
            ext_name = f"{ds_ident}_raw"
            wb_nodes.append({
                "id": ext_id,
                "kind": "extract",
                "op": op,
                "name": ext_name,
                "x": 40,
                "y": y_cursor,
                "config": ext_cfg,
                "note": f"Workbench source: {ds.get('name') or ds_path}",
            })
            upstream_id = ext_id
            pub_x = 380
            if tbl_period:
                flt_id = f"wb_flt_{ds_ident}"
                flt_sql = (
                    f"SELECT * FROM {ext_name} "
                    f"WHERE ('${{report_period}}' = '' OR CAST(\"{tbl_period}\" AS VARCHAR) <= '${{report_period}}') "
                    f"ORDER BY \"{tbl_period}\""
                )
                wb_nodes.append({
                    "id": flt_id,
                    "kind": "transform",
                    "op": "sql",
                    "name": f"{ds_ident}_as_of",
                    "x": 250,
                    "y": y_cursor,
                    "config": {"sql": flt_sql},
                    "note": f"Period cutoff ({tbl_period} <= {{{{report_period}}}})",
                })
                edge_seq += 1
                wb_edges.append({"id": f"wb_e_{edge_seq}", "from": ext_id, "to": flt_id})
                upstream_id = flt_id
                pub_x = 480
            wb_nodes.append({
                "id": pub_id,
                "kind": "publish",
                "op": "dataset",
                "name": ds_ident,
                "x": pub_x,
                "y": y_cursor,
                "config": {"name": ds_ident},
                "note": f"Published dataset for Workbench slots ({tname})",
            })
            edge_seq += 1
            wb_edges.append({"id": f"wb_e_{edge_seq}", "from": upstream_id, "to": pub_id})
            table_to_dataset[tname] = {"dataset": ds_ident, "extract_id": ext_id, "publish_id": pub_id}
            y_cursor += 155

    for n in keep_nodes:
        if n.get("op") == "dataset" and n.get("name"):
            dname = str(n["name"])
            table_to_dataset.setdefault(dname, {"dataset": dname, "extract_id": "", "publish_id": str(n.get("id") or "")})

    bp["pipeline"] = {
        "engine": existing_pipe.get("engine") or "duckdb",
        "nodes": keep_nodes + wb_nodes,
        "edges": keep_edges + wb_edges,
    }

    nodes_by_id: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    nodes_by_slot: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for page, node in _iter_bp_nodes_with_page(bp):
        nid = str(node.get("id") or "")
        if nid:
            nodes_by_id[nid] = (page, node)
        sid = str(node.get("workbenchSlotId") or "")
        if sid:
            nodes_by_slot[sid] = (page, node)

    metrics_list: list[dict[str, Any]] = [
        m for m in (bp.get("metrics") or []) if not str(m.get("id") or "").startswith("wb_")
    ]

    for slot in manifest.get("slots") or []:
        sid = slot["id"]
        spec = specs.get(sid)
        pair = nodes_by_slot.get(sid) or (nodes_by_id.get(str(slot.get("node_id") or "")) if slot.get("node_id") else None)
        page, node = pair if pair else (None, None)
        if page is not None and node is not None:
            slot["page_id"] = str(page.get("id") or "")
            slot["node_id"] = str(node.get("id") or "")
            node["workbenchSlotId"] = sid

        if slot.get("status") != "linked" or not spec:
            slot["dataset"] = ""
            slot["extract_node_id"] = ""
            slot["publish_node_id"] = ""
            if node is not None:
                if (node.get("bind") or {}).get("_workbench"):
                    node.pop("bind", None)
                if (node.get("aiText") or {}).get("_workbench"):
                    node.pop("aiText", None)
            continue

        kind = slot["kind"]
        tname = str(spec.get("table") or "")
        ds_info = table_to_dataset.get(tname) or (next(iter(table_to_dataset.values()), None) if tname else None)
        ds_name = ds_info["dataset"] if ds_info else ""
        slot["dataset"] = ds_name
        slot["extract_node_id"] = ds_info["extract_id"] if ds_info else ""
        slot["publish_node_id"] = ds_info["publish_id"] if ds_info else ""

        if kind == "metric":
            fmt = str(spec.get("format") or "number")
            fmt_spec = _bind_format_spec(fmt)
            slot["binding"] = {
                "source": spec.get("source") or "",
                "table": tname,
                "dataset": ds_name,
                "column": spec.get("column") or "",
                "period": spec.get("period"),
                "agg": spec.get("agg") or "last",
                "format": fmt,
            }
            if node is not None and ds_name:
                node["bind"] = {
                    "dataset": ds_name,
                    "column": spec.get("column") or "",
                    "agg": spec.get("agg") or "last",
                    "format": fmt_spec,
                    "_workbench": True,
                }
                if (node.get("aiText") or {}).get("_workbench"):
                    node.pop("aiText", None)
            if ds_name and spec.get("column"):
                metrics_list.append({
                    "id": f"wb_{sid}",
                    "slotId": sid,
                    "label": slot.get("name") or spec.get("column"),
                    "dataset": ds_name,
                    "column": spec.get("column"),
                    "agg": spec.get("agg") or "last",
                    "format": fmt_spec,
                    "source": spec.get("source") or "",
                    "owner": manifest.get("name") or slug,
                    "formula": f"{spec.get('agg') or 'last'}({ds_name}.{spec.get('column')})",
                    "refresh": "on build",
                    "target": "",
                })

        elif kind == "table":
            slot["binding"] = {
                "source": spec.get("source") or "",
                "table": tname,
                "dataset": ds_name,
                "columns": list(spec.get("columns") or []),
                "limit": int(spec.get("limit") or 25),
            }
            if node is not None and ds_name:
                node["bind"] = {
                    "dataset": ds_name,
                    "columns": list(spec.get("columns") or []),
                    "limit": int(spec.get("limit") or 25),
                    "_workbench": True,
                }

        elif kind == "visual":
            slot["binding"] = {
                "source": spec.get("source") or "",
                "table": tname,
                "dataset": ds_name,
                "category": spec.get("category") or "",
                "column": spec.get("column") or "",
                "series_name": spec.get("series_name") or spec.get("column") or "",
                "chart_type": spec.get("chart_type") or "bar",
                "color": spec.get("color") or _theme_chart_color(bp.get("theme")),
                "limit": int(spec.get("limit") or 24),
            }
            if node is not None and ds_name:
                node["bind"] = {
                    "dataset": ds_name,
                    "categoryColumn": spec.get("category") or "",
                    "valueColumns": [spec.get("column")] if spec.get("column") else [],
                    "chartType": spec.get("chart_type") or "bar",
                    "limit": int(spec.get("limit") or 24),
                    "_workbench": True,
                }

        elif kind == "text":
            existing_b = slot.get("binding") or {}
            prompt = str(existing_b.get("prompt") or f"Write concise executive copy for '{slot.get('name') or sid}' grounded in the wired metrics.")
            context = str(existing_b.get("context") or f"Legacy template text: {slot.get('legacy_value') or ''}")
            criteria = str(existing_b.get("criteria") or "Lead with the key takeaway in 1-2 factual sentences. Cite only live numbers.")
            slot["binding"] = {
                "prompt": prompt,
                "context": context,
                "criteria": criteria,
                "text": str(spec.get("text") or ""),
                "parts": list(spec.get("parts") or []),
            }
            if node is not None:
                node["aiText"] = {
                    "enabled": True,
                    "prompt": prompt,
                    "context": context,
                    "target": "text",
                    "criteria": criteria,
                    "_workbench": True,
                }
                if (node.get("bind") or {}).get("_workbench"):
                    node.pop("bind", None)

    bp["metrics"] = metrics_list
    bp["params"] = _ensure_workbench_params(workspace_dir, manifest, bp.get("params"))
    bp.setdefault("meta", {})["workbench"] = {
        "schema": WORKBENCH_SCHEMA,
        "project_id": slug,
        "linked": sum(1 for sl in manifest.get("slots") or [] if sl.get("status") == "linked"),
        "total": len(manifest.get("slots") or []),
    }

    manifest["dataflow"] = {
        "extract_count": sum(1 for n in bp["pipeline"]["nodes"] if n.get("kind") == "extract"),
        "publish_count": sum(1 for n in bp["pipeline"]["nodes"] if n.get("op") == "dataset"),
        "edge_count": len(bp["pipeline"]["edges"]),
        "datasets": [
            {
                "name": info["dataset"],
                "table": tbl,
                "extract_id": info["extract_id"],
                "publish_id": info["publish_id"],
                "bound_slots": [sl["id"] for sl in manifest.get("slots") or [] if sl.get("dataset") == info["dataset"]],
            }
            for tbl, info in table_to_dataset.items()
        ],
    }

    bp_path.write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")
    return bp


# ------------------------------------------------------------------- slot mutation
def update_slots(workspace_dir: str | Path, slug: str,
                 updates: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply Workbench UI edits (rename, ignore, re-link) and sync Data Flow + blueprint."""
    manifest = load_manifest(workspace_dir, slug)
    root = project_dir(workspace_dir, slug)
    by_id = {s["id"]: s for s in manifest["slots"]}
    changed: list[str] = []
    for update in updates or []:
        slot = by_id.get(str(update.get("id") or ""))
        if slot is None:
            continue
        if "name" in update:
            slot["name"] = str(update.get("name") or "").strip()[:80] or slot["name"]
        if "placeholder" in update:
            slot["placeholder"] = str(update.get("placeholder") or "").strip()[:80] or slot["placeholder"]
        if "kind" in update and str(update["kind"]) in SLOT_KINDS:
            slot["kind"] = str(update["kind"])
        if "status" in update:
            status = str(update.get("status") or "").strip().lower()
            if status in SLOT_STATUSES:
                slot["status"] = status
                if status == "ignored":
                    slot["pipeline_fn"] = ""
                    slot["dataset"] = ""
        changed.append(slot["id"])

    bp_path = root / "blueprint.json"
    theme = json.loads(bp_path.read_text(encoding="utf-8")).get("theme") if bp_path.exists() else None
    specs = _specs_from_manifest(manifest, theme)
    code = ""
    if specs or (root / "pipeline.py").exists():
        code = _emit_pipeline(manifest, specs)
        (root / "pipeline.py").write_text(code, encoding="utf-8")
    bp = _sync_blueprint_dataflow(workspace_dir, manifest, specs)
    manifest["wiring"] = {
        **(manifest.get("wiring") or {}),
        "linked": sum(1 for sl in manifest["slots"] if sl.get("status") == "linked"),
        "unlinked": sum(1 for sl in manifest["slots"] if sl.get("status") == "unlinked"),
        "specs": len(specs),
    }
    save_manifest(workspace_dir, manifest)
    return {
        "ok": True,
        "action": "workbench_manifest",
        "project_id": slug,
        "changed": changed,
        "manifest": manifest,
        "blueprint": bp,
        "code": code,
    }


def update_slot_binding(
    workspace_dir: str | Path,
    slug: str,
    slot_id: str,
    patch: dict[str, Any],
    *,
    theme_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interactively bind or override one slot and sync manifest, pipeline.py, and Data Flow."""
    manifest = load_manifest(workspace_dir, slug)
    root = project_dir(workspace_dir, slug)
    slot = next((s for s in manifest["slots"] if s["id"] == slot_id), None)
    if slot is None:
        return {"ok": False, "error": f"unknown slot: {slot_id}"}

    if "name" in patch and str(patch["name"] or "").strip():
        slot["name"] = str(patch["name"]).strip()[:80]
    if "kind" in patch and str(patch["kind"]) in SLOT_KINDS:
        slot["kind"] = str(patch["kind"])

    binding = dict(slot.get("binding") or {})
    has_binding_input = any(patch.get(k) for k in ("table", "source", "column", "columns", "text", "prompt"))
    raw_status = patch.get("status")
    status = str(raw_status if raw_status is not None else ("linked" if has_binding_input else (slot.get("status") or "linked"))).strip().lower()
    if status not in SLOT_STATUSES:
        status = "linked"

    chosen_table = str(patch.get("table") or binding.get("table") or "").strip()
    explicit_src = str(patch.get("source") or "").strip()
    if chosen_table.startswith("dataflow://"):
        explicit_src = chosen_table
        chosen_table = chosen_table[len("dataflow://"):].strip()
    if chosen_table:
        binding["table"] = chosen_table
        if explicit_src:
            binding["source"] = explicit_src
        else:
            # Prefer a Data Flow dataset if one matches this table name
            df_match = next(
                (d for d in (manifest.get("data_sources") or [])
                 if d.get("kind") == "dataflow" and d.get("dataset") == chosen_table),
                None,
            )
            if df_match:
                binding["source"] = str(df_match["path"])
            else:
                fallback = (manifest.get("data_sources") or [{}])[-1].get("path") or ""
                binding["source"] = _source_for_table(manifest, chosen_table, fallback)
        for ds in manifest.get("data_sources") or []:
            for t in ds.get("tables") or []:
                if t.get("name") == chosen_table:
                    cols = [c["name"] for c in t.get("columns") or []]
                    binding.setdefault("period", next((c for c in cols if re.search(r"(period|date|month|year|quarter|week)", c, re.I)), None))

    for key in ("column", "agg", "format", "category", "chart_type", "color", "series_name",
                "prompt", "context", "criteria", "text"):
        if key in patch and patch[key] is not None:
            binding[key] = str(patch[key])
    if "columns" in patch:
        raw_cols = patch["columns"]
        if isinstance(raw_cols, str):
            binding["columns"] = [c.strip() for c in raw_cols.split(",") if c.strip()]
        elif isinstance(raw_cols, list):
            binding["columns"] = [str(c).strip() for c in raw_cols if str(c).strip()]
    if "limit" in patch and patch["limit"] not in (None, ""):
        try:
            binding["limit"] = max(1, min(500, int(patch["limit"])))
        except (TypeError, ValueError):
            pass

    slot["binding"] = binding
    slot["status"] = status
    slot["pipeline_fn"] = f"slot_{slot['id']}" if status == "linked" else ""

    bp_path = root / "blueprint.json"
    theme = theme_override or (json.loads(bp_path.read_text(encoding="utf-8")).get("theme") if bp_path.exists() else None)
    specs = _specs_from_manifest(manifest, theme)
    code = _emit_pipeline(manifest, specs)
    (root / "pipeline.py").write_text(code, encoding="utf-8")
    bp = _sync_blueprint_dataflow(workspace_dir, manifest, specs, theme_override=theme_override)
    manifest["status"] = "wired" if specs else "ingested"
    manifest["wiring"] = {
        **(manifest.get("wiring") or {}),
        "generated_at": _now(),
        "mode": "interactive",
        "linked": sum(1 for sl in manifest["slots"] if sl.get("status") == "linked"),
        "unlinked": sum(1 for sl in manifest["slots"] if sl.get("status") == "unlinked"),
        "specs": len(specs),
    }
    save_manifest(workspace_dir, manifest)
    return {
        "ok": True,
        "action": "workbench_slot_binding",
        "project_id": slug,
        "slot": slot,
        "manifest": manifest,
        "blueprint": bp,
        "code": code,
    }


def sync_from_blueprint(
    workspace_dir: str | Path,
    blueprint: dict[str, Any],
    *,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Two-way live sync: pull Design, Data Flow, and Theme edits into Workbench,
    or initialize a Workbench manifest directly from ANY active blueprint!
    """
    bp = normalize_blueprint(blueprint)
    meta = bp.get("meta") or {}
    slug = slugify(project_id or (meta.get("workbench") or {}).get("project_id") or meta.get("slug") or meta.get("name") or "active_blueprint")
    root = project_dir(workspace_dir, slug)
    (root / "artifacts").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "template").mkdir(parents=True, exist_ok=True)

    (root / "blueprint.json").write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")
    (root / "theme.yaml").write_text(
        yaml.safe_dump(bp.get("theme") or {}, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    mpath = manifest_path(workspace_dir, slug)
    if mpath.exists():
        manifest = load_manifest(workspace_dir, slug)
    else:
        slots: list[dict[str, Any]] = []
        for p_idx, page in enumerate(bp.get("pages") or [], start=1):
            seq: dict[str, int] = {}
            for node, ox, oy in _frame_children(page):
                ntype = str(node.get("type") or "")
                if ntype in ("frame", "group", "line", "icon"):
                    continue
                if ntype == "table":
                    kind = "table"
                    legacy = f"{len(node.get('rows') or [])}×{len(node.get('columns') or [])} table"
                elif ntype in ("chart", "image"):
                    kind = "visual"
                    legacy = ntype
                elif ntype == "kpi":
                    kind = "metric"
                    legacy = str(node.get("text") or "")
                else:
                    txt = " ".join(str(node.get("text") or "").split())
                    if not txt:
                        continue
                    verdict = _classify_text(txt)
                    if verdict is None and not (node.get("bind") or {}).get("dataset") and not (node.get("aiText") or {}).get("enabled"):
                        continue
                    kind = verdict[0] if verdict else "text"
                    legacy = txt[:400]
                sl = _slot(
                    seq, p_idx, kind,
                    name=str(node.get("name") or legacy[:40] or kind),
                    legacy=legacy,
                    bbox=_bbox(ox + float(node.get("x") or 0), oy + float(node.get("y") or 0),
                               float(node.get("w") or 120), float(node.get("h") or 40)),
                    page_label=str(page.get("name") or f"Page {p_idx}"),
                )
                sl["page_id"] = str(page.get("id") or "")
                sl["node_id"] = str(node.get("id") or "")
                node["workbenchSlotId"] = sl["id"]
                slots.append(sl)
        manifest = {
            "schema": WORKBENCH_SCHEMA,
            "project_id": slug,
            "name": str(meta.get("name") or _pretty(slug)),
            "source_artifact": f"blueprints/{slug}/blueprint.json",
            "source_kind": "blueprint",
            "source_sha256": _sha256(json.dumps(bp, sort_keys=True).encode("utf-8")),
            "status": "ingested",
            "created_at": _now(),
            "updated_at": _now(),
            "page_info": {"pages": len(bp.get("pages") or [])},
            "files": {
                "template": f"blueprints/{slug}/blueprint.json",
                "blueprint": f"blueprints/{slug}/blueprint.json",
                "pipeline": f"blueprints/{slug}/pipeline.py",
                "theme": f"blueprints/{slug}/theme.yaml",
                "markdown": f"blueprints/{slug}/blueprint.md",
                "manifest": f"blueprints/{slug}/manifest.json",
            },
            "slots": slots[:MAX_SLOTS],
            "data_sources": [],
            "wiring": {"generated_at": None, "mode": "blueprint-sync", "linked": 0, "unlinked": len(slots)},
            "report": {"slots": len(slots), "tagged_nodes": len(slots)},
        }

    pipe_nodes = (bp.get("pipeline") or {}).get("nodes") or []
    pipe_edges = (bp.get("pipeline") or {}).get("edges") or []
    existing_paths = {str(d.get("path") or "") for d in manifest.get("data_sources") or []}
    for n in pipe_nodes:
        if n.get("kind") == "extract" and n.get("op") in ("csv", "parquet", "excel", "duckdb"):
            raw_path = str((n.get("config") or {}).get("path") or "").strip()
            if raw_path and raw_path not in existing_paths:
                try:
                    prof = profile_data_source(workspace_dir, raw_path)
                    manifest.setdefault("data_sources", []).append(prof)
                    existing_paths.add(prof["path"])
                except Exception:
                    pass

    node_map: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for page, node in _iter_bp_nodes_with_page(bp):
        if node.get("workbenchSlotId"):
            node_map[str(node["workbenchSlotId"])] = (page, node)
        if node.get("id"):
            node_map[str(node["id"])] = (page, node)

    pub_by_name = {str(n.get("name")): str(n.get("id") or "") for n in pipe_nodes if n.get("op") == "dataset" and n.get("name")}
    for slot in manifest.get("slots") or []:
        pair = node_map.get(slot["id"]) or (node_map.get(str(slot.get("node_id") or "")) if slot.get("node_id") else None)
        if not pair:
            continue
        page, node = pair
        slot["page_id"] = str(page.get("id") or "")
        slot["node_id"] = str(node.get("id") or "")
        bind = node.get("bind") if isinstance(node.get("bind"), dict) else None
        ai_text = node.get("aiText") if isinstance(node.get("aiText"), dict) else None
        if bind and bind.get("dataset"):
            ds_name = str(bind["dataset"])
            slot["dataset"] = ds_name
            slot["publish_node_id"] = pub_by_name.get(ds_name, "")
            slot["status"] = "linked"
            slot["pipeline_fn"] = f"slot_{slot['id']}"
            b = dict(slot.get("binding") or {})
            b["dataset"] = ds_name
            b.setdefault("table", ds_name)
            if bind.get("column"):
                b["column"] = str(bind["column"])
            if bind.get("agg"):
                b["agg"] = str(bind["agg"])
            if bind.get("categoryColumn"):
                b["category"] = str(bind["categoryColumn"])
            if bind.get("valueColumns"):
                b["column"] = str(bind["valueColumns"][0])
            if bind.get("columns"):
                b["columns"] = list(bind["columns"])
            if bind.get("chartType"):
                b["chart_type"] = str(bind["chartType"])
            if bind.get("limit"):
                b["limit"] = int(bind["limit"])
            slot["binding"] = b
        elif ai_text and ai_text.get("enabled"):
            slot["status"] = "linked"
            slot["pipeline_fn"] = f"slot_{slot['id']}"
            b = dict(slot.get("binding") or {})
            b["prompt"] = str(ai_text.get("prompt") or b.get("prompt") or "")
            b["context"] = str(ai_text.get("context") or b.get("context") or "")
            b["criteria"] = str(ai_text.get("criteria") or b.get("criteria") or "")
            slot["binding"] = b

    manifest["dataflow"] = {
        "extract_count": sum(1 for n in pipe_nodes if n.get("kind") == "extract"),
        "publish_count": sum(1 for n in pipe_nodes if n.get("op") == "dataset"),
        "edge_count": len(pipe_edges),
        "datasets": [
            {
                "name": dname,
                "table": dname,
                "extract_id": "",
                "publish_id": pid,
                "bound_slots": [sl["id"] for sl in manifest.get("slots") or [] if sl.get("dataset") == dname],
            }
            for dname, pid in pub_by_name.items()
        ],
    }

    specs = _specs_from_manifest(manifest, bp.get("theme"))
    code = ""
    if specs:
        code = _emit_pipeline(manifest, specs)
        (root / "pipeline.py").write_text(code, encoding="utf-8")
        manifest["status"] = "built" if manifest.get("status") == "built" else "wired"
    elif (root / "pipeline.py").exists():
        code = (root / "pipeline.py").read_text(encoding="utf-8")

    bp["params"] = _ensure_workbench_params(workspace_dir, manifest, bp.get("params"))
    (root / "blueprint.json").write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")
    save_manifest(workspace_dir, manifest)
    return {
        "ok": True,
        "action": "workbench_sync_doc",
        "project_id": slug,
        "manifest": manifest,
        "blueprint": bp,
        "code": code,
    }


# ------------------------------------------------------------------------ test slot
def test_slot(workspace_dir: str | Path, slug: str, slot_id: str, *,
              timeout: int = 120, theme_override: dict[str, Any] | None = None,
              params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute one slot function in a subprocess and return its JSON result."""
    manifest = load_manifest(workspace_dir, slug)
    slot = next((s for s in manifest["slots"] if s["id"] == slot_id), None)
    if slot is None:
        return {"ok": False, "error": f"unknown slot: {slot_id}"}
    root = project_dir(workspace_dir, slug)
    pipeline = root / "pipeline.py"
    if isinstance(theme_override, dict) and theme_override and slot.get("kind") == "visual":
        specs = _specs_from_manifest(manifest, normalize_theme(theme_override))
        if specs:
            pipeline.write_text(_emit_pipeline(manifest, specs), encoding="utf-8")
    if not pipeline.exists():
        return {"ok": False, "error": "pipeline.py not generated yet — run wiring first"}
    eff_params = _effective_params(manifest, params)
    cmd = [sys.executable, str(pipeline), "--slot", slot_id]
    if eff_params:
        cmd.extend(["--params", json.dumps(eff_params)])
    proc = subprocess.run(
        cmd,
        cwd=str(root), capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        return {"ok": False, "slot": slot_id, "error": (proc.stderr or proc.stdout or "").strip()[-4000:]}
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "slot": slot_id, "error": f"non-JSON output: {proc.stdout[:400]}"}
    result["ok"] = True
    result["legacy_value"] = slot.get("legacy_value")
    if result.get("artifact"):
        result["artifact_url"] = f"/blueprint-files/{slug}/{result['artifact']}"
        slot["artifact_path"] = f"blueprints/{slug}/{result['artifact']}"
        save_manifest(workspace_dir, manifest)
    return result


# ---------------------------------------------------------------------------- build
PYRAMID = """# {name}

> Workbench project `{slug}` · built {built} · source `{source}`

## Situation

{situation}

## Complication

{complication}

## Decision Ask

{decision}

## Slot bindings

| Slot | Kind | Page | Legacy value | Wired value | Status |
|---|---|---|---|---|---|
{bindings}

## Pipeline

`pipeline.py` defines {count} slot function(s). Run `python pipeline.py --all` to
reproduce every value in this document. `wiring_prompt.md` holds the agent
prompt used for narrative slots.

## Files

{files}
"""


def build_project(
    workspace_dir: str | Path,
    slug: str,
    *,
    answers: dict[str, Any] | None = None,
    formats: list[str] | None = None,
    params: dict[str, Any] | None = None,
    strict: bool = False,
    prefer_refill: bool = True,
) -> dict[str, Any]:
    """Run every slot, bake results into the blueprint, substitute params, write blueprint.md."""
    manifest = load_manifest(workspace_dir, slug)
    root = project_dir(workspace_dir, slug)
    pipeline = root / "pipeline.py"
    if not pipeline.exists():
        return {"ok": False, "error": "pipeline.py not generated yet — run wiring first"}

    if params:
        update_params(workspace_dir, slug, params)
        manifest = load_manifest(workspace_dir, slug)
    eff_params = _effective_params(manifest, params)
    cmd = [sys.executable, str(pipeline), "--all"]
    if eff_params:
        cmd.extend(["--params", json.dumps(eff_params)])
    proc = subprocess.run(
        cmd,
        cwd=str(root), capture_output=True, text=True, timeout=240,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or proc.stdout or "").strip()[-4000:]}
    try:
        values = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "error": f"non-JSON pipeline output: {proc.stdout[:400]}"}

    unlinked = [s["id"] for s in manifest["slots"] if s.get("status") == "unlinked" and s.get("kind") != "text"]
    for sid, result in values.items():
        slot = next((s for s in manifest["slots"] if s["id"] == sid), None)
        if slot and result.get("ok") and result.get("artifact"):
            slot["artifact_path"] = f"blueprints/{slug}/{result['artifact']}"

    blueprint_path = root / "blueprint.json"
    bp = json.loads(blueprint_path.read_text(encoding="utf-8"))
    if answers:
        for sid, answer in answers.items():
            result = values.get(sid)
            if isinstance(result, dict) and result.get("ok"):
                text = str((answer or {}).get("text") if isinstance(answer, dict) else answer or "").strip()
                if text:
                    result["value"] = text
                    result["display"] = text
    baked = _bake_values(bp, manifest, values, slug)

    # Wire global data rules into Workbench project directory
    try:
        from .data_rules import read_data_rules
        rules_info = read_data_rules(workspace_dir)
        rules_md = str(rules_info.get("markdown") or "").strip()
        if rules_md:
            (root / "DATA_RULES.md").write_text(rules_md, encoding="utf-8")
            manifest.setdefault("files", {})["data_rules"] = _rel(workspace_dir, root / "DATA_RULES.md")
    except Exception:
        pass

    build_errors: list[str] = []
    refill_reports: dict[str, Any] = {}
    if formats:
        from .refill import SUPPORTED_REFILL_FORMATS, refill_template
        from .render import render_format

        out_dir = root / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        src_kind = str(manifest.get("source_kind") or "").lower().lstrip(".")
        tpl_master = root / "template" / f"template_master.{src_kind}" if src_kind else None
        can_refill_native = (
            prefer_refill
            and src_kind in SUPPORTED_REFILL_FORMATS
            and tpl_master is not None
            and tpl_master.exists()
        )

        render_bp = None
        for fmt in formats:
            fmt_l = str(fmt or "").strip().lower().lstrip(".")
            if can_refill_native and fmt_l == src_kind:
                try:
                    out_path = out_dir / f"{slug}.{fmt_l}"
                    rep = refill_template(
                        tpl_master,
                        out_path,
                        manifest.get("slots") or [],
                        values,
                        project_root=root,
                        strict=strict,
                    )
                    refill_reports[fmt_l] = rep
                    if not rep.get("ok"):
                        build_errors.extend(rep.get("errors") or [f"Refill failed for {fmt_l}"])
                except Exception as exc:
                    build_errors.append(f"Refill error ({fmt_l}): {exc}")
                continue
            try:
                if render_bp is None:
                    render_bp = normalize_blueprint(copy.deepcopy(bp))
                    pmap = build_param_map(render_bp, eff_params)
                    render_bp = substitute_blueprint_texts(render_bp, pmap)
                render_format(fmt_l, render_bp, out_dir, base_dir=Path(workspace_dir).resolve(),
                              log=[])
            except Exception as exc:
                build_errors.append(f"Render error ({fmt_l}): {exc}")

        if refill_reports:
            manifest.setdefault("report", {})["refill"] = refill_reports
        if build_errors:
            manifest.setdefault("report", {})["render_error"] = "; ".join(build_errors)
        else:
            manifest.setdefault("report", {}).pop("render_error", None)

    blueprint_path.write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- markdown
    situation = _section_from_slots(manifest, values, "metric", "The report tracks")
    complication = _complication(manifest, values)
    decision = _decision(manifest, values)
    rows = []
    for slot in manifest["slots"]:
        result = values.get(slot["id"]) or {}
        wired = _display_of(result)
        rows.append(f"| `{slot['id']}` | {slot['kind']} | {slot['page']} | "
                    f"{slot['legacy_value'][:60] or '—'} | {wired[:60] or '—'} | {slot['status']} |")
    files = "\n".join(f"- `{k}` → `{v}`" for k, v in (manifest.get("files") or {}).items())
    markdown = PYRAMID.format(
        name=manifest["name"], slug=slug,
        built=_now() + (f" · period `{eff_params['report_period']}`" if eff_params.get("report_period") else ""),
        source=manifest.get("source_artifact"),
        situation=situation, complication=complication, decision=decision,
        bindings="\n".join(rows) or "| — | — | — | — | — | — |",
        count=len(values), files=files,
    )
    md_path = root / "blueprint.md"
    md_path.write_text(markdown, encoding="utf-8")

    manifest["status"] = "failed" if build_errors else "built"
    manifest["built_at"] = _now()
    manifest.setdefault("report", {})["baked_nodes"] = baked
    manifest["report"]["unlinked"] = unlinked
    save_manifest(workspace_dir, manifest)
    return {
        "ok": len(build_errors) == 0,
        **({"error": "; ".join(build_errors), "errors": build_errors} if build_errors else {}),
        **({"refill": refill_reports} if refill_reports else {}),
        "action": "workbench_build",
        "project_id": slug,
        "manifest": manifest,
        "values": values,
        "baked": baked,
        "unlinked": unlinked,
        "markdown": _rel(workspace_dir, md_path),
        "blueprint": _rel(workspace_dir, blueprint_path),
        "blueprint_doc": bp,
        "params": eff_params,
        "outputs": sorted(p.name for p in (root / "output").glob("*")) if (root / "output").exists() else [],
    }


def _display_of(result: dict[str, Any]) -> str:
    if not isinstance(result, dict):
        return ""
    if result.get("display"):
        return str(result["display"])
    if result.get("value") is not None:
        return str(result["value"])
    if result.get("rows"):
        return f"{len(result['rows'])} rows"
    if result.get("artifact"):
        return str(result["artifact"])
    return ""


def _section_from_slots(manifest: dict[str, Any], values: dict[str, Any], kind: str, lead: str) -> str:
    parts: list[str] = []
    for slot in manifest["slots"]:
        if slot["kind"] != kind or slot["status"] != "linked":
            continue
        shown = _display_of(values.get(slot["id"]) or {})
        if not shown:
            continue
        parts.append(f"- **{slot['name']}** — {shown}")
        if len(parts) >= 6:
            break
    if not parts:
        return f"{lead} no wired metrics yet."
    return f"{lead} the following figures, each traced to `pipeline.py`:\n\n" + "\n".join(parts)


def _complication(manifest: dict[str, Any], values: dict[str, Any]) -> str:
    for slot in manifest["slots"]:
        label = f"{slot.get('name')} {slot.get('legacy_value')}".lower()
        if any(k in label for k in ("risk", "issue", "variance", "gap", "shortfall", "overrun", "churn")):
            shown = _display_of(values.get(slot["id"]) or {})
            if shown:
                return f"- **{slot['name']}** — {shown}\n\nThe binding above is the constraint the decision has to respect."
    unlinked = [s["id"] for s in manifest["slots"] if s.get("status") == "unlinked"]
    if unlinked:
        return ("Open item: " + ", ".join(f"`{u}`" for u in unlinked[:6])
                + " still need data. Bind or ignore them before the numbers are treated as final.")
    return "No risk or variance slot was detected in the template; confirm this is intentional."


def _decision(manifest: dict[str, Any], values: dict[str, Any]) -> str:
    metrics = [s for s in manifest["slots"] if s["kind"] == "metric" and s["status"] == "linked"]
    if not metrics:
        return "Wire at least one metric so the ask can cite a number."
    first = metrics[0]
    shown = _display_of(values.get(first["id"]) or {})
    return (f"Approve the plan on the strength of **{first['name']}** ({shown or 'pending'}) "
            f"and the {len(metrics)} wired metric(s) in this pack.")


def _bake_values(bp: dict[str, Any], manifest: dict[str, Any],
                 values: dict[str, Any], slug: str) -> int:
    """Write slot results into their tagged blueprint nodes. Returns nodes changed."""
    by_id = {s["id"]: s for s in manifest["slots"]}
    changed = 0

    def walk(nodes: Any) -> None:
        nonlocal changed
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            sid = node.get("workbenchSlotId")
            if sid and sid in by_id:
                result = values.get(sid) or {}
                slot = by_id[sid]
                if result.get("ok"):
                    ok = _apply_to_node(node, slot, result, slug)
                    changed += 1 if ok else 0
            if node.get("children"):
                walk(node["children"])

    for page in bp.get("pages") or []:
        walk(page.get("nodes") or [])
    return changed


def _apply_to_node(node: dict[str, Any], slot: dict[str, Any], result: dict[str, Any],
                   slug: str) -> bool:
    kind = slot["kind"]
    if kind == "metric":
        shown = result.get("display") or format_number(result.get("value"))
        if not shown:
            return False
        node["text"] = shown
        if node.get("type") == "kpi":
            node["value"] = result.get("value")
        return True
    if kind == "text":
        text = str(result.get("value") or result.get("display") or "")
        if not text:
            return False
        node["text"] = text
        return True
    if kind == "table":
        cols = result.get("columns") or []
        rows = result.get("rows") or []
        if not cols:
            return False
        node["columns"] = [str(c) for c in cols]
        node["rows"] = [[("" if v is None else v) for v in row] for row in rows]
        return True
    if kind == "visual":
        chart = result.get("chart") or {}
        if node.get("type") == "chart" and chart.get("series"):
            node["data"] = {"categories": chart.get("categories") or [],
                            "series": chart.get("series") or []}
            return True
        artifact = result.get("artifact")
        if artifact:
            node["src"] = f"blueprints/{slug}/{artifact}"
            return True
    return False

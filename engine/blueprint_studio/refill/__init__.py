"""In-place OOXML template refill engine (Stage 3: never re-render what you can refill).

Copies template_master{ext} to the requested output path and updates only bound
elements natively per format:
  * PPTX: run-level text replacement, table cell updates, native chart data replacement,
    and picture replacement at original coordinates — preserving slide masters, layouts,
    and every untouched shape verbatim.
  * XLSX: openpyxl.load_workbook cell/named-range and table writes — preserving
    formulas, number formats, styles, and untouched sheets verbatim.
  * DOCX: run-level paragraph and table cell updates — preserving headers, footers,
    styles, and untouched content verbatim.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

SUPPORTED_REFILL_FORMATS = {"pptx", "xlsx", "docx"}


def _coerce_numeric(val: Any) -> int | float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return val
    if isinstance(val, str):
        s = val.strip().replace(",", "").replace("$", "").replace("€", "").replace("£", "")
        if not s:
            return None
        is_pct = s.endswith("%")
        if is_pct:
            s = s[:-1].strip()
        try:
            num = float(s)
            if is_pct:
                return num / 100.0
            return int(num) if num.is_integer() and "." not in s else num
        except ValueError:
            return None
    return None


def _display_value(result: dict[str, Any]) -> str:
    if not isinstance(result, dict):
        return ""
    if result.get("display") is not None and str(result.get("display")) != "":
        return str(result["display"])
    if result.get("value") is not None:
        return str(result["value"])
    return ""


def _resolve_artifact_path(result: dict[str, Any], project_root: Path | None) -> Path | None:
    art = result.get("artifact")
    if not art:
        return None
    p = Path(str(art))
    if p.is_absolute() and p.exists():
        return p
    if project_root is not None:
        cand = project_root / str(art)
        if cand.exists():
            return cand
    return None


# ---------------------------------------------------------------------------
# PPTX in-place refill
# ---------------------------------------------------------------------------

def _iter_pptx_shapes(shapes: Any, ox: float = 0.0, oy: float = 0.0):
    """Yield (shape, x_pt, y_pt, w_pt, h_pt, parent_shapes) recursively."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shp in list(shapes):
        try:
            x = ox + float(shp.left or 0) / 12700.0
            y = oy + float(shp.top or 0) / 12700.0
            w = float(shp.width or 0) / 12700.0
            h = float(shp.height or 0) / 12700.0
        except Exception:
            x = y = w = h = 0.0
        if getattr(shp, "shape_type", None) == MSO_SHAPE_TYPE.GROUP:
            yield from _iter_pptx_shapes(shp.shapes, x, y)
        else:
            yield (shp, x, y, w, h, shapes)


def _replace_pptx_text_preserving_style(shape: Any, new_text: str) -> bool:
    if not getattr(shape, "has_text_frame", False):
        return False
    tf = shape.text_frame
    lines = str(new_text).splitlines() or ['']
    paras = list(tf.paragraphs)
    if not paras:
        p = tf.paragraphs[0]
        p.text = str(new_text)
        return True

    p0 = paras[0]
    if p0.runs:
        p0.runs[0].text = lines[0]
        for extra_run in p0.runs[1:]:
            extra_run.text = ""
    else:
        p0.text = lines[0]

    for idx, p in enumerate(paras[1:], start=1):
        txt = lines[idx] if idx < len(lines) else ""
        if p.runs:
            p.runs[0].text = txt
            for extra_run in p.runs[1:]:
                extra_run.text = ""
        else:
            p.text = txt

    if len(lines) > len(paras):
        ref_font = p0.runs[0].font if p0.runs else None
        for extra_line in lines[len(paras):]:
            np = tf.add_paragraph()
            r = np.add_run()
            r.text = extra_line
            if ref_font is not None:
                try:
                    if ref_font.name:
                        r.font.name = ref_font.name
                    if ref_font.size:
                        r.font.size = ref_font.size
                    if ref_font.bold is not None:
                        r.font.bold = ref_font.bold
                    if ref_font.italic is not None:
                        r.font.italic = ref_font.italic
                except Exception:
                    pass
    return True


def _update_pptx_table(shape: Any, columns: list[Any], rows: list[list[Any]]) -> bool:
    if not getattr(shape, "has_table", False):
        return False
    tbl = shape.table
    n_rows = len(tbl.rows)
    n_cols = len(tbl.columns)
    if n_rows == 0 or n_cols == 0:
        return False

    def _set_cell(cell: Any, text: str) -> None:
        tf = cell.text_frame
        if tf.paragraphs and tf.paragraphs[0].runs:
            tf.paragraphs[0].runs[0].text = text
            for r in tf.paragraphs[0].runs[1:]:
                r.text = ""
            for p in tf.paragraphs[1:]:
                for r in p.runs:
                    r.text = ""
        else:
            cell.text = text

    start_row = 0
    if columns:
        for ci in range(min(n_cols, len(columns))):
            _set_cell(tbl.cell(0, ci), str(columns[ci]))
        start_row = 1

    avail_data_rows = max(0, n_rows - start_row)
    for ri in range(avail_data_rows):
        row_vals = rows[ri] if ri < len(rows) else []
        for ci in range(n_cols):
            val = "" if ci >= len(row_vals) or row_vals[ci] is None else str(row_vals[ci])
            _set_cell(tbl.cell(start_row + ri, ci), val)
    return True


def _update_pptx_chart(shape: Any, result: dict[str, Any]) -> bool:
    if not getattr(shape, "has_chart", False):
        return False
    from pptx.chart.data import CategoryChartData

    chart_spec = result.get("chart") if isinstance(result.get("chart"), dict) else None
    categories: list[Any] = []
    series_list: list[tuple[str, list[float]]] = []

    if chart_spec and chart_spec.get("categories") and chart_spec.get("series"):
        categories = [str(c) for c in chart_spec["categories"]]
        for s in chart_spec["series"]:
            if isinstance(s, dict):
                sname = str(s.get("name") or "Series")
                vals = [float(v) if v is not None else 0.0 for v in (s.get("values") or s.get("data") or [])]
                series_list.append((sname, vals))
    elif result.get("columns") and result.get("rows"):
        cols = list(result["columns"])
        rows = list(result["rows"])
        if len(cols) >= 2 and rows:
            categories = [str(r[0]) if len(r) > 0 else "" for r in rows]
            for ci in range(1, len(cols)):
                vals: list[float] = []
                for r in rows:
                    raw_v = r[ci] if ci < len(r) else 0.0
                    num = _coerce_numeric(raw_v)
                    vals.append(float(num) if num is not None else 0.0)
                series_list.append((str(cols[ci]), vals))

    if not categories or not series_list:
        return False

    cd = CategoryChartData()
    cd.categories = categories
    for sname, vals in series_list:
        padded = vals[:len(categories)] + [0.0] * max(0, len(categories) - len(vals))
        cd.add_series(sname, padded)
    shape.chart.replace_data(cd)
    return True


def _match_pptx_shape(slide_shapes: list[tuple[Any, float, float, float, float, Any]], slot: dict[str, Any]):
    meta = slot.get("meta") or {}
    want_id = meta.get("shape_id")
    want_name = str(meta.get("shape_name") or slot.get("name") or "").strip()
    kind = str(slot.get("kind") or "")
    legacy = str(slot.get("legacy_value") or "").strip()
    bbox = slot.get("bbox") or {}

    def _kind_ok(shp: Any) -> bool:
        if kind == "table":
            return bool(getattr(shp, "has_table", False))
        if kind == "visual":
            return bool(getattr(shp, "has_chart", False)) or getattr(shp, "shape_type", None) in (13, 7, 10)
        if kind in ("metric", "text"):
            return bool(getattr(shp, "has_text_frame", False)) and not bool(getattr(shp, "has_table", False))
        return True

    if want_id is not None:
        for item in slide_shapes:
            if getattr(item[0], "shape_id", None) == want_id:
                return item

    if want_name:
        exact = [item for item in slide_shapes if str(getattr(item[0], "name", "") or "").strip() == want_name and _kind_ok(item[0])]
        if len(exact) == 1:
            return exact[0]

    if kind in ("metric", "text") and legacy:
        text_hits = []
        for item in slide_shapes:
            shp = item[0]
            if _kind_ok(shp) and getattr(shp, "has_text_frame", False):
                if shp.text_frame.text.strip() == legacy:
                    text_hits.append(item)
        if len(text_hits) == 1:
            return text_hits[0]

    if bbox and all(k in bbox for k in ("x", "y", "w", "h")):
        sx, sy = float(bbox["x"]), float(bbox["y"])
        best = None
        best_dist = 1e9
        for item in slide_shapes:
            shp, x, y, w, h, _ = item
            if not _kind_ok(shp):
                continue
            dist = abs(x - sx) + abs(y - sy) + 0.25 * (abs(w - float(bbox["w"])) + abs(h - float(bbox["h"])))
            if dist < best_dist:
                best_dist = dist
                best = item
        if best is not None and best_dist < 180.0:
            return best

    compat = [item for item in slide_shapes if _kind_ok(item[0])]
    if len(compat) == 1:
        return compat[0]
    return None


def refill_pptx(
    template_path: Path,
    output_path: Path,
    slots: list[dict[str, Any]],
    values: dict[str, Any],
    *,
    project_root: Path | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    from pptx import Presentation

    output_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_path, output_path)
    prs = Presentation(str(output_path))

    updated: list[str] = []
    skipped: list[str] = []
    unmatched: list[str] = []
    errors: list[str] = []

    slides = list(prs.slides)
    for slot in slots:
        sid = str(slot.get("id") or "")
        status = str(slot.get("status") or "")
        if status == "ignored":
            skipped.append(sid)
            continue
        result = values.get(sid)
        if not isinstance(result, dict):
            if status == "linked":
                fallback = str((slot.get("binding") or {}).get("fallback") or "error").lower()
                if fallback == "error" and strict:
                    errors.append(f"Linked slot {sid!r} has no computed value")
                else:
                    skipped.append(sid)
            else:
                skipped.append(sid)
            continue
        if not result.get("ok"):
            fallback = str((slot.get("binding") or {}).get("fallback") or "error").lower()
            if status == "linked" and fallback == "error":
                errors.append(f"Linked slot {sid!r} failed: {result.get('error') or 'unknown error'}")
            else:
                skipped.append(sid)
            continue

        page = int(slot.get("page") or 1)
        if page < 1 or page > len(slides):
            if status == "linked":
                unmatched.append(sid)
            else:
                skipped.append(sid)
            continue
        slide = slides[page - 1]
        slide_shapes = list(_iter_pptx_shapes(slide.shapes))
        hit = _match_pptx_shape(slide_shapes, slot)
        if hit is None:
            if status == "linked":
                unmatched.append(sid)
            else:
                skipped.append(sid)
            continue

        shp, _, _, _, _, parent_shapes = hit
        kind = str(slot.get("kind") or "")
        did_update = False
        if kind in ("metric", "text"):
            disp = _display_value(result)
            if disp != "":
                did_update = _replace_pptx_text_preserving_style(shp, disp)
        elif kind == "table":
            cols = result.get("columns") or []
            rows = result.get("rows") or []
            if cols or rows:
                did_update = _update_pptx_table(shp, cols, rows)
        elif kind == "visual":
            if getattr(shp, "has_chart", False):
                did_update = _update_pptx_chart(shp, result)
            if not did_update:
                art = _resolve_artifact_path(result, project_root)
                if art is not None:
                    left, top, width, height = shp.left, shp.top, shp.width, shp.height
                    parent_shapes.add_picture(str(art), left, top, width=width, height=height)
                    shp._element.getparent().remove(shp._element)
                    did_update = True

        if did_update:
            updated.append(sid)
        elif status == "linked":
            skipped.append(sid)

    if strict and unmatched:
        errors.append(f"Linked slot(s) could not be matched in template PPTX: {', '.join(unmatched)}")

    prs.save(str(output_path))
    return {
        "ok": len(errors) == 0,
        "mode": "in_place_refill",
        "format": "pptx",
        "source_template": str(template_path),
        "output_path": str(output_path),
        "updated_slots": updated,
        "skipped_slots": skipped,
        "unmatched_slots": unmatched,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# XLSX in-place refill
# ---------------------------------------------------------------------------

def refill_xlsx(
    template_path: Path,
    output_path: Path,
    slots: list[dict[str, Any]],
    values: dict[str, Any],
    *,
    strict: bool = True,
) -> dict[str, Any]:
    import openpyxl
    from openpyxl.utils import coordinate_to_tuple

    output_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_path, output_path)
    wb = openpyxl.load_workbook(str(output_path), data_only=False)

    updated: list[str] = []
    skipped: list[str] = []
    unmatched: list[str] = []
    errors: list[str] = []

    for slot in slots:
        sid = str(slot.get("id") or "")
        status = str(slot.get("status") or "")
        if status == "ignored":
            skipped.append(sid)
            continue
        result = values.get(sid)
        if not isinstance(result, dict):
            if status == "linked":
                fallback = str((slot.get("binding") or {}).get("fallback") or "error").lower()
                if fallback == "error" and strict:
                    errors.append(f"Linked slot {sid!r} has no computed value")
                else:
                    skipped.append(sid)
            else:
                skipped.append(sid)
            continue
        if not result.get("ok"):
            fallback = str((slot.get("binding") or {}).get("fallback") or "error").lower()
            if status == "linked" and fallback == "error":
                errors.append(f"Linked slot {sid!r} failed: {result.get('error') or 'unknown error'}")
            else:
                skipped.append(sid)
            continue

        meta = slot.get("meta") or {}
        sheet_name = str(meta.get("sheet") or "")
        ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else None
        if ws is None:
            page = int(slot.get("page") or 1)
            if 1 <= page <= len(wb.worksheets):
                ws = wb.worksheets[page - 1]
        if ws is None:
            if status == "linked":
                unmatched.append(sid)
            continue

        kind = str(slot.get("kind") or "")
        if kind in ("metric", "text"):
            coord = meta.get("cell")
            named_range = meta.get("named_range")
            if not coord and named_range and named_range in wb.defined_names:
                dests = list(wb.defined_names[named_range].destinations)
                if dests:
                    dn_sheet, dn_coord = dests[0]
                    if dn_sheet in wb.sheetnames:
                        ws = wb[dn_sheet]
                        coord = dn_coord.replace("$", "").split(":")[0]
            if not coord:
                if status == "linked":
                    unmatched.append(sid)
                continue
            raw_val = result.get("value")
            if kind == "metric":
                num = _coerce_numeric(raw_val)
                ws[coord].value = num if num is not None else _display_value(result)
            else:
                ws[coord].value = _display_value(result)
            updated.append(sid)
        elif kind == "table":
            cols = result.get("columns") or []
            rows = result.get("rows") or []
            if not cols and not rows:
                skipped.append(sid)
                continue
            start_cell = str(meta.get("start_cell") or "A1")
            r0, c0 = coordinate_to_tuple(start_cell)
            cur_r = r0
            if cols:
                for ci, cname in enumerate(cols):
                    cell = ws.cell(row=cur_r, column=c0 + ci)
                    if not (isinstance(cell.value, str) and cell.value.startswith("=")):
                        cell.value = cname
                cur_r += 1
            for rvals in rows:
                for ci, val in enumerate(rvals):
                    cell = ws.cell(row=cur_r, column=c0 + ci)
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        continue
                    cell.value = val
                cur_r += 1
            updated.append(sid)
        else:
            skipped.append(sid)

    if strict and unmatched:
        errors.append(f"Linked slot(s) could not be matched in template XLSX: {', '.join(unmatched)}")

    wb.save(str(output_path))
    return {
        "ok": len(errors) == 0,
        "mode": "in_place_refill",
        "format": "xlsx",
        "source_template": str(template_path),
        "output_path": str(output_path),
        "updated_slots": updated,
        "skipped_slots": skipped,
        "unmatched_slots": unmatched,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# DOCX in-place refill
# ---------------------------------------------------------------------------

def _replace_docx_paragraph_preserving_style(para: Any, new_text: str) -> None:
    if para.runs:
        para.runs[0].text = str(new_text)
        for extra in para.runs[1:]:
            extra.text = ""
    else:
        para.text = str(new_text)


def refill_docx(
    template_path: Path,
    output_path: Path,
    slots: list[dict[str, Any]],
    values: dict[str, Any],
    *,
    strict: bool = True,
) -> dict[str, Any]:
    from docx import Document

    output_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_path, output_path)
    doc = Document(str(output_path))

    updated: list[str] = []
    skipped: list[str] = []
    unmatched: list[str] = []
    errors: list[str] = []

    for slot in slots:
        sid = str(slot.get("id") or "")
        status = str(slot.get("status") or "")
        if status == "ignored":
            skipped.append(sid)
            continue
        result = values.get(sid)
        if not isinstance(result, dict):
            if status == "linked":
                fallback = str((slot.get("binding") or {}).get("fallback") or "error").lower()
                if fallback == "error" and strict:
                    errors.append(f"Linked slot {sid!r} has no computed value")
                else:
                    skipped.append(sid)
            else:
                skipped.append(sid)
            continue
        if not result.get("ok"):
            fallback = str((slot.get("binding") or {}).get("fallback") or "error").lower()
            if status == "linked" and fallback == "error":
                errors.append(f"Linked slot {sid!r} failed: {result.get('error') or 'unknown error'}")
            else:
                skipped.append(sid)
            continue

        meta = slot.get("meta") or {}
        kind = str(slot.get("kind") or "")
        legacy = str(slot.get("legacy_value") or "").strip()

        if kind in ("metric", "text"):
            disp = _display_value(result)
            if disp == "":
                skipped.append(sid)
                continue
            target_para = None
            p_idx = meta.get("paragraph_index")
            if isinstance(p_idx, int) and 0 <= p_idx < len(doc.paragraphs):
                target_para = doc.paragraphs[p_idx]
            elif legacy:
                for p in doc.paragraphs:
                    if p.text.strip() == legacy or (len(legacy) >= 6 and legacy in p.text):
                        target_para = p
                        break
            if target_para is None:
                if status == "linked":
                    unmatched.append(sid)
                continue
            _replace_docx_paragraph_preserving_style(target_para, disp)
            updated.append(sid)
        elif kind == "table":
            cols = result.get("columns") or []
            rows = result.get("rows") or []
            if not cols and not rows:
                skipped.append(sid)
                continue
            t_idx = meta.get("table_index")
            target_tbl = None
            if isinstance(t_idx, int) and 0 <= t_idx < len(doc.tables):
                target_tbl = doc.tables[t_idx]
            elif len(doc.tables) == 1:
                target_tbl = doc.tables[0]
            if target_tbl is None:
                if status == "linked":
                    unmatched.append(sid)
                continue
            n_rows = len(target_tbl.rows)
            n_cols = len(target_tbl.columns)
            start_r = 0
            if cols and n_rows > 0:
                for ci in range(min(n_cols, len(cols))):
                    cell = target_tbl.cell(0, ci)
                    if cell.paragraphs:
                        _replace_docx_paragraph_preserving_style(cell.paragraphs[0], str(cols[ci]))
                    else:
                        cell.text = str(cols[ci])
                start_r = 1
            for ri in range(max(0, n_rows - start_r)):
                rvals = rows[ri] if ri < len(rows) else []
                for ci in range(n_cols):
                    val = "" if ci >= len(rvals) or rvals[ci] is None else str(rvals[ci])
                    cell = target_tbl.cell(start_r + ri, ci)
                    if cell.paragraphs:
                        _replace_docx_paragraph_preserving_style(cell.paragraphs[0], val)
                    else:
                        cell.text = val
            updated.append(sid)
        else:
            skipped.append(sid)

    if strict and unmatched:
        errors.append(f"Linked slot(s) could not be matched in template DOCX: {', '.join(unmatched)}")

    doc.save(str(output_path))
    return {
        "ok": len(errors) == 0,
        "mode": "in_place_refill",
        "format": "docx",
        "source_template": str(template_path),
        "output_path": str(output_path),
        "updated_slots": updated,
        "skipped_slots": skipped,
        "unmatched_slots": unmatched,
        "errors": errors,
    }


def refill_template(
    template_path: str | Path,
    output_path: str | Path,
    slots: list[dict[str, Any]],
    values: dict[str, Any],
    *,
    project_root: str | Path | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Dispatch in-place refill based on template_path extension."""
    tpl = Path(template_path)
    out = Path(output_path)
    ext = tpl.suffix.lower().lstrip(".")
    root = Path(project_root) if project_root is not None else None
    if ext == "pptx":
        return refill_pptx(tpl, out, slots, values, project_root=root, strict=strict)
    if ext == "xlsx":
        return refill_xlsx(tpl, out, slots, values, strict=strict)
    if ext == "docx":
        return refill_docx(tpl, out, slots, values, strict=strict)
    raise ValueError(f"Unsupported in-place refill format: {ext!r}")

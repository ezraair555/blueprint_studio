"""Import existing documents (PPTX, DOCX, XLSX, CSV, HTML, PDF) into editable Blueprint Canvas JSON."""

from __future__ import annotations

import base64
import csv
import io
import math
import os
import re
import sys
import uuid
import zipfile
import zlib
from pathlib import Path
from typing import Any, TextIO

from .model import default_theme, load_theme, normalize_blueprint, save_json, slugify
from .theme.extract import extract_theme

EMU_PER_PX = 9525.0  # 914400 EMU/in / 96 px/in
PT_TO_PX = 4.0 / 3.0


def _uid(prefix: str = "n") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _base_node(ntype: str, **extra: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": _uid("n"),
        "type": ntype,
        "name": ntype.capitalize(),
        "x": 0,
        "y": 0,
        "w": 200,
        "h": 80,
        "rotation": 0,
        "opacity": 1,
        "visible": True,
        "locked": False,
        "fill": "transparent",
        "stroke": "transparent",
        "strokeWidth": 1,
        "radius": 0,
        "shadow": False,
        "text": "",
        "textStyle": None,
        "fontFamily": None,
        "fontSize": None,
        "fontWeight": None,
        "italic": False,
        "color": None,
        "align": "left",
        "valign": "top",
        "lineHeight": 1.25,
        "intent": "",
        "bind": None,
    }
    node.update(extra)
    return node


def _make_frame(
    name: str,
    x: float,
    y: float,
    w: float,
    h: float,
    role: str = "slide",
    preset: str = "custom",
    fill: str = "token:background",
    notes: str = "",
) -> dict[str, Any]:
    return {
        "id": _uid("f"),
        "type": "frame",
        "name": name,
        "x": round(x),
        "y": round(y),
        "w": round(w),
        "h": round(h),
        "fill": fill,
        "role": role,
        "preset": preset,
        "clip": True,
        "notes": notes,
        "visible": True,
        "locked": False,
        "export": {"pdf": True, "pptx": True, "docx": True, "html": True, "xlsx": True},
        "children": [],
    }


#: Office uploads are capped at 25 MB compressed, but a zip entry can expand
#: far beyond that. These bounds stop a small upload from exhausting memory.
MAX_OOXML_ENTRY_BYTES = 64 * 1024 * 1024   # 64 MiB per single entry
MAX_OOXML_TOTAL_BYTES = 200 * 1024 * 1024  # 200 MiB across all entries
MAX_OOXML_ENTRIES = 5000


class OOXMLImportError(ValueError):
    """Raised when an Office archive fails the safety pre-flight."""


def _assert_safe_ooxml(zin: zipfile.ZipFile) -> None:
    """Reject obvious zip bombs before any entry is read into memory.

    ``file_size`` comes from the archive's own central directory, so it is a
    claim rather than proof; the streaming read below enforces the real limit
    regardless of what the directory advertises.
    """
    infos = zin.infolist()
    if len(infos) > MAX_OOXML_ENTRIES:
        raise OOXMLImportError(
            f"Office archive has {len(infos)} entries, above the {MAX_OOXML_ENTRIES} limit."
        )
    declared_total = 0
    for info in infos:
        if info.file_size > MAX_OOXML_ENTRY_BYTES:
            raise OOXMLImportError(
                f"Office archive entry {info.filename!r} declares {info.file_size} bytes, "
                f"above the per-entry limit of {MAX_OOXML_ENTRY_BYTES}."
            )
        declared_total += max(0, int(info.file_size))
        if declared_total > MAX_OOXML_TOTAL_BYTES:
            raise OOXMLImportError(
                f"Office archive expands beyond the {MAX_OOXML_TOTAL_BYTES}-byte total limit."
            )


def _read_entry_capped(zin: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """Read one entry, refusing to buffer more than :data:`MAX_OOXML_ENTRY_BYTES`."""
    with zin.open(info, "r") as fp:
        data = fp.read(MAX_OOXML_ENTRY_BYTES + 1)
    if len(data) > MAX_OOXML_ENTRY_BYTES:
        raise OOXMLImportError(
            f"Office archive entry {info.filename!r} exceeds the per-entry limit of "
            f"{MAX_OOXML_ENTRY_BYTES} bytes."
        )
    return data


def _patch_ooxml_template(data: bytes, old_ct: str, new_ct: str) -> bytes:
    """Patch Office template content-types (.potx/.dotx/.xltx) in memory so python-pptx/docx/openpyxl can open them."""
    buf_in = io.BytesIO(data)
    buf_out = io.BytesIO()
    with zipfile.ZipFile(buf_in, "r") as zin, zipfile.ZipFile(buf_out, "w", zipfile.ZIP_DEFLATED) as zout:
        _assert_safe_ooxml(zin)
        written = 0
        for item in zin.infolist():
            raw = _read_entry_capped(zin, item)
            if item.filename == "[Content_Types].xml":
                raw = raw.decode("utf-8", errors="replace").replace(old_ct, new_ct).encode("utf-8")
            written += len(raw)
            if written > MAX_OOXML_TOTAL_BYTES:
                raise OOXMLImportError(
                    f"Office archive expands beyond the {MAX_OOXML_TOTAL_BYTES}-byte total limit."
                )
            zout.writestr(item, raw)
    return buf_out.getvalue()


def _rgb_to_hex(rgb: Any) -> str | None:
    if rgb is None:
        return None
    s = str(rgb).strip().lstrip("#")
    if len(s) == 8:  # ARGB from openpyxl
        s = s[2:]
    if len(s) == 6 and all(c in "0123456789abcdefABCDEF" for c in s):
        return f"#{s.upper()}"
    return None


def _guess_image_mime(raw: bytes, ext: str = "") -> str:
    if raw.startswith(b"\x89PNG"):
        return "image/png"
    if raw.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if raw.startswith(b"GIF8"):
        return "image/gif"
    if raw.startswith(b"RIFF") and b"WEBP" in raw[:16]:
        return "image/webp"
    if ext.lower().endswith("svg"):
        return "image/svg+xml"
    return "image/png"


def _to_data_url(raw: bytes, ext: str = "") -> str:
    mime = _guess_image_mime(raw, ext)
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


# =====================================================================
# 1. PowerPoint (.pptx / .potx)
# =====================================================================


def _import_pptx(
    filename: str,
    data: bytes,
    report: list[str],
    stats: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    from pptx import Presentation
    from pptx.enum.dml import MSO_FILL
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.enum.text import PP_ALIGN

    _stats = stats if stats is not None else {}

    def _bump_approx(count: int = 1) -> None:
        _stats["approximated"] = _stats.get("approximated", 0) + count

    raw = data
    if filename.lower().endswith(".potx"):
        raw = _patch_ooxml_template(
            data,
            "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
        )

    prs = Presentation(io.BytesIO(raw))
    sw = max(320, round((prs.slide_width or 12192000) / EMU_PER_PX))
    sh = max(200, round((prs.slide_height or 6858000) / EMU_PER_PX))
    preset = "slide-16x9" if abs((sw / sh) - (16 / 9)) < 0.08 else ("slide-4x3" if abs((sw / sh) - (4 / 3)) < 0.08 else "custom")

    frames: list[dict[str, Any]] = []
    total_nodes = 0

    def _safe_fill_hex(fill_obj: Any) -> str | None:
        try:
            if fill_obj.type == MSO_FILL.SOLID and fill_obj.fore_color is not None:
                return _rgb_to_hex(fill_obj.fore_color.rgb)
        except Exception:
            pass
        return None

    def _safe_line_hex(line_obj: Any) -> tuple[str | None, int]:
        try:
            col = _safe_fill_hex(line_obj.fill)
            w = max(1, round((line_obj.width or 12700) / EMU_PER_PX)) if col else 0
            return col, w
        except Exception:
            return None, 0

    def _map_chart_type(ct: Any) -> str:
        name = str(ct or "").upper()
        if "DOUGHNUT" in name:
            return "doughnut"
        if "PIE" in name:
            return "pie"
        if "AREA" in name:
            return "area"
        if "LINE" in name or "SCATTER" in name:
            return "line"
        if "BAR_" in name or name.startswith("BAR"):
            return "bar"
        return "column"

    for idx, slide in enumerate(prs.slides, start=1):
        bg = _safe_fill_hex(slide.background.fill) or "token:background"
        notes_text = ""
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                notes_text = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            pass

        frame = _make_frame(
            name=f"Slide {idx}",
            x=(idx - 1) * (sw + 100),
            y=0,
            w=sw,
            h=sh,
            role="slide",
            preset=preset,
            fill=bg,
            notes=notes_text,
        )

        def _walk_shapes(shapes: Any, ox: float = 0.0, oy: float = 0.0, slide_num: int = idx) -> None:
            nonlocal total_nodes
            for shp in shapes:
                try:
                    x = round((shp.left or 0) / EMU_PER_PX) + ox
                    y = round((shp.top or 0) / EMU_PER_PX) + oy
                    w = max(8, round((shp.width or 0) / EMU_PER_PX))
                    h = max(8, round((shp.height or 0) / EMU_PER_PX))
                except Exception:
                    continue

                if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
                    try:
                        _walk_shapes(shp.shapes, ox=ox, oy=oy, slide_num=slide_num)
                    except Exception:
                        pass
                    continue

                # 1. Table
                if getattr(shp, "has_table", False):
                    tbl = shp.table
                    rows_data = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
                    cols = rows_data[0] if rows_data else ["Col 1"]
                    body = rows_data[1:] if len(rows_data) > 1 else []
                    header_fill = None
                    try:
                        if tbl.rows and tbl.rows[0].cells:
                            header_fill = _safe_fill_hex(tbl.rows[0].cells[0].fill)
                    except Exception:
                        pass
                    frame["children"].append(
                        _base_node(
                            "table",
                            name=shp.name or "Table",
                            x=x,
                            y=y,
                            w=w,
                            h=h,
                            fill="token:background",
                            stroke="token:border",
                            text="",
                            columns=cols,
                            rows=body,
                            headerFill=header_fill,
                            headerColor="#FFFFFF" if header_fill else None,
                            zebra=True,
                            fontSize=12,
                        )
                    )
                    total_nodes += 1
                    continue

                # 2. Chart
                if getattr(shp, "has_chart", False):
                    ch = shp.chart
                    title = ""
                    try:
                        if ch.has_title and ch.chart_title.has_text_frame:
                            title = ch.chart_title.text_frame.text.strip()
                    except Exception:
                        pass
                    cats: list[str] = []
                    series_list: list[dict[str, Any]] = []
                    chart_label = shp.name or title or "Chart"
                    try:
                        plot = ch.plots[0]
                        cats = [str(c.label) for c in plot.categories]
                        for s in plot.series:
                            vals = [float(v) if v is not None else 0.0 for v in s.values]
                            series_list.append({"name": str(s.name or "Series"), "values": vals, "color": None})
                    except Exception as exc:
                        cats = []
                        series_list = []
                        report.append(
                            f"Warning: Slide {slide_num} chart '{chart_label}' data could not be extracted ({exc}); left empty."
                        )
                    frame["children"].append(
                        _base_node(
                            "chart",
                            name=shp.name or title or "Chart",
                            x=x,
                            y=y,
                            w=w,
                            h=h,
                            fill="token:background",
                            stroke="token:border",
                            radius=6,
                            text=title or shp.name or "Chart",
                            textStyle="h3",
                            chartType=_map_chart_type(getattr(ch, "chart_type", None)),
                            showLegend=bool(getattr(ch, "has_legend", True)),
                            showValues=False,
                            data={"categories": cats, "series": series_list},
                        )
                    )
                    total_nodes += 1
                    continue

                # 3. Picture
                if shp.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    try:
                        img = shp.image
                        blob = img.blob
                        if len(blob) <= 2_500_000:
                            frame["children"].append(
                                _base_node(
                                    "image",
                                    name=shp.name or "Image",
                                    x=x,
                                    y=y,
                                    w=w,
                                    h=h,
                                    src=_to_data_url(blob, img.ext or ""),
                                    fit="contain",
                                )
                            )
                            total_nodes += 1
                            continue
                        _bump_approx()
                        report.append(
                            f"Warning: Slide {slide_num} image '{shp.name or 'Image'}' exceeds 2.5 MiB and was omitted."
                        )
                        continue
                    except Exception:
                        pass

                # 4. Connector / Line
                if shp.shape_type == MSO_SHAPE_TYPE.LINE:
                    lcol, lw = _safe_line_hex(shp.line)
                    frame["children"].append(
                        _base_node(
                            "line",
                            name=shp.name or "Line",
                            x=x,
                            y=y,
                            w=w,
                            h=max(0, round((shp.height or 0) / EMU_PER_PX)),
                            stroke=lcol or "token:border",
                            strokeWidth=max(1, lw or 2),
                            flipY=False,
                            arrowStart=False,
                            arrowEnd=False,
                        )
                    )
                    total_nodes += 1
                    continue

                # 5. Text / Auto-shape
                fill_hex = _safe_fill_hex(shp.fill) if hasattr(shp, "fill") else None
                stroke_hex, stroke_w = _safe_line_hex(shp.line) if hasattr(shp, "line") else (None, 0)
                text_str = ""
                font_name = None
                font_size_px = None
                font_bold = None
                font_italic = False
                font_color = None
                align = "left"

                if getattr(shp, "has_text_frame", False):
                    tf = shp.text_frame
                    text_str = "\n".join(p.text for p in tf.paragraphs).strip()
                    for p in tf.paragraphs:
                        if p.alignment == PP_ALIGN.CENTER:
                            align = "center"
                        elif p.alignment == PP_ALIGN.RIGHT:
                            align = "right"
                        for run in p.runs:
                            if not run.text.strip():
                                continue
                            if run.font.name and not font_name:
                                font_name = run.font.name
                            if run.font.size and not font_size_px:
                                font_size_px = max(10, round(run.font.size.pt * PT_TO_PX))
                            if run.font.bold is not None and font_bold is None:
                                font_bold = 700 if run.font.bold else 400
                            if run.font.italic:
                                font_italic = True
                            try:
                                if run.font.color and run.font.color.rgb and not font_color:
                                    font_color = _rgb_to_hex(run.font.color.rgb)
                            except Exception:
                                pass
                            break
                        if font_size_px:
                            break

                is_ellipse = False
                try:
                    if shp.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE and "OVAL" in str(shp.auto_shape_type).upper():
                        is_ellipse = True
                except Exception:
                    pass

                if not text_str and not fill_hex and not stroke_hex:
                    continue

                ntype = "ellipse" if is_ellipse else ("rect" if (fill_hex or stroke_hex) else "text")
                text_style = None
                if ntype == "text" and font_size_px is None:
                    text_style = "h1" if (idx == 1 and y < sh * 0.45) else "body"

                frame["children"].append(
                    _base_node(
                        ntype,
                        name=shp.name or (text_str[:28] if text_str else ntype.capitalize()),
                        x=x,
                        y=y,
                        w=w,
                        h=h,
                        fill=fill_hex or "transparent",
                        stroke=stroke_hex or "transparent",
                        strokeWidth=stroke_w or (1 if stroke_hex else 0),
                        radius=6 if ntype == "rect" else 0,
                        text=text_str,
                        textStyle=text_style,
                        fontFamily=font_name,
                        fontSize=font_size_px,
                        fontWeight=font_bold,
                        italic=font_italic,
                        color=font_color or ("token:text" if not fill_hex else None),
                        align=align,
                        valign="middle" if ntype in ("rect", "ellipse") else "top",
                    )
                )
                total_nodes += 1

        _walk_shapes(slide.shapes)
        frames.append(frame)

    report.append(f"Imported PowerPoint: {len(frames)} slide(s), {total_nodes} editable element(s) ({sw}x{sh}px).")
    return [{"id": _uid("pg"), "name": Path(filename).stem, "nodes": frames}]


# =====================================================================
# 2. Word (.docx / .dotx)
# =====================================================================


def _import_docx(
    filename: str,
    data: bytes,
    report: list[str],
    stats: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    _stats = stats if stats is not None else {}

    def _bump_approx(count: int = 1) -> None:
        _stats["approximated"] = _stats.get("approximated", 0) + count

    raw = data
    if filename.lower().endswith(".dotx"):
        raw = _patch_ooxml_template(
            data,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
        )

    doc = Document(io.BytesIO(raw))
    sec = doc.sections[0] if doc.sections else None
    pw = round((sec.page_width or 7772400) / EMU_PER_PX) if sec else 816
    ph = round((sec.page_height or 10058400) / EMU_PER_PX) if sec else 1056
    ml = round((sec.left_margin or 914400) / EMU_PER_PX) if sec else 72
    mr = round((sec.right_margin or 914400) / EMU_PER_PX) if sec else 72
    mt = round((sec.top_margin or 914400) / EMU_PER_PX) if sec else 72
    mb = round((sec.bottom_margin or 914400) / EMU_PER_PX) if sec else 72
    content_w = max(240, pw - ml - mr)

    frames: list[dict[str, Any]] = []
    cur_y = float(mt)
    total_nodes = 0

    def _new_page() -> dict[str, Any]:
        nonlocal cur_y
        idx = len(frames) + 1
        f = _make_frame(
            name=f"Page {idx}",
            x=(idx - 1) * (pw + 80),
            y=0,
            w=pw,
            h=ph,
            role="page",
            preset="letter" if abs(pw - 816) < 20 else "a4",
        )
        frames.append(f)
        cur_y = float(mt)
        return f

    cur_frame = _new_page()

    def _ensure_space(need_h: float) -> None:
        nonlocal cur_frame
        if cur_y + need_h > ph - mb and cur_frame["children"]:
            cur_frame = _new_page()

    # Walk body children in exact document order (paragraphs + tables)
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            # Check for embedded inline images
            blips = child.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip")
            for blip in blips:
                rid = blip.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
                if rid and rid in doc.part.rels:
                    try:
                        img_part = doc.part.rels[rid].target_part
                        blob = img_part.blob
                        if len(blob) <= 2_500_000:
                            ih = 220
                            _ensure_space(ih + 12)
                            cur_frame["children"].append(
                                _base_node(
                                    "image",
                                    name="Image",
                                    x=ml,
                                    y=round(cur_y),
                                    w=min(content_w, 420),
                                    h=ih,
                                    src=_to_data_url(blob),
                                    fit="contain",
                                )
                            )
                            cur_y += ih + 14
                            total_nodes += 1
                        else:
                            _bump_approx()
                            report.append("Warning: DOCX inline image exceeds 2.5 MiB and was omitted.")
                    except Exception:
                        pass

            txt = p.text.strip()
            if not txt:
                continue

            sname = (p.style.name or "").lower() if p.style else ""
            if "title" in sname:
                tstyle, fpx, est_lh = "title", 36, 44
            elif "heading 1" in sname:
                tstyle, fpx, est_lh = "h1", 26, 34
            elif "heading 2" in sname:
                tstyle, fpx, est_lh = "h2", 20, 26
            elif "heading 3" in sname:
                tstyle, fpx, est_lh = "h3", 16, 22
            else:
                tstyle, fpx, est_lh = "body", 14, 20

            run_color = None
            run_font = None
            for run in p.runs:
                if run.text.strip():
                    if run.font.name and not run_font:
                        run_font = run.font.name
                    try:
                        if run.font.color and run.font.color.rgb and not run_color:
                            run_color = _rgb_to_hex(run.font.color.rgb)
                    except Exception:
                        pass
                    break

            chars_per_line = max(24, int(content_w / max(6.5, fpx * 0.55)))
            lines = sum(max(1, (len(line) + chars_per_line - 1) // chars_per_line) for line in txt.splitlines())
            nh = max(est_lh + 6, lines * est_lh + 8)
            _ensure_space(nh + 8)
            cur_frame["children"].append(
                _base_node(
                    "text",
                    name=(tstyle.upper() + ": " + txt[:26]) if tstyle != "body" else txt[:32],
                    x=ml,
                    y=round(cur_y),
                    w=content_w,
                    h=round(nh),
                    text=txt,
                    textStyle=tstyle,
                    fontFamily=run_font,
                    color=run_color,
                )
            )
            cur_y += nh + (10 if tstyle != "body" else 8)
            total_nodes += 1

        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows_data = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
            if not rows_data:
                continue
            cols = rows_data[0]
            if len(rows_data) > 31:
                _bump_approx()
                report.append(
                    f"Warning: DOCX table truncated to 30 of {len(rows_data) - 1} body rows on canvas."
                )
            body = rows_data[1:31]
            th = max(110, min(420, 42 + len(body) * 26))
            _ensure_space(th + 14)
            cur_frame["children"].append(
                _base_node(
                    "table",
                    name="Table",
                    x=ml,
                    y=round(cur_y),
                    w=content_w,
                    h=th,
                    fill="token:background",
                    stroke="token:border",
                    text="",
                    columns=cols,
                    rows=body,
                    zebra=True,
                    fontSize=12,
                )
            )
            cur_y += th + 16
            total_nodes += 1

    report.append(f"Imported Word document: {len(frames)} page(s), {total_nodes} editable element(s).")
    report.append(
        "Warning (DOCX fidelity): Flow paragraphs and tables are approximated into fixed page frames; "
        "headers/footers, multi-column layouts, footnotes, floating shapes, and exact Word pagination are not preserved."
    )
    return [{"id": _uid("pg"), "name": Path(filename).stem, "nodes": frames}]


# =====================================================================
# 3. Spreadsheet (.xlsx / .xltx / .csv)
# =====================================================================


def _import_xlsx(
    filename: str,
    data: bytes,
    report: list[str],
    stats: dict[str, int] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import openpyxl

    _stats = stats if stats is not None else {}

    def _bump_approx(count: int = 1) -> None:
        _stats["approximated"] = _stats.get("approximated", 0) + count

    raw = data
    if filename.lower().endswith(".xltx"):
        raw = _patch_ooxml_template(
            data,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
        )

    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    frames: list[dict[str, Any]] = []
    pipe_nodes: list[dict[str, Any]] = []
    pipe_edges: list[dict[str, Any]] = []
    fw, fh = 1280, 800

    for idx, ws in enumerate(wb.worksheets):
        frame = _make_frame(
            name=ws.title or f"Sheet {idx + 1}",
            x=idx * (fw + 100),
            y=0,
            w=fw,
            h=fh,
            role="sheet",
            preset="sheet",
        )
        frame["children"].append(
            _base_node("text", name="Sheet Title", x=40, y=30, w=800, h=46, text=ws.title, textStyle="h1")
        )

        # Read non-empty rows (bounded to 30 body rows x 16 cols for responsive canvas editing)
        if (ws.max_row or 0) > 31 or (ws.max_column or 0) > 16:
            _bump_approx()
            report.append(
                f"Warning: Worksheet '{ws.title}' preview truncated to 30 body rows x 16 columns "
                f"(source extent: {ws.max_row or 0} rows x {ws.max_column or 0} cols)."
            )
        raw_rows: list[list[Any]] = []
        for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row or 1, 50), max_col=min(ws.max_column or 1, 16), values_only=True):
            if any(v is not None and str(v).strip() != "" for v in row):
                raw_rows.append(list(row))

        header_fill = None
        try:
            c1 = ws.cell(1, 1)
            if c1.fill and c1.fill.fill_type == "solid" and c1.fill.fgColor:
                hx = _rgb_to_hex(c1.fill.fgColor.rgb)
                if hx and hx not in ("#000000", "#FFFFFF"):
                    header_fill = hx
        except Exception:
            pass

        if raw_rows:
            # Trim trailing empty columns
            max_c = max(i + 1 for r in raw_rows for i, v in enumerate(r) if v is not None and str(v).strip() != "")
            cols = [str(v) if v is not None else f"Col {i+1}" for i, v in enumerate(raw_rows[0][:max_c])]
            body = [["" if v is None else str(v) for v in r[:max_c]] for r in raw_rows[1:31]]
            ds_name = slugify(ws.title or f"sheet_{idx+1}")
            frame["children"].append(
                _base_node(
                    "table",
                    name=f"{ws.title} Table",
                    x=40,
                    y=96,
                    w=1200,
                    h=min(620, max(200, 56 + len(body) * 26)),
                    fill="token:background",
                    stroke="token:border",
                    text=ws.title,
                    textStyle="h3",
                    columns=cols,
                    rows=body,
                    headerFill=header_fill,
                    headerColor="#FFFFFF" if header_fill else None,
                    zebra=True,
                    fontSize=12,
                )
            )
            # Also add inline sample extract + dataset in pipeline for the first 3 sheets so ELT is ready
            if idx < 3 and body:
                p_src = _uid("p")
                p_pub = _uid("p")
                pipe_nodes.append(
                    {
                        "id": p_src,
                        "kind": "extract",
                        "op": "inline",
                        "name": f"{ds_name}_raw",
                        "x": 40,
                        "y": 40 + idx * 140,
                        "note": f"Imported from {filename} ({ws.title})",
                        "config": {"columns": cols, "rows": [r[:max_c] for r in raw_rows[1:31]]},
                    }
                )
                pipe_nodes.append(
                    {
                        "id": p_pub,
                        "kind": "publish",
                        "op": "dataset",
                        "name": ds_name,
                        "x": 340,
                        "y": 40 + idx * 140,
                        "note": "",
                        "config": {},
                    }
                )
                pipe_edges.append({"id": _uid("e"), "from": p_src, "to": p_pub})
            elif idx >= 3 and body:
                report.append(
                    f"Warning: Worksheet '{ws.title}' did not get a starter ELT dataset (starter limit is 3 sheets)."
                )

        frames.append(frame)

    report.append(f"Imported Excel workbook: {len(frames)} sheet(s) + {len(pipe_nodes)//2} starter ELT dataset(s).")
    return [{"id": _uid("pg"), "name": Path(filename).stem, "nodes": frames}], {
        "engine": "duckdb",
        "nodes": pipe_nodes,
        "edges": pipe_edges,
    }


def _import_csv(
    filename: str,
    data: bytes,
    report: list[str],
    stats: dict[str, int] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    _stats = stats if stats is not None else {}
    text = data.decode("utf-8", errors="replace")
    reader = list(csv.reader(io.StringIO(text)))
    if len(reader) > 31 or (reader and len(reader[0]) > 16):
        _stats["approximated"] = _stats.get("approximated", 0) + 1
    cols = reader[0][:16] if reader else ["Col 1"]
    body = [r[: len(cols)] for r in reader[1:31]]
    stem = Path(filename).stem
    frame = _make_frame(name=stem, x=0, y=0, w=1280, h=800, role="sheet", preset="sheet")
    frame["children"].append(_base_node("text", name="Title", x=40, y=30, w=800, h=46, text=stem, textStyle="h1"))
    frame["children"].append(
        _base_node(
            "table",
            name=f"{stem} Table",
            x=40,
            y=96,
            w=1200,
            h=min(620, max(200, 56 + len(body) * 26)),
            fill="token:background",
            stroke="token:border",
            text=stem,
            textStyle="h3",
            columns=cols,
            rows=body,
            zebra=True,
            fontSize=12,
        )
    )
    ds = slugify(stem)
    p1, p2 = _uid("p"), _uid("p")
    pipeline = {
        "engine": "duckdb",
        "nodes": [
            {"id": p1, "kind": "extract", "op": "inline", "name": f"{ds}_raw", "x": 40, "y": 80, "note": f"Imported from {filename}", "config": {"columns": cols, "rows": body}},
            {"id": p2, "kind": "publish", "op": "dataset", "name": ds, "x": 340, "y": 80, "note": "", "config": {}},
        ],
        "edges": [{"id": _uid("e"), "from": p1, "to": p2}],
    }
    report.append(f"Imported CSV: {len(cols)} column(s), {len(reader) - 1} row(s) (showing up to 30 on canvas).")
    return [{"id": _uid("pg"), "name": stem, "nodes": [frame]}], pipeline


# =====================================================================
# 4. HTML (.html / .htm)
# =====================================================================


def _import_html(
    filename: str,
    data: bytes,
    report: list[str],
    stats: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    from bs4 import BeautifulSoup

    _stats = stats if stats is not None else {}

    def _bump_approx(count: int = 1) -> None:
        _stats["approximated"] = _stats.get("approximated", 0) + count

    soup = BeautifulSoup(data.decode("utf-8", errors="replace"), "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    title = (soup.title.string.strip() if soup.title and soup.title.string else "") or Path(filename).stem
    fw = 1280
    pad = 60
    cw = fw - pad * 2
    cur_y = 48.0
    children: list[dict[str, Any]] = []

    body_el = soup.body or soup
    seen_tables: set[int] = set()

    for el in body_el.find_all(["h1", "h2", "h3", "p", "table", "hr", "img", "ul", "ol"]):
        if el.find_parent("table") is not None:
            continue
        tag = el.name.lower()
        if tag == "hr":
            children.append(_base_node("line", name="Divider", x=pad, y=round(cur_y), w=cw, h=0, stroke="token:border", strokeWidth=1))
            cur_y += 20
        elif tag == "img":
            src = el.get("src") or ""
            if src.startswith("data:image/"):
                children.append(_base_node("image", name=el.get("alt") or "Image", x=pad, y=round(cur_y), w=420, h=220, src=src, fit="contain"))
                cur_y += 236
            else:
                _bump_approx()
                report.append(
                    f"Warning: External/non-inline HTML image ({src[:60] or 'missing src'}) was skipped."
                )
        elif tag == "table":
            if id(el) in seen_tables:
                continue
            seen_tables.add(id(el))
            trs = el.find_all("tr")
            if not trs:
                continue
            rows_raw = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])] for tr in trs]
            rows_raw = [r for r in rows_raw if any(r)]
            if not rows_raw:
                continue
            cols = rows_raw[0]
            if len(rows_raw) > 31:
                _bump_approx()
                report.append(
                    f"Warning: HTML table truncated to 30 of {len(rows_raw) - 1} body rows on canvas."
                )
            body_rows = rows_raw[1:31]
            th = max(120, min(420, 48 + len(body_rows) * 26))
            children.append(
                _base_node(
                    "table",
                    name="HTML Table",
                    x=pad,
                    y=round(cur_y),
                    w=cw,
                    h=th,
                    fill="token:background",
                    stroke="token:border",
                    columns=cols,
                    rows=body_rows,
                    zebra=True,
                    fontSize=12,
                )
            )
            cur_y += th + 20
        elif tag in ("ul", "ol"):
            items = [li.get_text(" ", strip=True) for li in el.find_all("li", recursive=False)]
            items = [x for x in items if x]
            if not items:
                continue
            txt = "\n".join(f"• {x}" for x in items)
            nh = max(32, len(items) * 24 + 12)
            children.append(_base_node("text", name="List", x=pad, y=round(cur_y), w=cw, h=nh, text=txt, textStyle="body"))
            cur_y += nh + 12
        else:
            txt = el.get_text(" ", strip=True)
            if not txt:
                continue
            if tag == "h1":
                tstyle, lh = "h1", 40
            elif tag == "h2":
                tstyle, lh = "h2", 30
            elif tag == "h3":
                tstyle, lh = "h3", 24
            else:
                tstyle, lh = "body", 20
            chars = max(30, int(cw / (14 if tstyle == "h1" else 8)))
            nlines = max(1, (len(txt) + chars - 1) // chars)
            nh = max(lh + 6, nlines * lh + 8)
            children.append(_base_node("text", name=f"{tag.upper()}: {txt[:24]}", x=pad, y=round(cur_y), w=cw, h=nh, text=txt, textStyle=tstyle))
            cur_y += nh + 12

    fh = max(900, round(cur_y + 60))
    frame = _make_frame(name=title, x=0, y=0, w=fw, h=fh, role="web", preset="web")
    frame["children"] = children
    report.append(f"Imported HTML page: 1 web frame ({fw}x{fh}px), {len(children)} editable element(s).")
    return [{"id": _uid("pg"), "name": Path(filename).stem, "nodes": [frame]}]


# =====================================================================
# 5. PDF (.pdf) — Pure-Python Content Stream Text & Layout Extractor
# =====================================================================


def _unescape_pdf_string(s: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == 92 and i + 1 < n:  # backslash
            nxt = s[i + 1]
            mapping = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12, ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
            # octal
            if 48 <= nxt <= 55:
                oct_digits = s[i + 1 : i + 4]
                m = re.match(rb"[0-7]{1,3}", oct_digits)
                if m:
                    out.append(int(m.group(0), 8) & 0xFF)
                    i += 1 + len(m.group(0))
                    continue
        out.append(ch)
        i += 1
    return out.decode("latin-1", errors="replace")


def _parse_pdf_stream_texts(stream: bytes, page_h_pt: float) -> list[dict[str, Any]]:
    """Extract positioned text runs from a PDF content stream (BT..ET blocks)."""
    text = stream.decode("latin-1", errors="ignore")
    items: list[dict[str, Any]] = []
    # Match BT ... ET blocks
    for block in re.findall(r"BT\s+(.*?)\s+ET", text, flags=re.S):
        tx, ty, fsize = 54.0, page_h_pt - 72.0, 12.0
        bold = False
        # Parse Tf (font & size)
        m_tf = re.search(r"/([A-Za-z0-9_+-]+)\s+([0-9.]+)\s+Tf", block)
        if m_tf:
            if "bold" in m_tf.group(1).lower() or "f2" in m_tf.group(1).lower():
                bold = True
            try:
                fsize = max(7.0, float(m_tf.group(2)))
            except ValueError:
                pass
        # Parse Tm or Td
        m_tm = re.search(r"[-0-9.]+\s+[-0-9.]+\s+[-0-9.]+\s+[-0-9.]+\s+([-0-9.]+)\s+([-0-9.]+)\s+Tm", block)
        if m_tm:
            tx, ty = float(m_tm.group(1)), float(m_tm.group(2))
        else:
            m_td = re.search(r"([-0-9.]+)\s+([-0-9.]+)\s+T[dD]", block)
            if m_td:
                tx, ty = float(m_td.group(1)), float(m_td.group(2))

        # Collect literal strings in Tj or TJ arrays
        parts: list[str] = []
        for m in re.finditer(r"\((?:\\.|[^\\()])*\)\s*Tj|\[(.*?)\]\s*TJ", block, flags=re.S):
            if m.group(1) is not None:
                for sm in re.finditer(r"\(((?:\\.|[^\\()])*)\)", m.group(1), flags=re.S):
                    parts.append(_unescape_pdf_string(sm.group(1).encode("latin-1")))
            else:
                sm = re.match(r"\(((?:\\.|[^\\()])*)\)", m.group(0), flags=re.S)
                if sm:
                    parts.append(_unescape_pdf_string(sm.group(1).encode("latin-1")))
        joined = "".join(parts).strip()
        if joined:
            items.append(
                {
                    "text": joined,
                    "x_px": max(0, round(tx * PT_TO_PX)),
                    "y_px": max(0, round((page_h_pt - ty - fsize) * PT_TO_PX)),
                    "size_px": max(10, round(fsize * PT_TO_PX)),
                    "bold": bold,
                }
            )
    return items


class _DSU:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def _pdf_object_bounds(obj: Any) -> tuple[float, float, float, float] | None:
    try:
        left, bottom, right, top = (float(v) for v in obj.get_bounds())
    except Exception:
        return None
    if right < left:
        left, right = right, left
    if top < bottom:
        bottom, top = top, bottom
    return left, bottom, right, top


def _cluster_axis(values: list[float], tolerance: float) -> list[float]:
    clusters: list[list[float]] = []
    for value in sorted(values):
        if clusters and abs(value - clusters[-1][-1]) <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [sum(cluster) / len(cluster) for cluster in clusters]


def _pdf_text_records(page: Any, textpage: Any, text_type: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for obj in page.get_objects(filter=[text_type], max_depth=15, textpage=textpage):
        try:
            text = str(obj.extract() or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        except Exception:
            continue
        bounds = _pdf_object_bounds(obj)
        if not text or bounds is None:
            continue
        left, bottom, right, top = bounds
        try:
            size_pt = abs(float(obj.get_font_size() or 0))
        except Exception:
            size_pt = 0.0
        # Many PDF exporters set the font size to 1 and apply the real size in
        # the text matrix. Use the matrix scale to recover the visible size.
        try:
            matrix = obj.get_matrix()
            scale = max(math.hypot(matrix.a, matrix.b), math.hypot(matrix.c, matrix.d))
            if scale > 0:
                size_pt *= scale
        except Exception:
            pass
        font_name = ""
        bold = False
        try:
            font = obj.get_font()
            if font is not None:
                font_name = str(font.get_base_name() or "")
                weight = int(font.get_weight() or 0)
                lowered = font_name.lower()
                bold = weight >= 600 or any(
                    token in lowered for token in ("bold", "bld", "black", "heavy", "semibold", "demi")
                )
        except Exception:
            pass
        records.append(
            {
                "text": text,
                "bounds": bounds,
                "cx": (left + right) / 2,
                "cy": (bottom + top) / 2,
                "font_size": size_pt,
                "font_name": font_name,
                "bold": bold,
            }
        )
    return records


def _pdf_path_records(page: Any, textpage: Any, path_type: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for idx, obj in enumerate(page.get_objects(filter=[path_type], max_depth=15, textpage=textpage)):
        bounds = _pdf_object_bounds(obj)
        if bounds is None:
            continue
        left, bottom, right, top = bounds
        records.append(
            {
                "idx": idx,
                "bounds": bounds,
                "left": left,
                "bottom": bottom,
                "right": right,
                "top": top,
                "w": right - left,
                "h": top - bottom,
                "area": (right - left) * (top - bottom),
            }
        )
    return records


def _pdf_line_table_candidates(path_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    horizontal: list[dict[str, Any]] = []
    vertical: list[dict[str, Any]] = []
    for rec in path_records:
        if rec["w"] >= 20 and rec["h"] <= 3:
            horizontal.append(rec)
        elif rec["h"] >= 20 and rec["w"] <= 3:
            vertical.append(rec)
    if len(horizontal) < 2 or len(vertical) < 2:
        return []

    dsu = _DSU(len(horizontal) + len(vertical))
    for h_idx, h_rec in enumerate(horizontal):
        h_y = (h_rec["bottom"] + h_rec["top"]) / 2
        for v_offset, v_rec in enumerate(vertical):
            v_x = (v_rec["left"] + v_rec["right"]) / 2
            if (
                h_rec["left"] - 2 <= v_x <= h_rec["right"] + 2
                and v_rec["bottom"] - 2 <= h_y <= v_rec["top"] + 2
            ):
                dsu.union(h_idx, len(horizontal) + v_offset)

    components: dict[int, dict[str, list[dict[str, Any]]]] = {}
    for idx in range(len(horizontal) + len(vertical)):
        root = dsu.find(idx)
        bucket = components.setdefault(root, {"h": [], "v": []})
        if idx < len(horizontal):
            bucket["h"].append(horizontal[idx])
        else:
            bucket["v"].append(vertical[idx - len(horizontal)])

    candidates: list[dict[str, Any]] = []
    for bucket in components.values():
        if len(bucket["h"]) < 2 or len(bucket["v"]) < 2:
            continue
        x_bounds = _cluster_axis(
            [(rec["left"] + rec["right"]) / 2 for rec in bucket["v"]],
            tolerance=2.5,
        )
        y_bounds = _cluster_axis(
            [(rec["bottom"] + rec["top"]) / 2 for rec in bucket["h"]],
            tolerance=2.5,
        )
        if len(x_bounds) < 2 or len(y_bounds) < 2:
            continue
        y_bounds.sort(reverse=True)
        candidates.append(
            {
                "x_bounds": x_bounds,
                "y_bounds": y_bounds,
                "path_indices": {rec["idx"] for rec in bucket["h"] + bucket["v"]},
                "cell_count": (len(x_bounds) - 1) * (len(y_bounds) - 1),
            }
        )
    return candidates


def _pdf_rect_table_candidates(
    path_records: list[dict[str, Any]],
    page_area: float,
) -> list[dict[str, Any]]:
    rects = [
        rec
        for rec in path_records
        if rec["w"] >= 20 and rec["h"] >= 5 and rec["area"] <= page_area * 0.5
    ]
    if len(rects) < 4:
        return []

    def shares_edge(left: dict[str, Any], right: dict[str, Any], tolerance: float = 3.0) -> bool:
        vertical_edge = (
            abs(left["left"] - right["right"]) <= tolerance
            or abs(left["right"] - right["left"]) <= tolerance
        ) and min(left["top"], right["top"]) - max(left["bottom"], right["bottom"]) > -tolerance
        horizontal_edge = (
            abs(left["top"] - right["bottom"]) <= tolerance
            or abs(left["bottom"] - right["top"]) <= tolerance
        ) and min(left["right"], right["right"]) - max(left["left"], right["left"]) > -tolerance
        return vertical_edge or horizontal_edge

    dsu = _DSU(len(rects))
    for left_idx, left in enumerate(rects):
        for right_idx in range(left_idx + 1, len(rects)):
            if shares_edge(left, rects[right_idx]):
                dsu.union(left_idx, right_idx)

    components: dict[int, list[dict[str, Any]]] = {}
    for idx, rec in enumerate(rects):
        components.setdefault(dsu.find(idx), []).append(rec)

    candidates: list[dict[str, Any]] = []
    for component in components.values():
        if len(component) < 4:
            continue
        x_bounds = _cluster_axis(
            [value for rec in component for value in (rec["left"], rec["right"])],
            tolerance=3.0,
        )
        y_bounds = _cluster_axis(
            [value for rec in component for value in (rec["top"], rec["bottom"])],
            tolerance=3.0,
        )
        if len(x_bounds) < 2 or len(y_bounds) < 2:
            continue
        y_bounds.sort(reverse=True)
        cell_count = (len(x_bounds) - 1) * (len(y_bounds) - 1)
        if cell_count < 4 or len(component) < max(2, cell_count // 2):
            continue
        candidates.append(
            {
                "x_bounds": x_bounds,
                "y_bounds": y_bounds,
                "path_indices": {rec["idx"] for rec in component},
                "cell_count": cell_count,
            }
        )
    return candidates


def _merge_pdf_table_candidates(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for candidate in sorted(candidates, key=lambda item: item["cell_count"], reverse=True):
        x_bounds = candidate["x_bounds"]
        y_bounds = candidate["y_bounds"]
        left, right = x_bounds[0], x_bounds[-1]
        bottom, top = y_bounds[-1], y_bounds[0]
        bounds = (left, bottom, right, top)
        area = max(1.0, (right - left) * (top - bottom))
        duplicate = False
        for existing in kept:
            e_left, e_bottom, e_right, e_top = existing["bounds"]
            intersection = max(0.0, min(right, e_right) - max(left, e_left)) * max(
                0.0, min(top, e_top) - max(bottom, e_bottom)
            )
            if intersection / min(area, existing["area"]) > 0.5:
                duplicate = True
                break
        if not duplicate:
            candidate["bounds"] = bounds
            candidate["area"] = area
            kept.append(candidate)
    return kept


def _pdf_table_rows(
    candidate: dict[str, Any],
    text_records: list[dict[str, Any]],
    used_text: set[int],
) -> tuple[list[list[str]], set[int]]:
    x_bounds = candidate["x_bounds"]
    y_bounds = candidate["y_bounds"]
    rows: list[list[str]] = []
    used: set[int] = set()
    for row_idx in range(len(y_bounds) - 1):
        top, bottom = y_bounds[row_idx], y_bounds[row_idx + 1]
        row: list[str] = []
        for col_idx in range(len(x_bounds) - 1):
            left, right = x_bounds[col_idx], x_bounds[col_idx + 1]
            cell_items: list[tuple[int, dict[str, Any]]] = []
            for idx, item in enumerate(text_records):
                if idx in used_text or idx in used:
                    continue
                if left - 1 <= item["cx"] <= right + 1 and bottom - 1 <= item["cy"] <= top + 1:
                    cell_items.append((idx, item))
                    used.add(idx)
            cell_items.sort(key=lambda pair: (-pair[1]["cy"], pair[1]["cx"]))
            lines: list[dict[str, Any]] = []
            for _, item in cell_items:
                if lines and abs(item["cy"] - lines[-1]["y"]) <= 2.0:
                    lines[-1]["parts"].append(item["text"])
                else:
                    lines.append({"y": item["cy"], "parts": [item["text"]]})
            row.append("\n".join(" ".join(line["parts"]) for line in lines).strip())
        rows.append(row)
    return rows, used


def _pdf_make_table_node(
    candidate: dict[str, Any],
    rows: list[list[str]],
    text_records: list[dict[str, Any]],
    used: set[int],
    page_h_pt: float,
    page_w_px: int,
    page_h_px: int,
    name: str,
) -> dict[str, Any] | None:
    x_bounds = candidate["x_bounds"]
    y_bounds = candidate["y_bounds"]
    column_count = len(x_bounds) - 1
    if column_count < 1 or not rows:
        return None
    normalized = [(row + [""] * column_count)[:column_count] for row in rows]
    if not any(cell.strip() for row in normalized for cell in row):
        return None
    left, right = x_bounds[0], x_bounds[-1]
    bottom, top = y_bounds[-1], y_bounds[0]
    x = max(0, round(left * PT_TO_PX))
    y = max(0, round((page_h_pt - top) * PT_TO_PX))
    w = max(24, round((right - left) * PT_TO_PX))
    h = max(24, round((top - bottom) * PT_TO_PX))
    x = min(x, page_w_px - 1)
    y = min(y, page_h_px - 1)
    w = min(w, page_w_px - x)
    h = min(h, page_h_px - y)
    font_sizes = sorted(
        max(8, min(96, round(text_records[idx]["font_size"] * PT_TO_PX)))
        for idx in used
        if idx < len(text_records) and text_records[idx]["font_size"] > 0
    )
    font_size = font_sizes[len(font_sizes) // 2] if font_sizes else 12
    return _base_node(
        "table",
        name=name,
        x=x,
        y=y,
        w=w,
        h=h,
        columns=normalized[0],
        rows=normalized[1:],
        zebra=True,
        fontSize=font_size,
    )


def _pdf_chart_regions(
    path_records: list[dict[str, Any]],
    used_path_indices: set[int],
    page_w_pt: float,
    page_h_pt: float,
    table_bounds: list[tuple[float, float, float, float]],
    image_bounds: list[tuple[float, float, float, float]],
) -> list[dict[str, Any]]:
    page_area = max(1.0, page_w_pt * page_h_pt)
    candidates = [
        rec
        for rec in path_records
        if rec["idx"] not in used_path_indices and rec["area"] <= page_area * 0.8
    ]
    if not candidates:
        return []

    def nearby(left: dict[str, Any], right: dict[str, Any], pad: float = 6.0) -> bool:
        return not (
            left["right"] + pad < right["left"]
            or right["right"] + pad < left["left"]
            or left["top"] + pad < right["bottom"]
            or right["top"] + pad < left["bottom"]
        )

    dsu = _DSU(len(candidates))
    for left_idx, left in enumerate(candidates):
        for right_idx in range(left_idx + 1, len(candidates)):
            if nearby(left, candidates[right_idx]):
                dsu.union(left_idx, right_idx)
    components: dict[int, list[dict[str, Any]]] = {}
    for idx, rec in enumerate(candidates):
        components.setdefault(dsu.find(idx), []).append(rec)

    regions: list[dict[str, Any]] = []
    for component in components.values():
        if len(component) < 2:
            continue
        left = min(rec["left"] for rec in component)
        bottom = min(rec["bottom"] for rec in component)
        right = max(rec["right"] for rec in component)
        top = max(rec["top"] for rec in component)
        width, height = right - left, top - bottom
        area = width * height
        if width < 80 or height < 60 or area < 2000 or area > page_area * 0.75:
            continue
        has_shape = any(rec["w"] >= 30 and rec["h"] >= 30 for rec in component)
        if not has_shape and len(component) < 3:
            continue
        if table_bounds:
            skip = False
            for t_left, t_bottom, t_right, t_top in table_bounds:
                intersection = max(0.0, min(right, t_right) - max(left, t_left)) * max(
                    0.0, min(top, t_top) - max(bottom, t_bottom)
                )
                if intersection / max(1.0, area) > 0.2:
                    skip = True
                    break
            if skip:
                continue
        overlaps_image = False
        for i_left, i_bottom, i_right, i_top in image_bounds:
            intersection = max(0.0, min(right, i_right) - max(left, i_left)) * max(
                0.0, min(top, i_top) - max(bottom, i_bottom)
            )
            if intersection / max(1.0, area) > 0.5:
                overlaps_image = True
                break
        if overlaps_image:
            continue
        padded = (
            max(0.0, left - 16.0),
            max(0.0, bottom - 16.0),
            min(page_w_pt, right + 16.0),
            min(page_h_pt, top + 16.0),
        )
        regions.append({"bounds": padded, "path_indices": {rec["idx"] for rec in component}})
    return regions


def _render_pdf_region(
    page: Any,
    page_w_pt: float,
    page_h_pt: float,
    bounds: tuple[float, float, float, float],
) -> bytes | None:
    left, bottom, right, top = bounds
    crop = (
        max(0.0, left),
        max(0.0, bottom),
        max(0.0, page_w_pt - right),
        max(0.0, page_h_pt - top),
    )
    if crop[0] + crop[2] >= page_w_pt or crop[1] + crop[3] >= page_h_pt:
        return None
    try:
        from PIL import Image

        for scale in (2.0, 1.5, 1.0):
            bitmap = page.render(scale=scale, crop=crop, may_draw_forms=True)
            image = bitmap.to_pil()
            if image.mode == "RGBA":
                background = Image.new("RGB", image.size, (255, 255, 255))
                background.paste(image, mask=image.split()[-1])
                image = background
            else:
                image = image.convert("RGB")
            output = io.BytesIO()
            image.save(output, format="PNG", optimize=True)
            blob = output.getvalue()
            if len(blob) <= 3_500_000 or scale == 1.0:
                return blob
    except Exception:
        return None
    return None


def _pdf_image_blob(image_obj: Any) -> bytes | None:
    try:
        output = io.BytesIO()
        image_obj.extract(output, fb_format="png")
        blob = output.getvalue()
        if blob:
            return blob
    except Exception:
        pass
    try:
        image = image_obj.get_bitmap().to_pil()
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    except Exception:
        return None


def _import_pdf_with_pdfium(
    filename: str,
    data: bytes,
    report: list[str],
    stats: dict[str, int] | None = None,
) -> list[dict[str, Any]] | None:
    """Extract positioned PDF text, editable tables, and chart/image objects.

    PDFium handles Form XObjects, complex font encodings, and many modern
    exporter PDFs that the legacy content-stream parser cannot read. It also
    exposes text/path/image objects, which lets the importer rebuild ruled
    tables as table nodes and chart-like vector regions as image objects.
    """
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None

    _stats = stats if stats is not None else {}
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception:
        return None

    frames: list[dict[str, Any]] = []
    text_page_counts: list[int] = []
    table_count = 0
    visual_count = 0
    try:
        text_type = int(getattr(pdfium.raw, "FPDF_PAGEOBJ_TEXT", 1))
        path_type = int(getattr(pdfium.raw, "FPDF_PAGEOBJ_PATH", 2))
        image_type = int(getattr(pdfium.raw, "FPDF_PAGEOBJ_IMAGE", 3))
        for idx in range(len(pdf)):
            page = pdf[idx]
            pw_pt, ph_pt = (float(value) for value in page.get_size())
            pw = max(320, round(pw_pt * PT_TO_PX))
            ph = max(240, round(ph_pt * PT_TO_PX))
            frame = _make_frame(
                name=f"Page {idx + 1}",
                x=idx * (pw + 80),
                y=0,
                w=pw,
                h=ph,
                role="page" if ph >= pw else "slide",
                preset="letter" if abs(pw - 816) < 25 else "custom",
            )
            text_records: list[dict[str, Any]] = []
            path_records: list[dict[str, Any]] = []
            try:
                textpage = page.get_textpage()
                text_records = _pdf_text_records(page, textpage, text_type)
                path_records = _pdf_path_records(page, textpage, path_type)
            except Exception as exc:
                report.append(f"Warning: pypdfium2 could not read page {idx + 1}: {exc}")

            text_page_counts.append(len(text_records))
            used_text: set[int] = set()
            used_paths: set[int] = set()
            table_nodes: list[dict[str, Any]] = []
            table_bounds: list[tuple[float, float, float, float]] = []

            line_candidates = _pdf_line_table_candidates(path_records)
            rect_candidates = _pdf_rect_table_candidates(path_records, pw_pt * ph_pt)
            for table_index, candidate in enumerate(
                _merge_pdf_table_candidates(line_candidates + rect_candidates),
                start=1,
            ):
                rows, used = _pdf_table_rows(candidate, text_records, used_text)
                node = _pdf_make_table_node(
                    candidate,
                    rows,
                    text_records,
                    used,
                    ph_pt,
                    pw,
                    ph,
                    f"Table {table_index}",
                )
                if node is None:
                    continue
                used_text.update(used)
                used_paths.update(candidate["path_indices"])
                table_nodes.append(node)
                table_bounds.append(candidate["bounds"])
            table_count += len(table_nodes)

            try:
                image_objects = list(
                    page.get_objects(filter=[image_type], max_depth=15, textpage=textpage)
                )
            except Exception:
                image_objects = []
            image_bounds = [
                bounds
                for bounds in (_pdf_object_bounds(image_obj) for image_obj in image_objects)
                if bounds is not None
            ]

            chart_nodes: list[dict[str, Any]] = []
            for chart_index, region in enumerate(
                _pdf_chart_regions(
                    path_records,
                    used_paths,
                    pw_pt,
                    ph_pt,
                    table_bounds,
                    image_bounds,
                ),
                start=1,
            ):
                blob = _render_pdf_region(page, pw_pt, ph_pt, region["bounds"])
                if not blob:
                    continue
                left, bottom, right, top = region["bounds"]
                x = max(0, round(left * PT_TO_PX))
                y = max(0, round((ph_pt - top) * PT_TO_PX))
                w = max(24, round((right - left) * PT_TO_PX))
                h = max(24, round((top - bottom) * PT_TO_PX))
                x = min(x, pw - 1)
                y = min(y, ph - 1)
                chart_nodes.append(
                    _base_node(
                        "image",
                        name=f"Chart {chart_index}",
                        x=x,
                        y=y,
                        w=min(w, pw - x),
                        h=min(h, ph - y),
                        src=_to_data_url(blob),
                        fit="contain",
                    )
                )
                used_paths.update(region["path_indices"])
                for text_idx, item in enumerate(text_records):
                    if left <= item["cx"] <= right and bottom <= item["cy"] <= top:
                        used_text.add(text_idx)
            visual_count += len(chart_nodes)

            image_nodes: list[dict[str, Any]] = []
            for image_index, image_obj in enumerate(image_objects, start=1):
                bounds = _pdf_object_bounds(image_obj)
                if bounds is None:
                    continue
                left, bottom, right, top = bounds
                area = max(0.0, (right - left) * (top - bottom))
                if area < pw_pt * ph_pt * 0.005:
                    continue
                blob = _pdf_image_blob(image_obj)
                if not blob:
                    report.append(f"Warning: page {idx + 1} image {image_index} could not be extracted.")
                    continue
                x = max(0, round(left * PT_TO_PX))
                y = max(0, round((ph_pt - top) * PT_TO_PX))
                w = max(24, round((right - left) * PT_TO_PX))
                h = max(24, round((top - bottom) * PT_TO_PX))
                x = min(x, pw - 1)
                y = min(y, ph - 1)
                image_nodes.append(
                    _base_node(
                        "image",
                        name=f"Image {image_index}",
                        x=x,
                        y=y,
                        w=min(w, pw - x),
                        h=min(h, ph - y),
                        src=_to_data_url(blob),
                        fit="contain",
                    )
                )
            visual_count += len(image_nodes)

            text_nodes: list[dict[str, Any]] = []
            for text_idx, item in enumerate(text_records):
                if text_idx in used_text:
                    continue
                left, bottom, right, top = item["bounds"]
                x_px = max(0, round(left * PT_TO_PX))
                y_px = max(0, round((ph_pt - top) * PT_TO_PX))
                w_px = max(24, round((right - left) * PT_TO_PX))
                h_px = max(18, round((top - bottom) * PT_TO_PX))
                if x_px >= pw or y_px >= ph:
                    continue
                w_px = min(w_px, pw - x_px)
                h_px = min(h_px, ph - y_px)
                font_size = max(
                    8,
                    min(
                        96,
                        round(item["font_size"] * PT_TO_PX)
                        if item["font_size"] > 0
                        else round(h_px * 0.8),
                    ),
                )
                text_nodes.append(
                    _base_node(
                        "text",
                        name=item["text"].splitlines()[0][:28],
                        x=x_px,
                        y=y_px,
                        w=w_px,
                        h=h_px,
                        text=item["text"],
                        fontFamily=item["font_name"] or None,
                        fontSize=font_size,
                        fontWeight=700 if item["bold"] else 400,
                        color="token:text",
                    )
                )
            frame["children"] = image_nodes + chart_nodes + table_nodes + text_nodes
            frames.append(frame)
    finally:
        close = getattr(pdf, "close", None)
        if callable(close):
            close()

    if not frames:
        return None
    total_text_nodes = sum(text_page_counts)
    report.append(
        f"Imported PDF: {len(frames)} page(s), {total_text_nodes} positioned text layer(s), "
        f"{table_count} table(s), {visual_count} chart/image object(s) using pypdfium2."
    )
    empty_pages = [idx + 1 for idx, count in enumerate(text_page_counts) if count == 0]
    if total_text_nodes == 0:
        _stats["approximated"] = _stats.get("approximated", 0) + len(frames)
        if visual_count:
            report.append(
                "Warning: PDF had no extractable text streams or text objects; page images/charts were "
                "preserved as image objects. OCR is required for editable text."
            )
        else:
            report.append(
                "Warning: PDF had no extractable text streams or text objects on any page (may be scanned images); "
                "route through OCR or rebuild manually."
            )
    elif empty_pages:
        _stats["approximated"] = _stats.get("approximated", 0) + len(empty_pages)
        joined = ", ".join(str(page) for page in empty_pages)
        report.append(f"Warning: PDF page(s) {joined} had no extractable text.")
    report.append(
        "Warning (PDF fidelity): tables are rebuilt as editable table nodes; charts and vector graphics "
        "are preserved as image objects. Embedded images are extracted where possible; scanned pages still "
        "require OCR for editable text."
    )
    return [{"id": _uid("pg"), "name": Path(filename).stem, "nodes": frames}]


def _import_pdf(
    filename: str,
    data: bytes,
    report: list[str],
    stats: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    _stats = stats if stats is not None else {}
    pdfium_frames = _import_pdf_with_pdfium(filename, data, report, stats)
    if pdfium_frames is not None:
        return pdfium_frames
    # Fallback: parse PDF objects to map Pages -> MediaBox & Contents streams
    obj_map: dict[int, bytes] = {}
    for m in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj", data, flags=re.S):
        obj_map[int(m.group(1))] = m.group(2)

    def _stream_bytes(obj_body: bytes) -> bytes:
        sm = re.search(rb"stream\r?\n(.*?)\r?\nendstream", obj_body, flags=re.S)
        if not sm:
            return b""
        raw = sm.group(1)
        if b"FlateDecode" in obj_body:
            try:
                return zlib.decompress(raw)
            except Exception:
                return b""
        return raw

    page_objs = [
        (oid, body)
        for oid, body in sorted(obj_map.items())
        if re.search(rb"/Type\s*/Page\b", body) and not re.search(rb"/Type\s*/Pages\b", body)
    ]

    frames: list[dict[str, Any]] = []
    total_nodes = 0
    empty_pages: list[int] = []

    for idx, (_, body) in enumerate(page_objs, start=1):
        mb = re.search(rb"/MediaBox\s*\[\s*([-0-9.]+)\s+([-0-9.]+)\s+([-0-9.]+)\s+([-0-9.]+)\s*\]", body)
        pw_pt = float(mb.group(3)) - float(mb.group(1)) if mb else 612.0
        ph_pt = float(mb.group(4)) - float(mb.group(2)) if mb else 792.0
        pw = max(320, round(pw_pt * PT_TO_PX))
        ph = max(240, round(ph_pt * PT_TO_PX))

        # Gather content stream object refs
        c_refs: list[int] = []
        m_arr = re.search(rb"/Contents\s*\[([^\]]+)\]", body)
        if m_arr:
            c_refs = [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", m_arr.group(1))]
        else:
            m_one = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", body)
            if m_one:
                c_refs = [int(m_one.group(1))]

        combined = b"\n".join(_stream_bytes(obj_map[r]) for r in c_refs if r in obj_map)
        runs = _parse_pdf_stream_texts(combined, ph_pt)
        if not runs:
            empty_pages.append(idx)

        # Merge text runs that sit on nearly the same baseline/column into clean editable blocks
        frame = _make_frame(
            name=f"Page {idx}",
            x=(idx - 1) * (pw + 80),
            y=0,
            w=pw,
            h=ph,
            role="page" if ph >= pw else "slide",
            preset="letter" if abs(pw - 816) < 25 else "custom",
        )
        for r in runs:
            est_w = min(pw - r["x_px"] - 20, max(120, int(len(r["text"]) * r["size_px"] * 0.62) + 24))
            est_h = max(22, int(r["size_px"] * 1.45) + 6)
            frame["children"].append(
                _base_node(
                    "text",
                    name=r["text"][:28],
                    x=r["x_px"],
                    y=r["y_px"],
                    w=max(80, est_w),
                    h=est_h,
                    text=r["text"],
                    fontSize=r["size_px"],
                    fontWeight=700 if r["bold"] else 400,
                    color="token:text",
                )
            )
            total_nodes += 1
        frames.append(frame)

    if not frames:
        frames.append(_make_frame(name="PDF Page 1", x=0, y=0, w=816, h=1056, role="page", preset="letter"))
        _stats["approximated"] = _stats.get("approximated", 0) + 1
        report.append("PDF had no extractable page text streams (may be scanned images); created a blank page frame.")
    else:
        report.append(f"Imported PDF: {len(frames)} page(s), {total_nodes} positioned text layer(s).")
        if total_nodes == 0:
            _stats["approximated"] = _stats.get("approximated", 0) + len(frames)
            report.append(
                "Warning: PDF had no extractable text streams on any page (may be scanned images or custom font "
                "encodings); route through OCR or rebuild manually."
            )
        elif empty_pages:
            _stats["approximated"] = _stats.get("approximated", 0) + len(empty_pages)
            joined = ", ".join(str(p) for p in empty_pages)
            report.append(f"Warning: PDF page(s) {joined} had no extractable text streams.")
    report.append(
        "Warning (PDF fidelity): Pure-Python content-stream import extracts positioned text runs from "
        "uncompressed/FlateDecode BT..ET streams only; vector graphics, embedded images, tables, form fields, "
        "CID/ToUnicode fonts, and scanned pages are not preserved."
    )
    return [{"id": _uid("pg"), "name": Path(filename).stem, "nodes": frames}]


# =====================================================================
# Public Entry Point
# =====================================================================


def _count_imported_elements(bp: dict[str, Any]) -> dict[str, int]:
    counts = {
        "pages": len(bp.get("pages") or []),
        "frames": 0,
        "text": 0,
        "tables": 0,
        "charts": 0,
        "images": 0,
    }

    def _walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            ntype = str(node.get("type") or "")
            if ntype == "frame":
                counts["frames"] += 1
            elif ntype == "text":
                counts["text"] += 1
            elif ntype == "table":
                counts["tables"] += 1
            elif ntype == "chart":
                counts["charts"] += 1
            elif ntype == "image":
                counts["images"] += 1
            if isinstance(node.get("children"), list):
                _walk(node["children"])

    for page in bp.get("pages") or []:
        if isinstance(page, dict):
            _walk(page.get("nodes") or [])
    return counts


def import_document(
    filename: str,
    data: bytes,
    *,
    extract_corporate_theme: bool = True,
) -> tuple[dict[str, Any], list[str]]:
    """Convert an uploaded PPTX, DOCX, XLSX, CSV, HTML, or PDF file into an editable Blueprint."""
    ext = Path(filename).suffix.lower()
    stem = Path(filename).stem or "Imported Document"
    report: list[str] = []
    stats: dict[str, int] = {"approximated": 0}
    pipeline: dict[str, Any] = {"engine": "duckdb", "nodes": [], "edges": []}

    if ext in (".pptx", ".potx"):
        pages = _import_pptx(filename, data, report, stats)
    elif ext in (".docx", ".dotx"):
        pages = _import_docx(filename, data, report, stats)
    elif ext in (".xlsx", ".xltx"):
        pages, pipeline = _import_xlsx(filename, data, report, stats)
    elif ext == ".csv":
        pages, pipeline = _import_csv(filename, data, report, stats)
    elif ext in (".html", ".htm"):
        pages = _import_html(filename, data, report, stats)
    elif ext == ".pdf":
        pages = _import_pdf(filename, data, report, stats)
    else:
        raise ValueError(f"Unsupported file type {ext!r}. Supported: .pptx, .potx, .docx, .dotx, .xlsx, .xltx, .csv, .html, .htm, .pdf")

    theme = default_theme()
    if extract_corporate_theme and ext != ".csv":
        try:
            theme, t_report = extract_theme([(filename, data)], name=f"{stem} Theme")
            report.extend(t_report)
        except Exception as exc:
            report.append(f"Theme extraction skipped: {exc}")

    bp = normalize_blueprint(
        {
            "schema": "blueprint-studio/2",
            "meta": {
                "name": stem,
                "slug": slugify(stem),
                "version": "1.0.0",
                "description": f"Imported from {filename}",
            },
            "brief": {
                "idea": f"Imported starter blueprint created from {filename}. Edit layout, bind ELT datasets, and compile to all formats.",
            },
            "theme": theme,
            "pages": pages,
            "pipeline": pipeline,
        }
    )
    c = _count_imported_elements(bp)
    approx = stats.get("approximated", 0)
    report.append(
        f"Summary: {c['pages']} page(s), {c['frames']} frame(s), {c['text']} text node(s), "
        f"{c['tables']} table(s), {c['charts']} chart(s), {c['images']} image(s), "
        f"{approx} unsupported/approximated item(s)."
    )
    return bp, report


SAVE_SOURCE_EXTS = frozenset({".csv", ".xlsx", ".xltx", ".xls"})


def _safe_child_path(base: Path, *parts: str) -> Path | None:
    """Resolve ``base / parts`` and verify it stays strictly within ``base``."""
    base_res = base.resolve()
    try:
        cand = base_res.joinpath(*parts).resolve()
    except Exception:
        return None
    if cand == base_res or base_res in cand.parents:
        return cand
    return None


def save_import_source(imports_dir: Path, slug: str, filename: str, raw: bytes) -> dict[str, Any]:
    """Save a CSV/Excel source safely under ``<imports_dir>/<slug>/<safe-file>``."""
    ext = Path(filename).suffix.lower()
    if ext not in SAVE_SOURCE_EXTS:
        raise ValueError(f"Unsupported data source extension: {ext!r}")
    imp_slug = slugify(slug, default="import")
    safe_stem = slugify(Path(filename).stem, default="data")
    imp_dir = _safe_child_path(imports_dir, imp_slug)
    if imp_dir is None or imp_dir == imports_dir.resolve():
        raise ValueError("Invalid import slug.")
    imp_dir.mkdir(parents=True, exist_ok=True)

    candidate_name = f"{safe_stem}{ext}"
    target = _safe_child_path(imp_dir, candidate_name)
    suffix = 2
    while target is not None and target.exists():
        candidate_name = f"{safe_stem}_{suffix}{ext}"
        target = _safe_child_path(imp_dir, candidate_name)
        suffix += 1
    if target is None or imports_dir.resolve() not in target.resolve().parents:
        raise ValueError("Invalid import source path.")
    target.write_bytes(raw)

    kind = "csv" if ext == ".csv" else "excel"
    row_count = 0
    if kind == "csv":
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8", errors="replace"))))
        non_empty = [r for r in rows if any(str(c).strip() for c in r)]
        row_count = max(0, len(non_empty) - 1)
    else:
        try:
            import openpyxl

            excel_raw = raw
            if ext == ".xltx":
                excel_raw = _patch_ooxml_template(
                    raw,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                )
            wb = openpyxl.load_workbook(io.BytesIO(excel_raw), read_only=True, data_only=True)
            ws = wb.active
            if ws is not None:
                non_empty_rows = sum(
                    1 for row in ws.iter_rows(values_only=True) if any(v is not None and str(v).strip() != "" for v in row)
                )
                row_count = max(0, non_empty_rows - 1)
            wb.close()
        except (ImportError, OSError, ValueError, KeyError, zipfile.BadZipFile):
            row_count = 0

    return {
        "path": f"imports/{imp_slug}/{candidate_name}",
        "kind": kind,
        "rows": row_count,
    }


def append_saved_source_pipeline(
    blueprint: dict[str, Any],
    source_info: dict[str, Any],
    filename: str,
) -> dict[str, str]:
    """Append a real Extract + Publish dataset pair for a saved tabular source."""
    pipe = blueprint.setdefault("pipeline", {"engine": "duckdb", "nodes": [], "edges": []})
    nodes = pipe.setdefault("nodes", [])
    edges = pipe.setdefault("edges", [])
    existing_names = {str(n.get("name") or "") for n in nodes if isinstance(n, dict)}

    base_ds = slugify(Path(filename).stem, default="imported_data")
    ds_name = base_ds
    idx = 2
    while ds_name in existing_names:
        ds_name = f"{base_ds}_{idx}"
        idx += 1

    ext_name = f"{ds_name}_source"
    while ext_name in existing_names:
        ext_name = f"{ext_name}_{idx}"
        idx += 1

    max_y = max((float(n.get("y") or 0) for n in nodes if isinstance(n, dict)), default=0.0)
    y_pos = int(max_y + 140) if nodes else 40
    is_excel = source_info.get("kind") == "excel"
    ext_id = _uid("p")
    pub_id = _uid("p")
    nodes.append(
        {
            "id": ext_id,
            "kind": "extract",
            "op": "excel" if is_excel else "csv",
            "name": ext_name,
            "x": 40,
            "y": y_pos,
            "note": f"Saved import source ({source_info.get('rows', 0)} row(s))",
            "config": (
                {"path": source_info["path"], "sheet": 0}
                if is_excel
                else {"path": source_info["path"], "delimiter": ",", "header": True}
            ),
        }
    )
    nodes.append(
        {
            "id": pub_id,
            "kind": "publish",
            "op": "dataset",
            "name": ds_name,
            "x": 340,
            "y": y_pos,
            "note": f"Published from {source_info['path']}",
            "config": {},
        }
    )
    edges.append({"id": _uid("e"), "from": ext_id, "to": pub_id})
    return {"extractName": ext_name, "datasetName": ds_name}


def count_blueprint_elements(bp: dict[str, Any]) -> dict[str, int]:
    """Count pages, frames, and node types in a blueprint."""
    counts = {
        "pages": len(bp.get("pages") or []),
        "frames": 0,
        "text": 0,
        "tables": 0,
        "charts": 0,
        "images": 0,
        "shapes": 0,
        "groups": 0,
    }

    def _walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            ntype = str(node.get("type") or "")
            if ntype == "frame":
                counts["frames"] += 1
            elif ntype == "text":
                counts["text"] += 1
            elif ntype == "table":
                counts["tables"] += 1
            elif ntype == "chart":
                counts["charts"] += 1
            elif ntype == "image":
                counts["images"] += 1
            elif ntype == "group":
                counts["groups"] += 1
            else:
                counts["shapes"] += 1
            if isinstance(node.get("children"), list):
                _walk(node["children"])

    for page in bp.get("pages") or []:
        if isinstance(page, dict):
            _walk(page.get("nodes") or [])
    return counts


def resolve_import_output_paths(
    out: str | Path | None,
    *,
    slug: str,
    source_path: Path | None = None,
    overwrite: bool = False,
) -> tuple[Path, Path]:
    """Resolve safe ``(blueprint_path, report_path)`` for a staged import."""
    safe_slug = slugify(slug, default="import")
    if out is None:
        out_dir = (Path("work") / "import" / safe_slug).resolve()
        bp_path = out_dir / f"{safe_slug}.blueprint.json"
        report_path = out_dir / "import-report.txt"
    else:
        raw_out = Path(out).expanduser()
        if raw_out.suffix.lower() == ".json":
            if raw_out.exists() and raw_out.is_dir():
                raise ValueError(f"Output path {raw_out} is a directory; expected a *.blueprint.json file path.")
            bp_path = raw_out.resolve()
            report_path = bp_path.parent / "import-report.txt"
        else:
            if raw_out.exists() and raw_out.is_file():
                raise ValueError(f"Output directory {raw_out} is an existing file.")
            out_dir = raw_out.resolve()
            bp_path = out_dir / f"{safe_slug}.blueprint.json"
            report_path = out_dir / "import-report.txt"

    if source_path is not None:
        src_resolved = source_path.resolve()
        if bp_path == src_resolved or report_path == src_resolved:
            raise ValueError(f"Refusing to overwrite the source file: {src_resolved}")

    if bp_path.exists() and not overwrite:
        raise FileExistsError(f"Output blueprint already exists: {bp_path}. Pass --overwrite to replace it.")
    return bp_path, report_path


def resolve_figma_token(
    *,
    token_env: str = "FIGMA_TOKEN",
    token_stdin: bool = False,
    explicit_token: str | None = None,
    stdin_stream: TextIO | None = None,
) -> str:
    """Resolve a Figma personal access token from stdin, explicit caller value, or env var."""
    if token_stdin and explicit_token is not None and str(explicit_token).strip():
        raise ValueError("Specify either --token-stdin or an explicit token, not both.")
    if token_stdin:
        stream = stdin_stream if stdin_stream is not None else sys.stdin
        token = stream.read().strip()
        if not token:
            raise ValueError("No Figma personal access token received on stdin.")
        return token
    if explicit_token is not None and str(explicit_token).strip():
        return str(explicit_token).strip()
    env_name = str(token_env or "FIGMA_TOKEN").strip() or "FIGMA_TOKEN"
    token = os.environ.get(env_name, "").strip()
    if not token:
        raise ValueError(
            f"Figma personal access token not found in environment variable {env_name!r}; "
            f"set {env_name} or pass --token-stdin."
        )
    return token


def stage_imported_blueprint(
    bp: dict[str, Any],
    report: list[str],
    *,
    out: str | Path | None = None,
    source_path: Path | None = None,
    overwrite: bool = False,
) -> tuple[Path, Path]:
    """Write a staged ``*.blueprint.json`` and ``import-report.txt`` safely."""
    bp_path, report_path = resolve_import_output_paths(
        out,
        slug=str((bp.get("meta") or {}).get("slug") or "import"),
        source_path=source_path,
        overwrite=overwrite,
    )
    bp_path.parent.mkdir(parents=True, exist_ok=True)
    save_json(bp_path, bp)
    report_path.write_text("\n".join(str(line) for line in report) + "\n", encoding="utf-8")
    return bp_path, report_path


def import_local_file(
    file: str | Path,
    *,
    out: str | Path | None = None,
    workspace_dir: str | Path | None = None,
    extract_corporate_theme: bool = True,
    theme: str | Path | None = None,
    include_reference: bool = False,
    save_source: bool = False,
    figma_json: bool = False,
    figma_only: bool = False,
    overwrite: bool = False,
    write_output: bool = True,
) -> dict[str, Any]:
    """Import a local document or Figma file with optional staging and references."""
    from .figma import import_figma_file
    from .reference import add_source_references, reference_report_lines

    source_path = Path(file).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(f"Source file not found: {source_path}")
    data = source_path.read_bytes()
    ext = source_path.suffix.lower()

    if write_output and out is not None and Path(out).expanduser().suffix.lower() == ".json":
        resolve_import_output_paths(
            out,
            slug=slugify(source_path.stem, default="import"),
            source_path=source_path,
            overwrite=overwrite,
        )

    ws_path = Path(workspace_dir or "workspace").expanduser().resolve()
    imports_dir = ws_path / "imports"
    is_figma_ext = ext in {".fig", ".svg"} or (ext == ".json" and (figma_json or figma_only))
    if figma_only and not is_figma_ext:
        raise ValueError(f"Unsupported Figma file extension {ext!r}. Expected .fig, .svg, or .json.")
    if ext == ".json" and not is_figma_ext:
        raise ValueError("JSON import requires --figma-json, or use `figma import` for a Figma export.")

    saved_source: dict[str, Any] | None = None
    if is_figma_ext:
        if save_source:
            raise ValueError("--save-source is only supported for tabular files (.csv, .xlsx, .xltx).")
        if write_output:
            bp, report = import_figma_file(
                source_path.name,
                data,
                include_reference=False,
            )
            bp_path, report_path = resolve_import_output_paths(
                out,
                slug=str((bp.get("meta") or {}).get("slug") or "import"),
                source_path=source_path,
                overwrite=overwrite,
            )
            if include_reference:
                bp, report = import_figma_file(
                    source_path.name,
                    data,
                    include_reference=True,
                    imports_dir=imports_dir,
                    workspace_dir=ws_path,
                )
        else:
            bp_path = report_path = None
            bp, report = import_figma_file(
                source_path.name,
                data,
                include_reference=include_reference,
                imports_dir=imports_dir if include_reference else None,
                workspace_dir=ws_path if include_reference else None,
            )
        route_format = "figma-json" if ext == ".json" else ext.lstrip(".")
    else:
        if save_source and ext not in SAVE_SOURCE_EXTS:
            raise ValueError(f"--save-source is only supported for tabular files (.csv, .xlsx, .xltx), not {ext!r}.")
        bp, report = import_document(
            source_path.name,
            data,
            extract_corporate_theme=(extract_corporate_theme and theme is None),
        )
        if write_output:
            bp_path, report_path = resolve_import_output_paths(
                out,
                slug=str((bp.get("meta") or {}).get("slug") or "import"),
                source_path=source_path,
                overwrite=overwrite,
            )
        else:
            bp_path = report_path = None
        if include_reference:
            fidelity = add_source_references(
                bp,
                source_path.name,
                data,
                imports_dir=imports_dir,
                workspace_dir=ws_path,
            )
            report.extend(reference_report_lines(fidelity))
        if save_source:
            saved_source = save_import_source(imports_dir, bp["meta"]["slug"], source_path.name, data)
            ds_info = append_saved_source_pipeline(bp, saved_source, source_path.name)
            report.append(
                f"Saved Data Flow source: {saved_source['path']} "
                f"({saved_source['kind']}, {saved_source['rows']} row(s), dataset {ds_info['datasetName']!r})."
            )
        route_format = ext.lstrip(".")

    if theme is not None:
        theme_path = Path(theme).expanduser().resolve()
        bp["theme"] = load_theme(theme_path)
        report.append(f"Applied theme override from {theme_path}.")
    elif is_figma_ext and not extract_corporate_theme:
        bp["theme"] = default_theme()
        report.append("Theme extraction disabled; using Blueprint Default theme.")

    if write_output:
        assert bp_path is not None and report_path is not None
        bp_path.parent.mkdir(parents=True, exist_ok=True)
        save_json(bp_path, bp)
        report_path.write_text("\n".join(str(line) for line in report) + "\n", encoding="utf-8")

    return {
        "blueprint": bp,
        "report": report,
        "source": str(source_path),
        "format": route_format,
        "counts": count_blueprint_elements(bp),
        "fidelity": bp.get("importFidelity"),
        "savedSource": saved_source,
        "blueprintPath": str(bp_path) if bp_path is not None else None,
        "reportPath": str(report_path) if report_path is not None else None,
    }


def import_figma_remote(
    url_or_key: str,
    token: str,
    *,
    out: str | Path | None = None,
    workspace_dir: str | Path | None = None,
    theme: str | Path | None = None,
    extract_corporate_theme: bool = True,
    include_reference: bool = False,
    overwrite: bool = False,
    write_output: bool = True,
) -> dict[str, Any]:
    """Import a Figma file by URL/key with optional staging and source references."""
    from .figma import figma_api_import, parse_figma_file_key

    file_key = parse_figma_file_key(url_or_key)
    if write_output and out is not None and Path(out).expanduser().suffix.lower() == ".json":
        resolve_import_output_paths(out, slug=file_key, overwrite=overwrite)

    ws_path = Path(workspace_dir or "workspace").expanduser().resolve()
    imports_dir = ws_path / "imports"
    bp, report = figma_api_import(
        url_or_key,
        token,
        include_reference=include_reference,
        imports_dir=imports_dir if include_reference else None,
        workspace_dir=ws_path if include_reference else None,
    )

    if theme is not None:
        theme_path = Path(theme).expanduser().resolve()
        bp["theme"] = load_theme(theme_path)
        report.append(f"Applied theme override from {theme_path}.")
    elif not extract_corporate_theme:
        bp["theme"] = default_theme()
        report.append("Theme extraction disabled; using Blueprint Default theme.")

    bp_path = report_path = None
    if write_output:
        bp_path, report_path = stage_imported_blueprint(
            bp,
            report,
            out=out,
            overwrite=overwrite,
        )

    return {
        "blueprint": bp,
        "report": report,
        "source": file_key,
        "format": "figma-url",
        "counts": count_blueprint_elements(bp),
        "fidelity": bp.get("importFidelity"),
        "savedSource": None,
        "blueprintPath": str(bp_path) if bp_path is not None else None,
        "reportPath": str(report_path) if report_path is not None else None,
    }

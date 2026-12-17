"""Native PowerPoint (PPTX) renderer using ``python-pptx``."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from ..model import (
    flatten_nodes,
    hex_to_rgb,
    iter_exportable_frames,
    px_to_in,
    px_to_pt,
    resolve_chart_palette,
    resolve_color,
    resolve_font,
    resolve_text_style,
)
from .gaps import GAP_LABEL, as_number, fmt_delta
from . import get_image_dimensions, load_image_bytes, logo_rect


def _patch_potx_to_pptx(template_path: Path) -> io.BytesIO:
    """Load a ``.pptx`` or ``.potx`` file into memory, patching POTX content types."""
    raw = template_path.read_bytes()
    if template_path.suffix.lower() != ".potx":
        return io.BytesIO(raw)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                text = data.decode("utf-8", errors="replace")
                text = text.replace(
                    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
                )
                data = text.encode("utf-8")
            zout.writestr(item, data)
    out.seek(0)
    return out


def _rgb(hex_color: str):
    from pptx.dml.color import RGBColor

    r, g, b = hex_to_rgb(hex_color)
    return RGBColor(r, g, b)


def _find_blank_layout(prs: Any):
    for layout in prs.slide_layouts:
        if (layout.name or "").strip().lower() == "blank":
            return layout
    # Fall back to the layout with the fewest placeholders
    return min(prs.slide_layouts, key=lambda l: len(l.placeholders))


def _set_text_frame(
    tf: Any,
    text: str,
    ts: dict[str, Any],
    *,
    margin_pt: float = 4.0,
) -> None:
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Pt

    tf.word_wrap = True
    tf.margin_left = Pt(margin_pt)
    tf.margin_right = Pt(margin_pt)
    tf.margin_top = Pt(margin_pt)
    tf.margin_bottom = Pt(margin_pt)

    valign_map = {"top": MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE, "bottom": MSO_ANCHOR.BOTTOM}
    tf.vertical_anchor = valign_map.get(ts.get("valign", "top"), MSO_ANCHOR.TOP)

    align_map = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}
    p_align = align_map.get(ts.get("align", "left"), PP_ALIGN.LEFT)

    lines = str(text).split("\n")
    for idx, line in enumerate(lines):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = p_align
        p.text = line
        p.font.name = ts["fontFamily"]
        p.font.size = Pt(max(6.0, float(ts["fontSizePt"])))
        p.font.bold = bool(ts["bold"])
        p.font.italic = bool(ts["italic"])
        p.font.underline = bool(ts.get("underline", False))
        p.font.color.rgb = _rgb(ts["color"])
        # python-pptx exposes paragraph fonts as defaults; mirror them onto the run
        # so underline and the other text properties survive a round trip.
        for run in p.runs:
            run.font.name = ts["fontFamily"]
            run.font.size = Pt(max(6.0, float(ts["fontSizePt"])))
            run.font.bold = bool(ts["bold"])
            run.font.italic = bool(ts["italic"])
            run.font.underline = bool(ts.get("underline", False))
            run.font.color.rgb = _rgb(ts["color"])


def _add_arrow_xml(connector: Any, arrow_start: bool, arrow_end: bool) -> None:
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement

    ln = connector.line._get_or_add_ln()
    if arrow_start:
        el = OxmlElement("a:headEnd")
        el.set("type", "triangle")
        el.set("w", "med")
        el.set("len", "med")
        ln.append(el)
    if arrow_end:
        el = OxmlElement("a:tailEnd")
        el.set("type", "triangle")
        el.set("w", "med")
        el.set("len", "med")
        ln.append(el)


def _add_kpi(slide: Any, node: dict[str, Any], theme: dict[str, Any]) -> None:
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    x, y, w, h = Inches(px_to_in(node["x"])), Inches(px_to_in(node["y"])), Inches(px_to_in(node["w"])), Inches(px_to_in(node["h"]))
    rad = float(node.get("radius", 6))
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rad > 0 else MSO_SHAPE.RECTANGLE
    card = slide.shapes.add_shape(shape_type, x, y, w, h)
    if rad > 0 and card.adjustments:
        card.adjustments[0] = min(0.2, rad / max(1.0, min(float(node["w"]), float(node["h"]))))

    fill = resolve_color(node.get("fill"), theme, fallback="#F5F7FA")
    stroke = resolve_color(node.get("stroke"), theme, fallback="#D2DAE2")
    if fill:
        card.fill.solid()
        card.fill.fore_color.rgb = _rgb(fill)
    else:
        card.fill.background()
    if stroke:
        card.line.color.rgb = _rgb(stroke)
        card.line.width = Pt(max(0.5, px_to_pt(float(node.get("strokeWidth", 1)))))
    else:
        card.line.fill.background()

    # Accent bar along top edge
    accent = resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93"
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, w, Inches(px_to_in(4)))
    bar.fill.solid()
    bar.fill.fore_color.rgb = _rgb(accent)
    bar.line.fill.background()

    tf = card.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Pt(12)
    tf.margin_right = Pt(12)
    tf.margin_top = Pt(10)
    tf.margin_bottom = Pt(8)

    head_font = resolve_font(node.get("fontFamily") or "token:heading", theme)
    body_font = resolve_font("token:body", theme)
    muted = resolve_color("token:textMuted", theme, fallback="#57606F") or "#57606F"
    txt_col = resolve_color(node.get("color"), theme) or resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"

    first_used = False
    sub = str(node.get("sub") or "")
    if sub:
        p = tf.paragraphs[0]
        first_used = True
        p.alignment = PP_ALIGN.LEFT
        p.text = sub
        p.font.name = body_font
        p.font.size = Pt(10)
        p.font.bold = True
        p.font.color.rgb = _rgb(muted)
        p.space_after = Pt(4)

    p_val = tf.add_paragraph() if first_used else tf.paragraphs[0]
    first_used = True
    p_val.alignment = PP_ALIGN.LEFT
    p_val.text = str(node.get("text") or "")
    p_val.font.name = head_font
    p_val.font.size = Pt(min(28, max(16, int(px_to_pt(node["h"]) * 0.28))))
    p_val.font.bold = True
    p_val.font.color.rgb = _rgb(txt_col)
    p_val.space_after = Pt(3)

    delta = fmt_delta(node.get("delta"))
    if delta:
        trend = str(node.get("trend") or "flat").lower()
        if trend == "up":
            d_col = resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"
            prefix = "▲ "
        elif trend == "down":
            d_col = resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"
            prefix = "▼ "
        else:
            d_col = muted
            prefix = ""
        p_d = tf.add_paragraph()
        p_d.alignment = PP_ALIGN.LEFT
        p_d.text = f"{prefix}{delta}" if delta != GAP_LABEL else delta
        p_d.font.name = body_font
        p_d.font.size = Pt(9.5)
        p_d.font.bold = True
        p_d.font.color.rgb = _rgb(d_col)


def _add_table(slide: Any, node: dict[str, Any], theme: dict[str, Any]) -> None:
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    cols = [str(c) for c in (node.get("columns") or [])]
    rows = node.get("rows") or []
    if not cols:
        return

    x_px, y_px, w_px, h_px = float(node["x"]), float(node["y"]), float(node["w"]), float(node["h"])
    title = str(node.get("text") or "")
    head_font = resolve_font("token:heading", theme)
    body_font = resolve_font("token:body", theme)
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"

    if title:
        tb = slide.shapes.add_textbox(Inches(px_to_in(x_px)), Inches(px_to_in(y_px)), Inches(px_to_in(w_px)), Inches(px_to_in(24)))
        _set_text_frame(
            tb.text_frame,
            title,
            {"fontFamily": head_font, "fontSizePt": 11.5, "bold": True, "italic": False, "color": txt_col, "align": "left", "valign": "top"},
            margin_pt=1.0,
        )
        y_px += 26.0
        h_px = max(40.0, h_px - 26.0)

    n_rows = 1 + len(rows)
    n_cols = len(cols)
    tbl_shape = slide.shapes.add_table(n_rows, n_cols, Inches(px_to_in(x_px)), Inches(px_to_in(y_px)), Inches(px_to_in(w_px)), Inches(px_to_in(h_px)))
    tbl = tbl_shape.table

    hdr_fill = resolve_color(node.get("headerFill") or (theme.get("tables") or {}).get("headerFill"), theme, fallback="#1F3A93") or "#1F3A93"
    hdr_col = resolve_color(node.get("headerColor") or (theme.get("tables") or {}).get("headerText"), theme, fallback="#FFFFFF") or "#FFFFFF"
    zebra_fill = resolve_color((theme.get("tables") or {}).get("zebraFill"), theme, fallback="#F1F2F6") or "#F1F2F6"
    bg_fill = resolve_color(node.get("fill"), theme, fallback="#FFFFFF") or "#FFFFFF"
    font_pt = max(7.5, min(13.0, px_to_pt(float(node.get("fontSize") or 13.33))))
    use_zebra = bool(node.get("zebra", True))

    col_w = Inches(px_to_in(w_px / n_cols))
    for ci, cname in enumerate(cols):
        tbl.columns[ci].width = col_w
        cell = tbl.cell(0, ci)
        cell.fill.solid()
        cell.fill.fore_color.rgb = _rgb(hdr_fill)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = cell.text_frame.paragraphs[0]
        p.text = cname
        p.font.name = body_font
        p.font.size = Pt(font_pt)
        p.font.bold = True
        p.font.color.rgb = _rgb(hdr_col)

    for ri, row in enumerate(rows):
        row_bg = zebra_fill if (use_zebra and ri % 2 == 1) else bg_fill
        for ci in range(n_cols):
            val = row[ci] if ci < len(row) else ""
            cell = tbl.cell(ri + 1, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(row_bg)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = cell.text_frame.paragraphs[0]
            p.text = "" if val is None else str(val)
            p.alignment = PP_ALIGN.RIGHT if isinstance(val, (int, float)) else PP_ALIGN.LEFT
            p.font.name = body_font
            p.font.size = Pt(font_pt)
            p.font.color.rgb = _rgb(txt_col)


def _add_chart(slide: Any, node: dict[str, Any], theme: dict[str, Any]) -> None:
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.util import Inches, Pt

    data = node.get("data") or {}
    cats = [str(c) for c in (data.get("categories") or [])]
    series = [s for s in (data.get("series") or []) if isinstance(s, dict)]
    if not cats or not series:
        return

    chart_type_str = str(node.get("chartType") or "column").lower()
    if chart_type_str in ("waterfall", "combo"):
        try:
            from .docx import _render_chart_png

            png = _render_chart_png(node, theme)
            if png:
                import io as _io

                slide.shapes.add_picture(
                    _io.BytesIO(png),
                    Inches(px_to_in(node["x"])),
                    Inches(px_to_in(node["y"])),
                    width=Inches(px_to_in(node["w"])),
                    height=Inches(px_to_in(node["h"])),
                )
                return
        except Exception:
            pass
    type_map = {
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "area": XL_CHART_TYPE.AREA,
        "pie": XL_CHART_TYPE.PIE,
        "doughnut": XL_CHART_TYPE.DOUGHNUT,
    }
    xl_type = type_map.get(chart_type_str, XL_CHART_TYPE.COLUMN_CLUSTERED)

    cd = CategoryChartData()
    cd.categories = cats
    target_series = series[:1] if chart_type_str in ("pie", "doughnut") else series
    for idx, ser in enumerate(target_series):
        # python-pptx writes these into the chart XML; a gap must be absent,
        # not 0.0, or the chart shows a measured zero.
        vals = [as_number(v) for v in (ser.get("values") or [])]
        if len(vals) < len(cats):
            vals.extend([None] * (len(cats) - len(vals)))
        cd.add_series(str(ser.get("name") or f"Series {idx + 1}"), vals[: len(cats)])

    x, y, w, h = Inches(px_to_in(node["x"])), Inches(px_to_in(node["y"])), Inches(px_to_in(node["w"])), Inches(px_to_in(node["h"]))
    chart_shape = slide.shapes.add_chart(xl_type, x, y, w, h, cd)
    chart = chart_shape.chart

    palette = resolve_chart_palette(theme)
    body_font = resolve_font("token:body", theme)
    head_font = resolve_font("token:heading", theme)
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"

    title = str(node.get("text") or "")
    if title:
        chart.has_title = True
        chart.chart_title.text_frame.text = title
        for p in chart.chart_title.text_frame.paragraphs:
            p.font.name = head_font
            p.font.size = Pt(12)
            p.font.bold = True
            p.font.color.rgb = _rgb(txt_col)
    else:
        chart.has_title = False

    show_legend = bool(node.get("showLegend", True))
    chart.has_legend = show_legend
    if show_legend and chart.legend is not None:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM if chart_type_str not in ("pie", "doughnut") else XL_LEGEND_POSITION.RIGHT
        chart.legend.include_in_layout = False
        chart.legend.font.name = body_font
        chart.legend.font.size = Pt(9)

    plot = chart.plots[0]
    plot.has_data_labels = bool(node.get("showValues", False))
    if plot.has_data_labels:
        plot.data_labels.font.name = body_font
        plot.data_labels.font.size = Pt(8)

    if chart_type_str in ("pie", "doughnut"):
        ser0 = plot.series[0]
        for pi in range(len(cats)):
            pt = ser0.points[pi]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = _rgb(palette[pi % len(palette)])
    else:
        for si, ser_obj in enumerate(plot.series):
            raw_col = target_series[si].get("color") if si < len(target_series) else None
            hex_c = resolve_color(raw_col, theme) or palette[si % len(palette)]
            if chart_type_str == "line":
                ser_obj.format.line.color.rgb = _rgb(hex_c)
                ser_obj.format.line.width = Pt(2.25)
            else:
                ser_obj.format.fill.solid()
                ser_obj.format.fill.fore_color.rgb = _rgb(hex_c)


def _add_image(
    slide: Any,
    x_px: float,
    y_px: float,
    w_px: float,
    h_px: float,
    img_bytes: bytes,
    fit: str = "contain",
) -> None:
    from pptx.util import Inches

    draw_x, draw_y, draw_w, draw_h = x_px, y_px, w_px, h_px
    dims = get_image_dimensions(img_bytes)
    if fit == "contain" and dims and dims[0] > 0 and dims[1] > 0:
        ir = dims[0] / dims[1]
        br = w_px / max(1.0, h_px)
        if ir > br:
            draw_w = w_px
            draw_h = w_px / ir
        else:
            draw_h = h_px
            draw_w = h_px * ir
        draw_x = x_px + (w_px - draw_w) / 2.0
        draw_y = y_px + (h_px - draw_h) / 2.0
    slide.shapes.add_picture(
        io.BytesIO(img_bytes),
        Inches(px_to_in(draw_x)),
        Inches(px_to_in(draw_y)),
        Inches(px_to_in(draw_w)),
        Inches(px_to_in(draw_h)),
    )


def render_pptx(
    blueprint: dict[str, Any],
    out_path: str | Path,
    *,
    base_dir: Path | None = None,
    log: list[str] | None = None,
) -> Path:
    """Render PPTX-exportable frames to a native PowerPoint presentation."""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.util import Inches, Pt

    theme = blueprint.get("theme") or {}
    frames = iter_exportable_frames(blueprint, "pptx")

    # Optional corporate template base (.pptx or .potx)
    tpl_raw = (theme.get("templates") or {}).get("pptx")
    tpl_path: Path | None = None
    if tpl_raw:
        cand = Path(tpl_raw)
        if not cand.is_absolute() and base_dir is not None:
            cand = base_dir / cand
        if cand.exists() and cand.is_file():
            tpl_path = cand

    if tpl_path is not None:
        prs = Presentation(_patch_potx_to_pptx(tpl_path))
        if log is not None:
            log.append(f"[pptx] loaded base template {tpl_path.name}")
    else:
        prs = Presentation()

    # Slide dimensions from first frame or theme.slide
    if frames:
        sw_px, sh_px = float(frames[0][1]["w"]), float(frames[0][1]["h"])
    else:
        sl = theme.get("slide") or {}
        sw_px, sh_px = float(sl.get("w", 1280)), float(sl.get("h", 720))
    prs.slide_width = Inches(px_to_in(sw_px))
    prs.slide_height = Inches(px_to_in(sh_px))

    blank_layout = _find_blank_layout(prs)
    logo_cfg = theme.get("logo")
    logo_bytes, _ = load_image_bytes(logo_cfg.get("src") if isinstance(logo_cfg, dict) else None, base_dir=base_dir)

    for _, frame in frames:
        slide = prs.slides.add_slide(blank_layout)
        bg = resolve_color(frame.get("fill"), theme, fallback="#FFFFFF")
        if bg:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = _rgb(bg)

        for node in flatten_nodes(frame.get("children") or []):
            ntype = node.get("type")
            if ntype == "kpi":
                _add_kpi(slide, node, theme)
            elif ntype == "table":
                _add_table(slide, node, theme)
            elif ntype == "chart":
                _add_chart(slide, node, theme)
            elif ntype in ("image", "icon"):
                raw, _ = load_image_bytes(node.get("src"), base_dir=base_dir)
                if raw:
                    _add_image(slide, float(node["x"]), float(node["y"]), float(node["w"]), float(node["h"]), raw, fit=str(node.get("fit") or "contain"))
            elif ntype == "line":
                x1 = float(node["x"])
                y1 = float(node["y"]) + (float(node["h"]) if node.get("flipY") else 0.0)
                x2 = float(node["x"]) + float(node["w"])
                y2 = float(node["y"]) + (0.0 if node.get("flipY") else float(node["h"]))
                conn = slide.shapes.add_connector(
                    MSO_CONNECTOR.STRAIGHT,
                    Inches(px_to_in(x1)),
                    Inches(px_to_in(y1)),
                    Inches(px_to_in(x2)),
                    Inches(px_to_in(y2)),
                )
                stroke = resolve_color(node.get("stroke"), theme, fallback="#1E272E") or "#1E272E"
                conn.line.color.rgb = _rgb(stroke)
                conn.line.width = Pt(max(0.5, px_to_pt(float(node.get("strokeWidth", 2)))))
                _add_arrow_xml(conn, bool(node.get("arrowStart", False)), bool(node.get("arrowEnd", False)))
            elif ntype == "text":
                tb = slide.shapes.add_textbox(
                    Inches(px_to_in(node["x"])),
                    Inches(px_to_in(node["y"])),
                    Inches(px_to_in(node["w"])),
                    Inches(px_to_in(node["h"])),
                )
                if node.get("rotation"):
                    tb.rotation = float(node["rotation"])
                fill = resolve_color(node.get("fill"), theme)
                if fill:
                    tb.fill.solid()
                    tb.fill.fore_color.rgb = _rgb(fill)
                ts = resolve_text_style(node, theme)
                _set_text_frame(tb.text_frame, str(node.get("text") or ""), ts, margin_pt=2.0)
            else:
                # rect or ellipse
                rad = float(node.get("radius", 0))
                if ntype == "ellipse":
                    st = MSO_SHAPE.OVAL
                elif rad > 0:
                    st = MSO_SHAPE.ROUNDED_RECTANGLE
                else:
                    st = MSO_SHAPE.RECTANGLE
                shp = slide.shapes.add_shape(
                    st,
                    Inches(px_to_in(node["x"])),
                    Inches(px_to_in(node["y"])),
                    Inches(px_to_in(node["w"])),
                    Inches(px_to_in(node["h"])),
                )
                if st == MSO_SHAPE.ROUNDED_RECTANGLE and shp.adjustments:
                    shp.adjustments[0] = min(0.25, rad / max(1.0, min(float(node["w"]), float(node["h"]))))
                if node.get("rotation"):
                    shp.rotation = float(node["rotation"])
                fill = resolve_color(node.get("fill"), theme)
                stroke = resolve_color(node.get("stroke"), theme)
                if fill:
                    shp.fill.solid()
                    shp.fill.fore_color.rgb = _rgb(fill)
                else:
                    shp.fill.background()
                sw = float(node.get("strokeWidth", 1))
                if stroke and sw > 0:
                    shp.line.color.rgb = _rgb(stroke)
                    shp.line.width = Pt(max(0.5, px_to_pt(sw)))
                else:
                    shp.line.fill.background()
                if node.get("text"):
                    ts = resolve_text_style(node, theme)
                    _set_text_frame(shp.text_frame, str(node["text"]), ts, margin_pt=6.0)

        if logo_bytes:
            lr = logo_rect(float(frame["w"]), float(frame["h"]), logo_cfg)
            if lr:
                _add_image(slide, lr[0], lr[1], lr[2], lr[3], logo_bytes, fit="contain")

        if frame.get("notes"):
            slide.notes_slide.notes_text_frame.text = str(frame["notes"])

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(target))
    if log is not None:
        log.append(f"[pptx] wrote {target.name} ({len(frames)} slide(s))")
    return target

"""Native vector PDF renderer built on ``pdfwriter.py`` (zero dependencies)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ..model import (
    flatten_nodes,
    iter_exportable_frames,
    mix_hex,
    px_to_pt,
    resolve_chart_palette,
    resolve_color,
    resolve_font,
    resolve_text_style,
)
from . import load_image_bytes, logo_rect
from .gaps import GAP_LABEL, as_number, finite_values, fmt_delta, segments
from .pdfwriter import PDFPage, PDFWriter, measure_text, resolve_pdf_font


def _fmt_num(v: float) -> str:
    # A NaN/inf must render as a visible gap, never crash the document and
    # never be coerced to 0 (which reads as a real measured value).
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    if f != f or f in (float("inf"), float("-inf")):
        return "—"
    v = f
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if abs(v) >= 10_000:
        return f"{v / 1_000:.0f}k"
    if abs(v - round(v)) < 1e-6:
        return f"{int(round(v)):,}"
    return f"{v:,.1f}"


def _draw_kpi(page: PDFPage, node: dict[str, Any], theme: dict[str, Any]) -> None:
    x, y, w, h = px_to_pt(node["x"]), px_to_pt(node["y"]), px_to_pt(node["w"]), px_to_pt(node["h"])
    op = float(node.get("opacity", 1.0))
    rot = float(node.get("rotation", 0.0))
    fill = resolve_color(node.get("fill"), theme, fallback="#F5F7FA")
    stroke = resolve_color(node.get("stroke"), theme, fallback="#D2DAE2")
    sw = px_to_pt(float(node.get("strokeWidth", 1.0)))
    rad = px_to_pt(float(node.get("radius", 6.0)))

    if node.get("shadow"):
        page.rect(x + 2, y + 2, w, h, fill="#000000", radius=rad, opacity=0.08 * op, rotation=rot)
    page.rect(x, y, w, h, fill=fill, stroke=stroke, stroke_width=sw, radius=rad, opacity=op, rotation=rot)

    # Top accent bar
    accent = resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93"
    page.rect(x + 1, y + 1, w - 2, min(3.0, h * 0.08), fill=accent, opacity=op)

    pad = max(8.0, min(14.0, w * 0.07))
    sub = str(node.get("sub") or "")
    val = str(node.get("text") or "")
    delta = fmt_delta(node.get("delta"))
    trend = str(node.get("trend") or "flat").lower()

    muted = resolve_color("token:textMuted", theme, fallback="#57606F") or "#57606F"
    txt_col = resolve_color(node.get("color"), theme) or resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"
    head_font = resolve_font(node.get("fontFamily") or "token:heading", theme)
    body_font = resolve_font("token:body", theme)

    if sub:
        page.text_box(
            x + pad,
            y + pad,
            w - 2 * pad,
            16.0,
            sub,
            font_family=body_font,
            size_pt=9.5,
            bold=True,
            color=muted,
            align="left",
            valign="top",
            opacity=op,
        )

    val_size = min(28.0, max(14.0, h * 0.28))
    val_y = y + (pad + 16.0 if sub else pad)
    val_h = max(20.0, h - (val_y - y) - (20.0 if delta else pad))
    page.text_box(
        x + pad,
        val_y,
        w - 2 * pad,
        val_h,
        val,
        font_family=head_font,
        size_pt=val_size,
        bold=True,
        color=txt_col,
        align="left",
        valign="middle",
        opacity=op,
    )

    if delta:
        if trend == "up":
            d_col = resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"
            prefix = "^ "
        elif trend == "down":
            d_col = resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"
            prefix = "v "
        else:
            d_col = muted
            prefix = ""
        page.text_box(
            x + pad,
            y + h - pad - 13.0,
            w - 2 * pad,
            15.0,
            f"{prefix}{delta}" if delta != GAP_LABEL else delta,
            font_family=body_font,
            size_pt=9.0,
            bold=True,
            color=d_col,
            align="left",
            valign="bottom",
            opacity=op,
        )


def _draw_table(page: PDFPage, node: dict[str, Any], theme: dict[str, Any]) -> None:
    x, y, w, h = px_to_pt(node["x"]), px_to_pt(node["y"]), px_to_pt(node["w"]), px_to_pt(node["h"])
    op = float(node.get("opacity", 1.0))
    title = str(node.get("text") or "")
    cols = [str(c) for c in (node.get("columns") or [])]
    rows = node.get("rows") or []

    bg = resolve_color(node.get("fill"), theme, fallback="#FFFFFF")
    border = resolve_color(node.get("stroke") or (theme.get("tables") or {}).get("border"), theme, fallback="#D2DAE2") or "#D2DAE2"
    hdr_fill = resolve_color(node.get("headerFill") or (theme.get("tables") or {}).get("headerFill"), theme, fallback="#1F3A93") or "#1F3A93"
    hdr_col = resolve_color(node.get("headerColor") or (theme.get("tables") or {}).get("headerText"), theme, fallback="#FFFFFF") or "#FFFFFF"
    zebra_fill = resolve_color((theme.get("tables") or {}).get("zebraFill"), theme, fallback="#F1F2F6") or "#F1F2F6"
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"
    body_font = resolve_font("token:body", theme)
    head_font = resolve_font("token:heading", theme)

    font_pt = max(7.0, min(13.0, px_to_pt(float(node.get("fontSize") or 13.33))))

    cur_y = y
    if title:
        title_h = 18.0
        page.text_box(
            x,
            cur_y,
            w,
            title_h,
            title,
            font_family=head_font,
            size_pt=11.0,
            bold=True,
            color=txt_col,
            align="left",
            valign="top",
            opacity=op,
        )
        cur_y += title_h + 2.0

    tbl_h = max(20.0, y + h - cur_y)
    if bg:
        page.rect(x, cur_y, w, tbl_h, fill=bg, stroke=border, stroke_width=0.6, opacity=op)

    n_cols = max(1, len(cols))
    col_w = w / n_cols
    hdr_h = min(24.0, max(16.0, font_pt * 1.9))
    row_h = min(20.0, max(14.0, font_pt * 1.7))

    # Header row
    page.rect(x, cur_y, w, hdr_h, fill=hdr_fill, stroke=border, stroke_width=0.5, opacity=op)
    for ci, cname in enumerate(cols):
        page.text_box(
            x + ci * col_w + 4.0,
            cur_y + 2.0,
            col_w - 8.0,
            hdr_h - 4.0,
            cname,
            font_family=body_font,
            size_pt=font_pt,
            bold=True,
            color=hdr_col,
            align="left",
            valign="middle",
            opacity=op,
            clip=True,
        )

    use_zebra = bool(node.get("zebra", True))
    row_y = cur_y + hdr_h
    max_y = y + h
    for ri, row in enumerate(rows):
        if row_y + 4.0 >= max_y:
            break
        actual_h = min(row_h, max_y - row_y)
        r_fill = zebra_fill if (use_zebra and ri % 2 == 1) else bg
        if r_fill:
            page.rect(x, row_y, w, actual_h, fill=r_fill, opacity=op)
        page.line(x, row_y + actual_h, x + w, row_y + actual_h, stroke=border, stroke_width=0.4, opacity=op)
        for ci in range(n_cols):
            val = row[ci] if ci < len(row) else ""
            sval = "" if val is None else str(val)
            is_num = isinstance(val, (int, float))
            page.text_box(
                x + ci * col_w + 4.0,
                row_y + 1.0,
                col_w - 8.0,
                actual_h - 2.0,
                sval,
                font_family=body_font,
                size_pt=font_pt,
                color=txt_col,
                align="right" if is_num else "left",
                valign="middle",
                opacity=op,
                clip=True,
            )
        row_y += actual_h

    # Outer border
    page.rect(x, cur_y, w, tbl_h, stroke=border, stroke_width=0.75, opacity=op)


def _draw_chart(page: PDFPage, node: dict[str, Any], theme: dict[str, Any]) -> None:
    x, y, w, h = px_to_pt(node["x"]), px_to_pt(node["y"]), px_to_pt(node["w"]), px_to_pt(node["h"])
    op = float(node.get("opacity", 1.0))
    fill = resolve_color(node.get("fill"), theme, fallback="#FFFFFF")
    stroke = resolve_color(node.get("stroke"), theme, fallback="#D2DAE2")
    rad = px_to_pt(float(node.get("radius", 6.0)))
    page.rect(x, y, w, h, fill=fill, stroke=stroke, stroke_width=0.75, radius=rad, opacity=op)

    palette = resolve_chart_palette(theme)
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"
    muted = resolve_color("token:textMuted", theme, fallback="#57606F") or "#57606F"
    grid_col = resolve_color("token:border", theme, fallback="#D2DAE2") or "#D2DAE2"
    chart_family = node.get("fontFamily")
    head_font = resolve_font(chart_family or "token:heading", theme)
    body_font = resolve_font(chart_family or "token:body", theme)

    pad = 10.0
    title = str(node.get("text") or "")
    top_y = y + pad
    if title:
        page.text_box(
            x + pad,
            top_y,
            w - 2 * pad,
            16.0,
            title,
            font_family=head_font,
            size_pt=10.5,
            bold=True,
            color=txt_col,
            opacity=op,
        )
        top_y += 18.0

    data = node.get("data") or {}
    cats = [str(c) for c in (data.get("categories") or [])]
    series = [s for s in (data.get("series") or []) if isinstance(s, dict)]
    chart_type = str(node.get("chartType") or "column").lower()
    show_legend = bool(node.get("showLegend", True))
    show_values = bool(node.get("showValues", False))

    if not series or not cats:
        page.text_box(
            x + pad,
            top_y,
            w - 2 * pad,
            max(16.0, y + h - top_y - pad),
            "No chart data",
            font_family=body_font,
            size_pt=9.0,
            color=muted,
            align="center",
            valign="middle",
        )
        return

    legend_h = 16.0 if show_legend else 0.0
    plot_bottom = y + h - pad - legend_h

    def _series_color(idx: int, s: dict[str, Any]) -> str:
        c = resolve_color(s.get("color"), theme)
        return c or palette[idx % len(palette)]

    if chart_type in ("pie", "doughnut"):
        raw_vals = series[0].get("values") or []
        vals = [max(0.0, as_number(v) or 0.0) for v in raw_vals]
        present = [i for i, v in enumerate(raw_vals) if as_number(v) is not None]
        total = sum(vals[i] for i in present) or 1.0
        avail_w = w - 2 * pad
        avail_h = max(24.0, plot_bottom - top_y)
        r_out = min(avail_w * 0.36, avail_h * 0.45)
        r_in = r_out * 0.54 if chart_type == "doughnut" else 0.0
        cx = x + pad + avail_w * 0.36
        cy = top_y + avail_h / 2.0
        ang = 0.0
        for idx, val in enumerate(vals):
            sweep = (val / total) * 360.0
            col = palette[idx % len(palette)]
            page.arc_wedge(cx, cy, r_out, r_in, ang, ang + sweep, fill=col, stroke="#FFFFFF", stroke_width=1.0, opacity=op)
            if show_values and sweep > 18:
                mid = math.radians(ang + sweep / 2.0 - 90.0)
                lr = (r_out + r_in) / 2.0 if r_in > 0 else r_out * 0.65
                lx = cx + lr * math.cos(mid) - 14
                ly = cy + lr * math.sin(mid) - 5
                page.text_box(lx, ly, 28, 10, f"{val / total * 100:.0f}%", font_family=body_font, size_pt=7.5, bold=True, color="#FFFFFF", align="center", valign="middle", clip=False)
            ang += sweep

        # Side legend for pie/doughnut
        if show_legend:
            leg_x = cx + r_out + 14.0
            leg_w = max(40.0, x + w - pad - leg_x)
            ly = top_y + 4.0
            for idx, cname in enumerate(cats):
                if ly + 12.0 > y + h - pad:
                    break
                col = palette[idx % len(palette)]
                page.rect(leg_x, ly + 2.0, 7.0, 7.0, fill=col, opacity=op)
                pct = (vals[idx] / total * 100.0) if idx < len(vals) else 0.0
                page.text_box(
                    leg_x + 11.0,
                    ly,
                    leg_w - 11.0,
                    12.0,
                    f"{cname} ({pct:.0f}%)",
                    font_family=body_font,
                    size_pt=8.0,
                    color=txt_col,
                    valign="middle",
                    opacity=op,
                )
                ly += 13.0
        return

    # Cartesian charts: bar, column, line, area, waterfall, combo
    wf_steps: list[dict[str, Any]] = []
    if chart_type == "waterfall":
        raw0 = (series[0].get("values") or []) if series else []
        running = 0.0
        for ci, cname in enumerate(cats):
            v = as_number(raw0[ci]) if ci < len(raw0) else None
            if v is None:
                wf_steps.append({"start": running, "end": running, "val": running,
                                 "kind": "total", "gap": True})
                continue
            cname_l = str(cname or "").strip().lower()
            is_total = ci == 0 or (
                ci == len(cats) - 1
                and cname_l.startswith(("total", "net", "end", "ending", "final", "summary", "balance"))
            )
            if is_total:
                target = running if (ci > 0 and v == 0.0 and running != 0.0) else v
                wf_steps.append({"start": 0.0, "end": target, "val": target, "kind": "total"})
                running = target
            else:
                start = running
                end = running + v
                wf_steps.append({"start": start, "end": end, "val": v, "kind": "pos" if v >= 0 else "neg"})
                running = end
        all_vals = [pt for st in wf_steps for pt in (st["start"], st["end"])]
    else:
        all_vals = [f for s in series for f in finite_values(s.get("values") or [])]
    max_val = max(all_vals) if all_vals else 1.0
    min_val = min(0.0, min(all_vals) if all_vals else 0.0)
    if node.get("yMin") is not None:
        min_val = float(node.get("yMin") or 0)
    if node.get("yMax") is not None:
        max_val = float(node.get("yMax") or 0)
    span = (max_val - min_val) or 1.0
    if node.get("yMax") is None:
        max_val = min_val + span * 1.12  # headroom

    if chart_type == "bar":
        left_margin = min(90.0, w * 0.28)
        px0 = x + pad + left_margin
        px1 = x + w - pad - 8.0
        py0 = top_y + 4.0
        py1 = plot_bottom - 14.0
        pw = max(20.0, px1 - px0)
        ph = max(20.0, py1 - py0)

        # Vertical gridlines
        for t in range(5):
            frac = t / 4.0
            gx = px0 + pw * frac
            page.line(gx, py0, gx, py1, stroke=grid_col, stroke_width=0.5, opacity=op)
            gv = min_val + (max_val - min_val) * frac
            page.text_box(gx - 20, py1 + 2, 40, 11, _fmt_num(gv), font_family=body_font, size_pt=7.0, color=muted, align="center", clip=False)

        n_cat = len(cats)
        n_ser = len(series)
        group_h = ph / max(1, n_cat)
        bar_h = max(3.0, (group_h * 0.72) / max(1, n_ser))

        for ci, cname in enumerate(cats):
            gy = py0 + ci * group_h
            page.text_box(x + pad, gy, left_margin - 4.0, group_h, cname, font_family=body_font, size_pt=7.5, color=txt_col, align="right", valign="middle", opacity=op)
            for si, ser in enumerate(series):
                vals = ser.get("values") or []
                v = as_number(vals[ci]) if ci < len(vals) else None
                by = gy + group_h * 0.14 + si * bar_h
                if v is None:
                    # No bar: a missing measurement must not read as zero.
                    if show_values:
                        page.text_box(px0 + 2, by, 30, bar_h, GAP_LABEL, font_family=body_font, size_pt=6.8, color=muted, valign="middle", clip=False)
                    continue
                bw = max(1.0, ((v - min_val) / (max_val - min_val)) * pw)
                page.rect(px0, by, bw, max(2.0, bar_h - 1.0), fill=_series_color(si, ser), opacity=op)
                if show_values:
                    page.text_box(px0 + bw + 3, by, 30, bar_h, _fmt_num(v), font_family=body_font, size_pt=6.8, color=txt_col, valign="middle", clip=False)
    else:
        left_margin = 34.0
        px0 = x + pad + left_margin
        px1 = x + w - pad - 4.0
        py0 = top_y + 4.0
        py1 = plot_bottom - 16.0
        pw = max(20.0, px1 - px0)
        ph = max(20.0, py1 - py0)

        # Horizontal gridlines & Y ticks
        for t in range(5):
            frac = t / 4.0
            gy = py1 - ph * frac
            page.line(px0, gy, px1, gy, stroke=grid_col, stroke_width=0.5, opacity=op)
            gv = min_val + (max_val - min_val) * frac
            page.text_box(x + pad, gy - 5, left_margin - 4, 10, _fmt_num(gv), font_family=body_font, size_pt=7.0, color=muted, align="right", valign="middle", clip=False)

        n_cat = len(cats)
        n_ser = len(series)
        group_w = pw / max(1, n_cat)

        # X labels
        for ci, cname in enumerate(cats):
            lx = px0 + ci * group_w
            page.text_box(lx, py1 + 2, group_w, 13, cname, font_family=body_font, size_pt=7.5, color=txt_col, align="center", valign="top", opacity=op)

        if chart_type == "column":
            bar_w = max(3.0, (group_w * 0.72) / max(1, n_ser))
            for ci in range(n_cat):
                gx = px0 + ci * group_w + group_w * 0.14
                for si, ser in enumerate(series):
                    vals = ser.get("values") or []
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    bx = gx + si * bar_w
                    if v is None:
                        if show_values:
                            page.text_box(bx - 4, py1 - 10, bar_w + 8, 9, GAP_LABEL, font_family=body_font, size_pt=6.8, color=muted, align="center", clip=False)
                        continue
                    bh = max(1.0, ((v - min_val) / (max_val - min_val)) * ph)
                    by = py1 - bh
                    page.rect(bx, by, max(2.0, bar_w - 1.5), bh, fill=_series_color(si, ser), opacity=op)
                    if show_values:
                        page.text_box(bx - 4, by - 10, bar_w + 8, 9, _fmt_num(v), font_family=body_font, size_pt=6.8, color=txt_col, align="center", clip=False)
        elif chart_type == "waterfall":
            pos_col = resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"
            neg_col = resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"
            tot_col = _series_color(0, series[0]) if series else (resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93")
            bar_w = max(6.0, group_w * 0.56)
            def _y_for(val: float) -> float:
                return py1 - ((val - min_val) / (max_val - min_val)) * ph
            if min_val < 0:
                zy = _y_for(0.0)
                page.line(px0, zy, px1, zy, stroke=muted, stroke_width=0.6, opacity=op)
            for ci, st in enumerate(wf_steps):
                bx = px0 + ci * group_w + (group_w - bar_w) / 2.0
                if st.get("gap"):
                    if show_values:
                        page.text_box(bx - 6, py1 - 10, bar_w + 12, 9, GAP_LABEL, font_family=body_font, size_pt=6.8, color=muted, align="center", clip=False)
                    continue
                ya = _y_for(st["start"])
                yb = _y_for(st["end"])
                top_b = min(ya, yb)
                bh = max(1.5, abs(yb - ya))
                col = tot_col if st["kind"] == "total" else (pos_col if st["kind"] == "pos" else neg_col)
                page.rect(bx, top_b, bar_w, bh, fill=col, opacity=op)
                if ci < len(wf_steps) - 1:
                    next_bx = px0 + (ci + 1) * group_w + (group_w - bar_w) / 2.0
                    page.line(bx + bar_w, yb, next_bx, yb, stroke=muted, stroke_width=0.6, opacity=0.7 * op, dash=(2.5, 2.0))
                if show_values:
                    lbl = ("+" if st["kind"] == "pos" and st["val"] > 0 else "") + _fmt_num(st["val"])
                    ly_txt = (top_b - 10.0) if st["end"] >= st["start"] else (top_b + bh + 1.5)
                    page.text_box(bx - 6, ly_txt, bar_w + 12, 9, lbl, font_family=body_font, size_pt=6.8, color=txt_col, align="center", clip=False)
        elif chart_type == "combo":
            col_idxs: list[int] = []
            line_idxs: list[int] = []
            for si, ser in enumerate(series):
                st_type = str(ser.get("chartType") or "").lower()
                if st_type == "line":
                    line_idxs.append(si)
                elif st_type == "column":
                    col_idxs.append(si)
                elif len(series) == 1 or si < len(series) - 1:
                    col_idxs.append(si)
                else:
                    line_idxs.append(si)
            if len(series) == 1:
                line_idxs.append(0)
            bar_w = max(3.0, (group_w * 0.68) / max(1, len(col_idxs)))
            for bi, si in enumerate(col_idxs):
                ser = series[si]
                vals = ser.get("values") or []
                col = _series_color(si, ser)
                for ci in range(n_cat):
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    bx = px0 + ci * group_w + group_w * 0.16 + bi * bar_w
                    if v is None:
                        if show_values and si not in line_idxs:
                            page.text_box(bx - 4, py1 - 10, bar_w + 8, 9, GAP_LABEL, font_family=body_font, size_pt=6.8, color=muted, align="center", clip=False)
                        continue
                    bh = max(1.0, ((v - min_val) / (max_val - min_val)) * ph)
                    by = py1 - bh
                    page.rect(bx, by, max(2.0, bar_w - 1.5), bh, fill=col, opacity=op)
                    if show_values and si not in line_idxs:
                        page.text_box(bx - 4, by - 10, bar_w + 8, 9, _fmt_num(v), font_family=body_font, size_pt=6.8, color=txt_col, align="center", clip=False)
            for si in line_idxs:
                ser = series[si]
                vals = ser.get("values") or []
                col = (resolve_color("token:accent3", theme) or palette[1 % len(palette)]) if len(series) == 1 else _series_color(si, ser)
                for run in segments(vals):
                    if len(run) < 2:
                        continue
                    pts = [
                        (px0 + (ci + 0.5) * group_w, py1 - ((v - min_val) / (max_val - min_val)) * ph)
                        for ci, v in run
                    ]
                    page.polyline(pts, stroke=col, stroke_width=2.0, opacity=op)
                for ci in range(n_cat):
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    px = px0 + (ci + 0.5) * group_w
                    if v is None:
                        if show_values:
                            page.text_box(px - 16, py1 - 12, 32, 9, GAP_LABEL, font_family=body_font, size_pt=6.8, color=muted, align="center", clip=False)
                        continue
                    py = py1 - ((v - min_val) / (max_val - min_val)) * ph
                    page.ellipse(px - 2.5, py - 2.5, 5.0, 5.0, fill=col, stroke="#FFFFFF", stroke_width=0.6, opacity=op)
                    if show_values:
                        page.text_box(px - 16, py - 12, 32, 9, _fmt_num(v), font_family=body_font, size_pt=6.8, color=txt_col, align="center", clip=False)
        else:
            # line or area
            for si, ser in enumerate(series):
                vals = ser.get("values") or []
                col = _series_color(si, ser)
                for run in segments(vals):
                    if len(run) < 2:
                        continue
                    pts = [
                        (px0 + (ci + 0.5) * group_w, py1 - ((v - min_val) / (max_val - min_val)) * ph)
                        for ci, v in run
                    ]
                    if chart_type == "area":
                        poly = [(pts[0][0], py1)] + pts + [(pts[-1][0], py1)]
                        page.polygon(poly, fill=mix_hex(col, "#FFFFFF", 0.55), opacity=0.45 * op)
                    page.polyline(pts, stroke=col, stroke_width=1.8, opacity=op)
                for ci in range(n_cat):
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    px = px0 + (ci + 0.5) * group_w
                    if v is None:
                        if show_values:
                            page.text_box(px - 16, py1 - 12, 32, 9, GAP_LABEL, font_family=body_font, size_pt=6.8, color=muted, align="center", clip=False)
                        continue
                    py = py1 - ((v - min_val) / (max_val - min_val)) * ph
                    page.ellipse(px - 2.3, py - 2.3, 4.6, 4.6, fill=col, stroke="#FFFFFF", stroke_width=0.6, opacity=op)
                    if show_values:
                        page.text_box(px - 16, py - 12, 32, 9, _fmt_num(v), font_family=body_font, size_pt=6.8, color=txt_col, align="center", clip=False)

    # Bottom legend
    if show_legend:
        ly = y + h - pad - 11.0
        lx = x + pad
        pdf_f = resolve_pdf_font(body_font)
        if chart_type == "waterfall":
            wf_leg = [
                ("Total", _series_color(0, series[0]) if series else (resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93")),
                ("Increase", resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"),
                ("Decrease", resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"),
            ]
            for sname, col in wf_leg:
                sw_txt = measure_text(sname, pdf_f, 7.8) + 18.0
                if lx + sw_txt > x + w - pad:
                    break
                page.rect(lx, ly + 2.0, 7.0, 7.0, fill=col, opacity=op)
                page.text_box(lx + 10.0, ly, sw_txt - 10.0, 11.0, sname, font_family=body_font, size_pt=7.8, color=txt_col, valign="middle", opacity=op, clip=False)
                lx += sw_txt + 6.0
        else:
            for si, ser in enumerate(series):
                sname = str(ser.get("name") or f"Series {si + 1}")
                col = _series_color(si, ser)
                sw_txt = measure_text(sname, pdf_f, 7.8) + 18.0
                if lx + sw_txt > x + w - pad:
                    break
                page.rect(lx, ly + 2.0, 7.0, 7.0, fill=col, opacity=op)
                page.text_box(lx + 10.0, ly, sw_txt - 10.0, 11.0, sname, font_family=body_font, size_pt=7.8, color=txt_col, valign="middle", opacity=op, clip=False)
                lx += sw_txt + 6.0


def _draw_node(
    page: PDFPage,
    node: dict[str, Any],
    theme: dict[str, Any],
    base_dir: Path | None,
) -> None:
    ntype = node.get("type")
    x, y, w, h = px_to_pt(node["x"]), px_to_pt(node["y"]), px_to_pt(node["w"]), px_to_pt(node["h"])
    op = float(node.get("opacity", 1.0))
    rot = float(node.get("rotation", 0.0))

    if ntype == "kpi":
        _draw_kpi(page, node, theme)
        return
    if ntype == "table":
        _draw_table(page, node, theme)
        return
    if ntype == "chart":
        _draw_chart(page, node, theme)
        return
    if ntype == "line":
        stroke = resolve_color(node.get("stroke"), theme, fallback="#1E272E") or "#1E272E"
        sw = px_to_pt(float(node.get("strokeWidth", 2.0)))
        flip_y = bool(node.get("flipY", False))
        x1, y1 = x, (y + h if flip_y else y)
        x2, y2 = x + w, (y if flip_y else y + h)
        page.line(
            x1,
            y1,
            x2,
            y2,
            stroke=stroke,
            stroke_width=sw,
            arrow_start=bool(node.get("arrowStart", False)),
            arrow_end=bool(node.get("arrowEnd", False)),
            opacity=op,
        )
        return
    if ntype in ("image", "icon"):
        raw, _ = load_image_bytes(node.get("src"), base_dir=base_dir)
        if raw:
            page.draw_image(x, y, w, h, raw, fit=str(node.get("fit") or "contain"), opacity=op, rotation=rot)
        else:
            page.rect(x, y, w, h, fill="#F1F2F6", stroke="#D2DAE2", stroke_width=0.75, opacity=op)
            page.text_box(x, y, w, h, str(node.get("name") or ("Icon" if ntype == "icon" else "Image")), size_pt=9.0, color="#57606F", align="center", valign="middle")
        return

    # rect, ellipse, text
    fill = resolve_color(node.get("fill"), theme)
    stroke = resolve_color(node.get("stroke"), theme)
    sw = px_to_pt(float(node.get("strokeWidth", 0 if ntype == "text" else 1)))
    rad = px_to_pt(float(node.get("radius", 0)))

    if ntype == "ellipse":
        if node.get("shadow"):
            page.ellipse(x + 2, y + 2, w, h, fill="#000000", opacity=0.08 * op, rotation=rot)
        page.ellipse(x, y, w, h, fill=fill, stroke=stroke, stroke_width=sw, opacity=op, rotation=rot)
    elif fill or (stroke and sw > 0):
        if node.get("shadow"):
            page.rect(x + 2, y + 2, w, h, fill="#000000", radius=rad, opacity=0.08 * op, rotation=rot)
        page.rect(x, y, w, h, fill=fill, stroke=stroke, stroke_width=sw, radius=rad, opacity=op, rotation=rot)

    text = str(node.get("text") or "")
    if text:
        ts = resolve_text_style(node, theme)
        pad = 6.0 if ntype in ("rect", "ellipse") else 2.0
        page.text_box(
            x,
            y,
            w,
            h,
            text,
            font_family=ts["fontFamily"],
            size_pt=ts["fontSizePt"],
            bold=ts["bold"],
            italic=ts["italic"],
            underline=ts.get("underline", False),
            color=ts["color"],
            align=ts["align"],
            valign=ts["valign"],
            line_height=ts["lineHeight"],
            opacity=op,
            rotation=rot,
            padding=pad,
        )


def render_pdf(
    blueprint: dict[str, Any],
    out_path: str | Path,
    *,
    base_dir: Path | None = None,
    log: list[str] | None = None,
) -> Path:
    """Render all PDF-exportable frames to a multi-page native vector PDF."""
    meta = blueprint.get("meta") or {}
    theme = blueprint.get("theme") or {}
    frames = iter_exportable_frames(blueprint, "pdf")
    writer = PDFWriter(title=str(meta.get("name") or ""), author=str(meta.get("author") or ""))

    logo_cfg = theme.get("logo")
    logo_bytes, _ = load_image_bytes(logo_cfg.get("src") if isinstance(logo_cfg, dict) else None, base_dir=base_dir)

    if not frames:
        # Ensure valid 1-page PDF even for empty blueprints
        page = writer.add_page(px_to_pt(816), px_to_pt(1056))
        page.text_box(48, 48, 500, 40, str(meta.get("name") or "Empty Blueprint"), size_pt=18, bold=True)
    else:
        for _, frame in frames:
            fw, fh = float(frame["w"]), float(frame["h"])
            page = writer.add_page(px_to_pt(fw), px_to_pt(fh))
            bg = resolve_color(frame.get("fill"), theme, fallback="#FFFFFF")
            if bg:
                page.rect(0, 0, px_to_pt(fw), px_to_pt(fh), fill=bg)
            if frame.get("clip", True):
                page.save_state()
                page.clip_rect(0, 0, px_to_pt(fw), px_to_pt(fh))

            for node in flatten_nodes(frame.get("children") or []):
                _draw_node(page, node, theme, base_dir=base_dir)

            if logo_bytes:
                lr = logo_rect(fw, fh, logo_cfg)
                if lr:
                    lx, ly, lw, lh = lr
                    page.draw_image(px_to_pt(lx), px_to_pt(ly), px_to_pt(lw), px_to_pt(lh), logo_bytes, fit="contain")

            if frame.get("clip", True):
                page.restore_state()

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(writer.to_bytes())
    if log is not None:
        log.append(f"[pdf] wrote {target.name} ({len(writer.pages)} page(s))")
    return target

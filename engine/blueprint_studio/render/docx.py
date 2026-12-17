"""Word (DOCX) flow-layout renderer using ``python-docx`` and optional ``matplotlib``."""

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
from . import load_image_bytes
from .gaps import GAP_LABEL, as_number, fmt_delta


#: Sentinel for a missing value that matplotlib will render as a gap.
_NAN = float("nan")


def _patch_dotx_to_docx(template_path: Path) -> io.BytesIO:
    raw = template_path.read_bytes()
    if template_path.suffix.lower() != ".dotx":
        return io.BytesIO(raw)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                text = data.decode("utf-8", errors="replace")
                text = text.replace(
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
                )
                data = text.encode("utf-8")
            zout.writestr(item, data)
    out.seek(0)
    return out


def _rgb(hex_color: str):
    from docx.shared import RGBColor

    r, g, b = hex_to_rgb(hex_color)
    return RGBColor(r, g, b)


def _set_cell_shading(cell: Any, hex_color: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color.lstrip("#").upper())
    tcPr.append(shd)


def _set_cell_margins(cell: Any, top: int = 80, bottom: int = 80, left: int = 120, right: int = 120) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_table_borders(table: Any, border_hex: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    col = border_hex.lstrip("#").upper()
    for name in ("top", "left", "bottom", "right", "insideH", "insideV"):
        b = OxmlElement(f"w:{name}")
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), "4")
        b.set(qn("w:space"), "0")
        b.set(qn("w:color"), col)
        borders.append(b)
    tblPr.append(borders)


def _render_chart_png(node: dict[str, Any], theme: dict[str, Any], width_in: float = 6.2) -> bytes | None:
    """Render a chart node to PNG bytes via matplotlib (returns None if unavailable)."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None

    data = node.get("data") or {}
    cats = [str(c) for c in (data.get("categories") or [])]
    series = [s for s in (data.get("series") or []) if isinstance(s, dict)]
    if not cats or not series:
        return None

    palette = resolve_chart_palette(theme)
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"
    muted = resolve_color("token:textMuted", theme, fallback="#57606F") or "#57606F"
    border = resolve_color("token:border", theme, fallback="#D2DAE2") or "#D2DAE2"
    bg = resolve_color(node.get("fill"), theme, fallback="#FFFFFF") or "#FFFFFF"
    chart_type = str(node.get("chartType") or "column").lower()

    ratio = max(0.35, min(0.85, float(node.get("h", 300)) / max(1.0, float(node.get("w", 500)))))
    fig, ax = plt.subplots(figsize=(width_in, max(2.6, width_in * ratio)), dpi=180)
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(bg)

    def _scol(i: int, s: dict[str, Any]) -> str:
        return resolve_color(s.get("color"), theme) or palette[i % len(palette)]

    xs = list(range(len(cats)))
    if chart_type in ("pie", "doughnut"):
        # matplotlib needs finite floats, so gaps must be excluded from the
        # pie rather than passed as 0.0 (which would add a real 0% wedge).
        raw0 = series[0].get("values") or []
        keep = [(i, as_number(v)) for i, v in enumerate(raw0) if as_number(v) is not None]
        vals = [max(0.0, v) for _, v in keep]
        pie_cats = [cats[i] if i < len(cats) else str(i) for i, _ in keep]
        colors = [palette[i % len(palette)] for i, _ in keep]
        wedgeprops = {"width": 0.45, "edgecolor": "white"} if chart_type == "doughnut" else {"edgecolor": "white"}
        if vals:
            ax.pie(vals, labels=pie_cats, colors=colors, autopct="%1.0f%%", startangle=90, counterclock=False, wedgeprops=wedgeprops, textprops={"color": txt_col, "fontsize": 8.5})
        else:
            ax.text(0.5, 0.5, "\u2014", ha="center", va="center", color=muted, transform=ax.transAxes)
    elif chart_type == "bar":
        n_s = len(series)
        bh = 0.72 / max(1, n_s)
        for si, ser in enumerate(series):
            # math.nan makes matplotlib omit the bar / break the line at a gap.
            vals = [(_NAN if (f := as_number(v)) is None else f) for v in (ser.get("values") or [])][: len(cats)]
            ys = [i + (si - (n_s - 1) / 2.0) * bh for i in xs]
            ax.barh(ys, vals, height=bh * 0.92, label=str(ser.get("name") or f"Series {si + 1}"), color=_scol(si, ser))
        ax.set_yticks(xs)
        ax.set_yticklabels(cats, color=txt_col, fontsize=8.5)
        ax.invert_yaxis()
        ax.grid(axis="x", color=border, linestyle="--", linewidth=0.6)
        ax.set_axisbelow(True)
    elif chart_type == "column":
        n_s = len(series)
        bw = 0.72 / max(1, n_s)
        for si, ser in enumerate(series):
            # math.nan makes matplotlib omit the bar / break the line at a gap.
            vals = [(_NAN if (f := as_number(v)) is None else f) for v in (ser.get("values") or [])][: len(cats)]
            pos = [i + (si - (n_s - 1) / 2.0) * bw for i in xs]
            ax.bar(pos, vals, width=bw * 0.92, label=str(ser.get("name") or f"Series {si + 1}"), color=_scol(si, ser))
        ax.set_xticks(xs)
        ax.set_xticklabels(cats, color=txt_col, fontsize=8.5)
        ax.grid(axis="y", color=border, linestyle="--", linewidth=0.6)
        ax.set_axisbelow(True)
    elif chart_type == "waterfall":
        raw0 = (series[0].get("values") or []) if series else []
        pos_col = resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"
        neg_col = resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"
        tot_col = _scol(0, series[0]) if series else (resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93")
        running = 0.0
        ends: list[float] = []
        for ci, cname in enumerate(cats):
            v = as_number(raw0[ci]) if ci < len(raw0) else None
            if v is None:
                # Missing step: carry the running total, draw nothing.
                ends.append(running)
                continue
            cname_l = str(cname or "").strip().lower()
            is_total = ci == 0 or (
                ci == len(cats) - 1
                and cname_l.startswith(("total", "net", "end", "ending", "final", "summary", "balance"))
            )
            if is_total:
                target = running if (ci > 0 and v == 0.0 and running != 0.0) else v
                bottom, height, col = min(0.0, target), abs(target), tot_col
                running = target
            else:
                start = running
                end = running + v
                bottom, height = min(start, end), abs(v)
                col = pos_col if v >= 0 else neg_col
                running = end
            ends.append(running)
            ax.bar([ci], [max(0.01, height)], bottom=[bottom], width=0.56, color=col)
            if ci > 0:
                ax.plot([ci - 1 + 0.28, ci - 0.28], [ends[ci - 1], ends[ci - 1]], color=muted, linestyle="--", linewidth=0.8)
        ax.axhline(0, color=border, linewidth=0.8)
        ax.set_xticks(xs)
        ax.set_xticklabels(cats, color=txt_col, fontsize=8.5)
        ax.grid(axis="y", color=border, linestyle="--", linewidth=0.6)
        ax.set_axisbelow(True)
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
        bw = 0.68 / max(1, len(col_idxs))
        for bi, si in enumerate(col_idxs):
            ser = series[si]
            # math.nan makes matplotlib omit the bar / break the line at a gap.
            vals = [(_NAN if (f := as_number(v)) is None else f) for v in (ser.get("values") or [])][: len(cats)]
            pos = [i + (bi - (len(col_idxs) - 1) / 2.0) * bw for i in xs]
            ax.bar(pos, vals, width=bw * 0.9, label=str(ser.get("name") or f"Series {si + 1}"), color=_scol(si, ser))
        for si in line_idxs:
            ser = series[si]
            # math.nan makes matplotlib omit the bar / break the line at a gap.
            vals = [(_NAN if (f := as_number(v)) is None else f) for v in (ser.get("values") or [])][: len(cats)]
            col = (resolve_color("token:accent3", theme) or palette[1 % len(palette)]) if len(series) == 1 else _scol(si, ser)
            lbl = None if (len(series) == 1 and si == 0) else str(ser.get("name") or f"Series {si + 1}")
            ax.plot(xs, vals, marker="o", linewidth=2.2, label=lbl, color=col)
        ax.set_xticks(xs)
        ax.set_xticklabels(cats, color=txt_col, fontsize=8.5)
        ax.grid(axis="y", color=border, linestyle="--", linewidth=0.6)
        ax.set_axisbelow(True)
    else:
        for si, ser in enumerate(series):
            # math.nan makes matplotlib omit the bar / break the line at a gap.
            vals = [(_NAN if (f := as_number(v)) is None else f) for v in (ser.get("values") or [])][: len(cats)]
            col = _scol(si, ser)
            ax.plot(xs, vals, marker="o", linewidth=2.0, label=str(ser.get("name") or f"Series {si + 1}"), color=col)
            if chart_type == "area":
                ax.fill_between(xs, vals, color=col, alpha=0.2)
        ax.set_xticks(xs)
        ax.set_xticklabels(cats, color=txt_col, fontsize=8.5)
        ax.grid(axis="y", color=border, linestyle="--", linewidth=0.6)
        ax.set_axisbelow(True)

    if chart_type not in ("pie", "doughnut"):
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        for spine in ("left", "bottom"):
            ax.spines[spine].set_color(border)
        ax.tick_params(colors=muted, labelsize=8)
        if node.get("showLegend", True) and chart_type != "waterfall" and len(series) >= 1:
            ax.legend(frameon=False, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=min(4, len(series)))

    title = str(node.get("text") or "")
    if title:
        ax.set_title(title, color=txt_col, fontsize=11, fontweight="bold", loc="left", pad=10)

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=180, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def _configure_styles(doc: Any, theme: dict[str, Any]) -> None:
    from docx.shared import Pt

    ts = theme.get("typeScale") or {}
    mapping = [
        ("Normal", "body"),
        ("Title", "title"),
        ("Heading 1", "h1"),
        ("Heading 2", "h2"),
        ("Heading 3", "h3"),
    ]
    for style_name, key in mapping:
        if style_name not in doc.styles:
            continue
        spec = ts.get(key) or {}
        st = doc.styles[style_name]
        st.font.name = resolve_font(f"token:{spec.get('font', 'body')}", theme)
        if spec.get("size"):
            st.font.size = Pt(float(spec["size"]))
        if spec.get("weight") is not None:
            st.font.bold = int(spec["weight"]) >= 600
        col = resolve_color(spec.get("color"), theme)
        if col:
            st.font.color.rgb = _rgb(col)


def _add_kpi_row(doc: Any, kpis: list[dict[str, Any]], theme: dict[str, Any]) -> None:
    from docx.shared import Pt

    tbl = doc.add_table(rows=1, cols=len(kpis))
    border_col = resolve_color("token:border", theme, fallback="#D2DAE2") or "#D2DAE2"
    _set_table_borders(tbl, border_col)
    surf = resolve_color("token:surface", theme, fallback="#F5F7FA") or "#F5F7FA"
    muted = resolve_color("token:textMuted", theme, fallback="#57606F") or "#57606F"
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"
    head_font = resolve_font("token:heading", theme)
    body_font = resolve_font("token:body", theme)

    for idx, kpi in enumerate(kpis):
        cell = tbl.cell(0, idx)
        fill = resolve_color(kpi.get("fill"), theme) or surf
        _set_cell_shading(cell, fill)
        _set_cell_margins(cell, top=120, bottom=120, left=140, right=140)
        p0 = cell.paragraphs[0]
        p0.paragraph_format.space_after = Pt(2)
        if kpi.get("sub"):
            r0 = p0.add_run(str(kpi["sub"]))
            r0.font.name = body_font
            r0.font.size = Pt(8.5)
            r0.font.bold = True
            r0.font.color.rgb = _rgb(muted)
            p_val = cell.add_paragraph()
        else:
            p_val = p0
        p_val.paragraph_format.space_after = Pt(2)
        rv = p_val.add_run(str(kpi.get("text") or ""))
        rv.font.name = head_font
        rv.font.size = Pt(18)
        rv.font.bold = True
        rv.font.color.rgb = _rgb(txt_col)

        delta_txt = fmt_delta(kpi.get("delta"))
        if delta_txt:
            trend = str(kpi.get("trend") or "flat").lower()
            d_col = (
                resolve_color("token:success", theme, fallback="#10AC84")
                if trend == "up"
                else resolve_color("token:danger", theme, fallback="#EE5253")
                if trend == "down"
                else muted
            ) or muted
            prefix = "▲ " if trend == "up" else ("▼ " if trend == "down" else "")
            disp = f"{prefix}{delta_txt}" if delta_txt != GAP_LABEL else delta_txt
            pd = cell.add_paragraph()
            pd.paragraph_format.space_after = Pt(0)
            rd = pd.add_run(disp)
            rd.font.name = body_font
            rd.font.size = Pt(8.5)
            rd.font.bold = True
            rd.font.color.rgb = _rgb(d_col)

    doc.add_paragraph().paragraph_format.space_after = Pt(4)


def _add_data_table(
    doc: Any,
    title: str,
    cols: list[str],
    rows: list[list[Any]],
    theme: dict[str, Any],
    *,
    header_fill: str | None = None,
    header_color: str | None = None,
    zebra: bool = True,
    font_pt: float = 9.5,
) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    body_font = resolve_font("token:body", theme)
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"
    hdr_fill = resolve_color(header_fill or (theme.get("tables") or {}).get("headerFill"), theme, fallback="#1F3A93") or "#1F3A93"
    hdr_col = resolve_color(header_color or (theme.get("tables") or {}).get("headerText"), theme, fallback="#FFFFFF") or "#FFFFFF"
    z_fill = resolve_color((theme.get("tables") or {}).get("zebraFill"), theme, fallback="#F1F2F6") or "#F1F2F6"
    b_col = resolve_color((theme.get("tables") or {}).get("border"), theme, fallback="#D2DAE2") or "#D2DAE2"

    if title:
        p = doc.add_paragraph(style="Heading 3")
        p.text = title
        p.paragraph_format.space_after = Pt(4)

    if not cols:
        return

    tbl = doc.add_table(rows=1 + len(rows), cols=len(cols))
    _set_table_borders(tbl, b_col)

    for ci, cname in enumerate(cols):
        cell = tbl.cell(0, ci)
        _set_cell_shading(cell, hdr_fill)
        _set_cell_margins(cell, top=80, bottom=80, left=100, right=100)
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(str(cname))
        r.font.name = body_font
        r.font.size = Pt(font_pt)
        r.font.bold = True
        r.font.color.rgb = _rgb(hdr_col)

    for ri, row in enumerate(rows):
        for ci in range(len(cols)):
            val = row[ci] if ci < len(row) else ""
            cell = tbl.cell(ri + 1, ci)
            if zebra and ri % 2 == 1:
                _set_cell_shading(cell, z_fill)
            _set_cell_margins(cell, top=60, bottom=60, left=100, right=100)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            if isinstance(val, (int, float)):
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            r = p.add_run("" if val is None else str(val))
            r.font.name = body_font
            r.font.size = Pt(font_pt)
            r.font.color.rgb = _rgb(txt_col)

    doc.add_paragraph().paragraph_format.space_after = Pt(4)


def render_docx(
    blueprint: dict[str, Any],
    out_path: str | Path,
    *,
    base_dir: Path | None = None,
    log: list[str] | None = None,
) -> Path:
    """Render DOCX-exportable frames as a styled flow Word document."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt

    theme = blueprint.get("theme") or {}
    frames = iter_exportable_frames(blueprint, "docx")

    tpl_raw = (theme.get("templates") or {}).get("docx")
    tpl_path: Path | None = None
    if tpl_raw:
        cand = Path(tpl_raw)
        if not cand.is_absolute() and base_dir is not None:
            cand = base_dir / cand
        if cand.exists() and cand.is_file():
            tpl_path = cand

    if tpl_path is not None:
        doc = Document(_patch_dotx_to_docx(tpl_path))
        if log is not None:
            log.append(f"[docx] loaded base template {tpl_path.name}")
    else:
        doc = Document()

    _configure_styles(doc, theme)

    # Configure page size and margins from theme.page
    pg = theme.get("page") or {}
    margins = pg.get("margins") or {}
    sec = doc.sections[0]
    sec.page_width = Inches(px_to_in(float(pg.get("w", 816))))
    sec.page_height = Inches(px_to_in(float(pg.get("h", 1056))))
    sec.top_margin = Inches(px_to_in(float(margins.get("top", 96))))
    sec.bottom_margin = Inches(px_to_in(float(margins.get("bottom", 96))))
    sec.left_margin = Inches(px_to_in(float(margins.get("left", 96))))
    sec.right_margin = Inches(px_to_in(float(margins.get("right", 96))))

    content_w_in = max(3.0, px_to_in(float(pg.get("w", 816)) - float(margins.get("left", 96)) - float(margins.get("right", 96))))

    # Optional logo in header
    logo_cfg = theme.get("logo")
    logo_bytes, _ = load_image_bytes(logo_cfg.get("src") if isinstance(logo_cfg, dict) else None, base_dir=base_dir)
    if logo_bytes:
        hp = sec.header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hp.add_run().add_picture(io.BytesIO(logo_bytes), width=Inches(1.1))

    align_map = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
    }

    for f_idx, (_, frame) in enumerate(frames):
        if f_idx > 0:
            doc.add_page_break()

        nodes = flatten_nodes(frame.get("children") or [])
        # Sort top-to-bottom (row-bucketed), then left-to-right
        nodes.sort(key=lambda n: (round(float(n.get("y", 0)) / 18.0), float(n.get("x", 0))))

        i = 0
        while i < len(nodes):
            node = nodes[i]
            ntype = node.get("type")

            # Group horizontally adjacent KPI cards into a single KPI row table
            if ntype == "kpi":
                row_kpis = [node]
                base_y = float(node.get("y", 0))
                while i + 1 < len(nodes) and nodes[i + 1].get("type") == "kpi" and abs(float(nodes[i + 1].get("y", 0)) - base_y) <= 45.0:
                    i += 1
                    row_kpis.append(nodes[i])
                row_kpis.sort(key=lambda k: float(k.get("x", 0)))
                _add_kpi_row(doc, row_kpis, theme)
                i += 1
                continue

            if ntype == "table":
                _add_data_table(
                    doc,
                    str(node.get("text") or ""),
                    [str(c) for c in (node.get("columns") or [])],
                    node.get("rows") or [],
                    theme,
                    header_fill=node.get("headerFill"),
                    header_color=node.get("headerColor"),
                    zebra=bool(node.get("zebra", True)),
                    font_pt=max(8.0, min(12.0, px_to_pt(float(node.get("fontSize") or 13.33)))),
                )
            elif ntype == "chart":
                png = _render_chart_png(node, theme, width_in=min(content_w_in, 6.2))
                if png:
                    p_img = doc.add_paragraph()
                    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p_img.add_run().add_picture(io.BytesIO(png), width=Inches(min(content_w_in, 6.0)))
                else:
                    # Graceful fallback when matplotlib is not installed
                    cdata = node.get("data") or {}
                    cats = cdata.get("categories") or []
                    ser = cdata.get("series") or []
                    cols = ["Category"] + [str(s.get("name") or f"Series {k+1}") for k, s in enumerate(ser)]
                    rows = [
                        [cats[ci]] + [((s.get("values") or [])[ci] if ci < len(s.get("values") or []) else "") for s in ser]
                        for ci in range(len(cats))
                    ]
                    _add_data_table(doc, str(node.get("text") or "Chart Data"), cols, rows, theme)
            elif ntype in ("image", "icon"):
                raw, _ = load_image_bytes(node.get("src"), base_dir=base_dir)
                if raw:
                    p_img = doc.add_paragraph()
                    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p_img.add_run().add_picture(
                        io.BytesIO(raw),
                        width=Inches(min(content_w_in, max(1.0, px_to_in(float(node.get("w", 300)))))),
                    )
            elif ntype in ("text", "rect", "ellipse"):
                text = str(node.get("text") or "").strip()
                if text:
                    ts = resolve_text_style(node, theme)
                    tstyle = str(node.get("textStyle") or "").lower()
                    sz = float(ts["fontSizePt"])

                    # Callout box if rect with explicit non-transparent fill & body-ish text
                    fill_hex = resolve_color(node.get("fill"), theme)
                    bg_hex = resolve_color("token:background", theme, fallback="#FFFFFF")
                    if ntype == "rect" and fill_hex and fill_hex != bg_hex and tstyle not in ("title", "h1"):
                        box = doc.add_table(rows=1, cols=1)
                        _set_table_borders(box, resolve_color(node.get("stroke"), theme, fallback="#D2DAE2") or "#D2DAE2")
                        cell = box.cell(0, 0)
                        _set_cell_shading(cell, fill_hex)
                        _set_cell_margins(cell, top=110, bottom=110, left=160, right=160)
                        p = cell.paragraphs[0]
                        p.alignment = align_map.get(ts["align"], WD_ALIGN_PARAGRAPH.LEFT)
                        r = p.add_run(text)
                        r.font.name = ts["fontFamily"]
                        r.font.size = Pt(sz)
                        r.font.bold = bool(ts["bold"])
                        r.font.italic = bool(ts["italic"])
                        r.font.underline = bool(ts.get("underline", False))
                        r.font.color.rgb = _rgb(ts["color"])
                        doc.add_paragraph().paragraph_format.space_after = Pt(4)
                    else:
                        if tstyle == "title" or sz >= 28:
                            p = doc.add_paragraph(style="Title")
                        elif tstyle == "h1" or sz >= 20:
                            p = doc.add_paragraph(style="Heading 1")
                        elif tstyle == "h2" or (sz >= 15 and ts["bold"]):
                            p = doc.add_paragraph(style="Heading 2")
                        elif tstyle == "h3" or (sz >= 13 and ts["bold"]):
                            p = doc.add_paragraph(style="Heading 3")
                        else:
                            p = doc.add_paragraph(style="Normal")
                        p.alignment = align_map.get(ts["align"], WD_ALIGN_PARAGRAPH.LEFT)
                        r = p.add_run(text)
                        r.font.name = ts["fontFamily"]
                        r.font.size = Pt(sz)
                        r.font.bold = bool(ts["bold"])
                        r.font.italic = bool(ts["italic"])
                        r.font.underline = bool(ts.get("underline", False))
                        r.font.color.rgb = _rgb(ts["color"])
            i += 1

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(target))
    if log is not None:
        log.append(f"[docx] wrote {target.name} ({len(frames)} section(s))")
    return target

"""Excel (XLSX) workbook renderer using ``openpyxl``."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any

from ..model import (
    flatten_nodes,
    iter_exportable_frames,
    resolve_chart_palette,
    resolve_color,
    resolve_font,
)
from .gaps import as_number, fmt_delta, finite_values


def _patch_xltx_to_xlsx(template_path: Path) -> io.BytesIO:
    raw = template_path.read_bytes()
    if template_path.suffix.lower() != ".xltx":
        return io.BytesIO(raw)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                text = data.decode("utf-8", errors="replace")
                text = text.replace(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                )
                data = text.encode("utf-8")
            zout.writestr(item, data)
    out.seek(0)
    return out


def _safe_sheet_name(raw: str, used: set[str], fallback: str = "Sheet") -> str:
    cleaned = re.sub(r"[\[\]:*?/\\]", "_", (raw or "").strip())
    cleaned = cleaned[:31].strip() or fallback
    cand = cleaned
    idx = 2
    while cand.lower() in used:
        suffix = f"_{idx}"
        cand = cleaned[: 31 - len(suffix)] + suffix
        idx += 1
    used.add(cand.lower())
    return cand


def _argb(hex_color: str) -> str:
    return hex_color.lstrip("#").upper()


_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _is_formula_like(value: Any) -> bool:
    """Return True if ``value`` is a string that spreadsheets may evaluate as a formula."""
    if not isinstance(value, str) or not value:
        return False
    stripped = value.lstrip(" \t\r\n")
    return bool(stripped) and (value[0] in _FORMULA_PREFIXES or stripped[0] in _FORMULA_PREFIXES)


def _set_cell_value(cell: Any, value: Any) -> None:
    """Assign ``value`` to an openpyxl cell, forcing string type for formula-like strings."""
    cell.value = value
    if _is_formula_like(value):
        cell.data_type = "s"
        cell.quotePrefix = True


def _append_safe_row(ws: Any, values: list[Any]) -> None:
    """Append a row to ``ws``, forcing string type for any formula-like string cells."""
    ws.append(values)
    row_idx = ws.max_row
    for col_idx, val in enumerate(values, start=1):
        if _is_formula_like(val):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.data_type = "s"
            cell.quotePrefix = True


def _autofit_sheet(ws: Any, min_w: int = 10, max_w: int = 44) -> None:
    from openpyxl.utils import get_column_letter

    for col in ws.columns:
        max_len = 0
        col_idx = col[0].column
        for cell in col:
            val = "" if cell.value is None else str(cell.value)
            max_len = max(max_len, len(val))
        ws.column_dimensions[get_column_letter(col_idx)].width = max(min_w, min(max_w, max_len + 4))


def _style_table_range(
    ws: Any,
    header_row: int,
    n_rows: int,
    n_cols: int,
    theme: dict[str, Any],
    *,
    header_fill_override: str | None = None,
    header_text_override: str | None = None,
    zebra: bool = True,
) -> None:
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    body_font = resolve_font("token:body", theme)
    hdr_fill_hex = resolve_color(header_fill_override or (theme.get("tables") or {}).get("headerFill"), theme, fallback="#1F3A93") or "#1F3A93"
    hdr_text_hex = resolve_color(header_text_override or (theme.get("tables") or {}).get("headerText"), theme, fallback="#FFFFFF") or "#FFFFFF"
    zebra_hex = resolve_color((theme.get("tables") or {}).get("zebraFill"), theme, fallback="#F1F2F6") or "#F1F2F6"
    border_hex = resolve_color((theme.get("tables") or {}).get("border"), theme, fallback="#D2DAE2") or "#D2DAE2"
    txt_hex = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"

    thin = Side(style="thin", color=_argb(border_hex))
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr_fill = PatternFill("solid", fgColor=_argb(hdr_fill_hex))
    hdr_font = Font(name=body_font, size=10, bold=True, color=_argb(hdr_text_hex))
    z_fill = PatternFill("solid", fgColor=_argb(zebra_hex))
    body_f = Font(name=body_font, size=10, color=_argb(txt_hex))

    for ci in range(1, n_cols + 1):
        c = ws.cell(row=header_row, column=ci)
        c.fill = hdr_fill
        c.font = hdr_font
        c.border = border
        c.alignment = Alignment(vertical="center", horizontal="left")
    ws.row_dimensions[header_row].height = 24

    for ri in range(header_row + 1, header_row + 1 + n_rows):
        is_z = zebra and ((ri - header_row) % 2 == 0)
        for ci in range(1, n_cols + 1):
            c = ws.cell(row=ri, column=ci)
            c.font = body_f
            c.border = border
            if is_z:
                c.fill = z_fill
            if isinstance(c.value, (int, float)):
                c.alignment = Alignment(vertical="center", horizontal="right")
            else:
                c.alignment = Alignment(vertical="center", horizontal="left")

    ws.freeze_panes = f"A{header_row + 1}"
    last_col = get_column_letter(max(1, n_cols))
    ws.auto_filter.ref = f"A{header_row}:{last_col}{header_row + max(0, n_rows)}"


def _add_chart_sheet(wb: Any, node: dict[str, Any], theme: dict[str, Any], used_names: set[str]) -> None:
    from openpyxl.chart import AreaChart, BarChart, DoughnutChart, LineChart, PieChart, Reference
    from openpyxl.styles import Font

    data = node.get("data") or {}
    cats = [str(c) for c in (data.get("categories") or [])]
    series = [s for s in (data.get("series") or []) if isinstance(s, dict)]
    if not cats or not series:
        return

    title = str(node.get("text") or node.get("name") or "Chart")
    sname = _safe_sheet_name(title, used_names, fallback="Chart")
    ws = wb.create_sheet(title=sname)

    head_font = resolve_font("token:heading", theme)
    primary = resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93"
    _set_cell_value(ws["A1"], title)
    ws["A1"].font = Font(name=head_font, size=14, bold=True, color=_argb(primary))

    ctype = str(node.get("chartType") or "column").lower()
    palette = resolve_chart_palette(theme)

    if ctype == "waterfall":
        headers = ["Category", "Base", "Increase", "Decrease", "Total"]
        ws.append([])
        _append_safe_row(ws, headers)  # row 3
        raw0 = (series[0].get("values") or []) if series else []
        running = 0.0
        for ci, cname in enumerate(cats):
            v = as_number(raw0[ci]) if ci < len(raw0) else None
            if v is None:
                # Missing: carry the running total, leave the delta cells blank.
                _append_safe_row(ws, [cname, running, None, None, None])
                continue
            cname_l = str(cname or "").strip().lower()
            is_total = ci == 0 or (
                ci == len(cats) - 1
                and cname_l.startswith(("total", "net", "end", "ending", "final", "summary", "balance"))
            )
            if is_total:
                target = running if (ci > 0 and v == 0.0 and running != 0.0) else v
                _append_safe_row(ws, [cname, 0.0, 0.0, 0.0, target])
                running = target
            elif v >= 0:
                _append_safe_row(ws, [cname, running, v, 0.0, 0.0])
                running += v
            else:
                _append_safe_row(ws, [cname, running + v, 0.0, abs(v), 0.0])
                running += v
        _style_table_range(ws, header_row=3, n_rows=len(cats), n_cols=len(headers), theme=theme)
        _autofit_sheet(ws)
        chart = BarChart()
        chart.type = "col"
        chart.grouping = "stacked"
        chart.overlap = 100
        chart.title = title
        chart.style = 2
        chart.width = 18
        chart.height = 11
        max_row = 3 + len(cats)
        data_ref = Reference(ws, min_col=2, min_row=3, max_col=5, max_row=max_row)
        cats_ref = Reference(ws, min_col=1, min_row=4, max_row=max_row)
        chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats_ref)
        wf_colors = [None, resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84", resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253", primary]
        for si, s_obj in enumerate(chart.series):
            if si == 0:
                s_obj.graphicalProperties.noFill = True
                s_obj.graphicalProperties.line.noFill = True
            else:
                s_obj.graphicalProperties.solidFill = _argb(wf_colors[si])
    elif ctype == "combo":
        headers = ["Category"] + [str(s.get("name") or f"Series {i + 1}") for i, s in enumerate(series)]
        ws.append([])
        _append_safe_row(ws, headers)  # row 3
        for ci, cname in enumerate(cats):
            # A missing cell stays blank; 0.0 would read as a measured zero.
            row = [cname] + [
                (as_number((s.get("values") or [])[ci]) if ci < len(s.get("values") or []) else None)
                for s in series
            ]
            _append_safe_row(ws, row)
        _style_table_range(ws, header_row=3, n_rows=len(cats), n_cols=len(headers), theme=theme)
        _autofit_sheet(ws)
        max_row = 3 + len(cats)
        cats_ref = Reference(ws, min_col=1, min_row=4, max_row=max_row)
        col_end = max(2, len(series)) if len(series) >= 2 else 2
        chart = BarChart()
        chart.type = "col"
        chart.title = title
        chart.style = 2
        chart.width = 18
        chart.height = 11
        chart.add_data(Reference(ws, min_col=2, min_row=3, max_col=col_end, max_row=max_row), titles_from_data=True)
        chart.set_categories(cats_ref)
        for si, s_obj in enumerate(chart.series):
            raw_col = series[si].get("color") if si < len(series) else None
            s_obj.graphicalProperties.solidFill = _argb(resolve_color(raw_col, theme) or palette[si % len(palette)])
        if len(series) >= 2:
            line_chart = LineChart()
            line_chart.add_data(Reference(ws, min_col=1 + len(series), min_row=3, max_col=1 + len(series), max_row=max_row), titles_from_data=True)
            line_chart.set_categories(cats_ref)
            raw_col = series[-1].get("color")
            line_chart.series[0].graphicalProperties.line.solidFill = _argb(resolve_color(raw_col, theme) or palette[(len(series) - 1) % len(palette)])
            chart += line_chart
    else:
        headers = ["Category"] + [str(s.get("name") or f"Series {i + 1}") for i, s in enumerate(series)]
        ws.append([])
        _append_safe_row(ws, headers)  # row 3
        for ci, cname in enumerate(cats):
            # A missing cell stays blank; 0.0 would read as a measured zero.
            row = [cname] + [
                (as_number((s.get("values") or [])[ci]) if ci < len(s.get("values") or []) else None)
                for s in series
            ]
            _append_safe_row(ws, row)

        _style_table_range(ws, header_row=3, n_rows=len(cats), n_cols=len(headers), theme=theme)
        _autofit_sheet(ws)

        if ctype == "bar":
            chart = BarChart()
            chart.type = "bar"
        elif ctype == "line":
            chart = LineChart()
        elif ctype == "area":
            chart = AreaChart()
        elif ctype == "pie":
            chart = PieChart()
        elif ctype == "doughnut":
            chart = DoughnutChart()
        else:
            chart = BarChart()
            chart.type = "col"

        chart.title = title
        chart.style = 2
        chart.width = 18
        chart.height = 11

        max_row = 3 + len(cats)
        max_col = 2 if ctype in ("pie", "doughnut") else (1 + len(series))
        data_ref = Reference(ws, min_col=2, min_row=3, max_col=max_col, max_row=max_row)
        cats_ref = Reference(ws, min_col=1, min_row=4, max_row=max_row)
        chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats_ref)

        for si, s_obj in enumerate(chart.series):
            raw_col = series[si].get("color") if si < len(series) else None
            col_hex = _argb(resolve_color(raw_col, theme) or palette[si % len(palette)])
            if ctype == "line":
                s_obj.graphicalProperties.line.solidFill = col_hex
            elif ctype not in ("pie", "doughnut"):
                s_obj.graphicalProperties.solidFill = col_hex

    if not node.get("showLegend", True):
        chart.legend = None

    anchor_col = max(4, len(headers) + 2)
    from openpyxl.utils import get_column_letter

    ws.add_chart(chart, f"{get_column_letter(anchor_col)}3")


def render_xlsx(
    blueprint: dict[str, Any],
    out_path: str | Path,
    *,
    datasets: dict[str, Any] | None = None,
    base_dir: Path | None = None,
    log: list[str] | None = None,
) -> Path:
    """Render KPIs, tables, charts, and pipeline datasets to an openpyxl workbook."""
    import openpyxl
    from openpyxl.styles import Font

    meta = blueprint.get("meta") or {}
    theme = blueprint.get("theme") or {}
    frames = iter_exportable_frames(blueprint, "xlsx")

    tpl_raw = (theme.get("templates") or {}).get("xlsx")
    tpl_path: Path | None = None
    if tpl_raw:
        cand = Path(tpl_raw)
        if not cand.is_absolute() and base_dir is not None:
            cand = base_dir / cand
        if cand.exists() and cand.is_file():
            tpl_path = cand

    if tpl_path is not None:
        wb = openpyxl.load_workbook(_patch_xltx_to_xlsx(tpl_path))
        ws_summary = wb.active
        ws_summary.title = "Summary"
    else:
        wb = openpyxl.Workbook()
        ws_summary = wb.active
        ws_summary.title = "Summary"

    used_names: set[str] = {"summary"}
    head_font = resolve_font("token:heading", theme)
    body_font = resolve_font("token:body", theme)
    primary = resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93"
    muted = resolve_color("token:textMuted", theme, fallback="#57606F") or "#57606F"
    success = resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"
    danger = resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"

    # Collect KPIs, tables, and charts across all exported frames
    kpis: list[tuple[str, dict[str, Any]]] = []
    tables: list[tuple[str, dict[str, Any]]] = []
    charts: list[tuple[str, dict[str, Any]]] = []

    for _, frame in frames:
        fname = str(frame.get("name") or "Frame")
        for node in flatten_nodes(frame.get("children") or []):
            ntype = node.get("type")
            if ntype == "kpi":
                kpis.append((fname, node))
            elif ntype == "table":
                tables.append((fname, node))
            elif ntype == "chart":
                charts.append((fname, node))

    # Populate Summary sheet
    _set_cell_value(ws_summary["A1"], str(meta.get("name") or "Blueprint Summary"))
    ws_summary["A1"].font = Font(name=head_font, size=16, bold=True, color=_argb(primary))
    _set_cell_value(ws_summary["A2"], str(meta.get("description") or f"Version {meta.get('version', '1.0.0')}"))
    ws_summary["A2"].font = Font(name=body_font, size=10, italic=True, color=_argb(muted))

    ws_summary.append([])
    _append_safe_row(ws_summary, ["Metric", "Value", "Delta", "Trend", "Frame"])  # row 4
    for fname, kpi in kpis:
        _append_safe_row(
            ws_summary,
            [
                str(kpi.get("sub") or kpi.get("name") or "KPI"),
                str(kpi.get("text") or ""),
                fmt_delta(kpi.get("delta")),
                str(kpi.get("trend") or "flat"),
                fname,
            ],
        )

    _style_table_range(ws_summary, header_row=4, n_rows=len(kpis), n_cols=5, theme=theme)
    for idx, (_, kpi) in enumerate(kpis):
        trend = str(kpi.get("trend") or "flat").lower()
        c_delta = ws_summary.cell(row=5 + idx, column=3)
        if trend == "up":
            c_delta.font = Font(name=body_font, size=10, bold=True, color=_argb(success))
        elif trend == "down":
            c_delta.font = Font(name=body_font, size=10, bold=True, color=_argb(danger))
    _autofit_sheet(ws_summary)

    # One sheet per table node
    for _, tbl_node in tables:
        title = str(tbl_node.get("text") or tbl_node.get("name") or "Table")
        cols = [str(c) for c in (tbl_node.get("columns") or [])]
        rows = tbl_node.get("rows") or []
        if not cols:
            continue
        sname = _safe_sheet_name(title, used_names, fallback="Table")
        ws = wb.create_sheet(title=sname)
        _set_cell_value(ws["A1"], title)
        ws["A1"].font = Font(name=head_font, size=14, bold=True, color=_argb(primary))
        ws.append([])
        _append_safe_row(ws, cols)  # row 3
        for row in rows:
            _append_safe_row(ws, [row[ci] if ci < len(row) else "" for ci in range(len(cols))])
        _style_table_range(
            ws,
            header_row=3,
            n_rows=len(rows),
            n_cols=len(cols),
            theme=theme,
            header_fill_override=tbl_node.get("headerFill"),
            header_text_override=tbl_node.get("headerColor"),
            zebra=bool(tbl_node.get("zebra", True)),
        )
        _autofit_sheet(ws)

    # One sheet per chart node (data + native openpyxl chart)
    for _, ch_node in charts:
        _add_chart_sheet(wb, ch_node, theme, used_names)

    # One sheet per published dataset if pipeline ran
    if datasets:
        for ds_name, df in datasets.items():
            sname = _safe_sheet_name(f"Dataset_{ds_name}", used_names, fallback="Dataset")
            ws = wb.create_sheet(title=sname)
            _set_cell_value(ws["A1"], f"Dataset: {ds_name}")
            ws["A1"].font = Font(name=head_font, size=13, bold=True, color=_argb(primary))
            ws.append([])
            cols = [str(c) for c in list(df.columns)]
            _append_safe_row(ws, cols)  # row 3
            for row in df.itertuples(index=False, name=None):
                clean = []
                for v in row:
                    if hasattr(v, "item"):
                        try:
                            v = v.item()
                        except Exception:
                            pass
                    clean.append("" if v is None else v)
                _append_safe_row(ws, clean)
            _style_table_range(ws, header_row=3, n_rows=len(df), n_cols=len(cols), theme=theme)
            _autofit_sheet(ws)

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(target))
    if log is not None:
        log.append(f"[xlsx] wrote {target.name} ({len(wb.sheetnames)} sheet(s))")
    return target

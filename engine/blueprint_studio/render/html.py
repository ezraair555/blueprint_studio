"""Self-contained responsive HTML5 renderer with inline SVG charts and print CSS."""

from __future__ import annotations

import base64
import html as _html
import math
import re
from pathlib import Path
from typing import Any

from ..model import (
    flatten_nodes,
    iter_exportable_frames,
    resolve_chart_palette,
    resolve_color,
    resolve_font,
    resolve_text_style,
)
from . import load_image_bytes, logo_rect
from .gaps import GAP_LABEL, as_number, finite_values, fmt_delta, segments

_CSS_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_CSS_ESCAPE_CHARS = frozenset("\\'\"<>/;{}()")


def _esc(s: Any) -> str:
    return _html.escape("" if s is None else str(s), quote=True)


def _font_css_stack(value: Any, fallback: str = "sans-serif") -> str:
    """Return a CSS font stack, including local fallbacks for licensed fonts."""
    family = _css_str_escape(value)
    if str(value or "").strip().lower() == "century new gothic":
        return "'Century New Gothic', 'URW Gothic', 'Century Gothic', 'Segoe UI', sans-serif"
    return f"'{family}',{fallback}"


def _css_str_escape(value: Any) -> str:
    """Escape a string for safe interpolation inside a CSS string literal in <style>."""
    s = "" if value is None else str(value)
    out: list[str] = []
    for ch in s:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or ch in _CSS_ESCAPE_CHARS:
            out.append(f"\\{code:x} ")
        else:
            out.append(ch)
    return "".join(out)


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


def _img_data_uri(src: str | None, base_dir: Path | None) -> str | None:
    if not src:
        return None
    if src.strip().startswith("data:"):
        return src.strip()
    raw, mime = load_image_bytes(src, base_dir=base_dir)
    if not raw:
        return None
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime or 'image/png'};base64,{b64}"


def _svg_chart(node: dict[str, Any], theme: dict[str, Any]) -> str:
    w = max(120.0, float(node.get("w", 400)))
    h = max(100.0, float(node.get("h", 260)))
    data = node.get("data") or {}
    cats = [str(c) for c in (data.get("categories") or [])]
    series = [s for s in (data.get("series") or []) if isinstance(s, dict)]
    ctype = str(node.get("chartType") or "column").lower()
    palette = resolve_chart_palette(theme)
    txt_col = resolve_color("token:text", theme, fallback="#1E272E") or "#1E272E"
    muted = resolve_color("token:textMuted", theme, fallback="#57606F") or "#57606F"
    grid_col = resolve_color("token:border", theme, fallback="#D2DAE2") or "#D2DAE2"
    show_legend = bool(node.get("showLegend", True))
    show_values = bool(node.get("showValues", False))

    title = str(node.get("text") or "")
    top_y = 36.0 if title else 14.0
    legend_h = 26.0 if show_legend else 8.0
    pad = 16.0

    els: list[str] = []
    if title:
        els.append(
            f'<text x="{pad}" y="24" fill="{txt_col}" font-size="14" font-weight="700" font-family="var(--font-heading)">{_esc(title)}</text>'
        )

    if not cats or not series:
        els.append(
            f'<text x="{w / 2:.1f}" y="{h / 2:.1f}" text-anchor="middle" fill="{muted}" font-size="12">No chart data</text>'
        )
        return f'<svg viewBox="0 0 {w:.0f} {h:.0f}" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg">{"".join(els)}</svg>'

    def _scol(i: int, s: dict[str, Any]) -> str:
        return resolve_color(s.get("color"), theme) or palette[i % len(palette)]

    if ctype in ("pie", "doughnut"):
        # A gap contributes no slice and no share of the total.
        raw_vals = series[0].get("values") or []
        vals = [max(0.0, as_number(v) or 0.0) for v in raw_vals]
        present = [i for i, v in enumerate(raw_vals) if as_number(v) is not None]
        total = sum(vals[i] for i in present) or 1.0
        avail_w = w - 2 * pad
        avail_h = max(40.0, h - top_y - pad)
        r_out = min(avail_w * 0.34, avail_h * 0.44)
        r_in = r_out * 0.55 if ctype == "doughnut" else 0.0
        cx = pad + avail_w * 0.35
        cy = top_y + avail_h / 2.0
        ang = -math.pi / 2.0
        for idx, v in enumerate(vals):
            if idx not in present:
                continue
            sweep = (v / total) * 2.0 * math.pi
            a1 = ang
            a2 = ang + sweep
            large = 1 if sweep > math.pi else 0
            x1, y1 = cx + r_out * math.cos(a1), cy + r_out * math.sin(a1)
            x2, y2 = cx + r_out * math.cos(a2), cy + r_out * math.sin(a2)
            col = palette[idx % len(palette)]
            if sweep >= 2.0 * math.pi - 1e-4:
                els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r_out:.1f}" fill="{col}" />')
                if r_in > 0:
                    els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r_in:.1f}" fill="#FFFFFF" />')
            elif r_in > 0:
                ix1, iy1 = cx + r_in * math.cos(a2), cy + r_in * math.sin(a2)
                ix2, iy2 = cx + r_in * math.cos(a1), cy + r_in * math.sin(a1)
                d = f"M {x1:.1f} {y1:.1f} A {r_out:.1f} {r_out:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} L {ix1:.1f} {iy1:.1f} A {r_in:.1f} {r_in:.1f} 0 {large} 0 {ix2:.1f} {iy2:.1f} Z"
                els.append(f'<path d="{d}" fill="{col}" stroke="#FFFFFF" stroke-width="1.5" />')
            else:
                d = f"M {cx:.1f} {cy:.1f} L {x1:.1f} {y1:.1f} A {r_out:.1f} {r_out:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} Z"
                els.append(f'<path d="{d}" fill="{col}" stroke="#FFFFFF" stroke-width="1.5" />')
            ang = a2
        if show_legend:
            lx = cx + r_out + 22.0
            ly = top_y + 12.0
            for idx, cname in enumerate(cats):
                has_val = idx in present
                pct = (vals[idx] / total * 100.0) if has_val else 0.0
                col = palette[idx % len(palette)]
                els.append(f'<rect x="{lx:.1f}" y="{ly - 8:.1f}" width="10" height="10" rx="2" fill="{col}" />')
                pct_txt = f"{pct:.0f}%" if has_val else GAP_LABEL
                els.append(f'<text x="{lx + 15:.1f}" y="{ly + 1:.1f}" fill="{txt_col}" font-size="11">{_esc(cname)} ({pct_txt})</text>')
                ly += 19.0
        return f'<svg viewBox="0 0 {w:.0f} {h:.0f}" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg">{"".join(els)}</svg>'

    wf_steps: list[dict[str, Any]] = []
    if ctype == "waterfall":
        raw0 = (series[0].get("values") or []) if series else []
        running = 0.0
        for ci, cname in enumerate(cats):
            v = as_number(raw0[ci]) if ci < len(raw0) else None
            if v is None:
                # Missing: carry the running total forward and mark the step
                # as a gap instead of drawing a zero-height bar.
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
    max_v = max(all_vals) if all_vals else 1.0
    min_v = min(0.0, min(all_vals) if all_vals else 0.0)
    span = (max_v - min_v) or 1.0
    max_v = min_v + span * 1.12

    plot_bottom = h - pad - legend_h - 18.0
    if ctype == "bar":
        left_m = min(110.0, w * 0.28)
        px0, px1 = pad + left_m, w - pad - 12.0
        py0, py1 = top_y + 4.0, plot_bottom
        pw, ph = max(30.0, px1 - px0), max(30.0, py1 - py0)
        for t in range(5):
            fr = t / 4.0
            gx = px0 + pw * fr
            els.append(f'<line x1="{gx:.1f}" y1="{py0:.1f}" x2="{gx:.1f}" y2="{py1:.1f}" stroke="{grid_col}" stroke-width="1" />')
            els.append(f'<text x="{gx:.1f}" y="{py1 + 14:.1f}" text-anchor="middle" fill="{muted}" font-size="10">{_fmt_num(min_v + (max_v - min_v) * fr)}</text>')
        gh = ph / len(cats)
        bh = max(4.0, (gh * 0.72) / len(series))
        for ci, cname in enumerate(cats):
            gy = py0 + ci * gh
            els.append(f'<text x="{px0 - 8:.1f}" y="{gy + gh / 2 + 4:.1f}" text-anchor="end" fill="{txt_col}" font-size="10.5">{_esc(cname)}</text>')
            for si, ser in enumerate(series):
                vals = ser.get("values") or []
                v = as_number(vals[ci]) if ci < len(vals) else None
                by = gy + gh * 0.14 + si * bh
                if v is None:
                    # No bar: a missing measurement must not read as zero.
                    if show_values:
                        els.append(f'<text x="{px0 + 4:.1f}" y="{by + bh / 2 + 3:.1f}" fill="{muted}" font-size="9.5">{GAP_LABEL}</text>')
                    continue
                bw = max(2.0, ((v - min_v) / (max_v - min_v)) * pw)
                els.append(f'<rect x="{px0:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{max(2.0, bh - 2):.1f}" rx="2" fill="{_scol(si, ser)}" />')
                if show_values:
                    els.append(f'<text x="{px0 + bw + 4:.1f}" y="{by + bh / 2 + 3:.1f}" fill="{txt_col}" font-size="9.5">{_fmt_num(v)}</text>')
    else:
        left_m = 44.0
        px0, px1 = pad + left_m, w - pad - 6.0
        py0, py1 = top_y + 4.0, plot_bottom
        pw, ph = max(30.0, px1 - px0), max(30.0, py1 - py0)
        for t in range(5):
            fr = t / 4.0
            gy = py1 - ph * fr
            els.append(f'<line x1="{px0:.1f}" y1="{gy:.1f}" x2="{px1:.1f}" y2="{gy:.1f}" stroke="{grid_col}" stroke-width="1" />')
            els.append(f'<text x="{px0 - 6:.1f}" y="{gy + 3.5:.1f}" text-anchor="end" fill="{muted}" font-size="10">{_fmt_num(min_v + (max_v - min_v) * fr)}</text>')
        gw = pw / len(cats)
        for ci, cname in enumerate(cats):
            els.append(f'<text x="{px0 + (ci + 0.5) * gw:.1f}" y="{py1 + 15:.1f}" text-anchor="middle" fill="{txt_col}" font-size="10.5">{_esc(cname)}</text>')
        if ctype == "column":
            bw = max(4.0, (gw * 0.72) / len(series))
            for ci in range(len(cats)):
                gx = px0 + ci * gw + gw * 0.14
                for si, ser in enumerate(series):
                    vals = ser.get("values") or []
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    bx = gx + si * bw
                    if v is None:
                        if show_values:
                            els.append(f'<text x="{bx + bw / 2:.1f}" y="{py1 - 4:.1f}" text-anchor="middle" fill="{muted}" font-size="9.5">{GAP_LABEL}</text>')
                        continue
                    bh = max(2.0, ((v - min_v) / (max_v - min_v)) * ph)
                    by = py1 - bh
                    els.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{max(2.0, bw - 2):.1f}" height="{bh:.1f}" rx="2" fill="{_scol(si, ser)}" />')
                    if show_values:
                        els.append(f'<text x="{bx + bw / 2:.1f}" y="{by - 4:.1f}" text-anchor="middle" fill="{txt_col}" font-size="9.5">{_fmt_num(v)}</text>')
        elif ctype == "waterfall":
            pos_col = resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"
            neg_col = resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"
            tot_col = _scol(0, series[0]) if series else (resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93")
            bw = max(8.0, gw * 0.56)
            def _y_for(val: float) -> float:
                return py1 - ((val - min_v) / (max_v - min_v)) * ph
            if min_v < 0:
                zy = _y_for(0.0)
                els.append(f'<line x1="{px0:.1f}" y1="{zy:.1f}" x2="{px1:.1f}" y2="{zy:.1f}" stroke="{muted}" stroke-opacity="0.6" stroke-width="1" />')
            for ci, st in enumerate(wf_steps):
                ya = _y_for(st["start"])
                yb = _y_for(st["end"])
                top_b = min(ya, yb)
                bh = max(2.0, abs(yb - ya))
                bx = px0 + ci * gw + (gw - bw) / 2.0
                col = tot_col if st["kind"] == "total" else (pos_col if st["kind"] == "pos" else neg_col)
                els.append(f'<rect x="{bx:.1f}" y="{top_b:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2" fill="{col}" />')
                if ci < len(wf_steps) - 1:
                    next_bx = px0 + (ci + 1) * gw + (gw - bw) / 2.0
                    els.append(f'<line x1="{bx + bw:.1f}" y1="{yb:.1f}" x2="{next_bx:.1f}" y2="{yb:.1f}" stroke="{muted}" stroke-dasharray="3,2" stroke-opacity="0.7" stroke-width="1" />')
                if show_values:
                    lbl = ("+" if st["kind"] == "pos" and st["val"] > 0 else "") + _fmt_num(st["val"])
                    ly_txt = (top_b - 5.0) if st["end"] >= st["start"] else (top_b + bh + 11.0)
                    els.append(f'<text x="{bx + bw / 2:.1f}" y="{ly_txt:.1f}" text-anchor="middle" fill="{txt_col}" font-size="9.5">{_esc(lbl)}</text>')
        elif ctype == "combo":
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
            bw = max(4.0, (gw * 0.68) / max(1, len(col_idxs)))
            for bi, si in enumerate(col_idxs):
                ser = series[si]
                vals = ser.get("values") or []
                col = _scol(si, ser)
                for ci in range(len(cats)):
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    bx = px0 + ci * gw + gw * 0.16 + bi * bw
                    if v is None:
                        if show_values and si not in line_idxs:
                            els.append(f'<text x="{bx + bw / 2:.1f}" y="{py1 - 4:.1f}" text-anchor="middle" fill="{muted}" font-size="9.5">{GAP_LABEL}</text>')
                        continue
                    bh = max(2.0, ((v - min_v) / (max_v - min_v)) * ph)
                    by = py1 - bh
                    els.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{max(2.0, bw - 2):.1f}" height="{bh:.1f}" rx="2" fill="{col}" />')
                    if show_values and si not in line_idxs and ci < len(vals):
                        els.append(f'<text x="{bx + bw / 2:.1f}" y="{by - 4:.1f}" text-anchor="middle" fill="{txt_col}" font-size="9.5">{_fmt_num(v)}</text>')
            for si in line_idxs:
                ser = series[si]
                vals = ser.get("values") or []
                col = (resolve_color("token:accent3", theme) or palette[1 % len(palette)]) if len(series) == 1 else _scol(si, ser)
                for run in segments(vals):
                    if len(run) < 2:
                        continue
                    pts = [
                        (px0 + (ci + 0.5) * gw, py1 - ((v - min_v) / (max_v - min_v)) * ph)
                        for ci, v in run
                    ]
                    pt_str = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
                    els.append(f'<polyline points="{pt_str}" fill="none" stroke="{col}" stroke-width="2.5" stroke-linejoin="round" />')
                for ci in range(len(cats)):
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    px = px0 + (ci + 0.5) * gw
                    if v is None:
                        if show_values:
                            els.append(f'<text x="{px:.1f}" y="{py1 - 8:.1f}" text-anchor="middle" fill="{muted}" font-size="9.5">{GAP_LABEL}</text>')
                        continue
                    py = py1 - ((v - min_v) / (max_v - min_v)) * ph
                    els.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.8" fill="{col}" stroke="#FFFFFF" stroke-width="1.2" />')
                    if show_values:
                        els.append(f'<text x="{px:.1f}" y="{py - 8:.1f}" text-anchor="middle" fill="{txt_col}" font-size="9.5">{_fmt_num(v)}</text>')
        else:
            for si, ser in enumerate(series):
                vals = ser.get("values") or []
                col = _scol(si, ser)
                # One stroke per run of consecutive present points, so a gap
                # shows as a break instead of a line pulled through zero.
                for run in segments(vals):
                    if len(run) < 2:
                        continue
                    pts = [
                        (px0 + (ci + 0.5) * gw, py1 - ((v - min_v) / (max_v - min_v)) * ph)
                        for ci, v in run
                    ]
                    pt_str = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
                    if ctype == "area":
                        area_str = f"{pts[0][0]:.1f},{py1:.1f} {pt_str} {pts[-1][0]:.1f},{py1:.1f}"
                        els.append(f'<polygon points="{area_str}" fill="{col}" fill-opacity="0.18" />')
                    els.append(f'<polyline points="{pt_str}" fill="none" stroke="{col}" stroke-width="2.5" stroke-linejoin="round" />')
                for ci in range(len(cats)):
                    v = as_number(vals[ci]) if ci < len(vals) else None
                    px = px0 + (ci + 0.5) * gw
                    if v is None:
                        if show_values:
                            els.append(f'<text x="{px:.1f}" y="{py1 - 8:.1f}" text-anchor="middle" fill="{muted}" font-size="9.5">{GAP_LABEL}</text>')
                        continue
                    py = py1 - ((v - min_v) / (max_v - min_v)) * ph
                    els.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.8" fill="{col}" stroke="#FFFFFF" stroke-width="1.2" />')
                    if show_values:
                        els.append(f'<text x="{px:.1f}" y="{py - 8:.1f}" text-anchor="middle" fill="{txt_col}" font-size="9.5">{_fmt_num(v)}</text>')

    if show_legend:
        ly = h - pad - 4.0
        lx = pad
        if ctype == "waterfall":
            wf_leg = [
                ("Total", _scol(0, series[0]) if series else (resolve_color("token:primary", theme, fallback="#1F3A93") or "#1F3A93")),
                ("Increase", resolve_color("token:success", theme, fallback="#10AC84") or "#10AC84"),
                ("Decrease", resolve_color("token:danger", theme, fallback="#EE5253") or "#EE5253"),
            ]
            for sname, col in wf_leg:
                els.append(f'<rect x="{lx:.1f}" y="{ly - 9:.1f}" width="10" height="10" rx="2" fill="{col}" />')
                els.append(f'<text x="{lx + 14:.1f}" y="{ly:.1f}" fill="{txt_col}" font-size="10.5">{_esc(sname)}</text>')
                lx += max(68.0, len(sname) * 6.8 + 26.0)
        else:
            for si, ser in enumerate(series):
                sname = str(ser.get("name") or f"Series {si + 1}")
                col = _scol(si, ser)
                els.append(f'<rect x="{lx:.1f}" y="{ly - 9:.1f}" width="10" height="10" rx="2" fill="{col}" />')
                els.append(f'<text x="{lx + 14:.1f}" y="{ly:.1f}" fill="{txt_col}" font-size="10.5">{_esc(sname)}</text>')
                lx += max(68.0, len(sname) * 6.8 + 26.0)

    return f'<svg viewBox="0 0 {w:.0f} {h:.0f}" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg">{"".join(els)}</svg>'


def _render_node_html(node: dict[str, Any], theme: dict[str, Any], base_dir: Path | None) -> str:
    ntype = node.get("type")
    x, y, w, h = float(node["x"]), float(node["y"]), float(node["w"]), float(node["h"])
    op = float(node.get("opacity", 1.0))
    rot = float(node.get("rotation", 0.0))
    transform = f"transform:rotate({rot}deg);" if abs(rot) > 1e-3 else ""
    base_pos = f"position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;opacity:{op};{transform}"

    if ntype == "line":
        stroke = resolve_color(node.get("stroke"), theme, fallback="#1E272E") or "#1E272E"
        sw = max(1.0, float(node.get("strokeWidth", 2)))
        flip_y = bool(node.get("flipY", False))
        x1, y1 = 0.0, (h if flip_y else 0.0)
        x2, y2 = w, (0.0 if flip_y else h)
        mid = _esc(f"arr_{node.get('id', 'l')}")
        defs = (
            f'<defs><marker id="{mid}" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto-start-reverse">'
            f'<polygon points="0 0, 9 3.5, 0 7" fill="{stroke}"/></marker></defs>'
        )
        m_start = f' marker-start="url(#{mid})"' if node.get("arrowStart") else ""
        m_end = f' marker-end="url(#{mid})"' if node.get("arrowEnd") else ""
        svg = (
            f'<svg style="{base_pos}overflow:visible;" viewBox="0 0 {max(1.0, w):.1f} {max(1.0, h):.1f}" '
            f'xmlns="http://www.w3.org/2000/svg">{defs}'
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{sw}"{m_start}{m_end}/></svg>'
        )
        return svg

    if ntype == "kpi":
        fill = resolve_color(node.get("fill"), theme, fallback="#F5F7FA") or "#F5F7FA"
        stroke = resolve_color(node.get("stroke"), theme, fallback="#D2DAE2") or "#D2DAE2"
        rad = float(node.get("radius", 6))
        trend = str(node.get("trend") or "flat").lower()
        d_col = (
            resolve_color("token:success", theme, fallback="#10AC84")
            if trend == "up"
            else resolve_color("token:danger", theme, fallback="#EE5253")
            if trend == "down"
            else resolve_color("token:textMuted", theme, fallback="#57606F")
        )
        prefix = "▲ " if trend == "up" else ("▼ " if trend == "down" else "")
        _delta_txt = fmt_delta(node.get("delta"))
        _delta_disp = (prefix + _delta_txt) if (_delta_txt and _delta_txt != GAP_LABEL) else _delta_txt
        shadow_css = "box-shadow:0 4px 14px rgba(0,0,0,0.08);" if node.get("shadow") else ""
        return (
            f'<div class="bp-kpi" style="{base_pos}background:{fill};border:1px solid {stroke};border-top:4px solid var(--color-primary);'
            f'border-radius:{rad}px;{shadow_css}">'
            f'<div class="bp-kpi-sub">{_esc(node.get("sub", ""))}</div>'
            f'<div class="bp-kpi-val">{_esc(node.get("text", ""))}</div>'
                        f'<div class="bp-kpi-delta" style="color:{d_col};">{_esc(_delta_disp) if _delta_disp else ""}</div>'
            f"</div>"
        )

    if ntype == "table":
        cols = [str(c) for c in (node.get("columns") or [])]
        rows = node.get("rows") or []
        title = str(node.get("text") or "")
        hdr_fill = resolve_color(node.get("headerFill") or (theme.get("tables") or {}).get("headerFill"), theme, fallback="#1F3A93")
        hdr_col = resolve_color(node.get("headerColor") or (theme.get("tables") or {}).get("headerText"), theme, fallback="#FFFFFF")
        zebra_fill = resolve_color((theme.get("tables") or {}).get("zebraFill"), theme, fallback="#F1F2F6")
        border = resolve_color(node.get("stroke") or (theme.get("tables") or {}).get("border"), theme, fallback="#D2DAE2")
        fsize = float(node.get("fontSize") or 13.33)
        use_zebra = bool(node.get("zebra", True))
        ths = "".join(f'<th style="background:{hdr_fill};color:{hdr_col};border-color:{border};">{_esc(c)}</th>' for c in cols)
        trs = []
        for ri, row in enumerate(rows):
            bg_row = f"background:{zebra_fill};" if (use_zebra and ri % 2 == 1) else ""
            tds = []
            for ci in range(len(cols)):
                v = row[ci] if ci < len(row) else ""
                cls = ' class="num"' if isinstance(v, (int, float)) else ""
                tds.append(f'<td{cls} style="border-color:{border};">{_esc(v)}</td>')
            trs.append(f'<tr style="{bg_row}">{"".join(tds)}</tr>')
        t_html = f'<div class="bp-table-title">{_esc(title)}</div>' if title else ""
        return (
            f'<div class="bp-table-wrap" style="{base_pos}font-size:{fsize:.1f}px;">'
            f'{t_html}<table class="bp-table" style="border-color:{border};"><thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'
        )

    if ntype == "chart":
        fill = resolve_color(node.get("fill"), theme, fallback="#FFFFFF") or "#FFFFFF"
        stroke = resolve_color(node.get("stroke"), theme, fallback="#D2DAE2") or "#D2DAE2"
        rad = float(node.get("radius", 6))
        return (
            f'<div class="bp-chart" style="{base_pos}background:{fill};border:1px solid {stroke};border-radius:{rad}px;overflow:hidden;">'
            f"{_svg_chart(node, theme)}</div>"
        )

    if ntype in ("image", "icon"):
        uri = _img_data_uri(node.get("src"), base_dir=base_dir)
        fit = str(node.get("fit") or "contain")
        if uri:
            return f'<img src="{_esc(uri)}" alt="{_esc(node.get("name", ""))}" style="{base_pos}object-fit:{_esc(fit)};" />'
        return f'<div style="{base_pos}background:var(--color-surface);border:1px dashed var(--color-border);display:flex;align-items:center;justify-content:center;color:var(--color-textMuted);font-size:12px;">{_esc(node.get("name", "Icon" if ntype == "icon" else "Image"))}</div>'

    # rect, ellipse, text
    fill = resolve_color(node.get("fill"), theme)
    stroke = resolve_color(node.get("stroke"), theme)
    sw = float(node.get("strokeWidth", 0 if ntype == "text" else 1))
    rad = "50%" if ntype == "ellipse" else f"{float(node.get('radius', 0))}px"
    bg_css = f"background:{fill};" if fill else "background:transparent;"
    bd_css = f"border:{sw}px solid {stroke};" if (stroke and sw > 0) else ""
    sh_css = "box-shadow:0 4px 14px rgba(0,0,0,0.08);" if node.get("shadow") else ""
    ts = resolve_text_style(node, theme)
    text_align = ts["align"] if ts["align"] in ("left", "center", "right", "justify") else "left"
    align_items = {"top": "flex-start", "middle": "center", "bottom": "flex-end"}.get(ts["valign"], "flex-start")
    justify = {"left": "flex-start", "center": "center", "right": "flex-end"}.get(text_align, "flex-start")
    pad = "8px 12px" if ntype in ("rect", "ellipse") else "2px"
    text_html = _esc(node.get("text") or "").replace("\n", "<br/>")
    return (
        f'<div class="bp-node" style="{base_pos}{bg_css}{bd_css}border-radius:{rad};{sh_css}'
        f'padding:{pad};display:flex;align-items:{align_items};justify-content:{justify};text-align:{text_align};'
        f'font-family:{_font_css_stack(ts["fontFamily"])};font-size:{ts["fontSize"]:.1f}px;'
        f'font-weight:{ts["fontWeight"]};font-style:{"italic" if ts["italic"] else "normal"};'
        f'text-decoration:{("underline" if ts.get("underline", False) else "none")};'
        f'color:{ts["color"]};line-height:{ts["lineHeight"]};">{text_html}</div>'
    )


def render_html(
    blueprint: dict[str, Any],
    out_path: str | Path,
    *,
    base_dir: Path | None = None,
    log: list[str] | None = None,
) -> Path:
    """Render all HTML-exportable frames into a single self-contained responsive HTML file."""
    meta = blueprint.get("meta") or {}
    theme = blueprint.get("theme") or {}
    frames = iter_exportable_frames(blueprint, "html")

    colors = theme.get("colors") or {}
    css_vars = [
        f"--color-{k}: {resolve_color(v, theme) or '#000000'};"
        for k, v in colors.items()
        if isinstance(k, str) and _CSS_KEY_RE.match(k) and isinstance(v, str)
    ]
    css_vars.append(f"--font-heading: {_font_css_stack(resolve_font('token:heading', theme), 'system-ui, sans-serif')};")
    css_vars.append(f"--font-body: {_font_css_stack(resolve_font('token:body', theme), 'system-ui, sans-serif')};")
    css_vars.append(f"--font-mono: {_font_css_stack(resolve_font('token:mono', theme), 'monospace')};")

    logo_cfg = theme.get("logo")
    logo_uri = _img_data_uri(logo_cfg.get("src") if isinstance(logo_cfg, dict) else None, base_dir=base_dir)

    sections: list[str] = []
    for _, frame in frames:
        fw, fh = float(frame["w"]), float(frame["h"])
        bg = resolve_color(frame.get("fill"), theme, fallback="#FFFFFF") or "#FFFFFF"
        children_html = [
            _render_node_html(n, theme, base_dir=base_dir) for n in flatten_nodes(frame.get("children") or [])
        ]
        if logo_uri:
            lr = logo_rect(fw, fh, logo_cfg)
            if lr:
                lx, ly, lw, lh = lr
                children_html.append(
                    f'<img src="{_esc(logo_uri)}" alt="Logo" style="position:absolute;left:{lx}px;top:{ly}px;width:{lw}px;height:{lh}px;object-fit:contain;" />'
                )
        sections.append(
            f'<section class="bp-frame-shell" data-w="{fw:.0f}" data-h="{fh:.0f}" aria-label="{_esc(frame.get("name", "Frame"))}">'
            f'<div class="bp-frame" style="width:{fw:.0f}px;height:{fh:.0f}px;background:{bg};">'
            f'{"".join(children_html)}</div></section>'
        )

    csp = (
        "default-src 'none'; "
        "img-src data:; "
        "style-src 'unsafe-inline'; "
        "script-src 'unsafe-inline'; "
        "connect-src 'none'; "
        "form-action 'none'; "
        "object-src 'none'; "
        "base-uri 'none';"
    )

    doc_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta http-equiv="Content-Security-Policy" content="{csp}" />
<title>{_esc(meta.get("name", "Blueprint Studio Output"))}</title>
<style>
:root {{
  {" ".join(css_vars)}
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0; padding: 28px 16px; background: #E9EEF5;
  font-family: var(--font-body); color: var(--color-text);
  display: flex; flex-direction: column; align-items: center; gap: 28px;
}}
.bp-frame-shell {{
  width: 100%; max-width: 1280px; display: flex; justify-content: center;
  overflow: hidden;
}}
.bp-frame {{
  position: relative; overflow: hidden; flex-shrink: 0;
  transform-origin: top left;
  box-shadow: 0 10px 30px rgba(15, 23, 42, 0.14);
  border-radius: 4px;
}}
.bp-kpi {{
  padding: 14px 16px; display: flex; flex-direction: column; justify-content: space-between;
}}
.bp-kpi-sub {{
  font-size: 12px; font-weight: 600; color: var(--color-textMuted); text-transform: uppercase; letter-spacing: 0.03em;
}}
.bp-kpi-val {{
  font-family: var(--font-heading); font-size: 32px; font-weight: 700; color: var(--color-text); line-height: 1.1;
}}
.bp-kpi-delta {{ font-size: 12px; font-weight: 600; }}
.bp-table-wrap {{ overflow: hidden; display: flex; flex-direction: column; }}
.bp-table-title {{
  font-family: var(--font-heading); font-weight: 700; font-size: 15px; margin-bottom: 6px; color: var(--color-text);
}}
.bp-table {{ width: 100%; border-collapse: collapse; background: var(--color-background); }}
.bp-table th, .bp-table td {{
  padding: 6px 10px; border: 1px solid var(--color-border); text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}}
.bp-table td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
@media print {{
  body {{ background: #FFFFFF; padding: 0; gap: 0; }}
  .bp-frame-shell {{ max-width: none; page-break-after: always; break-after: page; }}
  .bp-frame {{ box-shadow: none; border-radius: 0; }}
}}
</style>
</head>
<body>
{"".join(sections)}
<script>
(function() {{
  function rescale() {{
    document.querySelectorAll('.bp-frame-shell').forEach(function(shell) {{
      var fw = parseFloat(shell.dataset.w) || 1280;
      var fh = parseFloat(shell.dataset.h) || 720;
      var frame = shell.firstElementChild;
      var avail = Math.min(window.innerWidth - 32, fw);
      var scale = Math.min(1, avail / fw);
      frame.style.transform = 'scale(' + scale + ')';
      frame.style.marginRight = (-(fw * (1 - scale))) + 'px';
      frame.style.marginBottom = (-(fh * (1 - scale))) + 'px';
      shell.style.height = Math.ceil(fh * scale) + 'px';
    }});
  }}
  window.addEventListener('resize', rescale);
  rescale();
}})();
</script>
</body>
</html>
"""

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(doc_html, encoding="utf-8")
    if log is not None:
        log.append(f"[html] wrote {target.name} ({len(frames)} frame(s))")
    return target

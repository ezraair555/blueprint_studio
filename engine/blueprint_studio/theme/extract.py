"""Zero-dependency corporate theme extractor from PPTX, DOCX, XLSX, PDF, and HTML/CSS.

Uses only the Python standard library (``zipfile``, ``xml.etree.ElementTree``,
``zlib``, ``re``, ``base64``) to extract colors, fonts, type scales, page/slide
geometry, table fills, and logo candidates, merging multiple sample files into a
single normalized Blueprint Studio Theme with provenance and a human-readable
extraction report.
"""

from __future__ import annotations

import base64
import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
from pathlib import Path
from typing import Any

from ..model import (
    default_theme,
    hex_to_rgb,
    mix_hex,
    normalize_hex,
    normalize_theme,
    relative_luminance,
    rgb_to_hex,
    slugify,
)

# XML namespaces used across OOXML files
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _is_neutral(hex_color: str) -> bool:
    r, g, b = hex_to_rgb(hex_color)
    spread = max(r, g, b) - min(r, g, b)
    lum = relative_luminance(hex_color)
    return spread < 18 or lum > 0.94 or lum < 0.06


def _extract_ooxml_theme_xml(xml_bytes: bytes) -> dict[str, Any]:
    """Parse DrawingML ``theme*.xml`` ``clrScheme`` and ``fontScheme``."""
    out: dict[str, Any] = {"officeColors": {}, "fonts": {}}
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return out

    clr_scheme = root.find(f".//{{{_NS_A}}}clrScheme")
    if clr_scheme is not None:
        keys = ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink")
        for key in keys:
            el = clr_scheme.find(f"{{{_NS_A}}}{key}")
            if el is None:
                continue
            srgb = el.find(f"{{{_NS_A}}}srgbClr")
            sysclr = el.find(f"{{{_NS_A}}}sysClr")
            val = None
            if srgb is not None and srgb.get("val"):
                val = normalize_hex("#" + srgb.get("val", ""))
            elif sysclr is not None and sysclr.get("lastClr"):
                val = normalize_hex("#" + sysclr.get("lastClr", ""))
            if val:
                out["officeColors"][key] = val

    font_scheme = root.find(f".//{{{_NS_A}}}fontScheme")
    if font_scheme is not None:
        maj = font_scheme.find(f"{{{_NS_A}}}majorFont/{{{_NS_A}}}latin")
        minf = font_scheme.find(f"{{{_NS_A}}}minorFont/{{{_NS_A}}}latin")
        if maj is not None and maj.get("typeface") and not maj.get("typeface", "").startswith("+"):
            out["fonts"]["heading"] = maj.get("typeface")
        if minf is not None and minf.get("typeface") and not minf.get("typeface", "").startswith("+"):
            out["fonts"]["body"] = minf.get("typeface")
    return out


def extract_from_pptx(data: bytes, filename: str) -> tuple[dict[str, Any], list[str]]:
    """Extract theme tokens from a ``.pptx`` or ``.potx`` archive."""
    res: dict[str, Any] = {
        "officeColors": {},
        "colorCounts": Counter(),
        "fonts": {},
        "typeScale": {},
        "slide": {},
        "logo": None,
    }
    report: list[str] = []

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()

        # 1. Theme XML
        theme_files = sorted(n for n in names if re.match(r"ppt/theme/theme\d*\.xml$", n))
        if theme_files:
            parsed = _extract_ooxml_theme_xml(zf.read(theme_files[0]))
            res["officeColors"].update(parsed["officeColors"])
            res["fonts"].update(parsed["fonts"])
            report.append(
                f"{filename}: extracted {len(parsed['officeColors'])} Office theme colors and fonts "
                f"({parsed['fonts'].get('heading', '—')} / {parsed['fonts'].get('body', '—')}) from {theme_files[0]}"
            )

        # 2. Slide dimensions from presentation.xml
        if "ppt/presentation.xml" in names:
            try:
                pres = ET.fromstring(zf.read("ppt/presentation.xml"))
                sld_sz = pres.find(f".//{{{_NS_P}}}sldSz")
                if sld_sz is not None and sld_sz.get("cx") and sld_sz.get("cy"):
                    w_px = int(round(int(sld_sz.get("cx", "0")) / 9525.0))
                    h_px = int(round(int(sld_sz.get("cy", "0")) / 9525.0))
                    if w_px > 0 and h_px > 0:
                        res["slide"]["w"] = w_px
                        res["slide"]["h"] = h_px
                        report.append(f"{filename}: slide size {w_px}x{h_px}px")
            except Exception:
                pass

        # 3. Slide master title/body sizes
        master_files = sorted(n for n in names if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n))
        for mf in master_files:
            try:
                mroot = ET.fromstring(zf.read(mf))
                for style_tag, scale_key in (("titleStyle", "title"), ("bodyStyle", "body")):
                    st_el = mroot.find(f".//{{{_NS_P}}}{style_tag}/{{{_NS_A}}}lvl1pPr/{{{_NS_A}}}defRPr")
                    if st_el is not None and st_el.get("sz"):
                        pt = round(int(st_el.get("sz", "0")) / 100.0, 1)
                        if 6 <= pt <= 72:
                            res["typeScale"].setdefault(scale_key, {})["size"] = pt
                            if st_el.get("b") == "1":
                                res["typeScale"][scale_key]["weight"] = 700
            except Exception:
                pass

        # 4. Layout names
        layouts: list[str] = []
        for lf in sorted(n for n in names if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n)):
            try:
                lroot = ET.fromstring(zf.read(lf))
                csld = lroot.find(f".//{{{_NS_P}}}cSld")
                if csld is not None and csld.get("name"):
                    lname = csld.get("name", "").strip()
                    if lname and lname not in layouts:
                        layouts.append(lname)
            except Exception:
                pass
        if layouts:
            res["slide"]["layouts"] = layouts
            report.append(f"{filename}: discovered {len(layouts)} slide layout(s): {', '.join(layouts[:5])}")

        # 5. srgbClr frequency in slides
        slide_files = sorted(n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n))
        for sf in slide_files:
            try:
                sroot = ET.fromstring(zf.read(sf))
                for el in sroot.iter(f"{{{_NS_A}}}srgbClr"):
                    hx = normalize_hex("#" + (el.get("val") or ""))
                    if hx:
                        res["colorCounts"][hx] += 1
            except Exception:
                pass
        if res["colorCounts"]:
            top_c = ", ".join(f"{c}({n})" for c, n in res["colorCounts"].most_common(4))
            report.append(f"{filename}: scanned {len(slide_files)} slide(s) for colors: {top_c}")

        # 6. Logo candidate from slideMaster / slideLayout relationships
        rel_files = sorted(
            n for n in names if re.match(r"ppt/(slideMasters|slideLayouts)/_rels/.*\.rels$", n)
        )
        for rf in rel_files:
            if res["logo"] is not None:
                break
            try:
                rroot = ET.fromstring(zf.read(rf))
                for rel in rroot:
                    target = rel.get("Target") or ""
                    if "media/" not in target:
                        continue
                    media_name = "ppt/" + target.lstrip("../").lstrip("/")
                    if media_name not in names:
                        continue
                    ext = Path(media_name).suffix.lower().lstrip(".")
                    if ext not in ("png", "jpg", "jpeg"):
                        continue
                    img_bytes = zf.read(media_name)
                    if 64 <= len(img_bytes) <= 200_000:
                        mime = "image/png" if ext == "png" else "image/jpeg"
                        b64 = base64.b64encode(img_bytes).decode("ascii")
                        res["logo"] = {"src": f"data:{mime};base64,{b64}", "placement": "top-right"}
                        report.append(f"{filename}: captured logo candidate from {media_name} ({len(img_bytes)} bytes)")
                        break
            except Exception:
                pass

    return res, report


def extract_from_docx(data: bytes, filename: str) -> tuple[dict[str, Any], list[str]]:
    """Extract theme tokens from a ``.docx`` or ``.dotx`` archive."""
    res: dict[str, Any] = {
        "officeColors": {},
        "colorCounts": Counter(),
        "fonts": {},
        "typeScale": {},
        "page": {},
    }
    report: list[str] = []

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()

        # 1. Theme XML
        theme_files = sorted(n for n in names if re.match(r"word/theme/theme\d*\.xml$", n))
        if theme_files:
            parsed = _extract_ooxml_theme_xml(zf.read(theme_files[0]))
            res["officeColors"].update(parsed["officeColors"])
            res["fonts"].update(parsed["fonts"])
            report.append(f"{filename}: parsed {theme_files[0]} ({len(parsed['officeColors'])} colors)")

        # 2. styles.xml for Normal, Title, Heading1-3
        if "word/styles.xml" in names:
            try:
                sroot = ET.fromstring(zf.read("word/styles.xml"))
                style_map = {
                    "normal": "body",
                    "title": "title",
                    "heading1": "h1",
                    "heading 1": "h1",
                    "heading2": "h2",
                    "heading 2": "h2",
                    "heading3": "h3",
                    "heading 3": "h3",
                }
                found_styles: list[str] = []
                for st in sroot.findall(f"{{{_NS_W}}}style"):
                    sid = (st.get(f"{{{_NS_W}}}styleId") or "").strip().lower()
                    name_el = st.find(f"{{{_NS_W}}}name")
                    sname = (name_el.get(f"{{{_NS_W}}}val") or "").strip().lower() if name_el is not None else ""
                    key = style_map.get(sid) or style_map.get(sname)
                    if not key:
                        continue
                    rpr = st.find(f"{{{_NS_W}}}rPr")
                    if rpr is None:
                        continue
                    entry: dict[str, Any] = {}
                    rf = rpr.find(f"{{{_NS_W}}}rFonts")
                    if rf is not None:
                        fam = rf.get(f"{{{_NS_W}}}ascii") or rf.get(f"{{{_NS_W}}}hAnsi")
                        if fam:
                            if key == "body":
                                res["fonts"]["body"] = fam
                            elif key in ("title", "h1"):
                                res["fonts"]["heading"] = fam
                    sz = rpr.find(f"{{{_NS_W}}}sz")
                    if sz is not None and sz.get(f"{{{_NS_W}}}val"):
                        try:
                            pt = round(int(sz.get(f"{{{_NS_W}}}val", "0")) / 2.0, 1)
                            if 6 <= pt <= 72:
                                entry["size"] = pt
                        except ValueError:
                            pass
                    col = rpr.find(f"{{{_NS_W}}}color")
                    if col is not None and col.get(f"{{{_NS_W}}}val"):
                        hx = normalize_hex("#" + col.get(f"{{{_NS_W}}}val", ""))
                        if hx:
                            entry["color"] = hx
                            res["colorCounts"][hx] += 2
                    b_el = rpr.find(f"{{{_NS_W}}}b")
                    if b_el is not None:
                        bval = (b_el.get(f"{{{_NS_W}}}val") or "1").lower()
                        entry["weight"] = 700 if bval not in ("0", "false") else 400
                    if entry:
                        res["typeScale"][key] = entry
                        found_styles.append(key)
                if found_styles:
                    report.append(f"{filename}: extracted Word styles ({', '.join(sorted(set(found_styles)))})")
            except Exception:
                pass

        # 3. Page size and margins from document.xml sectPr
        if "word/document.xml" in names:
            try:
                droot = ET.fromstring(zf.read("word/document.xml"))
                sect = droot.find(f".//{{{_NS_W}}}sectPr")
                if sect is not None:
                    pg_sz = sect.find(f"{{{_NS_W}}}pgSz")
                    if pg_sz is not None:
                        w_tw = int(pg_sz.get(f"{{{_NS_W}}}w", "0") or 0)
                        h_tw = int(pg_sz.get(f"{{{_NS_W}}}h", "0") or 0)
                        if w_tw > 0 and h_tw > 0:
                            w_px = int(round(w_tw / 15.0))
                            h_px = int(round(h_tw / 15.0))
                            size_name = "a4" if abs(w_px - 794) <= 10 and abs(h_px - 1123) <= 10 else "letter"
                            res["page"]["size"] = size_name
                            res["page"]["w"] = w_px
                            res["page"]["h"] = h_px
                    pg_mar = sect.find(f"{{{_NS_W}}}pgMar")
                    if pg_mar is not None:
                        margins: dict[str, int] = {}
                        for side in ("top", "right", "bottom", "left"):
                            raw = pg_mar.get(f"{{{_NS_W}}}{side}")
                            if raw:
                                margins[side] = int(round(int(raw) / 15.0))
                        if margins:
                            res["page"]["margins"] = margins
                    if res["page"]:
                        report.append(
                            f"{filename}: page setup {res['page'].get('w', '?')}x{res['page'].get('h', '?')}px"
                        )
            except Exception:
                pass

    return res, report


def extract_from_xlsx(data: bytes, filename: str) -> tuple[dict[str, Any], list[str]]:
    """Extract theme tokens from an ``.xlsx`` or ``.xltx`` archive."""
    res: dict[str, Any] = {
        "officeColors": {},
        "colorCounts": Counter(),
        "fonts": {},
        "tables": {},
    }
    report: list[str] = []

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()
        theme_files = sorted(n for n in names if re.match(r"xl/theme/theme\d*\.xml$", n))
        if theme_files:
            parsed = _extract_ooxml_theme_xml(zf.read(theme_files[0]))
            res["officeColors"].update(parsed["officeColors"])
            res["fonts"].update(parsed["fonts"])
            report.append(f"{filename}: parsed {theme_files[0]} ({len(parsed['officeColors'])} colors)")

        if "xl/styles.xml" in names:
            try:
                sroot = ET.fromstring(zf.read("xl/styles.xml"))
                fonts_el = sroot.find(f"{{{_NS_S}}}fonts")
                if fonts_el is not None:
                    first_f = fonts_el.find(f"{{{_NS_S}}}font")
                    if first_f is not None:
                        nm = first_f.find(f"{{{_NS_S}}}name")
                        if nm is not None and nm.get("val"):
                            res["fonts"].setdefault("body", nm.get("val"))
                        sz = first_f.find(f"{{{_NS_S}}}sz")
                        if sz is not None and sz.get("val"):
                            try:
                                res["tables"]["fontSize"] = float(sz.get("val", "10"))
                            except ValueError:
                                pass
                fills_el = sroot.find(f"{{{_NS_S}}}fills")
                fill_colors: list[str] = []
                if fills_el is not None:
                    for fill in fills_el.findall(f"{{{_NS_S}}}fill"):
                        pf = fill.find(f"{{{_NS_S}}}patternFill")
                        if pf is None:
                            continue
                        fg = pf.find(f"{{{_NS_S}}}fgColor")
                        if fg is not None and fg.get("rgb"):
                            rgb = fg.get("rgb", "")
                            hx = normalize_hex("#" + (rgb[-6:] if len(rgb) >= 6 else rgb))
                            if hx and hx not in ("#000000", "#FFFFFF"):
                                res["colorCounts"][hx] += 2
                                fill_colors.append(hx)
                if fill_colors:
                    # Pick darkest non-neutral fill as likely headerFill
                    branded = [c for c in fill_colors if not _is_neutral(c)]
                    header_cand = branded[0] if branded else fill_colors[0]
                    res["tables"]["headerFill"] = header_cand
                    report.append(f"{filename}: detected spreadsheet header fill {header_cand}")
            except Exception:
                pass

    return res, report


def extract_from_pdf(data: bytes, filename: str) -> tuple[dict[str, Any], list[str]]:
    """Extract MediaBox, BaseFont names, and RGB paint colors from a PDF file."""
    res: dict[str, Any] = {
        "officeColors": {},
        "colorCounts": Counter(),
        "fonts": {},
        "page": {},
    }
    report: list[str] = []

    # 1. MediaBox
    mb = re.search(rb"/MediaBox\s*\[\s*([0-9.-]+)\s+([0-9.-]+)\s+([0-9.-]+)\s+([0-9.-]+)\s*\]", data)
    if mb:
        x0, y0, x1, y1 = (float(mb.group(i)) for i in range(1, 5))
        w_px = int(round(abs(x1 - x0) * 4.0 / 3.0))
        h_px = int(round(abs(y1 - y0) * 4.0 / 3.0))
        if w_px > 100 and h_px > 100:
            res["page"]["w"] = w_px
            res["page"]["h"] = h_px
            res["page"]["size"] = "a4" if abs(w_px - 794) <= 12 and abs(h_px - 1123) <= 12 else "letter"
            report.append(f"{filename}: PDF MediaBox {w_px}x{h_px}px")

    # 2. BaseFont names
    font_names: list[str] = []
    for m in re.finditer(rb"/BaseFont\s*/([A-Za-z0-9_+.-]+)", data):
        raw = m.group(1).decode("latin1", errors="ignore")
        # Strip 6-letter subset prefix (e.g., ABCDEF+Calibri-Bold)
        clean = re.sub(r"^[A-Z]{6}\+", "", raw)
        base = re.split(r"[-,]", clean)[0]
        if base and base not in font_names:
            font_names.append(base)
    if font_names:
        for fn in font_names:
            low = fn.lower()
            if any(k in low for k in ("courier", "consolas", "mono")):
                res["fonts"].setdefault("mono", fn)
            elif "bold" in low or "light" in low:
                res["fonts"].setdefault("heading", fn)
            else:
                res["fonts"].setdefault("body", fn)
        res["fonts"].setdefault("heading", font_names[0])
        res["fonts"].setdefault("body", font_names[-1])
        report.append(f"{filename}: PDF BaseFonts discovered: {', '.join(font_names[:6])}")

    # 3. Scan content streams (both compressed FlateDecode and raw) for `r g b rg` / `RG`
    color_re = re.compile(rb"([01](?:\.\d+)?|\.\d+)\s+([01](?:\.\d+)?|\.\d+)\s+([01](?:\.\d+)?|\.\d+)\s+(?:rg|RG)\b")
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        chunk = m.group(1)
        decoded = chunk
        try:
            decoded = zlib.decompress(chunk)
        except Exception:
            pass
        for cm in color_re.finditer(decoded):
            try:
                r = int(round(float(cm.group(1)) * 255))
                g = int(round(float(cm.group(2)) * 255))
                b = int(round(float(cm.group(3)) * 255))
                hx = rgb_to_hex(r, g, b)
                res["colorCounts"][hx] += 1
            except ValueError:
                pass

    if res["colorCounts"]:
        top_c = ", ".join(f"{c}({n})" for c, n in res["colorCounts"].most_common(5))
        report.append(f"{filename}: scanned PDF streams for RGB colors: {top_c}")
    return res, report


def _parse_css_size_to_pt(raw: str) -> float | None:
    m = re.match(r"^\s*([0-9.]+)\s*(px|pt|rem|em)?\s*$", raw.strip(), re.I)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "px").lower()
    if unit == "pt":
        return round(val, 1)
    if unit in ("rem", "em"):
        return round(val * 12.0, 1)
    return round(val * 0.75, 1)


def extract_from_html(data: bytes, filename: str) -> tuple[dict[str, Any], list[str]]:
    """Extract CSS custom properties, color frequencies, fonts, and type sizes from HTML/CSS."""
    res: dict[str, Any] = {
        "officeColors": {},
        "colorCounts": Counter(),
        "cssVars": {},
        "fonts": {},
        "typeScale": {},
    }
    report: list[str] = []
    text = data.decode("utf-8", errors="replace")

    # CSS custom properties
    for m in re.finditer(r"--([a-zA-Z0-9_-]+)\s*:\s*([^;}\n]+)", text):
        k = m.group(1).strip().lower()
        v = m.group(2).strip()
        hx = normalize_hex(v)
        if hx:
            res["cssVars"][k] = hx
            res["colorCounts"][hx] += 3
        elif "font" in k:
            fam = v.split(",")[0].strip().strip("'\"")
            if fam:
                if "head" in k or "display" in k or "title" in k:
                    res["fonts"]["heading"] = fam
                elif "mono" in k or "code" in k:
                    res["fonts"]["mono"] = fam
                else:
                    res["fonts"]["body"] = fam

    # Hex & rgb() colors across stylesheet
    for m in re.finditer(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", text):
        hx = normalize_hex("#" + m.group(1))
        if hx:
            res["colorCounts"][hx] += 1
    for m in re.finditer(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", text, re.I):
        hx = rgb_to_hex(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        res["colorCounts"][hx] += 1

    # Selector-scoped font-family & font-size
    for sel, key in (("body", "body"), ("h1", "h1"), ("h2", "h2"), ("h3", "h3")):
        block_m = re.search(rf"(?:^|[\s,}}]){sel}\s*\{{([^}}]+)\}}", text, re.I | re.M)
        if not block_m:
            continue
        body_css = block_m.group(1)
        ff = re.search(r"font-family\s*:\s*([^;]+)", body_css, re.I)
        if ff:
            fam = ff.group(1).split(",")[0].strip().strip("'\"")
            if fam and not fam.startswith("var("):
                if key == "body":
                    res["fonts"].setdefault("body", fam)
                else:
                    res["fonts"].setdefault("heading", fam)
        fs = re.search(r"font-size\s*:\s*([^;]+)", body_css, re.I)
        if fs:
            pt = _parse_css_size_to_pt(fs.group(1))
            if pt and 6 <= pt <= 72:
                res["typeScale"].setdefault(key, {})["size"] = pt

    if res["cssVars"]:
        report.append(f"{filename}: extracted {len(res['cssVars'])} CSS color variable(s)")
    if res["colorCounts"]:
        top_c = ", ".join(f"{c}({n})" for c, n in res["colorCounts"].most_common(4))
        report.append(f"{filename}: HTML/CSS color frequencies: {top_c}")
    return res, report


def extract_theme(
    files: list[tuple[str, bytes]],
    name: str = "Extracted Theme",
) -> tuple[dict[str, Any], list[str]]:
    """Extract and merge a Blueprint Studio Theme from one or more sample files.

    Parameters
    ----------
    files:
        List of ``(filename, raw_bytes)`` pairs. Supported extensions:
        ``.pptx``, ``.potx``, ``.docx``, ``.dotx``, ``.xlsx``, ``.xltx``,
        ``.pdf``, ``.html``, ``.htm``, ``.css``.
    name:
        Human-readable theme display name.

    Returns
    -------
    tuple[dict, list[str]]
        ``(normalized_theme, report_lines)``
    """
    theme = default_theme()
    theme["name"] = name or "Extracted Theme"
    theme["id"] = slugify(theme["name"], default="extracted_theme")
    theme["sources"] = []

    merged_office: dict[str, str] = {}
    merged_css_vars: dict[str, str] = {}
    all_color_counts: Counter[str] = Counter()
    merged_fonts: dict[str, str] = {}
    merged_type_scale: dict[str, dict[str, Any]] = {}
    merged_slide: dict[str, Any] = {}
    merged_page: dict[str, Any] = {}
    merged_tables: dict[str, Any] = {}
    logo_candidate: dict[str, Any] | None = None
    report: list[str] = []

    for fname, raw in files:
        ext = Path(fname).suffix.lower().lstrip(".")
        kind = ext
        if ext in ("pptx", "potx"):
            part, rep = extract_from_pptx(raw, fname)
            kind = "pptx"
        elif ext in ("docx", "dotx"):
            part, rep = extract_from_docx(raw, fname)
            kind = "docx"
        elif ext in ("xlsx", "xltx"):
            part, rep = extract_from_xlsx(raw, fname)
            kind = "xlsx"
        elif ext == "pdf":
            part, rep = extract_from_pdf(raw, fname)
            kind = "pdf"
        elif ext in ("html", "htm", "css"):
            part, rep = extract_from_html(raw, fname)
            kind = "html" if ext != "css" else "css"
        else:
            report.append(f"{fname}: unsupported file extension '.{ext}' (skipped)")
            continue

        theme["sources"].append({"file": Path(fname).name, "kind": kind})
        report.extend(rep)

        for k, v in (part.get("officeColors") or {}).items():
            merged_office.setdefault(k, v)
        for k, v in (part.get("cssVars") or {}).items():
            merged_css_vars.setdefault(k, v)
        all_color_counts.update(part.get("colorCounts") or {})
        for k, v in (part.get("fonts") or {}).items():
            merged_fonts.setdefault(k, v)
        for k, v in (part.get("typeScale") or {}).items():
            merged_type_scale.setdefault(k, {}).update(v)
        for k, v in (part.get("slide") or {}).items():
            merged_slide.setdefault(k, v)
        for k, v in (part.get("page") or {}).items():
            if k == "margins" and isinstance(v, dict):
                merged_page.setdefault("margins", {}).update(v)
            else:
                merged_page.setdefault(k, v)
        for k, v in (part.get("tables") or {}).items():
            merged_tables.setdefault(k, v)
        if logo_candidate is None and part.get("logo") is not None:
            logo_candidate = part["logo"]

    # Map Office theme colors -> schema colors
    colors = theme["colors"]
    office_to_schema = {
        "dk1": "dark1",
        "lt1": "light1",
        "dk2": "dark2",
        "lt2": "light2",
        "accent1": "accent1",
        "accent2": "accent2",
        "accent3": "accent3",
        "accent4": "accent4",
        "accent5": "accent5",
        "accent6": "accent6",
        "hlink": "hyperlink",
    }
    for ok, sk in office_to_schema.items():
        if ok in merged_office:
            colors[sk] = merged_office[ok]

    # Map CSS custom property hints
    css_aliases = {
        "primary": ("primary", "brand", "brand-primary", "color-primary"),
        "secondary": ("secondary", "brand-secondary", "color-secondary"),
        "background": ("background", "bg", "color-background", "page-bg"),
        "surface": ("surface", "card-bg", "color-surface"),
        "text": ("text", "fg", "foreground", "color-text"),
        "border": ("border", "color-border"),
        "accent1": ("accent", "accent1", "accent-1"),
        "accent2": ("accent2", "accent-2"),
        "accent3": ("accent3", "accent-3"),
    }
    for sk, keys in css_aliases.items():
        for ck in keys:
            if ck in merged_css_vars:
                colors[sk] = merged_css_vars[ck]
                break

    # Branded (non-neutral) colors ordered by frequency
    branded_freq = [c for c, _ in all_color_counts.most_common() if not _is_neutral(c)]

    # Choose primary: accent1 from Office unless CSS var explicitly set or frequency strongly favors another accent
    if "accent1" in merged_office:
        colors["primary"] = merged_office["accent1"]
        colors["secondary"] = merged_office.get("accent2", colors["secondary"])
        # If slide/doc frequency strongly favors another accent (>=3x accent1), promote it
        if branded_freq:
            top_c = branded_freq[0]
            a1_cnt = all_color_counts.get(merged_office["accent1"], 0)
            top_cnt = all_color_counts.get(top_c, 0)
            if top_c != merged_office["accent1"] and top_cnt >= max(4, a1_cnt * 3):
                colors["primary"] = top_c
                report.append(
                    f"Primary color promoted to {top_c} based on high document usage frequency ({top_cnt} occurrences)."
                )
    elif "primary" not in merged_css_vars and branded_freq:
        colors["primary"] = branded_freq[0]
        if len(branded_freq) > 1:
            colors["secondary"] = branded_freq[1]
        for idx, hx in enumerate(branded_freq[:6], start=1):
            colors[f"accent{idx}"] = hx

    # Background / Text / derived neutrals
    if "lt1" in merged_office:
        colors["background"] = merged_office["lt1"]
    if "dk2" in merged_office:
        colors["text"] = merged_office["dk2"]
    elif "dk1" in merged_office:
        colors["text"] = merged_office["dk1"]

    # Derive surface, border, textMuted by clean mixing unless explicitly supplied
    bg = colors["background"]
    txt = colors["text"]
    if "surface" not in merged_css_vars:
        colors["surface"] = merged_office.get("lt2") or mix_hex(bg, txt, 0.04)
    if "border" not in merged_css_vars:
        colors["border"] = mix_hex(bg, txt, 0.16)
    colors["textMuted"] = mix_hex(txt, bg, 0.38)
    colors["hyperlink"] = merged_office.get("hlink") or colors["secondary"]

    # Chart palette
    palette = [colors[f"accent{i}"] for i in range(1, 7)]
    if colors["primary"] not in palette:
        palette = [colors["primary"]] + palette[:5]
    theme["chartPalette"] = palette

    # Fonts
    for k in ("heading", "body", "mono"):
        if k in merged_fonts:
            theme["fonts"][k] = merged_fonts[k]

    # Type scale overrides
    for sk, spec in merged_type_scale.items():
        if sk in theme["typeScale"]:
            theme["typeScale"][sk].update(spec)

    # Slide, page, tables, logo
    if merged_slide:
        theme["slide"].update(merged_slide)
    if merged_page:
        if "margins" in merged_page:
            theme["page"]["margins"].update(merged_page.pop("margins"))
        theme["page"].update(merged_page)
    if merged_tables:
        theme["tables"].update(merged_tables)
    if logo_candidate is not None:
        theme["logo"] = logo_candidate

    normalized = normalize_theme(theme)
    report.append(
        f"Merged theme '{normalized['name']}': primary={normalized['colors']['primary']}, "
        f"heading='{normalized['fonts']['heading']}', body='{normalized['fonts']['body']}'."
    )
    return normalized, report


def extract_theme_from_paths(
    paths: list[str | Path],
    name: str = "Extracted Theme",
) -> tuple[dict[str, Any], list[str]]:
    """Convenience wrapper that reads files from disk and calls ``extract_theme``."""
    loaded: list[tuple[str, bytes]] = []
    for p in paths:
        fp = Path(p)
        loaded.append((fp.name, fp.read_bytes()))
    return extract_theme(loaded, name=name)

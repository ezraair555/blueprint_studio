"""Zero-dependency pure-Python PDF 1.4 writer.

Supports arbitrary page sizes, rectangles, rounded rectangles, ellipses, lines
with arrowheads, polygons, pie/doughnut arcs, opacity via ``ExtGState``,
rotation via ``cm`` transforms, Standard 14 Type1 fonts (Helvetica, Times,
Courier + bold/italic variants) with AFM character width tables for accurate
wrapping and alignment, WinAnsi encoding, and embedded images (direct JPEG
``DCTDecode`` and PNG/other via optional Pillow with ``FlateDecode`` + alpha
``SMask``).

All drawing coordinates on ``PDFPage`` are **top-left origin in points**
(``1 pt = 1/72 in``); conversion to PDF's native bottom-left coordinate system
is handled internally.
"""

from __future__ import annotations

import io
import math
import zlib
from dataclasses import dataclass, field
from typing import Sequence

from ..fonts import CUSTOM_FONT_FAMILIES, custom_font_available, get_embedded_font, is_custom_font
from ..model import hex_to_rgb_float

# ---------------------------------------------------------------------------
# Standard 14 Type1 font mapping & AFM character width tables (1/1000 em)
# ---------------------------------------------------------------------------

FONT_MAP: dict[tuple[str, bool, bool], str] = {
    ("helvetica", False, False): "Helvetica",
    ("helvetica", True, False): "Helvetica-Bold",
    ("helvetica", False, True): "Helvetica-Oblique",
    ("helvetica", True, True): "Helvetica-BoldOblique",
    ("times", False, False): "Times-Roman",
    ("times", True, False): "Times-Bold",
    ("times", False, True): "Times-Italic",
    ("times", True, True): "Times-BoldItalic",
    ("courier", False, False): "Courier",
    ("courier", True, False): "Courier-Bold",
    ("courier", False, True): "Courier-Oblique",
    ("courier", True, True): "Courier-BoldOblique",
}

# Standard Adobe AFM widths for ASCII 32..126
_HELV_REGULAR: list[int] = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
]

_HELV_BOLD: list[int] = [
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
]

_TIMES_REGULAR: list[int] = [
    250, 333, 408, 500, 500, 833, 778, 180, 333, 333, 500, 564, 250, 333, 250, 278,
    500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 278, 278, 564, 564, 564, 444,
    921, 722, 667, 667, 722, 611, 556, 722, 722, 333, 389, 722, 611, 889, 722, 722,
    556, 722, 667, 556, 611, 722, 722, 944, 722, 722, 611, 333, 278, 333, 469, 500,
    333, 444, 500, 444, 500, 444, 333, 500, 500, 278, 278, 500, 278, 778, 500, 500,
    500, 500, 333, 389, 278, 500, 500, 722, 500, 500, 444, 480, 200, 480, 541,
]

_TIMES_BOLD: list[int] = [
    250, 333, 555, 500, 500, 1000, 833, 278, 333, 333, 500, 570, 250, 333, 250, 278,
    500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 333, 333, 570, 570, 570, 500,
    930, 722, 667, 722, 722, 667, 611, 778, 778, 389, 500, 778, 667, 944, 722, 778,
    611, 778, 722, 556, 667, 722, 722, 1000, 722, 722, 667, 333, 278, 333, 581, 500,
    333, 500, 556, 444, 556, 444, 333, 500, 556, 278, 333, 556, 278, 833, 556, 500,
    556, 556, 444, 389, 333, 556, 500, 722, 500, 500, 444, 394, 220, 394, 520,
]

_SERIF_HINTS = ("times", "georgia", "garamond", "cambria", "palatino", "book", "serif", "baskerville", "didot")
_MONO_HINTS = ("consolas", "courier", "monaco", "menlo", "mono", "fira code", "jetbrains", "inconsolata", "source code")

# Unicode characters outside WinAnsi replaced cleanly
_UNICODE_FALLBACKS = {
    "\u2191": "^",   # up arrow
    "\u2193": "v",   # down arrow
    "\u2192": "->",  # right arrow
    "\u2190": "<-",  # left arrow
    "\u25b2": "^",   # up triangle
    "\u25bc": "v",   # down triangle
    "\u25cf": "\u2022",  # circle -> bullet (in WinAnsi)
    "\u2264": "<=",
    "\u2265": ">=",
    "\u2260": "!=",
    "\u2713": "v",
    "\u2714": "v",
    "\u2717": "x",
}


def map_font_family(family: str | None) -> str:
    """Map an arbitrary font family name to ``helvetica``, ``times``, or ``courier``."""
    f = (family or "").strip().lower()
    if any(k in f for k in _MONO_HINTS):
        return "courier"
    if any(k in f for k in _SERIF_HINTS) and "sans" not in f:
        return "times"
    return "helvetica"


def resolve_pdf_font(family: str | None, bold: bool = False, italic: bool = False) -> str:
    """Resolve a font family + style flags to a PDF font resource name."""
    key = str(family or "").strip().lower()
    aliases = CUSTOM_FONT_FAMILIES.get(key)
    if aliases is not None:
        token = aliases[(2 if italic else 0) + (1 if bold else 0)]
        if custom_font_available(token):
            return token
    base = map_font_family(family)
    return FONT_MAP[(base, bool(bold), bool(italic))]


def _char_width_1000(ch: str, pdf_font: str) -> int:
    if pdf_font.startswith("Courier"):
        return 600
    code = ord(ch)
    if pdf_font.startswith("Times"):
        tbl = _TIMES_BOLD if "Bold" in pdf_font else _TIMES_REGULAR
        default_w = 500
    else:
        tbl = _HELV_BOLD if "Bold" in pdf_font else _HELV_REGULAR
        default_w = 556
    if 32 <= code <= 126:
        return tbl[code - 32]
    if ch in ("\u2014",):  # em-dash
        return 1000
    if ch in ("\u2013", "\u2022"):
        return 500
    return default_w


def _winansi_raw(text: str) -> bytes:
    cleaned_chars: list[str] = []
    for ch in text:
        cleaned_chars.append(_UNICODE_FALLBACKS.get(ch, ch))
    return "".join(cleaned_chars).encode("cp1252", errors="replace")


def measure_text(text: str, pdf_font: str, size_pt: float) -> float:
    """Measure string width in points using embedded or Standard 14 metrics."""
    if not text:
        return 0.0
    if is_custom_font(pdf_font):
        embedded = get_embedded_font(pdf_font)
        if embedded is not None:
            total = sum(embedded.widths[b] for b in _winansi_raw(text))
            return (total / 1000.0) * float(size_pt)
    total = sum(_char_width_1000(ch, pdf_font) for ch in text)
    return (total / 1000.0) * float(size_pt)


def wrap_text(text: str, pdf_font: str, size_pt: float, max_w_pt: float) -> list[str]:
    """Word-wrap text to fit within ``max_w_pt`` points, preserving explicit newlines."""
    if not text:
        return []
    max_w = max(float(max_w_pt), float(size_pt) * 0.6)
    lines: list[str] = []
    for raw_para in str(text).split("\n"):
        if not raw_para:
            lines.append("")
            continue
        words = raw_para.split(" ")
        cur = ""
        for word in words:
            cand = f"{cur} {word}".strip() if cur else word
            if measure_text(cand, pdf_font, size_pt) <= max_w:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                if measure_text(word, pdf_font, size_pt) <= max_w:
                    cur = word
                else:
                    # Hard-break long word
                    piece = ""
                    for ch in word:
                        if piece and measure_text(piece + ch, pdf_font, size_pt) > max_w:
                            lines.append(piece)
                            piece = ch
                        else:
                            piece += ch
                    cur = piece
        lines.append(cur)
    return lines


def _encode_winansi(text: str) -> bytes:
    """Encode text to WinAnsi (cp1252) and escape PDF literal string bytes."""
    raw = _winansi_raw(text)
    out = bytearray()
    for b in raw:
        if b in (0x28, 0x29, 0x5C):  # ( ) \
            out.append(0x5C)
            out.append(b)
        elif b < 0x20 or b >= 0x7F:
            out.extend(f"\\{b:03o}".encode("ascii"))
        else:
            out.append(b)
    return bytes(out)


def _fmt(v: float) -> str:
    if abs(v) < 1e-6:
        return "0"
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return s or "0"


def _parse_jpeg_header(data: bytes) -> tuple[int, int, int] | None:
    """Return ``(width, height, components)`` from JPEG SOF marker."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    i = 2
    n = len(data)
    while i < n - 1:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > n:
            break
        seg_len = int.from_bytes(data[i : i + 2], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            if i + 8 <= n:
                h = int.from_bytes(data[i + 3 : i + 5], "big")
                w = int.from_bytes(data[i + 5 : i + 7], "big")
                comp = data[i + 7]
                return w, h, comp
            return None
        i += max(2, seg_len)
    return None


# ---------------------------------------------------------------------------
# PDF image resource & page
# ---------------------------------------------------------------------------


@dataclass
class _ImageResource:
    name: str
    width: int
    height: int
    color_space: str  # /DeviceRGB or /DeviceGray or /DeviceCMYK
    bits: int
    filter_name: str  # /DCTDecode or /FlateDecode
    data: bytes
    smask_data: bytes | None = None


@dataclass
class PDFPage:
    """A single PDF page with top-left point coordinate drawing primitives."""

    width: float
    height: float
    _ops: list[bytes] = field(default_factory=list)
    _fonts: dict[str, str] = field(default_factory=dict)  # pdf_font_name -> /F1
    _gstates: dict[tuple[float, float], str] = field(default_factory=dict)  # (ca, CA) -> /GS1
    _images: list[_ImageResource] = field(default_factory=list)

    def _y(self, top_y: float) -> float:
        return self.height - top_y

    def _op(self, s: str) -> None:
        self._ops.append(s.encode("ascii"))

    def _use_font(self, pdf_font: str) -> str:
        if pdf_font not in self._fonts:
            self._fonts[pdf_font] = f"F{len(self._fonts) + 1}"
        return self._fonts[pdf_font]

    def _use_opacity(self, fill_alpha: float, stroke_alpha: float | None = None) -> str | None:
        ca = round(max(0.0, min(1.0, float(fill_alpha))), 3)
        CA = round(max(0.0, min(1.0, float(fill_alpha if stroke_alpha is None else stroke_alpha))), 3)
        if ca >= 0.999 and CA >= 0.999:
            return None
        key = (ca, CA)
        if key not in self._gstates:
            self._gstates[key] = f"GS{len(self._gstates) + 1}"
        return self._gstates[key]

    def _apply_rotation(self, cx: float, cy_top: float, degrees: float) -> None:
        if abs(degrees) < 1e-4:
            return
        # Canvas clockwise rotation corresponds to negative radians in PDF bottom-up coords
        rad = -math.radians(degrees)
        c = math.cos(rad)
        s = math.sin(rad)
        cy = self._y(cy_top)
        tx = cx - (c * cx - s * cy)
        ty = cy - (s * cx + c * cy)
        self._op(f"{_fmt(c)} {_fmt(s)} {_fmt(-s)} {_fmt(c)} {_fmt(tx)} {_fmt(ty)} cm")

    def save_state(self) -> None:
        self._op("q")

    def restore_state(self) -> None:
        self._op("Q")

    def clip_rect(self, x: float, y: float, w: float, h: float) -> None:
        py = self._y(y + h)
        self._op(f"{_fmt(x)} {_fmt(py)} {_fmt(w)} {_fmt(h)} re W n")

    def _set_fill(self, hex_color: str) -> None:
        r, g, b = hex_to_rgb_float(hex_color)
        self._op(f"{_fmt(r)} {_fmt(g)} {_fmt(b)} rg")

    def _set_stroke(self, hex_color: str, width: float = 1.0) -> None:
        r, g, b = hex_to_rgb_float(hex_color)
        self._op(f"{_fmt(r)} {_fmt(g)} {_fmt(b)} RG {_fmt(max(0.1, width))} w")

    def _paint_path(self, fill: str | None, stroke: str | None, stroke_width: float) -> None:
        has_fill = bool(fill)
        has_stroke = bool(stroke) and stroke_width > 0
        if has_fill:
            self._set_fill(fill)  # type: ignore[arg-type]
        if has_stroke:
            self._set_stroke(stroke, stroke_width)  # type: ignore[arg-type]
        if has_fill and has_stroke:
            self._op("B")
        elif has_fill:
            self._op("f")
        elif has_stroke:
            self._op("S")
        else:
            self._op("n")

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
        radius: float = 0.0,
        opacity: float = 1.0,
        rotation: float = 0.0,
    ) -> None:
        if w <= 0 or h <= 0 or (not fill and (not stroke or stroke_width <= 0)):
            return
        self.save_state()
        gs = self._use_opacity(opacity)
        if gs:
            self._op(f"/{gs} gs")
        self._apply_rotation(x + w / 2.0, y + h / 2.0, rotation)

        r = min(max(0.0, float(radius)), w / 2.0, h / 2.0)
        if r <= 0.1:
            py = self._y(y + h)
            self._op(f"{_fmt(x)} {_fmt(py)} {_fmt(w)} {_fmt(h)} re")
        else:
            # Rounded rect in PDF bottom-up coords
            x0, x1 = x, x + w
            y0, y1 = self._y(y + h), self._y(y)  # y0 bottom, y1 top
            k = 0.5522847498 * r
            self._op(f"{_fmt(x0 + r)} {_fmt(y0)} m")
            self._op(f"{_fmt(x1 - r)} {_fmt(y0)} l")
            self._op(f"{_fmt(x1 - r + k)} {_fmt(y0)} {_fmt(x1)} {_fmt(y0 + r - k)} {_fmt(x1)} {_fmt(y0 + r)} c")
            self._op(f"{_fmt(x1)} {_fmt(y1 - r)} l")
            self._op(f"{_fmt(x1)} {_fmt(y1 - r + k)} {_fmt(x1 - r + k)} {_fmt(y1)} {_fmt(x1 - r)} {_fmt(y1)} c")
            self._op(f"{_fmt(x0 + r)} {_fmt(y1)} l")
            self._op(f"{_fmt(x0 + r - k)} {_fmt(y1)} {_fmt(x0)} {_fmt(y1 - r + k)} {_fmt(x0)} {_fmt(y1 - r)} c")
            self._op(f"{_fmt(x0)} {_fmt(y0 + r)} l")
            self._op(f"{_fmt(x0)} {_fmt(y0 + r - k)} {_fmt(x0 + r - k)} {_fmt(y0)} {_fmt(x0 + r)} {_fmt(y0)} c")
            self._op("h")

        self._paint_path(fill, stroke, stroke_width)
        self.restore_state()

    def ellipse(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
        opacity: float = 1.0,
        rotation: float = 0.0,
    ) -> None:
        if w <= 0 or h <= 0 or (not fill and (not stroke or stroke_width <= 0)):
            return
        self.save_state()
        gs = self._use_opacity(opacity)
        if gs:
            self._op(f"/{gs} gs")
        self._apply_rotation(x + w / 2.0, y + h / 2.0, rotation)

        cx = x + w / 2.0
        cy = self._y(y + h / 2.0)
        rx = w / 2.0
        ry = h / 2.0
        kx = 0.5522847498 * rx
        ky = 0.5522847498 * ry

        self._op(f"{_fmt(cx + rx)} {_fmt(cy)} m")
        self._op(f"{_fmt(cx + rx)} {_fmt(cy + ky)} {_fmt(cx + kx)} {_fmt(cy + ry)} {_fmt(cx)} {_fmt(cy + ry)} c")
        self._op(f"{_fmt(cx - kx)} {_fmt(cy + ry)} {_fmt(cx - rx)} {_fmt(cy + ky)} {_fmt(cx - rx)} {_fmt(cy)} c")
        self._op(f"{_fmt(cx - rx)} {_fmt(cy - ky)} {_fmt(cx - kx)} {_fmt(cy - ry)} {_fmt(cx)} {_fmt(cy - ry)} c")
        self._op(f"{_fmt(cx + kx)} {_fmt(cy - ry)} {_fmt(cx + rx)} {_fmt(cy - ky)} {_fmt(cx + rx)} {_fmt(cy)} c")
        self._op("h")

        self._paint_path(fill, stroke, stroke_width)
        self.restore_state()

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        stroke: str = "#1E272E",
        stroke_width: float = 1.5,
        arrow_start: bool = False,
        arrow_end: bool = False,
        opacity: float = 1.0,
        dash: tuple[float, float] | None = None,
    ) -> None:
        if not stroke or stroke_width <= 0:
            return
        self.save_state()
        gs = self._use_opacity(opacity)
        if gs:
            self._op(f"/{gs} gs")
        if dash:
            self._op(f"[{_fmt(dash[0])} {_fmt(dash[1])}] 0 d")
        self._set_stroke(stroke, stroke_width)
        self._op("1 J")  # round cap
        py1, py2 = self._y(y1), self._y(y2)
        self._op(f"{_fmt(x1)} {_fmt(py1)} m {_fmt(x2)} {_fmt(py2)} l S")

        # Arrowheads in top-left space
        dx = x2 - x1
        dy = y2 - y1
        dist = math.hypot(dx, dy)
        if dist > 1e-3 and (arrow_start or arrow_end):
            ux, uy = dx / dist, dy / dist
            px, py = -uy, ux
            head_len = max(6.0, stroke_width * 4.0)
            head_w = max(3.5, stroke_width * 2.3)

            def _arrow(tip_x: float, tip_y: float, dir_x: float, dir_y: float) -> None:
                bx = tip_x - dir_x * head_len
                by = tip_y - dir_y * head_len
                p1 = (bx + px * head_w, by + py * head_w)
                p2 = (bx - px * head_w, by - py * head_w)
                self._set_fill(stroke)
                self._op(
                    f"{_fmt(tip_x)} {_fmt(self._y(tip_y))} m "
                    f"{_fmt(p1[0])} {_fmt(self._y(p1[1]))} l "
                    f"{_fmt(p2[0])} {_fmt(self._y(p2[1]))} l h f"
                )

            if arrow_end:
                _arrow(x2, y2, ux, uy)
            if arrow_start:
                _arrow(x1, y1, -ux, -uy)
        self.restore_state()

    def polyline(
        self,
        points: Sequence[tuple[float, float]],
        *,
        stroke: str = "#1F3A93",
        stroke_width: float = 1.5,
        opacity: float = 1.0,
    ) -> None:
        if len(points) < 2 or not stroke:
            return
        self.save_state()
        gs = self._use_opacity(opacity)
        if gs:
            self._op(f"/{gs} gs")
        self._set_stroke(stroke, stroke_width)
        self._op("1 J 1 j")
        self._op(f"{_fmt(points[0][0])} {_fmt(self._y(points[0][1]))} m")
        for x, y in points[1:]:
            self._op(f"{_fmt(x)} {_fmt(self._y(y))} l")
        self._op("S")
        self.restore_state()

    def polygon(
        self,
        points: Sequence[tuple[float, float]],
        *,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
        opacity: float = 1.0,
    ) -> None:
        if len(points) < 3:
            return
        self.save_state()
        gs = self._use_opacity(opacity)
        if gs:
            self._op(f"/{gs} gs")
        self._op(f"{_fmt(points[0][0])} {_fmt(self._y(points[0][1]))} m")
        for x, y in points[1:]:
            self._op(f"{_fmt(x)} {_fmt(self._y(y))} l")
        self._op("h")
        self._paint_path(fill, stroke, stroke_width)
        self.restore_state()

    def arc_wedge(
        self,
        cx: float,
        cy: float,
        r_outer: float,
        r_inner: float,
        start_deg: float,
        end_deg: float,
        *,
        fill: str,
        stroke: str | None = "#FFFFFF",
        stroke_width: float = 0.75,
        opacity: float = 1.0,
    ) -> None:
        """Draw a pie or doughnut slice from ``start_deg`` to ``end_deg`` (0 = 12 o'clock, CW)."""
        sweep = end_deg - start_deg
        if sweep <= 0.05 or r_outer <= 0:
            return
        # Approximate smoothly with polygonal arc segments (2 deg step is visually exact)
        steps = max(4, int(math.ceil(sweep / 3.0)))
        pts: list[tuple[float, float]] = []
        for i in range(steps + 1):
            ang = math.radians(start_deg + sweep * (i / steps) - 90.0)
            pts.append((cx + r_outer * math.cos(ang), cy + r_outer * math.sin(ang)))
        if r_inner > 0.5:
            for i in range(steps, -1, -1):
                ang = math.radians(start_deg + sweep * (i / steps) - 90.0)
                pts.append((cx + r_inner * math.cos(ang), cy + r_inner * math.sin(ang)))
        else:
            pts.append((cx, cy))
        self.polygon(pts, fill=fill, stroke=stroke, stroke_width=stroke_width, opacity=opacity)

    def text_box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        text: str,
        *,
        font_family: str = "Helvetica",
        size_pt: float = 11.0,
        bold: bool = False,
        italic: bool = False,
        underline: bool = False,
        color: str = "#1E272E",
        align: str = "left",
        valign: str = "top",
        line_height: float = 1.25,
        opacity: float = 1.0,
        rotation: float = 0.0,
        clip: bool = True,
        padding: float = 0.0,
    ) -> None:
        if not text:
            return
        pdf_font = resolve_pdf_font(font_family, bold=bold, italic=italic)
        f_res = self._use_font(pdf_font)
        inner_x = x + padding
        inner_y = y + padding
        inner_w = max(4.0, w - 2 * padding)
        inner_h = max(4.0, h - 2 * padding)

        lines = wrap_text(str(text), pdf_font, size_pt, inner_w)
        if not lines:
            return

        leading = size_pt * max(1.0, float(line_height))
        total_h = (len(lines) - 1) * leading + size_pt

        if valign == "middle":
            start_top = inner_y + max(0.0, (inner_h - total_h) / 2.0)
        elif valign == "bottom":
            start_top = inner_y + max(0.0, inner_h - total_h)
        else:
            start_top = inner_y

        self.save_state()
        gs = self._use_opacity(opacity)
        if gs:
            self._op(f"/{gs} gs")
        self._apply_rotation(x + w / 2.0, y + h / 2.0, rotation)
        if clip:
            self.clip_rect(x, y, w, h)
        self._set_fill(color)

        ascent = size_pt * 0.80
        for idx, line in enumerate(lines):
            if not line:
                continue
            line_top = start_top + idx * leading
            if clip and line_top > y + h + size_pt:
                break
            lw = measure_text(line, pdf_font, size_pt)
            if align == "center":
                lx = inner_x + (inner_w - lw) / 2.0
            elif align == "right":
                lx = inner_x + inner_w - lw
            else:
                lx = inner_x
            baseline_pdf_y = self._y(line_top + ascent)
            enc = _encode_winansi(line)
            self._ops.append(
                f"BT /{f_res} {_fmt(size_pt)} Tf 1 0 0 1 {_fmt(lx)} {_fmt(baseline_pdf_y)} Tm (".encode("ascii")
                + enc
                + b") Tj ET"
            )
            if underline:
                underline_y = line_top + ascent + max(1.0, size_pt * 0.08)
                self.line(
                    lx,
                    underline_y,
                    lx + lw,
                    underline_y,
                    stroke=color,
                    stroke_width=max(0.5, size_pt * 0.055),
                    opacity=opacity,
                )
        self.restore_state()

    def draw_image(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        img_bytes: bytes,
        *,
        fit: str = "contain",
        opacity: float = 1.0,
        rotation: float = 0.0,
    ) -> bool:
        """Embed JPEG directly or PNG/other via Pillow (RGB + optional SMask alpha)."""
        if not img_bytes or w <= 0 or h <= 0:
            return False

        res: _ImageResource | None = None
        im_name = f"Im{len(self._images) + 1}"

        # Direct JPEG path (zero dependencies)
        jpg_info = _parse_jpeg_header(img_bytes)
        if jpg_info is not None:
            iw, ih, comps = jpg_info
            cs = "/DeviceGray" if comps == 1 else ("/DeviceCMYK" if comps == 4 else "/DeviceRGB")
            res = _ImageResource(
                name=im_name,
                width=iw,
                height=ih,
                color_space=cs,
                bits=8,
                filter_name="/DCTDecode",
                data=img_bytes,
            )
        else:
            # Pillow fallback for PNG / GIF / BMP / WebP
            try:
                from PIL import Image

                with Image.open(io.BytesIO(img_bytes)) as im:
                    iw, ih = im.size
                    has_alpha = im.mode in ("RGBA", "LA") or (
                        im.mode == "P" and "transparency" in im.info
                    )
                    if has_alpha:
                        rgba = im.convert("RGBA")
                        rgb_bytes = rgba.convert("RGB").tobytes()
                        alpha_bytes = rgba.getchannel("A").tobytes()
                        res = _ImageResource(
                            name=im_name,
                            width=iw,
                            height=ih,
                            color_space="/DeviceRGB",
                            bits=8,
                            filter_name="/FlateDecode",
                            data=zlib.compress(rgb_bytes, 6),
                            smask_data=zlib.compress(alpha_bytes, 6),
                        )
                    else:
                        rgb = im.convert("RGB")
                        res = _ImageResource(
                            name=im_name,
                            width=iw,
                            height=ih,
                            color_space="/DeviceRGB",
                            bits=8,
                            filter_name="/FlateDecode",
                            data=zlib.compress(rgb.tobytes(), 6),
                        )
            except Exception:
                return False

        self._images.append(res)

        # Compute draw box for fit mode
        draw_x, draw_y, draw_w, draw_h = x, y, w, h
        if fit in ("contain", "cover") and res.width > 0 and res.height > 0:
            img_ratio = res.width / res.height
            box_ratio = w / h
            if (fit == "contain" and img_ratio > box_ratio) or (fit == "cover" and img_ratio < box_ratio):
                draw_w = w
                draw_h = w / img_ratio
            else:
                draw_h = h
                draw_w = h * img_ratio
            draw_x = x + (w - draw_w) / 2.0
            draw_y = y + (h - draw_h) / 2.0

        self.save_state()
        gs = self._use_opacity(opacity)
        if gs:
            self._op(f"/{gs} gs")
        self._apply_rotation(x + w / 2.0, y + h / 2.0, rotation)
        if fit == "cover":
            self.clip_rect(x, y, w, h)
        py = self._y(draw_y + draw_h)
        self._op(f"{_fmt(draw_w)} 0 0 {_fmt(draw_h)} {_fmt(draw_x)} {_fmt(py)} cm /{res.name} Do")
        self.restore_state()
        return True


# ---------------------------------------------------------------------------
# PDF Document Serializer
# ---------------------------------------------------------------------------


class PDFWriter:
    """Builds a multi-page PDF 1.4 document with zero external dependencies."""

    def __init__(self, title: str = "", author: str = "") -> None:
        self.title = title
        self.author = author
        self.pages: list[PDFPage] = []

    def add_page(self, width_pt: float, height_pt: float) -> PDFPage:
        page = PDFPage(width=float(width_pt), height=float(height_pt))
        self.pages.append(page)
        return page

    def to_bytes(self) -> bytes:
        objects: list[bytes] = []

        def add_obj(body: bytes) -> int:
            objects.append(body)
            return len(objects)  # 1-based PDF object number

        # Reserve 1 = Catalog, 2 = Pages
        add_obj(b"")
        add_obj(b"")

        # Shared font objects (deduplicated across pages)
        font_obj_ids: dict[str, int] = {}

        def add_embedded_font(embedded) -> int:
            data = embedded.ttf_data
            compressed = zlib.compress(data, 9)
            file_id = add_obj(
                (
                    f"<< /Length1 {len(data)} /Length {len(compressed)} "
                    f"/Filter /FlateDecode >>\nstream\n"
                ).encode("ascii")
                + compressed
                + b"\nendstream"
            )
            bbox = " ".join(str(value) for value in embedded.bbox)
            descriptor_id = add_obj(
                (
                    f"<< /Type /FontDescriptor /FontName /{embedded.base_name} "
                    f"/Flags {embedded.flags} /FontBBox [{bbox}] "
                    f"/ItalicAngle {embedded.italic_angle} /Ascent {embedded.ascent} "
                    f"/Descent {embedded.descent} /CapHeight {embedded.cap_height} "
                    f"/StemV 80 /FontFile2 {file_id} 0 R >>"
                ).encode("ascii")
            )
            widths = " ".join(str(value) for value in embedded.widths)
            return add_obj(
                (
                    f"<< /Type /Font /Subtype /TrueType /BaseFont /{embedded.base_name} "
                    f"/Encoding /WinAnsiEncoding /FirstChar 0 /LastChar 255 "
                    f"/Widths [{widths}] /FontDescriptor {descriptor_id} 0 R >>"
                ).encode("ascii")
            )

        for page in self.pages:
            for pdf_font in page._fonts:
                if pdf_font in font_obj_ids:
                    continue
                embedded = get_embedded_font(pdf_font) if is_custom_font(pdf_font) else None
                if embedded is not None:
                    font_obj_ids[pdf_font] = add_embedded_font(embedded)
                    continue
                standard_name = pdf_font
                if is_custom_font(pdf_font):
                    bold = "Demi" in pdf_font
                    italic = "Oblique" in pdf_font
                    standard_name = FONT_MAP[("helvetica", bold, italic)]
                font_obj_ids[pdf_font] = add_obj(
                    f"<< /Type /Font /Subtype /Type1 /BaseFont /{standard_name} /Encoding /WinAnsiEncoding >>".encode(
                        "ascii"
                    )
                )

        # Shared ExtGState objects
        gs_obj_ids: dict[tuple[float, float], int] = {}
        for page in self.pages:
            for key in page._gstates:
                if key not in gs_obj_ids:
                    ca, CA = key
                    gs_obj_ids[key] = add_obj(
                        f"<< /Type /ExtGState /ca {_fmt(ca)} /CA {_fmt(CA)} >>".encode("ascii")
                    )

        page_obj_ids: list[int] = []
        for page in self.pages:
            # Image XObjects for this page
            xobj_entries: list[str] = []
            for img in page._images:
                smask_ref = ""
                if img.smask_data is not None:
                    sm_id = add_obj(
                        (
                            f"<< /Type /XObject /Subtype /Image /Width {img.width} /Height {img.height} "
                            f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode "
                            f"/Length {len(img.smask_data)} >>\nstream\n"
                        ).encode("ascii")
                        + img.smask_data
                        + b"\nendstream"
                    )
                    smask_ref = f" /SMask {sm_id} 0 R"
                im_id = add_obj(
                    (
                        f"<< /Type /XObject /Subtype /Image /Width {img.width} /Height {img.height} "
                        f"/ColorSpace {img.color_space} /BitsPerComponent {img.bits} "
                        f"/Filter {img.filter_name}{smask_ref} /Length {len(img.data)} >>\nstream\n"
                    ).encode("ascii")
                    + img.data
                    + b"\nendstream"
                )
                xobj_entries.append(f"/{img.name} {im_id} 0 R")

            # Content stream
            raw_stream = b"\n".join(page._ops)
            comp_stream = zlib.compress(raw_stream, 6)
            content_id = add_obj(
                f"<< /Filter /FlateDecode /Length {len(comp_stream)} >>\nstream\n".encode("ascii")
                + comp_stream
                + b"\nendstream"
            )

            # Page resource dict
            res_parts: list[str] = []
            if page._fonts:
                f_str = " ".join(
                    f"/{alias} {font_obj_ids[pdf_font]} 0 R"
                    for pdf_font, alias in page._fonts.items()
                )
                res_parts.append(f"/Font << {f_str} >>")
            if page._gstates:
                g_str = " ".join(
                    f"/{alias} {gs_obj_ids[key]} 0 R"
                    for key, alias in page._gstates.items()
                )
                res_parts.append(f"/ExtGState << {g_str} >>")
            if xobj_entries:
                res_parts.append(f"/XObject << {' '.join(xobj_entries)} >>")

            page_id = add_obj(
                (
                    f"<< /Type /Page /Parent 2 0 R "
                    f"/MediaBox [0 0 {_fmt(page.width)} {_fmt(page.height)}] "
                    f"/Resources << {' '.join(res_parts)} >> "
                    f"/Contents {content_id} 0 R >>"
                ).encode("ascii")
            )
            page_obj_ids.append(page_id)

        # Info dict
        info_fields = [b"/Producer (Blueprint Studio PDFWriter)"]
        if self.title:
            info_fields.append(b"/Title (" + _encode_winansi(self.title) + b")")
        if self.author:
            info_fields.append(b"/Author (" + _encode_winansi(self.author) + b")")
        info_id = add_obj(b"<< " + b" ".join(info_fields) + b" >>")

        # Fill Catalog & Pages
        kids = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
        objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_ids)} >>".encode("ascii")

        # Serialize PDF with exact byte offsets
        buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]
        for idx, body in enumerate(objects, start=1):
            offsets.append(len(buf))
            buf.extend(f"{idx} 0 obj\n".encode("ascii"))
            buf.extend(body)
            buf.extend(b"\nendobj\n")

        xref_pos = len(buf)
        buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        buf.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        buf.extend(
            (
                f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {info_id} 0 R >>\n"
                f"startxref\n{xref_pos}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(buf)

"""Optional TrueType/OpenType font embedding for the PDF writer.

The default PDF writer uses the Standard 14 fonts. For a small allowlist of
font families we can do better: resolve a local font, convert CFF/OpenType
outlines to TrueType when necessary, and embed it as a WinAnsi TrueType font.

Font resolution is best-effort. Missing font files, missing fontTools, or a
conversion failure fall back to the writer's normal Standard 14 mapping; they
never block a build.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Family name (lowercased) -> (regular token, bold token, italic token, bold-italic token)
CUSTOM_FONT_FAMILIES: dict[str, tuple[str, str, str, str]] = {
    "century new gothic": (
        "CenturyNewGothic-Book",
        "CenturyNewGothic-Demi",
        "CenturyNewGothic-BookOblique",
        "CenturyNewGothic-DemiOblique",
    ),
    "century gothic": (
        "CenturyNewGothic-Book",
        "CenturyNewGothic-Demi",
        "CenturyNewGothic-BookOblique",
        "CenturyNewGothic-DemiOblique",
    ),
    "urw gothic": (
        "CenturyNewGothic-Book",
        "CenturyNewGothic-Demi",
        "CenturyNewGothic-BookOblique",
        "CenturyNewGothic-DemiOblique",
    ),
}

_TOKEN_SOURCES: dict[str, dict[str, object]] = {
    "CenturyNewGothic-Book": {
        "style": "Book",
        "linux": "/usr/share/fonts/opentype/urw-base35/URWGothic-Book.otf",
        "windows": r"C:\Windows\Fonts\GOTHIC.TTF",
    },
    "CenturyNewGothic-Demi": {
        "style": "Demi",
        "linux": "/usr/share/fonts/opentype/urw-base35/URWGothic-Demi.otf",
        "windows": r"C:\Windows\Fonts\GOTHICB.TTF",
    },
    "CenturyNewGothic-BookOblique": {
        "style": "Book Oblique",
        "linux": "/usr/share/fonts/opentype/urw-base35/URWGothic-BookOblique.otf",
        "windows": r"C:\Windows\Fonts\GOTHICI.TTF",
    },
    "CenturyNewGothic-DemiOblique": {
        "style": "Demi Oblique",
        "linux": "/usr/share/fonts/opentype/urw-base35/URWGothic-DemiOblique.otf",
        "windows": r"C:\Windows\Fonts\GOTHICBI.TTF",
    },
}

_FONT_CACHE: dict[str, "EmbeddedFont | None"] = {}
_AVAILABLE_CACHE: dict[str, bool] = {}


@dataclass(frozen=True)
class EmbeddedFont:
    token: str
    base_name: str
    ttf_data: bytes
    widths: tuple[int, ...]
    units_per_em: int
    bbox: tuple[int, int, int, int]
    ascent: int
    descent: int
    cap_height: int
    flags: int
    italic_angle: int


def _find_font_file(token: str) -> Path | None:
    source = _TOKEN_SOURCES.get(token)
    if not source:
        return None
    style = str(source["style"])
    # Prefer an installed exact family; fontconfig otherwise returns an arbitrary
    # fallback, so verify the matched filename before accepting it.
    fc_match = shutil.which("fc-match")
    if fc_match:
        try:
            matched = subprocess.check_output(
                [fc_match, "-f", "%{file}", f"Century New Gothic:style={style}"],
                text=True,
                timeout=5,
            ).strip()
            candidate = Path(matched)
            lowered = candidate.name.lower()
            if candidate.is_file() and ("century" in lowered or "gothic" in lowered):
                return candidate
        except Exception:
            pass
    for key in ("linux", "windows"):
        candidate = Path(str(source[key]))
        if candidate.is_file():
            return candidate
    return None


def _convert_to_ttf(path: Path) -> bytes | None:
    """Return TrueType bytes, converting CFF/OpenType outlines when needed."""
    try:
        if path.suffix.lower() == ".ttf":
            return path.read_bytes()
        from fontTools.pens.cu2quPen import Cu2QuPen
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        from fontTools.ttLib import TTFont, newTable

        font = TTFont(path)
        if font.sfntVersion == "\x00\x01\x00\x00" and "glyf" in font:
            return path.read_bytes()
        glyph_order = font.getGlyphOrder()
        glyph_set = font.getGlyphSet()
        glyf = newTable("glyf")
        glyf.glyphOrder = glyph_order
        glyf.glyphs = {}
        for name in glyph_order:
            pen = TTGlyphPen(glyph_set)
            converter = Cu2QuPen(pen, max_err=1.0, reverse_direction=True)
            glyph_set[name].draw(converter)
            glyf[name] = pen.glyph()
        font["glyf"] = glyf
        font["loca"] = newTable("loca")
        if "CFF " in font:
            del font["CFF "]
        font.sfntVersion = "\x00\x01\x00\x00"
        output = io.BytesIO()
        font.save(output)
        return output.getvalue()
    except Exception:
        return None


def _cached_ttf(path: Path) -> bytes | None:
    try:
        cache_root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        cache_dir = cache_root / "blueprint_studio" / "fonts"
        cache_dir.mkdir(parents=True, exist_ok=True)
        stat = path.stat()
        cache_path = cache_dir / f"{path.stem}-{stat.st_size}-{int(stat.st_mtime)}.ttf"
        if cache_path.is_file():
            return cache_path.read_bytes()
        data = _convert_to_ttf(path)
        if data:
            cache_path.write_bytes(data)
        return data
    except Exception:
        return _convert_to_ttf(path)


def _cp1252_width(font: object, cmap: dict[int, str], code: int) -> int:
    try:
        char = bytes([code]).decode("cp1252")
    except Exception:
        return 0
    glyph_name = cmap.get(ord(char))
    if glyph_name is None:
        return 0
    try:
        return int(font["hmtx"].metrics[glyph_name][0])  # type: ignore[index]
    except Exception:
        return 0


def _build_embedded_font(token: str, path: Path) -> EmbeddedFont | None:
    data = _cached_ttf(path)
    if not data:
        return None
    try:
        from fontTools.ttLib import TTFont

        font = TTFont(io.BytesIO(data))
        units = int(font["head"].unitsPerEm)
        cmap = font.getBestCmap() or {}
        widths = tuple(
            max(0, round(_cp1252_width(font, cmap, code) * 1000 / max(1, units)))
            for code in range(256)
        )
        head = font["head"]
        hhea = font["hhea"]
        try:
            cap_height = int(font["OS/2"].sCapHeight)
        except Exception:
            cap_height = int(hhea.ascent)
        italic = "oblique" in token.lower()
        return EmbeddedFont(
            token=token,
            base_name=token,
            ttf_data=data,
            widths=widths,
            units_per_em=units,
            bbox=(
                round(head.xMin * 1000 / units),
                round(head.yMin * 1000 / units),
                round(head.xMax * 1000 / units),
                round(head.yMax * 1000 / units),
            ),
            ascent=round(hhea.ascent * 1000 / units),
            descent=round(hhea.descent * 1000 / units),
            cap_height=round(cap_height * 1000 / units),
            flags=32 | (64 if italic else 0),
            italic_angle=-12 if italic else 0,
        )
    except Exception:
        return None


def is_custom_font(token: str) -> bool:
    return token in _TOKEN_SOURCES


def get_embedded_font(token: str) -> EmbeddedFont | None:
    if token in _FONT_CACHE:
        return _FONT_CACHE[token]
    path = _find_font_file(token)
    font = _build_embedded_font(token, path) if path is not None else None
    _FONT_CACHE[token] = font
    _AVAILABLE_CACHE[token] = font is not None
    return font


def custom_font_available(token: str) -> bool:
    if token in _AVAILABLE_CACHE:
        return _AVAILABLE_CACHE[token]
    return get_embedded_font(token) is not None

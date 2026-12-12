"""Figma starting-point importer for Blueprint Studio.

Supports:
1. Local ``.fig`` files (raw ``fig-kiwi`` / ``fig-jam.`` streams and ZIP containers
   holding ``canvas.fig``) via a bounded, pure-Python Kiwi binary decoder.
2. Figma-exported ``.svg`` files via stdlib ``xml.etree.ElementTree`` (with
   transform support, editable text, and self-contained SVG image fallbacks for
   complex paths).
3. Figma REST API file JSON (either exported ``.json`` or fetched live via
   ``https://api.figma.com/v1/files/<key>`` using a personal access token that
   is never logged or persisted).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
import struct
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
import zlib
from collections import Counter
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .model import (
    default_theme,
    iter_all_frames,
    normalize_blueprint,
    normalize_hex,
    relative_luminance,
    rgb_to_hex,
    slugify,
)

# ---------------------------------------------------------------------------
# Limits & constants
# ---------------------------------------------------------------------------

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
FIG_MAGICS = (b"fig-kiwi", b"fig-jam.")

MAX_FIG_DECOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MiB per segment
MAX_KIWI_TYPES = 4096
MAX_KIWI_FIELDS = 4096
MAX_KIWI_ARRAY_LEN = 200_000
MAX_KIWI_DEPTH = 64
MAX_KIWI_OBJECTS = 250_000
MAX_FIGMA_NODES = 10_000
MAX_SVG_BYTES = 10 * 1024 * 1024
MAX_SVG_NODES = 10_000
MAX_SVG_DEPTH = 64
MAX_API_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_EMBED_BYTES = 2_500_000
MAX_FIGMA_ASSET_BYTES = 8_000_000
MAX_FIGMA_IMAGE_FILLS = 64
MAX_FIGMA_NODE_RENDERS = 64
MAX_FIGMA_TOTAL_EMBED_BYTES = 15_000_000
MAX_FIGMA_REFERENCE_BYTES = 64_000_000
FIGMA_IMAGE_BATCH_SIZE = 25
_RASTER_FALLBACK_TYPES = frozenset(
    {"VECTOR", "BOOLEAN_OPERATION", "STAR", "POLYGON", "REGULAR_POLYGON"}
)
_FIGMA_ASSET_EXACT_HOSTS = frozenset(
    {"s3-alpha-sig.figma.com", "figma-alpha-api.s3.amazonaws.com"}
)
_FIGMA_ASSET_HOST_RE = re.compile(r"^figma-alpha-api\.s3[.-][a-z0-9.-]+\.amazonaws\.com$")

_KIWI_PRIMITIVES = ("bool", "byte", "int", "uint", "float", "string", "int64", "uint64")
_KIWI_KIND_ENUM = 0
_KIWI_KIND_STRUCT = 1
_KIWI_KIND_MESSAGE = 2

_FIGMA_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_FIGMA_URL_PREFIXES = frozenset({"file", "design", "board", "proto", "slides"})
_FIGMA_HOSTS = frozenset({"figma.com", "www.figma.com"})

_SVG_ENTITY_RE = re.compile(rb"<!\s*ENTITY\b", re.IGNORECASE)
_SVG_DOCTYPE_RE = re.compile(rb"<!\s*DOCTYPE\b[^>]*>", re.IGNORECASE | re.DOTALL)
_SVG_TRANSFORM_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")
_SVG_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_RGB_FUNC_RE = re.compile(r"^rgba?\(\s*([0-9.]+%?)\s*,\s*([0-9.]+%?)\s*,\s*([0-9.]+%?)(?:\s*,\s*([0-9.]+))?\s*\)$", re.IGNORECASE)

_CSS_NAMED_COLORS: dict[str, str] = {
    "black": "#000000",
    "white": "#FFFFFF",
    "red": "#FF0000",
    "green": "#008000",
    "blue": "#0000FF",
    "yellow": "#FFFF00",
    "cyan": "#00FFFF",
    "magenta": "#FF00FF",
    "gray": "#808080",
    "grey": "#808080",
    "silver": "#C0C0C0",
    "navy": "#000080",
    "teal": "#008080",
    "purple": "#800080",
    "orange": "#FFA500",
    "maroon": "#800000",
    "olive": "#808000",
    "lime": "#00FF00",
    "aqua": "#00FFFF",
    "fuchsia": "#FF00FF",
    "pink": "#FFC0CB",
    "gold": "#FFD700",
    "indigo": "#4B0082",
    "violet": "#EE82EE",
    "coral": "#FF7F50",
    "crimson": "#DC143C",
    "slategray": "#708090",
    "slategrey": "#708090",
    "lightgray": "#D3D3D3",
    "lightgrey": "#D3D3D3",
    "darkgray": "#A9A9A9",
    "darkgrey": "#A9A9A9",
}

_TOP_FRAME_TYPES = frozenset({"FRAME", "COMPONENT", "SYMBOL", "INSTANCE", "SECTION", "COMPONENT_SET"})
_CONTAINER_TYPES = frozenset({"FRAME", "COMPONENT", "SYMBOL", "INSTANCE", "GROUP", "SECTION", "COMPONENT_SET"})
_UNSUPPORTED_NODE_TYPES = frozenset(
    {
        "VECTOR",
        "BOOLEAN_OPERATION",
        "STAR",
        "POLYGON",
        "REGULAR_POLYGON",
        "SLICE",
        "STICKY",
        "CONNECTOR",
        "SHAPE_WITH_TEXT",
        "WASHI_TAPE",
        "WIDGET",
        "EMBED",
        "LINK_UNFURL",
        "STAMP",
        "HIGHLIGHT",
        "TABLE",
        "TABLE_CELL",
        "CODE_BLOCK",
    }
)


class FigmaImportError(ValueError):
    """Raised when a Figma file, SVG, or API response cannot be decoded or imported."""


# ---------------------------------------------------------------------------
# Shared Blueprint node/frame helpers
# ---------------------------------------------------------------------------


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
        "strokeWidth": 0,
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
    *,
    role: str = "slide",
    preset: str = "custom",
    fill: str = "token:background",
    clip: bool = True,
    notes: str = "",
) -> dict[str, Any]:
    return {
        "id": _uid("f"),
        "type": "frame",
        "name": name or "Frame",
        "x": round(x, 2),
        "y": round(y, 2),
        "w": max(1, round(w, 2)),
        "h": max(1, round(h, 2)),
        "fill": fill,
        "role": role,
        "preset": preset,
        "clip": bool(clip),
        "notes": notes,
        "visible": True,
        "locked": False,
        "export": {"pdf": True, "pptx": True, "docx": True, "html": True, "xlsx": True},
        "children": [],
    }


def _guess_frame_role_preset(w: float, h: float) -> tuple[str, str]:
    if abs(w - 1280) <= 40 and abs(h - 720) <= 40:
        return "slide", "slide-16x9"
    if abs(w - 960) <= 40 and abs(h - 720) <= 40:
        return "slide", "slide-4x3"
    if abs(w - 816) <= 30 and abs(h - 1056) <= 30:
        return "page", "letter"
    if abs(w - 794) <= 30 and abs(h - 1123) <= 30:
        return "page", "a4"
    if w <= 460 and h >= 600:
        return "web", "mobile"
    if w >= 1200 and h > 800:
        return "web", "web"
    if h > w * 1.15:
        return "page", "custom"
    return "slide", "custom"


def _guess_image_mime(raw: bytes) -> str:
    if raw.startswith(b"\x89PNG"):
        return "image/png"
    if raw.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if raw.startswith(b"GIF8"):
        return "image/gif"
    if raw.startswith(b"RIFF") and b"WEBP" in raw[:16]:
        return "image/webp"
    if raw.lstrip().startswith(b"<svg") or b"<svg" in raw[:256]:
        return "image/svg+xml"
    return "image/png"


def _to_data_url(raw: bytes, mime: str | None = None) -> str:
    m = mime or _guess_image_mime(raw)
    return f"data:{m};base64,{base64.b64encode(raw).decode('ascii')}"


def _blob_bytes(blob: Any) -> bytes | None:
    """Return raw bytes from a Kiwi blob record."""
    if isinstance(blob, dict):
        blob = blob.get("bytes")
    if isinstance(blob, list):
        try:
            return bytes(blob)
        except (TypeError, ValueError):
            return None
    if isinstance(blob, (bytes, bytearray)):
        return bytes(blob)
    return None


def _commands_blob_to_path(data: bytes | None) -> str | None:
    """Decode Figma's commandsBlob into an SVG path string."""
    if not data:
        return None
    pos = 0
    parts: list[str] = []
    while pos < len(data):
        cmd = data[pos]
        pos += 1
        if cmd == 0:
            continue
        if cmd == 3:
            parts.append("Z")
            continue
        width = {1: 8, 2: 8, 4: 24}.get(cmd)
        if width is None or pos + width > len(data):
            break
        values = struct.unpack_from("<" + "f" * (width // 4), data, pos)
        pos += width
        if cmd == 1:
            parts.append(f"M {values[0]:.2f} {values[1]:.2f}")
        elif cmd == 2:
            parts.append(f"L {values[0]:.2f} {values[1]:.2f}")
        else:
            parts.append("C " + " ".join(f"{value:.2f}" for value in values))
    return " ".join(parts) if parts else None


def _vector_network_to_path(data: bytes | None) -> str | None:
    """Decode Figma's editable vectorNetworkBlob into an SVG path string."""
    if not data or len(data) < 12:
        return None
    vertex_count, segment_count, region_count = struct.unpack_from("<III", data, 0)
    if vertex_count == 0 or segment_count == 0:
        return None
    if vertex_count > 100_000 or segment_count > 200_000 or region_count > 10_000:
        return None
    pos = 12
    vertices: list[tuple[float, float]] = []
    for _ in range(vertex_count):
        if pos + 12 > len(data):
            return None
        pos += 4
        x, y = struct.unpack_from("<ff", data, pos)
        pos += 8
        vertices.append((x, y))
    segments: list[tuple[int, float, float, int, float, float]] = []
    for _ in range(segment_count):
        if pos + 28 > len(data):
            return None
        pos += 4
        start, = struct.unpack_from("<I", data, pos)
        pos += 4
        tsx, tsy = struct.unpack_from("<ff", data, pos)
        pos += 8
        end, = struct.unpack_from("<I", data, pos)
        pos += 4
        tex, tey = struct.unpack_from("<ff", data, pos)
        pos += 8
        if start >= vertex_count or end >= vertex_count:
            return None
        segments.append((start, tsx, tsy, end, tex, tey))
    loops: list[list[int]] = []
    for _ in range(region_count):
        if pos + 8 > len(data):
            break
        pos += 4
        loop_count, = struct.unpack_from("<I", data, pos)
        pos += 4
        for _ in range(loop_count):
            if pos + 4 > len(data):
                break
            index_count, = struct.unpack_from("<I", data, pos)
            pos += 4
            loop: list[int] = []
            for _ in range(index_count):
                if pos + 4 > len(data):
                    break
                index, = struct.unpack_from("<I", data, pos)
                pos += 4
                loop.append(index)
            loops.append(loop)

    def segment_path(segment: tuple[int, float, float, int, float, float]) -> str:
        start, tsx, tsy, end, tex, tey = segment
        x0, y0 = vertices[start]
        x1, y1 = vertices[end]
        if abs(tsx) > 0.001 or abs(tsy) > 0.001 or abs(tex) > 0.001 or abs(tey) > 0.001:
            return (
                f"C {x0 + tsx:.2f} {y0 + tsy:.2f} "
                f"{x1 + tex:.2f} {y1 + tey:.2f} {x1:.2f} {y1:.2f}"
            )
        return f"L {x1:.2f} {y1:.2f}"

    parts: list[str] = []
    if loops:
        for loop in loops:
            for index, segment_index in enumerate(loop):
                if segment_index >= len(segments):
                    continue
                segment = segments[segment_index]
                if index == 0:
                    x0, y0 = vertices[segment[0]]
                    parts.append(f"M {x0:.2f} {y0:.2f}")
                parts.append(segment_path(segment))
            parts.append("Z")
    else:
        for index, segment in enumerate(segments):
            if index == 0 or (parts and parts[-1] == "Z"):
                x0, y0 = vertices[segment[0]]
                parts.append(f"M {x0:.2f} {y0:.2f}")
            parts.append(segment_path(segment))
    return " ".join(parts) if parts else None


def _svg_fill_for_paints(
    paints: Any,
    defs: list[str] | None = None,
    id_prefix: str = "paint",
) -> tuple[str, float] | None:
    """Return (fill color or gradient URL, opacity) for a paint list."""
    if not isinstance(paints, list) or not paints:
        return "#000000", 1.0
    visible = [paint for paint in paints if isinstance(paint, dict) and paint.get("visible") is not False]
    if not visible:
        return None
    for paint in visible:
        ptype = str(paint.get("type") or "").upper()
        try:
            paint_opacity = max(0.0, min(1.0, float(paint.get("opacity", 1.0) or 1.0)))
        except (TypeError, ValueError):
            paint_opacity = 1.0
        if ptype == "SOLID":
            hex_color, alpha = _rgba_dict_to_hex(paint.get("color"))
            return hex_color or "#000000", round(paint_opacity * alpha, 4)
        if ptype.startswith("GRADIENT"):
            if defs is not None and ptype in {"GRADIENT_LINEAR", "GRADIENT_RADIAL"}:
                gradient_id = f"{id_prefix}{len(defs)}"
                gradient = _svg_gradient_def(paint, gradient_id, ptype)
                if gradient:
                    defs.append(gradient)
                    return f"url(#{gradient_id})", paint_opacity
            stops = paint.get("stops") or paint.get("gradientStops") or []
            if isinstance(stops, list) and stops and isinstance(stops[0], dict):
                hex_color, alpha = _rgba_dict_to_hex(stops[0].get("color"))
                return hex_color or "#000000", round(paint_opacity * alpha, 4)
            return "#000000", paint_opacity
    return None


def _svg_gradient_def(paint: dict[str, Any], gradient_id: str, ptype: str) -> str | None:
    """Build an SVG gradient definition from a Figma paint."""
    stops = paint.get("stops") or paint.get("gradientStops") or []
    if not isinstance(stops, list) or not stops:
        return None
    stop_xml: list[str] = []
    for stop in stops:
        if not isinstance(stop, dict):
            continue
        hex_color, alpha = _rgba_dict_to_hex(stop.get("color"))
        try:
            position = max(0.0, min(1.0, float(stop.get("position", 0) or 0)))
        except (TypeError, ValueError):
            position = 0.0
        stop_xml.append(
            f'<stop offset="{position:.4f}" stop-color="{hex_color or "#000000"}" '
            f'stop-opacity="{alpha:.4f}"/>'
        )
    if not stop_xml:
        return None
    matrix = paint.get("transform") if isinstance(paint.get("transform"), dict) else {}
    try:
        m00 = float(matrix.get("m00", 1.0))
        m01 = float(matrix.get("m01", 0.0))
        m02 = float(matrix.get("m02", 0.0))
        m10 = float(matrix.get("m10", 0.0))
        m11 = float(matrix.get("m11", 1.0))
        m12 = float(matrix.get("m12", 0.0))
    except (TypeError, ValueError):
        m00, m01, m02, m10, m11, m12 = 1.0, 0.0, 0.0, 0.0, 1.0, 0.0
    determinant = m00 * m11 - m01 * m10
    transform_attr = ""
    if abs(determinant) > 1e-8:
        inv00 = m11 / determinant
        inv01 = -m01 / determinant
        inv10 = -m10 / determinant
        inv11 = m00 / determinant
        inv02 = (m01 * m12 - m11 * m02) / determinant
        inv12 = (m10 * m02 - m00 * m12) / determinant
        transform_attr = (
            f' gradientTransform="matrix({inv00:.5f} {inv10:.5f} '
            f'{inv01:.5f} {inv11:.5f} {inv02:.5f} {inv12:.5f})"'
        )
    stops_xml = "".join(stop_xml)
    if ptype == "GRADIENT_RADIAL":
        return (
            f'<radialGradient id="{gradient_id}" cx="0.5" cy="0.5" r="0.5" '
            f'gradientUnits="objectBoundingBox"{transform_attr}>{stops_xml}</radialGradient>'
        )
    return (
        f'<linearGradient id="{gradient_id}" x1="0" y1="0" x2="1" y2="0" '
        f'gradientUnits="objectBoundingBox"{transform_attr}>{stops_xml}</linearGradient>'
    )


def _style_paints(node: dict[str, Any], style_id: Any, key: str) -> Any:
    """Resolve a fill/stroke paint list from a vector style override."""
    if style_id:
        vector_data = node.get("vectorData") if isinstance(node.get("vectorData"), dict) else {}
        for entry in vector_data.get("styleOverrideTable") or []:
            if isinstance(entry, dict) and entry.get("styleID") == style_id:
                paints = entry.get(key)
                if paints is not None:
                    return paints
    return node.get(key) or []


def _fig_node_svg(node: dict[str, Any], blobs: list[Any]) -> tuple[str, float, float] | None:
    """Build an SVG for a .fig vector node from its pre-baked/network geometry."""
    size = node.get("size") if isinstance(node.get("size"), dict) else {}
    width = float(size.get("x", 0) or 0)
    height = float(size.get("y", 0) or 0)
    if width <= 0 and height <= 0:
        return None
    # Hairline vector strokes can have one zero dimension. Keep a 1px SVG
    # viewport so CairoSVG still rasterizes them.
    width = max(1.0, width)
    height = max(1.0, height)
    fill_paths: list[str] = []
    stroke_paths: list[str] = []
    defs: list[str] = []

    for geometry in node.get("fillGeometry") or []:
        if not isinstance(geometry, dict):
            continue
        blob_index = geometry.get("commandsBlob")
        if not isinstance(blob_index, int) or not (0 <= blob_index < len(blobs)):
            continue
        path = _commands_blob_to_path(_blob_bytes(blobs[blob_index]))
        if not path:
            continue
        fill = _svg_fill_for_paints(
            _style_paints(node, geometry.get("styleID"), "fillPaints"),
            defs,
            "fill",
        )
        if fill is None:
            continue
        color, opacity = fill
        rule = "evenodd" if str(geometry.get("windingRule") or "").upper() in {"ODD", "EVENODD"} else "nonzero"
        fill_paths.append(
            f'<path d="{path}" fill="{color}" fill-opacity="{opacity:.3f}" fill-rule="{rule}"/>'
        )

    for geometry in node.get("strokeGeometry") or []:
        if not isinstance(geometry, dict):
            continue
        blob_index = geometry.get("commandsBlob")
        if not isinstance(blob_index, int) or not (0 <= blob_index < len(blobs)):
            continue
        path = _commands_blob_to_path(_blob_bytes(blobs[blob_index]))
        if not path:
            continue
        stroke = _svg_fill_for_paints(
            _style_paints(node, geometry.get("styleID"), "strokePaints"),
            defs,
            "stroke",
        )
        if stroke is None:
            continue
        color, opacity = stroke
        stroke_paths.append(f'<path d="{path}" fill="{color}" fill-opacity="{opacity:.3f}"/>')

    if not fill_paths and not stroke_paths:
        vector_data = node.get("vectorData") if isinstance(node.get("vectorData"), dict) else {}
        blob_index = vector_data.get("vectorNetworkBlob")
        if isinstance(blob_index, int) and 0 <= blob_index < len(blobs):
            path = _vector_network_to_path(_blob_bytes(blobs[blob_index]))
            if path:
                fill = _svg_fill_for_paints(node.get("fillPaints"), defs, "fill")
                if fill is not None:
                    color, opacity = fill
                    fill_paths.append(
                        f'<path d="{path}" fill="{color}" fill-opacity="{opacity:.3f}" fill-rule="evenodd"/>'
                    )
                stroke = _svg_fill_for_paints(node.get("strokePaints"), defs, "stroke")
                if stroke is not None:
                    color, opacity = stroke
                    try:
                        stroke_width = max(0.25, float(node.get("strokeWeight", 1.0) or 1.0))
                    except (TypeError, ValueError):
                        stroke_width = 1.0
                    cap = str(node.get("strokeCap") or "").upper()
                    join = str(node.get("strokeJoin") or "").upper()
                    line_cap = "round" if cap == "ROUND" else ("square" if cap == "SQUARE" else "butt")
                    line_join = "round" if join == "ROUND" else ("bevel" if join == "BEVEL" else "miter")
                    stroke_paths.append(
                        f'<path d="{path}" fill="none" stroke="{color}" stroke-opacity="{opacity:.3f}" '
                        f'stroke-width="{stroke_width:.2f}" stroke-linecap="{line_cap}" stroke-linejoin="{line_join}"/>'
                    )

    if not fill_paths and not stroke_paths:
        return None
    vector_data = node.get("vectorData") if isinstance(node.get("vectorData"), dict) else {}
    normalized = vector_data.get("normalizedSize") if isinstance(vector_data.get("normalizedSize"), dict) else {}
    try:
        norm_w = float(normalized.get("x", 0) or 0)
        norm_h = float(normalized.get("y", 0) or 0)
    except (TypeError, ValueError):
        norm_w = norm_h = 0.0
    view_w = norm_w if norm_w > width + 0.5 else width
    view_h = norm_h if norm_h > height + 0.5 else height
    view_w = max(0.5, view_w)
    view_h = max(0.5, view_h)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.2f}" height="{height:.2f}" '
        f'viewBox="0 0 {view_w:.2f} {view_h:.2f}">'
        + (f"<defs>{''.join(defs)}</defs>" if defs else "")
        + "".join(fill_paths + stroke_paths)
        + "</svg>"
    )
    return svg, width, height


def _svg_to_png(svg: str | bytes, width: float = 0, height: float = 0) -> bytes | None:
    """Rasterize an SVG to a bounded PNG using CairoSVG when available."""
    try:
        import cairosvg
    except ImportError:
        return None
    try:
        svg_bytes = svg.encode("utf-8") if isinstance(svg, str) else svg
        kwargs: dict[str, Any] = {"bytestring": svg_bytes}
        if width > 0 and height > 0:
            scale = min(2.0, 2048.0 / max(width, height))
            if width * height * scale * scale > 4_000_000:
                scale = (4_000_000 / (width * height)) ** 0.5
            scale = max(0.0001, scale)
            kwargs["output_width"] = max(1, int(round(width * scale)))
            kwargs["output_height"] = max(1, int(round(height * scale)))
        else:
            kwargs["output_width"] = 2048
            kwargs["output_height"] = 2048
        return cairosvg.svg2png(**kwargs)
    except Exception:
        return None


def _rgba_dict_to_hex(color: Any) -> tuple[str | None, float]:
    """Convert a Figma ``{r, g, b, a}`` (0..1 floats) dict into ``(#RRGGBB, alpha)``."""
    if not isinstance(color, dict):
        return None, 1.0
    try:
        r = float(color.get("r", 0.0))
        g = float(color.get("g", 0.0))
        b = float(color.get("b", 0.0))
        a = float(color.get("a", 1.0))
    except (TypeError, ValueError):
        return None, 1.0
    hx = rgb_to_hex(round(max(0.0, min(1.0, r)) * 255), round(max(0.0, min(1.0, g)) * 255), round(max(0.0, min(1.0, b)) * 255))
    return hx, max(0.0, min(1.0, a))


def _is_neutral_hex(hx: str) -> bool:
    r = int(hx[1:3], 16)
    g = int(hx[3:5], 16)
    b = int(hx[5:7], 16)
    return max(r, g, b) - min(r, g, b) < 22


def _build_figma_theme(
    name: str,
    color_counts: Counter[str],
    font_counts: Counter[str],
    *,
    source_label: str,
) -> dict[str, Any]:
    theme = default_theme()
    theme["id"] = slugify(f"{name}_theme", default="figma_theme")
    theme["name"] = f"{name} Theme"
    theme["description"] = f"Starter theme derived from Figma source ({source_label})."
    theme["sources"] = [{"file": source_label, "kind": "figma"}]

    ranked_colors = [c for c, _ in color_counts.most_common()]
    chromatic = [c for c in ranked_colors if not _is_neutral_hex(c)]
    neutrals = [c for c in ranked_colors if _is_neutral_hex(c)]

    if chromatic:
        theme["colors"]["primary"] = chromatic[0]
        theme["colors"]["accent1"] = chromatic[0]
        if len(chromatic) > 1:
            theme["colors"]["secondary"] = chromatic[1]
            theme["colors"]["accent2"] = chromatic[1]
            theme["colors"]["hyperlink"] = chromatic[1]
        for idx, col in enumerate(chromatic[:6], start=1):
            theme["colors"][f"accent{idx}"] = col
        palette = list(chromatic[:6])
        for fallback in default_theme()["chartPalette"]:
            if len(palette) >= 6:
                break
            if fallback not in palette:
                palette.append(fallback)
        theme["chartPalette"] = palette

    light_neutrals = [c for c in neutrals if relative_luminance(c) >= 0.85]
    dark_neutrals = [c for c in neutrals if relative_luminance(c) <= 0.25]
    if light_neutrals:
        theme["colors"]["background"] = light_neutrals[0]
        theme["colors"]["light1"] = light_neutrals[0]
    if dark_neutrals:
        theme["colors"]["text"] = dark_neutrals[0]
        theme["colors"]["dark1"] = dark_neutrals[0]

    ranked_fonts = [f for f, _ in font_counts.most_common() if f and str(f).strip()]
    if ranked_fonts:
        theme["fonts"]["heading"] = ranked_fonts[0]
        theme["fonts"]["body"] = ranked_fonts[0]
        if len(ranked_fonts) > 1:
            # Keep the most common font as body, second as heading if distinct
            theme["fonts"]["body"] = ranked_fonts[0]
            theme["fonts"]["heading"] = ranked_fonts[1]

    return theme


def _count_elements(bp: dict[str, Any]) -> dict[str, int]:
    counts = {"pages": len(bp.get("pages") or []), "frames": 0, "text": 0, "shapes": 0, "images": 0, "groups": 0}

    def _walk(nodes: list[dict[str, Any]]) -> None:
        for n in nodes or []:
            if not isinstance(n, dict):
                continue
            t = str(n.get("type") or "")
            if t == "frame":
                counts["frames"] += 1
            elif t == "text":
                counts["text"] += 1
            elif t == "image":
                counts["images"] += 1
            elif t == "group":
                counts["groups"] += 1
            else:
                counts["shapes"] += 1
            if isinstance(n.get("children"), list):
                _walk(n["children"])

    for pg in bp.get("pages") or []:
        if isinstance(pg, dict):
            _walk(pg.get("nodes") or [])
    return counts


# ---------------------------------------------------------------------------
# 1. Pure-Python .fig container & Kiwi binary decoder
# ---------------------------------------------------------------------------


def _decompress_zstd(compressed: bytes, *, max_bytes: int) -> bytes:
    """Decompress a zstd frame using Python 3.14+ ``compression.zstd`` or ``zstandard``."""
    try:
        from compression import zstd as std_zstd  # type: ignore[import-not-found]
    except ImportError:
        std_zstd = None

    if std_zstd is not None:
        try:
            decomp = std_zstd.ZstdDecompressor()
            out = decomp.decompress(compressed, max_length=max_bytes + 1)
            if len(out) > max_bytes or not decomp.eof:
                raise FigmaImportError(f"Decompressed zstd segment exceeds {max_bytes} bytes.")
            return out
        except FigmaImportError:
            raise
        except Exception as exc:
            raise FigmaImportError(f"Failed to decompress zstd segment: {exc}") from exc

    try:
        import zstandard  # type: ignore[import-not-found]
    except ImportError as exc:
        raise FigmaImportError(
            "This .fig file uses zstd compression; install 'zstandard>=0.22' or use Python 3.14+."
        ) from exc

    try:
        dctx = zstandard.ZstdDecompressor()
        with dctx.stream_reader(io.BytesIO(compressed)) as reader:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = reader.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise FigmaImportError(f"Decompressed zstd segment exceeds {max_bytes} bytes.")
                chunks.append(chunk)
        return b"".join(chunks)
    except FigmaImportError:
        raise
    except Exception as exc:
        raise FigmaImportError(f"Failed to decompress zstd segment: {exc}") from exc


def _decompress_deflate(compressed: bytes, *, max_bytes: int) -> bytes:
    """Decompress a raw DEFLATE stream with an explicit output size cap."""
    try:
        decomp = zlib.decompressobj(-15)
        out = decomp.decompress(compressed, max_bytes + 1)
        if len(out) > max_bytes or decomp.unconsumed_tail:
            raise FigmaImportError(f"Decompressed deflate segment exceeds {max_bytes} bytes.")
        tail = decomp.flush()
        if len(out) + len(tail) > max_bytes:
            raise FigmaImportError(f"Decompressed deflate segment exceeds {max_bytes} bytes.")
        return out + tail
    except FigmaImportError:
        raise
    except zlib.error as exc:
        raise FigmaImportError(f"Failed to decompress deflate segment: {exc}") from exc


def _decompress_segment(compressed: bytes, *, max_bytes: int = MAX_FIG_DECOMPRESSED_BYTES) -> bytes:
    if not compressed:
        raise FigmaImportError("Empty .fig segment.")
    if compressed.startswith(ZSTD_MAGIC):
        return _decompress_zstd(compressed, max_bytes=max_bytes)
    return _decompress_deflate(compressed, max_bytes=max_bytes)


class _KiwiReader:
    """Bounded binary reader for the Kiwi wire format."""

    __slots__ = ("_buf", "_len", "_pos")

    def __init__(self, data: bytes) -> None:
        self._buf = data
        self._len = len(data)
        self._pos = 0

    def _require(self, n: int) -> None:
        if self._pos + n > self._len:
            raise FigmaImportError(
                f"Unexpected end of Kiwi stream at offset {self._pos} (needed {n} byte(s), buffer size {self._len})."
            )

    def byte(self) -> int:
        self._require(1)
        b = self._buf[self._pos]
        self._pos += 1
        return b

    def bool(self) -> bool:
        return self.byte() != 0

    def uint(self) -> int:
        val = 0
        shift = 0
        for _ in range(5):
            b = self.byte()
            val |= (b & 0x7F) << shift
            if b < 0x80:
                return val & 0xFFFFFFFF
            shift += 7
        raise FigmaImportError(f"Malformed 32-bit varuint at offset {self._pos}.")

    def uint64(self) -> int:
        val = 0
        shift = 0
        for _ in range(10):
            b = self.byte()
            val |= (b & 0x7F) << shift
            if b < 0x80:
                return val & 0xFFFFFFFFFFFFFFFF
            shift += 7
        raise FigmaImportError(f"Malformed 64-bit varuint at offset {self._pos}.")

    def int(self) -> int:
        v = self.uint()
        return (v >> 1) ^ -(v & 1)

    def int64(self) -> int:
        v = self.uint64()
        return (v >> 1) ^ -(v & 1)

    def float(self) -> float:
        b0 = self.byte()
        if b0 == 0:
            return 0.0
        self._require(3)
        b1 = self._buf[self._pos]
        b2 = self._buf[self._pos + 1]
        b3 = self._buf[self._pos + 2]
        self._pos += 3
        bits = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
        bits = ((bits << 23) | (bits >> 9)) & 0xFFFFFFFF
        return float(struct.unpack("<f", struct.pack("<I", bits))[0])

    def string(self) -> str:
        end = self._buf.find(b"\x00", self._pos)
        if end < 0:
            raise FigmaImportError(f"Unterminated Kiwi string starting at offset {self._pos}.")
        raw = self._buf[self._pos : end]
        self._pos = end + 1
        return raw.decode("utf-8", errors="replace")


def _decode_kiwi_schema(schema_bytes: bytes) -> list[dict[str, Any]]:
    reader = _KiwiReader(schema_bytes)
    type_count = reader.uint()
    if type_count == 0 or type_count > MAX_KIWI_TYPES:
        raise FigmaImportError(f"Invalid Kiwi schema type count: {type_count}.")

    types: list[dict[str, Any]] = []
    for _ in range(type_count):
        name = reader.string()
        kind = reader.byte()
        if kind not in (_KIWI_KIND_ENUM, _KIWI_KIND_STRUCT, _KIWI_KIND_MESSAGE):
            raise FigmaImportError(f"Invalid Kiwi type kind {kind} for type {name!r}.")
        field_count = reader.uint()
        if field_count > MAX_KIWI_FIELDS:
            raise FigmaImportError(f"Too many Kiwi fields ({field_count}) in type {name!r}.")
        fields_by_id: dict[int, dict[str, Any]] = {}
        fields_order: list[dict[str, Any]] = []
        for _ in range(field_count):
            fname = reader.string()
            ftype = reader.int()
            is_array = reader.bool()
            fval = reader.uint()
            finfo = {"name": fname, "type": ftype, "array": is_array, "value": fval}
            fields_by_id[fval] = finfo
            fields_order.append(finfo)
        types.append(
            {
                "name": name,
                "kind": kind,
                "fields": fields_by_id,
                "order": fields_order,
            }
        )

    # Validate all referenced type indexes up front
    n_types = len(types)
    n_prims = len(_KIWI_PRIMITIVES)
    for tdef in types:
        if tdef["kind"] == _KIWI_KIND_ENUM:
            continue
        for f in tdef["order"]:
            tid = f["type"]
            if tid < 0:
                if (~tid) >= n_prims:
                    raise FigmaImportError(f"Invalid Kiwi primitive type index {tid} on field {tdef['name']}.{f['name']}.")
            elif tid >= n_types:
                raise FigmaImportError(f"Invalid Kiwi type index {tid} on field {tdef['name']}.{f['name']}.")

    return types


class _KiwiDecoder:
    """Bounded Kiwi message decoder."""

    def __init__(self, types: list[dict[str, Any]]) -> None:
        self._types = types
        self._objects = 0

    def _bump_objects(self, count: int = 1) -> None:
        self._objects += count
        if self._objects > MAX_KIWI_OBJECTS:
            raise FigmaImportError(f"Decoded .fig payload exceeds maximum object budget ({MAX_KIWI_OBJECTS}).")

    def decode_root(self, data_bytes: bytes, root_name: str = "Message") -> dict[str, Any]:
        root_type = next((t for t in self._types if t["name"] == root_name), None)
        if root_type is None or root_type["kind"] != _KIWI_KIND_MESSAGE:
            raise FigmaImportError(f"Kiwi schema does not define root message {root_name!r}.")
        reader = _KiwiReader(data_bytes)
        result = self._decode_message(reader, root_type, depth=0)
        node_changes = result.get("nodeChanges")
        if isinstance(node_changes, list) and len(node_changes) > MAX_FIGMA_NODES:
            raise FigmaImportError(
                f"Figma file contains {len(node_changes)} nodeChanges (limit {MAX_FIGMA_NODES})."
            )
        return result

    def _decode_message(self, reader: _KiwiReader, tdef: dict[str, Any], depth: int) -> dict[str, Any]:
        if depth > MAX_KIWI_DEPTH:
            raise FigmaImportError(f"Kiwi decoding exceeded maximum nesting depth ({MAX_KIWI_DEPTH}).")
        self._bump_objects()
        obj: dict[str, Any] = {}
        fields = tdef["fields"]
        while True:
            fid = reader.uint()
            if fid == 0:
                break
            f = fields.get(fid)
            if f is None:
                raise FigmaImportError(f"Unknown Kiwi field id {fid} in message {tdef['name']!r}.")
            obj[f["name"]] = self._decode_value(reader, f["type"], f["array"], depth + 1)
        return obj

    def _decode_struct(self, reader: _KiwiReader, tdef: dict[str, Any], depth: int) -> dict[str, Any]:
        if depth > MAX_KIWI_DEPTH:
            raise FigmaImportError(f"Kiwi decoding exceeded maximum nesting depth ({MAX_KIWI_DEPTH}).")
        self._bump_objects()
        out: dict[str, Any] = {}
        for f in tdef["order"]:
            out[f["name"]] = self._decode_value(reader, f["type"], f["array"], depth + 1)
        return out

    def _decode_enum(self, reader: _KiwiReader, tdef: dict[str, Any]) -> str | int:
        val = reader.uint()
        f = tdef["fields"].get(val)
        return f["name"] if f is not None else val

    def _decode_primitive(self, reader: _KiwiReader, type_id: int) -> Any:
        idx = ~type_id
        if idx < 0 or idx >= len(_KIWI_PRIMITIVES):
            raise FigmaImportError(f"Invalid Kiwi primitive type index: {type_id}.")
        prim = _KIWI_PRIMITIVES[idx]
        if prim == "bool":
            return reader.bool()
        if prim == "byte":
            return reader.byte()
        if prim == "int":
            return reader.int()
        if prim == "uint":
            return reader.uint()
        if prim == "float":
            return reader.float()
        if prim == "string":
            return reader.string()
        if prim == "int64":
            return reader.int64()
        return reader.uint64()

    def _decode_value(self, reader: _KiwiReader, type_id: int, is_array: bool, depth: int) -> Any:
        if depth > MAX_KIWI_DEPTH:
            raise FigmaImportError(f"Kiwi decoding exceeded maximum nesting depth ({MAX_KIWI_DEPTH}).")
        if is_array:
            count = reader.uint()
            if count > MAX_KIWI_ARRAY_LEN:
                raise FigmaImportError(f"Kiwi array length {count} exceeds limit ({MAX_KIWI_ARRAY_LEN}).")
            # Fast path for byte arrays (hashes, command blobs, etc.)
            if type_id == ~1:  # "byte"
                reader._require(count)
                start = reader._pos
                reader._pos += count
                return list(reader._buf[start : start + count])
            return [self._decode_value(reader, type_id, False, depth + 1) for _ in range(count)]

        if type_id < 0:
            return self._decode_primitive(reader, type_id)

        if type_id >= len(self._types):
            raise FigmaImportError(f"Invalid Kiwi type index: {type_id}.")
        tdef = self._types[type_id]
        kind = tdef["kind"]
        if kind == _KIWI_KIND_ENUM:
            return self._decode_enum(reader, tdef)
        if kind == _KIWI_KIND_STRUCT:
            return self._decode_struct(reader, tdef, depth)
        if kind == _KIWI_KIND_MESSAGE:
            return self._decode_message(reader, tdef, depth)
        raise FigmaImportError(f"Unsupported Kiwi type kind: {kind}.")


def _safe_zip_member(name: str) -> bool:
    """Reject path traversal or absolute paths inside a ZIP archive."""
    if not name or name.startswith("/"):
        return False
    parts = Path(name).parts
    return not any(p == ".." for p in parts)


def _extract_fig_container(data: bytes) -> tuple[bytes, dict[str, bytes]]:
    """Return ``(canvas_fig_bytes, embedded_images_by_hex)`` from raw or ZIP ``.fig`` data."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        raise FigmaImportError("Input is empty or too short to be a valid .fig file.")

    raw_bytes = bytes(data)
    images: dict[str, bytes] = {}
    if raw_bytes[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                canvas_info: zipfile.ZipInfo | None = None
                for info in zf.infolist():
                    if not _safe_zip_member(info.filename):
                        raise FigmaImportError(f"Unsafe path inside .fig archive: {info.filename!r}")
                    norm_name = info.filename.lstrip("./")
                    if norm_name == "canvas.fig" and canvas_info is None:
                        canvas_info = info
                    elif norm_name.startswith("images/") and not info.is_dir():
                        key = Path(norm_name).name.lower()
                        if key and info.file_size <= MAX_IMAGE_EMBED_BYTES and len(images) < 128:
                            with zf.open(info, "r") as fp:
                                blob = fp.read(MAX_IMAGE_EMBED_BYTES + 1)
                            if len(blob) <= MAX_IMAGE_EMBED_BYTES:
                                images[key] = blob
                if canvas_info is None:
                    raise FigmaImportError("ZIP .fig archive is missing 'canvas.fig'.")
                if canvas_info.file_size > MAX_FIG_DECOMPRESSED_BYTES:
                    raise FigmaImportError("'canvas.fig' inside archive exceeds maximum allowed size.")
                with zf.open(canvas_info, "r") as fp:
                    canvas_bytes = fp.read(MAX_FIG_DECOMPRESSED_BYTES + 1)
                if len(canvas_bytes) > MAX_FIG_DECOMPRESSED_BYTES:
                    raise FigmaImportError("'canvas.fig' inside archive exceeds maximum allowed size.")
                return canvas_bytes, images
        except FigmaImportError:
            raise
        except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error) as exc:
            raise FigmaImportError(f"Corrupt .fig ZIP archive: {exc}") from exc

    return raw_bytes, images


def decode_fig(data: bytes) -> dict[str, Any]:
    """Decode a Figma ``.fig`` binary (raw ``fig-kiwi`` or ZIP containing ``canvas.fig``).

    Returns the decoded root Kiwi ``Message`` as a plain Python dictionary.
    """
    canvas_bytes, _ = _extract_fig_container(data)
    if len(canvas_bytes) < 12:
        raise FigmaImportError("Truncated .fig header (expected at least 12 bytes).")

    magic = canvas_bytes[:8]
    if magic not in FIG_MAGICS:
        raise FigmaImportError(
            f"Invalid .fig header magic {magic!r}; expected one of {FIG_MAGICS!r}."
        )
    version = struct.unpack_from("<I", canvas_bytes, 8)[0]
    if version == 0 or version > 100_000:
        raise FigmaImportError(f"Unsupported .fig format version: {version}.")

    pos = 12
    segments: list[bytes] = []
    for seg_label in ("schema", "data"):
        if pos + 4 > len(canvas_bytes):
            raise FigmaImportError(f"Truncated .fig {seg_label} segment length at offset {pos}.")
        seg_len = struct.unpack_from("<I", canvas_bytes, pos)[0]
        pos += 4
        if seg_len == 0:
            raise FigmaImportError(f"Empty .fig {seg_label} segment.")
        if pos + seg_len > len(canvas_bytes):
            raise FigmaImportError(
                f"Truncated .fig {seg_label} segment: declared {seg_len} bytes, only {len(canvas_bytes) - pos} available."
            )
        compressed = canvas_bytes[pos : pos + seg_len]
        pos += seg_len
        segments.append(_decompress_segment(compressed, max_bytes=MAX_FIG_DECOMPRESSED_BYTES))

    schema_types = _decode_kiwi_schema(segments[0])
    decoder = _KiwiDecoder(schema_types)
    return decoder.decode_root(segments[1], root_name="Message")


# ---------------------------------------------------------------------------
# 2. Figma Document (REST JSON or decoded .fig Message) -> Blueprint
# ---------------------------------------------------------------------------


def _parse_font_weight_italic(
    style_name: str | None,
    explicit_weight: Any = None,
    explicit_italic: Any = None,
) -> tuple[int, bool]:
    italic = bool(explicit_italic) if explicit_italic is not None else False
    weight = 400
    if explicit_weight is not None:
        try:
            weight = max(100, min(900, int(explicit_weight)))
        except (TypeError, ValueError):
            weight = 400

    s = (style_name or "").lower()
    if s:
        if "italic" in s or "oblique" in s:
            italic = True
        if explicit_weight is None:
            if "black" in s or "heavy" in s:
                weight = 900
            elif "extrabold" in s or "ultrabold" in s:
                weight = 800
            elif "semibold" in s or "demibold" in s:
                weight = 600
            elif "bold" in s:
                weight = 700
            elif "medium" in s:
                weight = 500
            elif "extralight" in s or "ultralight" in s:
                weight = 200
            elif "thin" in s or "hairline" in s:
                weight = 100
            elif "light" in s:
                weight = 300
    return weight, italic


def _map_halign(value: Any) -> str:
    v = str(value or "LEFT").upper()
    if v == "CENTER":
        return "center"
    if v == "RIGHT":
        return "right"
    return "left"


def _map_valign(value: Any) -> str:
    v = str(value or "TOP").upper()
    if v == "CENTER":
        return "middle"
    if v == "BOTTOM":
        return "bottom"
    return "top"


def _extract_paints(
    paints: Any,
    color_counts: Counter[str],
) -> tuple[str | None, float, dict[str, Any] | None, bool]:
    """Inspect a Figma paint list (``fills`` or ``fillPaints``).

    Returns ``(solid_hex, paint_opacity, image_paint, had_gradient)``.
    """
    if not isinstance(paints, list):
        return None, 1.0, None, False

    solid_hex: str | None = None
    solid_opacity = 1.0
    image_paint: dict[str, Any] | None = None
    had_gradient = False

    for paint in paints:
        if not isinstance(paint, dict):
            continue
        if paint.get("visible") is False:
            continue
        ptype = str(paint.get("type") or "").upper()
        if ptype == "IMAGE" and image_paint is None:
            image_paint = paint
        elif ptype == "SOLID" and solid_hex is None:
            hx, ca = _rgba_dict_to_hex(paint.get("color"))
            if hx:
                solid_hex = hx
                p_op = float(paint.get("opacity", 1.0) if paint.get("opacity") is not None else 1.0)
                solid_opacity = max(0.0, min(1.0, p_op * ca))
                color_counts[hx] += 1
        elif ptype.startswith("GRADIENT") and solid_hex is None:
            stops = paint.get("gradientStops") or paint.get("stops") or []
            if isinstance(stops, list) and stops and isinstance(stops[0], dict):
                hx, ca = _rgba_dict_to_hex(stops[0].get("color"))
                if hx:
                    solid_hex = hx
                    p_op = float(paint.get("opacity", 1.0) if paint.get("opacity") is not None else 1.0)
                    solid_opacity = max(0.0, min(1.0, p_op * ca))
                    color_counts[hx] += 1
                    had_gradient = True

    return solid_hex, solid_opacity, image_paint, had_gradient


def _image_ref_from_paint(paint: dict[str, Any]) -> tuple[str, str]:
    """Return ``(hex_hash_or_ref, display_name)`` from an IMAGE paint."""
    if isinstance(paint.get("imageRef"), str) and paint["imageRef"]:
        return paint["imageRef"], paint["imageRef"]
    img_obj = paint.get("image")
    if isinstance(img_obj, dict):
        name = str(img_obj.get("name") or "")
        hval = img_obj.get("hash")
        if isinstance(hval, (list, bytes, bytearray)) and hval:
            try:
                hex_hash = bytes(hval).hex()
                return hex_hash, name or hex_hash[:12]
            except ValueError:
                pass
        if isinstance(hval, str) and hval:
            return hval, name or hval[:12]
        return "", name
    return "", ""


def _image_fit_from_paint(paint: dict[str, Any]) -> str:
    """Map Figma imageScaleMode/scaleMode to a Blueprint image fit."""
    mode = str(paint.get("imageScaleMode") or paint.get("scaleMode") or "FILL").upper()
    return "contain" if mode == "FIT" else "cover"


def _image_paint_opacity(paint: dict[str, Any]) -> float:
    """Return an IMAGE paint's opacity clamped to 0..1."""
    try:
        return max(0.0, min(1.0, float(paint.get("opacity", 1.0))))
    except (TypeError, ValueError):
        return 1.0


def _corner_radius(node: dict[str, Any]) -> float:
    cr = node.get("cornerRadius")
    if cr is not None:
        try:
            return max(0.0, round(float(cr), 2))
        except (TypeError, ValueError):
            pass
    radii = node.get("rectangleCornerRadii")
    if isinstance(radii, list) and radii:
        try:
            vals = [float(v) for v in radii]
            return max(0.0, round(sum(vals) / len(vals), 2))
        except (TypeError, ValueError):
            pass
    for key in (
        "rectangleTopLeftCornerRadius",
        "rectangleTopRightCornerRadius",
        "rectangleBottomLeftCornerRadius",
        "rectangleBottomRightCornerRadius",
    ):
        if node.get(key):
            try:
                return max(0.0, round(float(node[key]), 2))
            except (TypeError, ValueError):
                pass
    return 0.0


def _fig_matrix_parts(node: dict[str, Any]) -> tuple[float, float, float, float, float, float]:
    tx = node.get("transform")
    if isinstance(tx, dict):
        return (
            float(tx.get("m00", 1.0)),
            float(tx.get("m01", 0.0)),
            float(tx.get("m02", 0.0)),
            float(tx.get("m10", 0.0)),
            float(tx.get("m11", 1.0)),
            float(tx.get("m12", 0.0)),
        )
    rtx = node.get("relativeTransform")
    if isinstance(rtx, list) and len(rtx) == 2 and len(rtx[0]) == 3 and len(rtx[1]) == 3:
        return (
            float(rtx[0][0]),
            float(rtx[0][1]),
            float(rtx[0][2]),
            float(rtx[1][0]),
            float(rtx[1][1]),
            float(rtx[1][2]),
        )
    return 1.0, 0.0, 0.0, 0.0, 1.0, 0.0


def _mat_mul(
    a: tuple[float, float, float, float, float, float],
    b: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    a00, a01, a02, a10, a11, a12 = a
    b00, b01, b02, b10, b11, b12 = b
    return (
        a00 * b00 + a01 * b10,
        a00 * b01 + a01 * b11,
        a00 * b02 + a01 * b12 + a02,
        a10 * b00 + a11 * b10,
        a10 * b01 + a11 * b11,
        a10 * b02 + a11 * b12 + a12,
    )


def _rotation_from_matrix(m00: float, m10: float) -> float:
    deg = math.degrees(math.atan2(m10, m00))
    return 0.0 if abs(deg) < 0.01 else round(deg, 2)


def _guid_key(guid: Any) -> tuple[int, int] | None:
    if isinstance(guid, dict) and "sessionID" in guid and "localID" in guid:
        return int(guid["sessionID"]), int(guid["localID"])
    return None


def _reconstruct_fig_tree(message: dict[str, Any]) -> tuple[dict[str, Any], dict[tuple[int, int], dict[str, Any]]]:
    """Reconstruct a hierarchical document tree from decoded ``.fig`` ``nodeChanges``."""
    raw_changes = message.get("nodeChanges")
    if not isinstance(raw_changes, list) or not raw_changes:
        raise FigmaImportError("Decoded .fig message contains no 'nodeChanges'.")
    if len(raw_changes) > MAX_FIGMA_NODES:
        raise FigmaImportError(f"Figma file exceeds maximum node count ({MAX_FIGMA_NODES}).")

    nodes_by_guid: dict[tuple[int, int], dict[str, Any]] = {}
    removed: set[tuple[int, int]] = set()

    for nc in raw_changes:
        if not isinstance(nc, dict):
            continue
        gk = _guid_key(nc.get("guid"))
        if gk is None:
            continue
        if str(nc.get("phase") or "").upper() == "REMOVED":
            removed.add(gk)
            nodes_by_guid.pop(gk, None)
            continue
        if gk in removed:
            continue
        if gk in nodes_by_guid:
            # Merge incremental change into existing node
            nodes_by_guid[gk].update(nc)
        else:
            nodes_by_guid[gk] = dict(nc)

    children_map: dict[tuple[int, int], list[tuple[str, dict[str, Any]]]] = {}
    roots: list[dict[str, Any]] = []

    for gk, node in nodes_by_guid.items():
        node["_children"] = []
        pidx = node.get("parentIndex")
        parent_gk = _guid_key(pidx.get("guid")) if isinstance(pidx, dict) else None
        if parent_gk is not None and parent_gk in nodes_by_guid and parent_gk != gk:
            pos = str(pidx.get("position") or "")
            children_map.setdefault(parent_gk, []).append((pos, node))
        else:
            roots.append(node)

    for parent_gk, items in children_map.items():
        items.sort(key=lambda pair: pair[0])
        nodes_by_guid[parent_gk]["_children"] = [item[1] for item in items]

    doc_node = next((n for n in roots if str(n.get("type") or "").upper() == "DOCUMENT"), None)
    if doc_node is None:
        doc_node = next((n for n in nodes_by_guid.values() if str(n.get("type") or "").upper() == "DOCUMENT"), None)
    if doc_node is None:
        doc_node = {"type": "DOCUMENT", "name": "Document", "_children": roots}

    return doc_node, nodes_by_guid


def _apply_instance_overrides(
    sym_children: list[dict[str, Any]],
    overrides: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return shallow copies of symbol children with matching single-hop overrides applied."""
    override_by_guid: dict[tuple[int, int], dict[str, Any]] = {}
    for ov in overrides:
        if not isinstance(ov, dict):
            continue
        gp = ov.get("guidPath")
        guids = gp.get("guids") if isinstance(gp, dict) else None
        if isinstance(guids, list) and guids:
            gk = _guid_key(guids[-1])
            if gk is not None:
                override_by_guid[gk] = ov

    out: list[dict[str, Any]] = []
    for child in sym_children:
        c = dict(child)
        gk = _guid_key(c.get("guid"))
        if gk in override_by_guid:
            ov = override_by_guid[gk]
            for k, v in ov.items():
                if k not in ("guidPath", "guid", "parentIndex", "_children"):
                    c[k] = v
        out.append(c)
    return out


def figma_to_blueprint(
    document: dict[str, Any],
    *,
    name: str,
    file_key: str | None = None,
    token: str | None = None,
    report: list[str] | None = None,
    images: dict[str, bytes] | None = None,
    node_renders: dict[str, bytes] | None = None,
    source_label: str | None = None,
    embed_budget: dict[str, int] | None = None,
    blobs: list[Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Convert Figma REST file JSON or a decoded ``.fig`` ``Message`` into a Blueprint.

    Note: ``token`` is accepted for interface parity and is never stored or logged.
    """
    del token  # Never persist or log caller tokens.

    if not isinstance(document, dict):
        raise FigmaImportError("Figma document must be a JSON/dict object.")

    rep: list[str] = list(report) if report is not None else []
    img_map = images or {}
    render_map = node_renders or {}
    blob_list = blobs or []
    embed_budget = embed_budget if embed_budget is not None else {"bytes": 0}

    def _embed_image(blob: bytes) -> str:
        encoded_size = ((len(blob) + 2) // 3) * 4
        if embed_budget["bytes"] + encoded_size > MAX_FIGMA_TOTAL_EMBED_BYTES:
            if not embed_budget.get("warned"):
                rep.append(
                    "Warning: inline image budget reached; some images were left as placeholders."
                )
                embed_budget["warned"] = 1
            return ""
        embed_budget["bytes"] += encoded_size
        return _to_data_url(blob)

    is_fig = "nodeChanges" in document
    nodes_by_guid: dict[tuple[int, int], dict[str, Any]] = {}
    source_format = "fig" if is_fig else "rest"
    source_label = str(source_label or file_key or name or "Figma Design")

    if is_fig:
        doc_root, nodes_by_guid = _reconstruct_fig_tree(document)
        doc_name = name or str(doc_root.get("name") or "Figma Design")
    else:
        if isinstance(document.get("document"), dict) and isinstance(document["document"].get("children"), list):
            doc_root = document["document"]
            doc_name = name or str(document.get("name") or doc_root.get("name") or "Figma Design")
        elif isinstance(document.get("children"), list):
            doc_root = document
            doc_name = name or str(doc_root.get("name") or "Figma Design")
        else:
            raise FigmaImportError(
                "Unrecognized Figma document structure: expected 'nodeChanges' (.fig) or 'document.children' (REST JSON)."
            )

    color_counts: Counter[str] = Counter()
    font_counts: Counter[str] = Counter()
    unsupported_counts: Counter[str] = Counter()
    unresolved_images = 0
    embedded_images = 0
    gradient_approx = 0
    converted_nodes = 0
    rendered_fallbacks = 0

    def _get_children(node: dict[str, Any]) -> list[dict[str, Any]]:
        if is_fig:
            kids = node.get("_children")
            return list(kids) if isinstance(kids, list) else []
        kids = node.get("children")
        return [c for c in kids if isinstance(c, dict)] if isinstance(kids, list) else []

    def _node_paints(node: dict[str, Any]) -> tuple[Any, Any]:
        if is_fig:
            return node.get("fillPaints"), node.get("strokePaints")
        return node.get("fills"), node.get("strokes")

    def _rest_box(node: dict[str, Any]) -> tuple[float, float, float, float]:
        bb = node.get("absoluteBoundingBox")
        if isinstance(bb, dict):
            return (
                float(bb.get("x", 0.0)),
                float(bb.get("y", 0.0)),
                float(bb.get("width", 0.0)),
                float(bb.get("height", 0.0)),
            )
        _, _, m02, _, _, m12 = _fig_matrix_parts(node)
        sz = node.get("size") if isinstance(node.get("size"), dict) else {}
        return m02, m12, float(sz.get("x", 0.0)), float(sz.get("y", 0.0))

    def _fig_size(node: dict[str, Any]) -> tuple[float, float]:
        sz = node.get("size")
        if isinstance(sz, dict):
            return float(sz.get("x", 0.0)), float(sz.get("y", 0.0))
        return 0.0, 0.0

    def _extract_text_props(node: dict[str, Any]) -> dict[str, Any]:
        if is_fig:
            td = node.get("textData") if isinstance(node.get("textData"), dict) else {}
            chars = str(td.get("characters") if td.get("characters") is not None else node.get("characters") or "")
            fn = node.get("fontName") if isinstance(node.get("fontName"), dict) else {}
            fmeta = td.get("fontMetaData") if isinstance(td.get("fontMetaData"), list) else []
            first_meta = fmeta[0] if fmeta and isinstance(fmeta[0], dict) else {}
            meta_key = first_meta.get("key") if isinstance(first_meta.get("key"), dict) else {}
            family = fn.get("family") or meta_key.get("family")
            style_str = fn.get("style") or meta_key.get("style")
            fsize = node.get("fontSize")
            if fsize is None:
                glyphs = td.get("glyphs") if isinstance(td.get("glyphs"), list) else []
                if glyphs and isinstance(glyphs[0], dict):
                    fsize = glyphs[0].get("fontSize")
            fweight, fitalic = _parse_font_weight_italic(
                style_str,
                explicit_weight=first_meta.get("fontWeight"),
                explicit_italic=str(first_meta.get("fontStyle") or "").upper() == "ITALIC"
                if first_meta.get("fontStyle")
                else None,
            )
            halign = _map_halign(node.get("textAlignHorizontal"))
            valign = _map_valign(node.get("textAlignVertical"))
            lh_raw = first_meta.get("fontLineHeight")
            lh = float(lh_raw) if isinstance(lh_raw, (int, float)) and 0.8 <= float(lh_raw) <= 3.0 else 1.25
        else:
            chars = str(node.get("characters") or "")
            st = node.get("style") if isinstance(node.get("style"), dict) else {}
            family = st.get("fontFamily")
            fsize = st.get("fontSize")
            fweight, fitalic = _parse_font_weight_italic(
                st.get("fontPostScriptName"),
                explicit_weight=st.get("fontWeight"),
                explicit_italic=st.get("italic"),
            )
            halign = _map_halign(st.get("textAlignHorizontal") or node.get("textAlignHorizontal"))
            valign = _map_valign(st.get("textAlignVertical") or node.get("textAlignVertical"))
            lh_px = st.get("lineHeightPx")
            lh_pct = st.get("lineHeightPercentFontSize")
            if (
                isinstance(lh_px, (int, float))
                and isinstance(fsize, (int, float))
                and float(fsize) > 0
                and 0.5 <= float(lh_px) / float(fsize) <= 4.0
            ):
                lh = round(float(lh_px) / float(fsize), 2)
            elif isinstance(lh_pct, (int, float)) and 80 <= float(lh_pct) <= 300:
                lh = round(float(lh_pct) / 100.0, 2)
            else:
                lh = 1.25

        if family:
            font_counts[str(family)] += 1
        size_px = max(8.0, round(float(fsize), 2)) if isinstance(fsize, (int, float)) and float(fsize) > 0 else 14.0
        return {
            "text": chars,
            "fontFamily": str(family) if family else None,
            "fontSize": size_px,
            "fontWeight": fweight,
            "italic": fitalic,
            "align": halign,
            "valign": valign,
            "lineHeight": round(lh, 2),
        }

    def _convert_child(
        node: dict[str, Any],
        *,
        frame_origin: tuple[float, float],
        parent_mat: tuple[float, float, float, float, float, float],
        depth: int,
        visited_symbols: frozenset[tuple[int, int]],
    ) -> dict[str, Any] | None:
        nonlocal unresolved_images, embedded_images, gradient_approx, converted_nodes, rendered_fallbacks
        if depth > MAX_KIWI_DEPTH:
            return None
        converted_nodes += 1
        if converted_nodes > MAX_FIGMA_NODES:
            raise FigmaImportError(f"Figma conversion exceeded node limit ({MAX_FIGMA_NODES}).")

        fig_type = str(node.get("type") or "UNKNOWN").upper()
        node_name = str(node.get("name") or fig_type.title())
        visible = bool(node.get("visible", True))
        node_opacity = float(node.get("opacity", 1.0) if node.get("opacity") is not None else 1.0)
        node_opacity = max(0.0, min(1.0, node_opacity))

        if is_fig:
            local_mat = _fig_matrix_parts(node)
            world_mat = _mat_mul(parent_mat, local_mat)
            x = round(world_mat[2], 2)
            y = round(world_mat[5], 2)
            w, h = _fig_size(node)
            w = round(w, 2)
            h = round(h, 2)
            rotation = _rotation_from_matrix(world_mat[0], world_mat[3])
        else:
            ax, ay, aw, ah = _rest_box(node)
            x = round(ax - frame_origin[0], 2)
            y = round(ay - frame_origin[1], 2)
            w = round(aw, 2)
            h = round(ah, 2)
            world_mat = parent_mat
            if isinstance(node.get("relativeTransform"), list):
                m00, _, _, m10, _, _ = _fig_matrix_parts(node)
                rotation = _rotation_from_matrix(m00, m10)
            else:
                rval = node.get("rotation")
                rotation = round(float(rval), 2) if isinstance(rval, (int, float)) and abs(float(rval)) >= 0.01 else 0.0

        fills_raw, strokes_raw = _node_paints(node)
        fill_hex, fill_op, img_paint, had_grad = _extract_paints(fills_raw, color_counts)
        if had_grad:
            gradient_approx += 1
        stroke_hex, _, _, _ = _extract_paints(strokes_raw, color_counts)
        stroke_w = round(float(node.get("strokeWeight", 1.0) or 1.0), 2) if stroke_hex else 0
        radius = _corner_radius(node)

        # 1. Nested containers -> group
        if fig_type in _CONTAINER_TYPES:
            kids_raw = _get_children(node)
            next_visited = visited_symbols
            if is_fig and fig_type == "INSTANCE" and not kids_raw:
                sdata = node.get("symbolData")
                sym_gk = _guid_key(sdata.get("symbolID")) if isinstance(sdata, dict) else None
                if sym_gk is not None and sym_gk in nodes_by_guid and sym_gk not in visited_symbols:
                    sym_node = nodes_by_guid[sym_gk]
                    sym_kids = _get_children(sym_node)
                    overrides = sdata.get("symbolOverrides") if isinstance(sdata.get("symbolOverrides"), list) else []
                    kids_raw = _apply_instance_overrides(sym_kids, overrides)
                    next_visited = visited_symbols | {sym_gk}

            group_children: list[dict[str, Any]] = []
            # If a nested frame/card has a visible fill or stroke, keep it as a background rect child
            if fig_type != "GROUP" and (fill_hex or stroke_hex or img_paint is not None) and w > 0 and h > 0:
                if img_paint is not None:
                    ref, iname = _image_ref_from_paint(img_paint)
                    blob = img_map.get(ref.lower()) if ref else None
                    src = _embed_image(blob) if blob else ""
                    if src:
                        embedded_images += 1
                        intent = f"Figma IMAGE fill: {iname or node_name}"
                    elif blob:
                        unresolved_images += 1
                        intent = f"Figma IMAGE fill omitted by inline image budget: {iname or node_name}"
                    else:
                        unresolved_images += 1
                        intent = f"Unresolved Figma IMAGE fill ({iname or ref or node_name})"
                    group_children.append(
                        _base_node(
                            "image",
                            name=f"{node_name} Background",
                            x=x,
                            y=y,
                            w=max(1, w),
                            h=max(1, h),
                            rotation=rotation,
                            opacity=round(node_opacity * _image_paint_opacity(img_paint), 3),
                            visible=visible,
                            src=src,
                            fit=_image_fit_from_paint(img_paint),
                            radius=radius,
                            intent=intent,
                        )
                    )
                else:
                    group_children.append(
                        _base_node(
                            "rect",
                            name=f"{node_name} Background",
                            x=x,
                            y=y,
                            w=max(1, w),
                            h=max(1, h),
                            rotation=rotation,
                            opacity=round(node_opacity * fill_op, 3),
                            visible=visible,
                            fill=fill_hex or "transparent",
                            stroke=stroke_hex or "transparent",
                            strokeWidth=stroke_w,
                            radius=radius,
                        )
                    )

            for child in kids_raw:
                mapped = _convert_child(
                    child,
                    frame_origin=frame_origin,
                    parent_mat=world_mat,
                    depth=depth + 1,
                    visited_symbols=next_visited,
                )
                if mapped is not None:
                    group_children.append(mapped)

            return _base_node(
                "group",
                name=node_name,
                x=x,
                y=y,
                w=max(1, w),
                h=max(1, h),
                rotation=rotation,
                opacity=round(node_opacity, 3),
                visible=visible,
                children=group_children,
            )

        # 2. IMAGE paint on shapes -> image node
        if img_paint is not None and fig_type in ("RECTANGLE", "ROUNDED_RECTANGLE", "ELLIPSE"):
            ref, iname = _image_ref_from_paint(img_paint)
            blob = img_map.get(ref.lower()) if ref else None
            src = _embed_image(blob) if blob else ""
            if src:
                embedded_images += 1
                intent = f"Figma IMAGE fill: {iname or node_name}"
            elif blob:
                unresolved_images += 1
                intent = f"Figma IMAGE fill omitted by inline image budget: {iname or node_name}"
            else:
                unresolved_images += 1
                intent = f"Unresolved Figma IMAGE fill ({iname or ref or node_name})"
            scale_mode = str(img_paint.get("imageScaleMode") or img_paint.get("scaleMode") or "FILL").upper()
            fit = "contain" if scale_mode == "FIT" else "cover"
            return _base_node(
                "image",
                name=node_name,
                x=x,
                y=y,
                w=max(1, w),
                h=max(1, h),
                rotation=rotation,
                opacity=round(node_opacity * _image_paint_opacity(img_paint), 3),
                visible=visible,
                src=src,
                fit=fit,
                stroke=stroke_hex or "transparent",
                strokeWidth=stroke_w,
                radius=radius,
                intent=intent,
            )

        # 3. Basic shapes & text
        if fig_type in ("RECTANGLE", "ROUNDED_RECTANGLE"):
            return _base_node(
                "rect",
                name=node_name,
                x=x,
                y=y,
                w=max(1, w),
                h=max(1, h),
                rotation=rotation,
                opacity=round(node_opacity * fill_op, 3),
                visible=visible,
                fill=fill_hex or "transparent",
                stroke=stroke_hex or "transparent",
                strokeWidth=stroke_w,
                radius=radius,
            )

        if fig_type == "ELLIPSE":
            return _base_node(
                "ellipse",
                name=node_name,
                x=x,
                y=y,
                w=max(1, w),
                h=max(1, h),
                rotation=rotation,
                opacity=round(node_opacity * fill_op, 3),
                visible=visible,
                fill=fill_hex or "transparent",
                stroke=stroke_hex or "transparent",
                strokeWidth=stroke_w,
            )

        if fig_type == "LINE":
            return _base_node(
                "line",
                name=node_name,
                x=x,
                y=y,
                w=max(1, w),
                h=max(0, h),
                rotation=rotation,
                opacity=round(node_opacity, 3),
                visible=visible,
                stroke=stroke_hex or fill_hex or "token:border",
                strokeWidth=max(1, stroke_w or 1),
                flipY=False,
                arrowStart=False,
                arrowEnd=False,
            )

        if fig_type == "TEXT":
            tprops = _extract_text_props(node)
            text_h = max(8.0, h)
            if tprops.get("valign") == "top":
                # Figma's box is measured with the original font. A small
                # allowance keeps substituted fonts from clipping the last line.
                text_h = round(text_h + max(2.0, text_h * 0.05), 2)
            return _base_node(
                "text",
                name=node_name,
                x=x,
                y=y,
                w=max(8, w),
                h=text_h,
                rotation=rotation,
                opacity=round(node_opacity * fill_op, 3),
                visible=visible,
                fill="transparent",
                stroke="transparent",
                strokeWidth=0,
                color=fill_hex or "token:text",
                **tprops,
            )

        # 4. Unsupported / complex Figma types -> high-fidelity image when a
        # Figma render or local vector geometry is available, otherwise a
        # visible placeholder rect.
        if is_fig and blob_list:
            svg_info = _fig_node_svg(node, blob_list)
            if svg_info:
                png = _svg_to_png(svg_info[0], svg_info[1], svg_info[2])
                if png:
                    src = _embed_image(png)
                    if src:
                        rendered_fallbacks += 1
                        return _base_node(
                            "image",
                            name=node_name,
                            x=x,
                            y=y,
                            w=max(8, w),
                            h=max(8, h),
                            rotation=rotation,
                            opacity=round(node_opacity, 3),
                            visible=visible,
                            src=src,
                            fit="contain",
                            intent=f"Figma {fig_type} local vector render: {node_name}",
                        )
        node_id = str(node.get("id") or "")
        render_blob = render_map.get(node_id) if node_id else None
        if render_blob:
            src = _embed_image(render_blob)
            if src:
                rendered_fallbacks += 1
                return _base_node(
                    "image",
                    name=node_name,
                    x=x,
                    y=y,
                    w=max(8, w),
                    h=max(8, h),
                    rotation=0,
                    opacity=1,
                    visible=visible,
                    src=src,
                    fit="contain",
                    intent=f"Figma {fig_type} rendered fallback: {node_name}",
                )
        if is_fig and fig_type == "BOOLEAN_OPERATION":
            group_children: list[dict[str, Any]] = []
            for child in _get_children(node):
                mapped = _convert_child(
                    child,
                    frame_origin=frame_origin,
                    parent_mat=world_mat,
                    depth=depth + 1,
                    visited_symbols=visited_symbols,
                )
                if mapped is not None:
                    group_children.append(mapped)
            if group_children:
                return _base_node(
                    "group",
                    name=node_name,
                    x=x,
                    y=y,
                    w=max(1, w),
                    h=max(1, h),
                    rotation=rotation,
                    opacity=round(node_opacity, 3),
                    visible=visible,
                    children=group_children,
                )
        unsupported_counts[fig_type] += 1
        return _base_node(
            "rect",
            name=node_name,
            x=x,
            y=y,
            w=max(8, w),
            h=max(8, h),
            rotation=rotation,
            opacity=round(node_opacity * fill_op, 3),
            visible=visible,
            fill=fill_hex or "#F1F5F9",
            stroke=stroke_hex or "#94A3B8",
            strokeWidth=max(1, stroke_w or 1),
            radius=2,
            intent=f"Figma {fig_type} placeholder: {node_name}",
        )

    # Walk canvases (pages)
    raw_canvases = [
        c
        for c in _get_children(doc_root)
        if str(c.get("type") or "").upper() in ("CANVAS", "PAGE")
    ]
    # Filter out internal-only Figma canvases (e.g. "Internal Only Canvas") when normal canvases exist
    visible_canvases = [
        c
        for c in raw_canvases
        if not c.get("internalOnly") and str(c.get("name") or "") != "Internal Only Canvas"
    ]
    canvases = visible_canvases or raw_canvases
    if not canvases:
        canvases = [{"type": "CANVAS", "name": doc_name, "_children": _get_children(doc_root), "children": _get_children(doc_root)}]

    pages: list[dict[str, Any]] = []
    for c_idx, canvas in enumerate(canvases, start=1):
        canvas_name = str(canvas.get("name") or f"Page {c_idx}")
        top_children = _get_children(canvas)

        frame_nodes: list[tuple[float, float, float, float, dict[str, Any]]] = []
        loose_nodes: list[dict[str, Any]] = []
        for child in top_children:
            ctype = str(child.get("type") or "").upper()
            if ctype in _TOP_FRAME_TYPES:
                if is_fig:
                    _, _, fx, _, _, fy = _fig_matrix_parts(child)
                    fw, fh = _fig_size(child)
                else:
                    fx, fy, fw, fh = _rest_box(child)
                frame_nodes.append((fx, fy, max(1.0, fw), max(1.0, fh), child))
            else:
                loose_nodes.append(child)

        # Normalize negative top-level frame coordinates so frames land cleanly in the Studio viewport
        if frame_nodes:
            min_x = min(item[0] for item in frame_nodes)
            min_y = min(item[1] for item in frame_nodes)
            shift_x = -min_x if min_x < 0 else 0.0
            shift_y = -min_y if min_y < 0 else 0.0
        else:
            shift_x = shift_y = 0.0

        bp_frames: list[dict[str, Any]] = []
        for fx, fy, fw, fh, fnode in frame_nodes:
            fills_raw, _ = _node_paints(fnode)
            bg_hex, _, bg_img, had_grad = _extract_paints(fills_raw, color_counts)
            if had_grad:
                gradient_approx += 1
            if not bg_hex and isinstance(fnode.get("backgroundColor"), dict):
                bg_hex, _ = _rgba_dict_to_hex(fnode["backgroundColor"])
                if bg_hex:
                    color_counts[bg_hex] += 1
            role, preset = _guess_frame_role_preset(fw, fh)
            clip = bool(fnode.get("clipsContent")) if "clipsContent" in fnode else (not bool(fnode.get("frameMaskDisabled", False)))
            frame = _make_frame(
                name=str(fnode.get("name") or "Frame"),
                x=fx + shift_x,
                y=fy + shift_y,
                w=fw,
                h=fh,
                role=role,
                preset=preset,
                fill=bg_hex or "token:background",
                clip=clip,
            )
            frame["visible"] = bool(fnode.get("visible", True))
            source_node_id = str(fnode.get("id") or "")
            if source_node_id:
                frame["sourceId"] = source_node_id
            if bg_img is not None:
                ref, iname = _image_ref_from_paint(bg_img)
                blob = img_map.get(ref.lower()) if ref else None
                src = _embed_image(blob) if blob else ""
                if src:
                    embedded_images += 1
                    intent = f"Figma IMAGE fill: {iname or frame['name']}"
                elif blob:
                    unresolved_images += 1
                    intent = f"Figma IMAGE fill omitted by inline image budget: {iname or frame['name']}"
                else:
                    unresolved_images += 1
                    intent = f"Unresolved Figma IMAGE fill ({iname or ref or frame['name']})"
                frame["children"].append(
                    _base_node(
                        "image",
                        name=f"{frame['name']} Background Image",
                        x=0,
                        y=0,
                        w=round(fw, 2),
                        h=round(fh, 2),
                        src=src,
                        fit=_image_fit_from_paint(bg_img),
                        opacity=round(_image_paint_opacity(bg_img), 3),
                        intent=intent,
                    )
                )

            identity_mat = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
            for child in _get_children(fnode):
                mapped = _convert_child(
                    child,
                    frame_origin=(fx, fy),
                    parent_mat=identity_mat,
                    depth=1,
                    visited_symbols=frozenset(),
                )
                if mapped is not None:
                    frame["children"].append(mapped)
            bp_frames.append(frame)

        # Wrap any loose top-level canvas elements into a synthetic frame
        if loose_nodes:
            synth_frame = _make_frame(
                name=f"{canvas_name} Canvas",
                x=(max((f["x"] + f["w"] + 80 for f in bp_frames), default=0.0)),
                y=0,
                w=1280,
                h=720,
                role="slide",
                preset="custom",
            )
            identity_mat = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
            for child in loose_nodes:
                mapped = _convert_child(
                    child,
                    frame_origin=(0.0, 0.0),
                    parent_mat=identity_mat,
                    depth=1,
                    visited_symbols=frozenset(),
                )
                if mapped is not None:
                    synth_frame["children"].append(mapped)
            bp_frames.append(synth_frame)

        if bp_frames or len(canvases) == 1:
            if not bp_frames:
                bp_frames.append(_make_frame(name=canvas_name, x=0, y=0, w=1280, h=720))
            pages.append({"id": _uid("pg"), "name": canvas_name, "nodes": bp_frames})

    if not pages:
        pages = [{"id": _uid("pg"), "name": doc_name, "nodes": [_make_frame(name=doc_name, x=0, y=0, w=1280, h=720)]}]

    theme = _build_figma_theme(doc_name, color_counts, font_counts, source_label=source_label)

    # Build truthful import report
    rep.append(
        f"Imported Figma ({source_format}): {len(pages)} page(s), "
        f"{sum(len(p['nodes']) for p in pages)} frame(s) from {doc_name}."
    )
    if unsupported_counts:
        details = ", ".join(f"{cnt} {typ}" for typ, cnt in sorted(unsupported_counts.items()))
        rep.append(
            f"Warning: {sum(unsupported_counts.values())} unsupported Figma node(s) converted to visible placeholder "
            f"rectangles ({details})."
        )
    if rendered_fallbacks:
        rep.append(
            f"Rendered {rendered_fallbacks} complex Figma node(s) as high-fidelity image fallback(s)."
        )
    if unresolved_images:
        rep.append(
            f"Warning: {unresolved_images} Figma IMAGE fill(s) had unresolved image references and were created as "
            f"image placeholders (no broken paths)."
        )
    if embedded_images:
        origin = "the local .fig archive" if source_format == "fig" else "Figma"
        rep.append(f"Embedded {embedded_images} image fill(s) from {origin}.")
    if gradient_approx:
        rep.append(f"Warning: {gradient_approx} gradient fill(s) were approximated using their first stop color.")

    source_meta: dict[str, Any] = {
        "kind": "figma",
        "format": source_format,
    }
    if file_key:
        source_meta["fileKey"] = file_key

    bp = normalize_blueprint(
        {
            "schema": "blueprint-studio/2",
            "meta": {
                "name": doc_name,
                "slug": slugify(doc_name),
                "version": "1.0.0",
                "description": f"Imported from Figma ({source_format})",
                "source": source_meta,
            },
            "brief": {
                "idea": f"Starter blueprint imported from Figma ({doc_name}). Refine layout, bind Data Flow datasets, and build all outputs.",
            },
            "theme": theme,
            "pages": pages,
            "pipeline": {"engine": "duckdb", "nodes": [], "edges": []},
        }
    )
    c = _count_elements(bp)
    approx_total = sum(unsupported_counts.values()) + unresolved_images + gradient_approx + rendered_fallbacks
    rep.append(
        f"Summary: {c['pages']} page(s), {c['frames']} frame(s), {c['text']} text node(s), "
        f"{c['shapes']} shape(s), {c['images']} image(s), {approx_total} unsupported/approximated item(s)."
    )
    return bp, rep


# ---------------------------------------------------------------------------
# 3. Figma-exported SVG importer
# ---------------------------------------------------------------------------


def _svg_local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _parse_svg_length(value: str | None, default: float = 0.0) -> float:
    if not value:
        return default
    s = value.strip()
    m = _SVG_NUM_RE.match(s)
    if not m:
        return default
    num = float(m.group(0))
    unit = s[m.end() :].strip().lower()
    if unit == "pt":
        return num * (4.0 / 3.0)
    if unit == "in":
        return num * 96.0
    if unit == "cm":
        return num * (96.0 / 2.54)
    if unit == "mm":
        return num * (96.0 / 25.4)
    return num


def _parse_svg_color(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    if not v or v.lower() in ("none", "transparent", "inherit", "currentcolor") or v.lower().startswith("url("):
        return None
    hx = normalize_hex(v)
    if hx:
        return hx
    low = v.lower()
    if low in _CSS_NAMED_COLORS:
        return _CSS_NAMED_COLORS[low]
    m = _RGB_FUNC_RE.match(v)
    if m:
        chans = []
        for idx in (1, 2, 3):
            tok = m.group(idx)
            if tok.endswith("%"):
                chans.append(round(float(tok[:-1]) * 2.55))
            else:
                chans.append(round(float(tok)))
        return rgb_to_hex(chans[0], chans[1], chans[2])
    return None


def _parse_inline_style(style_str: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not style_str:
        return out
    for part in style_str.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        v = v.strip()
        if k:
            out[k] = v
    return out


def _parse_svg_transform(transform_str: str | None) -> tuple[float, float, float, float, float, float]:
    """Parse SVG ``transform`` attribute (translate/scale/matrix/rotate) into a 2x3 matrix."""
    mat = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    if not transform_str:
        return mat
    for m in _SVG_TRANSFORM_RE.finditer(transform_str):
        fn = m.group(1).lower()
        nums = [float(x) for x in _SVG_NUM_RE.findall(m.group(2))]
        if fn == "translate" and nums:
            tx = nums[0]
            ty = nums[1] if len(nums) > 1 else 0.0
            mat = _mat_mul(mat, (1.0, 0.0, tx, 0.0, 1.0, ty))
        elif fn == "scale" and nums:
            sx = nums[0]
            sy = nums[1] if len(nums) > 1 else sx
            mat = _mat_mul(mat, (sx, 0.0, 0.0, 0.0, sy, 0.0))
        elif fn == "matrix" and len(nums) >= 6:
            a, b, c, d, e, f = nums[:6]
            mat = _mat_mul(mat, (a, c, e, b, d, f))
        elif fn == "rotate" and nums:
            rad = math.radians(nums[0])
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            rot = (cos_a, -sin_a, 0.0, sin_a, cos_a, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                mat = _mat_mul(mat, (1.0, 0.0, cx, 0.0, 1.0, cy))
                mat = _mat_mul(mat, rot)
                mat = _mat_mul(mat, (1.0, 0.0, -cx, 0.0, 1.0, -cy))
            else:
                mat = _mat_mul(mat, rot)
    return mat


def _apply_mat_pt(mat: tuple[float, float, float, float, float, float], x: float, y: float) -> tuple[float, float]:
    m00, m01, m02, m10, m11, m12 = mat
    return m00 * x + m01 * y + m02, m10 * x + m11 * y + m12


def _apply_mat_box(
    mat: tuple[float, float, float, float, float, float],
    x: float,
    y: float,
    w: float,
    h: float,
) -> tuple[float, float, float, float]:
    pts = [
        _apply_mat_pt(mat, x, y),
        _apply_mat_pt(mat, x + w, y),
        _apply_mat_pt(mat, x, y + h),
        _apply_mat_pt(mat, x + w, y + h),
    ]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _estimate_path_bbox(d_attr: str, mat: tuple[float, float, float, float, float, float]) -> tuple[float, float, float, float] | None:
    """Estimate bounding box from SVG path ``d`` command coordinates."""
    tokens = re.findall(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d_attr or "")
    pts: list[tuple[float, float]] = []
    cmd = ""
    cx, cy = 0.0, 0.0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                continue
            continue
        if not cmd:
            break
        try:
            if cmd in ("M", "L", "T"):
                nx, ny = float(tokens[i]), float(tokens[i + 1])
                cx, cy = nx, ny
                pts.append((cx, cy))
                i += 2
            elif cmd in ("m", "l", "t"):
                nx, ny = float(tokens[i]), float(tokens[i + 1])
                cx, cy = cx + nx, cy + ny
                pts.append((cx, cy))
                i += 2
            elif cmd == "H":
                cx = float(tokens[i])
                pts.append((cx, cy))
                i += 1
            elif cmd == "h":
                cx += float(tokens[i])
                pts.append((cx, cy))
                i += 1
            elif cmd == "V":
                cy = float(tokens[i])
                pts.append((cx, cy))
                i += 1
            elif cmd == "v":
                cy += float(tokens[i])
                pts.append((cx, cy))
                i += 1
            elif cmd == "C":
                x1, y1, x2, y2, x3, y3 = [float(tokens[i + k]) for k in range(6)]
                pts.extend([(x1, y1), (x2, y2), (x3, y3)])
                cx, cy = x3, y3
                i += 6
            elif cmd == "c":
                dx1, dy1, dx2, dy2, dx3, dy3 = [float(tokens[i + k]) for k in range(6)]
                pts.extend([(cx + dx1, cy + dy1), (cx + dx2, cy + dy2), (cx + dx3, cy + dy3)])
                cx, cy = cx + dx3, cy + dy3
                i += 6
            elif cmd in ("S", "Q"):
                x1, y1, x2, y2 = [float(tokens[i + k]) for k in range(4)]
                pts.extend([(x1, y1), (x2, y2)])
                cx, cy = x2, y2
                i += 4
            elif cmd in ("s", "q"):
                dx1, dy1, dx2, dy2 = [float(tokens[i + k]) for k in range(4)]
                pts.extend([(cx + dx1, cy + dy1), (cx + dx2, cy + dy2)])
                cx, cy = cx + dx2, cy + dy2
                i += 4
            elif cmd == "A":
                nx, ny = float(tokens[i + 5]), float(tokens[i + 6])
                cx, cy = nx, ny
                pts.append((cx, cy))
                i += 7
            elif cmd == "a":
                nx, ny = float(tokens[i + 5]), float(tokens[i + 6])
                cx, cy = cx + nx, cy + ny
                pts.append((cx, cy))
                i += 7
            else:
                i += 1
        except (IndexError, ValueError):
            break

    if not pts:
        return None
    tpts = [_apply_mat_pt(mat, px, py) for px, py in pts]
    xs = [p[0] for p in tpts]
    ys = [p[1] for p in tpts]
    return min(xs), min(ys), max(1.0, max(xs) - min(xs)), max(1.0, max(ys) - min(ys))


def _serialize_svg_snippet(
    el: ET.Element,
    *,
    view_x: float,
    view_y: float,
    view_w: float,
    view_h: float,
    mat: tuple[float, float, float, float, float, float],
    style: dict[str, str],
) -> str:
    """Wrap a single SVG element in a self-contained SVG document data URL."""
    tag = _svg_local_tag(el.tag)
    clone = ET.Element(tag)
    for k, v in el.attrib.items():
        local_k = k.rsplit("}", 1)[-1] if "}" in k else k
        if local_k == "transform":
            continue
        clone.set(local_k, v)
    # Apply inherited presentation attributes if missing on element
    for attr in ("fill", "stroke", "stroke-width", "opacity", "fill-opacity", "stroke-opacity"):
        if attr not in clone.attrib and attr in style:
            clone.set(attr, style[attr])
    m00, m01, m02, m10, m11, m12 = mat
    if (m00, m01, m02, m10, m11, m12) != (1.0, 0.0, 0.0, 0.0, 1.0, 0.0):
        clone.set("transform", f"matrix({m00} {m10} {m01} {m11} {m02} {m12})")

    svg_root = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "viewBox": f"{view_x:.2f} {view_y:.2f} {max(1.0, view_w):.2f} {max(1.0, view_h):.2f}",
            "width": f"{max(1.0, view_w):.2f}",
            "height": f"{max(1.0, view_h):.2f}",
        },
    )
    svg_root.append(clone)
    raw = ET.tostring(svg_root, encoding="utf-8", xml_declaration=False)
    return _to_data_url(raw, mime="image/svg+xml")


def import_figma_svg(
    filename: str,
    data: bytes,
    report: list[str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Import a Figma-exported ``.svg`` file into an editable Blueprint."""
    if not isinstance(data, (bytes, bytearray)) or not data.strip():
        raise FigmaImportError("SVG payload is empty.")
    if len(data) > MAX_SVG_BYTES:
        raise FigmaImportError(f"SVG exceeds maximum allowed size ({MAX_SVG_BYTES} bytes).")
    if _SVG_ENTITY_RE.search(data):
        raise FigmaImportError("SVG files containing XML ENTITY declarations are not allowed.")

    cleaned = _SVG_DOCTYPE_RE.sub(b"", bytes(data))
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError as exc:
        raise FigmaImportError(f"Malformed SVG XML: {exc}") from exc

    if _svg_local_tag(root.tag) != "svg":
        raise FigmaImportError("Root element of SVG file must be <svg>.")

    vb_raw = root.attrib.get("viewBox") or ""
    vb_nums = [float(x) for x in _SVG_NUM_RE.findall(vb_raw)]
    if len(vb_nums) >= 4 and vb_nums[2] > 0 and vb_nums[3] > 0:
        vb_x, vb_y, vb_w, vb_h = vb_nums[:4]
    else:
        vb_x, vb_y = 0.0, 0.0
        vb_w = _parse_svg_length(root.attrib.get("width"), 800.0)
        vb_h = _parse_svg_length(root.attrib.get("height"), 600.0)
    fw = max(16.0, round(vb_w, 2))
    fh = max(16.0, round(vb_h, 2))

    rep: list[str] = list(report) if report is not None else []
    color_counts: Counter[str] = Counter()
    font_counts: Counter[str] = Counter()
    approx_paths = 0
    unresolved_imgs = 0
    node_budget = 0

    base_mat = (1.0, 0.0, -vb_x, 0.0, 1.0, -vb_y)

    def _merged_style(el: ET.Element, parent_style: dict[str, str]) -> dict[str, str]:
        st = dict(parent_style)
        for attr in (
            "fill",
            "stroke",
            "stroke-width",
            "opacity",
            "fill-opacity",
            "stroke-opacity",
            "font-family",
            "font-size",
            "font-weight",
            "font-style",
            "text-anchor",
        ):
            if attr in el.attrib:
                st[attr] = el.attrib[attr]
        st.update(_parse_inline_style(el.attrib.get("style")))
        return st

    def _walk(
        el: ET.Element,
        parent_mat: tuple[float, float, float, float, float, float],
        parent_style: dict[str, str],
        depth: int,
    ) -> list[dict[str, Any]]:
        nonlocal approx_paths, unresolved_imgs, node_budget
        if depth > MAX_SVG_DEPTH:
            return []
        out: list[dict[str, Any]] = []
        for child in list(el):
            tag = _svg_local_tag(child.tag)
            if tag in ("defs", "style", "title", "desc", "metadata", "clippath", "mask", "lineargradient", "radialgradient", "filter", "script"):
                continue
            node_budget += 1
            if node_budget > MAX_SVG_NODES:
                raise FigmaImportError(f"SVG exceeds maximum element count ({MAX_SVG_NODES}).")

            style = _merged_style(child, parent_style)
            local_mat = _parse_svg_transform(child.attrib.get("transform"))
            mat = _mat_mul(parent_mat, local_mat)
            rot = _rotation_from_matrix(mat[0], mat[3])
            op = max(0.0, min(1.0, _parse_svg_length(style.get("opacity"), 1.0)))
            el_name = child.attrib.get("id") or child.attrib.get("data-name") or tag.capitalize()

            fill_raw = style.get("fill")
            # SVG default fill is black if unspecified on shapes/text
            fill_hex = _parse_svg_color(fill_raw) if fill_raw is not None else ("#000000" if tag != "line" else None)
            if fill_hex:
                color_counts[fill_hex] += 1
            stroke_hex = _parse_svg_color(style.get("stroke"))
            if stroke_hex:
                color_counts[stroke_hex] += 1
            stroke_w = _parse_svg_length(style.get("stroke-width"), 1.0) if stroke_hex else 0.0

            if tag == "g":
                kids = _walk(child, mat, style, depth + 1)
                if kids:
                    xs = [k["x"] for k in kids]
                    ys = [k["y"] for k in kids]
                    x2s = [k["x"] + k["w"] for k in kids]
                    y2s = [k["y"] + k["h"] for k in kids]
                    gx, gy = min(xs), min(ys)
                    gw, gh = max(1.0, max(x2s) - gx), max(1.0, max(y2s) - gy)
                    out.append(
                        _base_node(
                            "group",
                            name=el_name,
                            x=round(gx, 2),
                            y=round(gy, 2),
                            w=round(gw, 2),
                            h=round(gh, 2),
                            opacity=round(op, 3),
                            children=kids,
                        )
                    )
                continue

            if tag == "rect":
                rx = _parse_svg_length(child.attrib.get("x"), 0.0)
                ry = _parse_svg_length(child.attrib.get("y"), 0.0)
                rw = _parse_svg_length(child.attrib.get("width"), 0.0)
                rh = _parse_svg_length(child.attrib.get("height"), 0.0)
                rad = _parse_svg_length(child.attrib.get("rx") or child.attrib.get("ry"), 0.0)
                bx, by, bw, bh = _apply_mat_box(mat, rx, ry, rw, rh)
                out.append(
                    _base_node(
                        "rect",
                        name=el_name,
                        x=round(bx, 2),
                        y=round(by, 2),
                        w=max(1.0, round(bw, 2)),
                        h=max(1.0, round(bh, 2)),
                        rotation=rot,
                        opacity=round(op, 3),
                        fill=fill_hex or "transparent",
                        stroke=stroke_hex or "transparent",
                        strokeWidth=round(stroke_w, 2),
                        radius=round(rad, 2),
                    )
                )
                continue

            if tag in ("circle", "ellipse"):
                cx = _parse_svg_length(child.attrib.get("cx"), 0.0)
                cy = _parse_svg_length(child.attrib.get("cy"), 0.0)
                if tag == "circle":
                    rx_r = ry_r = _parse_svg_length(child.attrib.get("r"), 0.0)
                else:
                    rx_r = _parse_svg_length(child.attrib.get("rx"), 0.0)
                    ry_r = _parse_svg_length(child.attrib.get("ry"), 0.0)
                bx, by, bw, bh = _apply_mat_box(mat, cx - rx_r, cy - ry_r, rx_r * 2.0, ry_r * 2.0)
                out.append(
                    _base_node(
                        "ellipse",
                        name=el_name,
                        x=round(bx, 2),
                        y=round(by, 2),
                        w=max(1.0, round(bw, 2)),
                        h=max(1.0, round(bh, 2)),
                        rotation=rot,
                        opacity=round(op, 3),
                        fill=fill_hex or "transparent",
                        stroke=stroke_hex or "transparent",
                        strokeWidth=round(stroke_w, 2),
                    )
                )
                continue

            if tag == "line":
                x1, y1 = _apply_mat_pt(mat, _parse_svg_length(child.attrib.get("x1")), _parse_svg_length(child.attrib.get("y1")))
                x2, y2 = _apply_mat_pt(mat, _parse_svg_length(child.attrib.get("x2")), _parse_svg_length(child.attrib.get("y2")))
                lx, ly = min(x1, x2), min(y1, y2)
                lw, lh = abs(x2 - x1), abs(y2 - y1)
                flip_y = (x1 < x2 and y1 > y2) or (x1 > x2 and y1 < y2)
                out.append(
                    _base_node(
                        "line",
                        name=el_name,
                        x=round(lx, 2),
                        y=round(ly, 2),
                        w=max(1.0, round(lw, 2)),
                        h=round(lh, 2),
                        opacity=round(op, 3),
                        stroke=stroke_hex or fill_hex or "token:border",
                        strokeWidth=max(1.0, round(stroke_w or 1.0, 2)),
                        flipY=flip_y,
                        arrowStart=False,
                        arrowEnd=False,
                    )
                )
                continue

            if tag in ("polyline", "polygon"):
                nums = [float(x) for x in _SVG_NUM_RE.findall(child.attrib.get("points") or "")]
                pts = [_apply_mat_pt(mat, nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
                if len(pts) == 2 and tag == "polyline":
                    (x1, y1), (x2, y2) = pts
                    out.append(
                        _base_node(
                            "line",
                            name=el_name,
                            x=round(min(x1, x2), 2),
                            y=round(min(y1, y2), 2),
                            w=max(1.0, round(abs(x2 - x1), 2)),
                            h=round(abs(y2 - y1), 2),
                            opacity=round(op, 3),
                            stroke=stroke_hex or fill_hex or "token:border",
                            strokeWidth=max(1.0, round(stroke_w or 1.0, 2)),
                            flipY=(x1 < x2 and y1 > y2) or (x1 > x2 and y1 < y2),
                            arrowStart=False,
                            arrowEnd=False,
                        )
                    )
                elif pts:
                    xs = [p[0] for p in pts]
                    ys = [p[1] for p in pts]
                    pad = max(2.0, stroke_w)
                    bx, by = min(xs) - pad, min(ys) - pad
                    bw, bh = max(4.0, max(xs) - min(xs) + pad * 2), max(4.0, max(ys) - min(ys) + pad * 2)
                    src = _serialize_svg_snippet(child, view_x=bx, view_y=by, view_w=bw, view_h=bh, mat=mat, style=style)
                    out.append(
                        _base_node(
                            "image",
                            name=el_name,
                            x=round(bx, 2),
                            y=round(by, 2),
                            w=round(bw, 2),
                            h=round(bh, 2),
                            opacity=round(op, 3),
                            src=src,
                            fit="contain",
                            intent=f"SVG {tag} embedded as vector image",
                        )
                    )
                continue

            if tag == "text":
                # Collect text + tspan lines
                parts: list[str] = []
                if child.text and child.text.strip():
                    parts.append(child.text.strip())
                for sp in child:
                    if _svg_local_tag(sp.tag) == "tspan":
                        stxt = "".join(sp.itertext()).strip()
                        if stxt:
                            parts.append(stxt)
                    if sp.tail and sp.tail.strip():
                        parts.append(sp.tail.strip())
                txt = "\n".join(parts) if parts else "".join(child.itertext()).strip()
                if not txt:
                    continue
                tx = _parse_svg_length(child.attrib.get("x"), 0.0)
                ty = _parse_svg_length(child.attrib.get("y"), 0.0)
                px, py = _apply_mat_pt(mat, tx, ty)
                fsize = max(8.0, _parse_svg_length(style.get("font-size"), 16.0))
                scale_y = math.hypot(mat[1], mat[4]) or 1.0
                fsize_scaled = max(8.0, round(fsize * scale_y, 2))
                fam_raw = (style.get("font-family") or "").split(",")[0].strip().strip('\"')
                if fam_raw:
                    font_counts[fam_raw] += 1
                fw_raw = style.get("font-weight")
                fw_int = None
                if fw_raw:
                    try:
                        fw_int = int(fw_raw)
                    except ValueError:
                        fw_int = None
                fweight, fitalic = _parse_font_weight_italic(
                    f"{fw_raw or ''} {style.get('font-style') or ''}".strip(),
                    explicit_weight=fw_int,
                )
                anchor = (style.get("text-anchor") or "start").lower()
                align = "center" if anchor == "middle" else ("right" if anchor == "end" else "left")
                longest = max((len(line) for line in txt.splitlines()), default=1)
                est_w = max(40.0, round(longest * fsize_scaled * 0.62 + 12.0, 2))
                est_h = max(20.0, round(len(txt.splitlines()) * fsize_scaled * 1.3 + 6.0, 2))
                if align == "center":
                    px -= est_w / 2.0
                elif align == "right":
                    px -= est_w
                # SVG y is baseline; shift up to top of text box
                py -= fsize_scaled * 0.85
                out.append(
                    _base_node(
                        "text",
                        name=el_name if el_name != "Text" else txt[:28],
                        x=round(px, 2),
                        y=round(max(0.0, py), 2),
                        w=est_w,
                        h=est_h,
                        rotation=rot,
                        opacity=round(op, 3),
                        text=txt,
                        fontFamily=fam_raw or None,
                        fontSize=fsize_scaled,
                        fontWeight=fweight,
                        italic=fitalic,
                        color=fill_hex or "token:text",
                        align=align,
                        valign="top",
                    )
                )
                continue

            if tag == "image":
                ix = _parse_svg_length(child.attrib.get("x"), 0.0)
                iy = _parse_svg_length(child.attrib.get("y"), 0.0)
                iw = _parse_svg_length(child.attrib.get("width"), 100.0)
                ih = _parse_svg_length(child.attrib.get("height"), 100.0)
                bx, by, bw, bh = _apply_mat_box(mat, ix, iy, iw, ih)
                href = (
                    child.attrib.get("href")
                    or child.attrib.get("{http://www.w3.org/1999/xlink}href")
                    or ""
                ).strip()
                if href.startswith("data:image/"):
                    src = href
                    intent = f"SVG embedded image: {el_name}"
                else:
                    unresolved_imgs += 1
                    src = ""
                    intent = f"Unresolved SVG image reference ({el_name})"
                out.append(
                    _base_node(
                        "image",
                        name=el_name,
                        x=round(bx, 2),
                        y=round(by, 2),
                        w=max(1.0, round(bw, 2)),
                        h=max(1.0, round(bh, 2)),
                        rotation=rot,
                        opacity=round(op, 3),
                        src=src,
                        fit="contain",
                        intent=intent,
                    )
                )
                continue

            # Complex elements (<path>, <use>, etc.) -> self-contained SVG image node
            approx_paths += 1
            bbox = _estimate_path_bbox(child.attrib.get("d", ""), mat) if tag == "path" else None
            if bbox is None:
                bx, by, bw, bh = 0.0, 0.0, fw, fh
            else:
                pad = max(2.0, stroke_w)
                bx = bbox[0] - pad
                by = bbox[1] - pad
                bw = bbox[2] + pad * 2
                bh = bbox[3] + pad * 2
            src = _serialize_svg_snippet(child, view_x=bx, view_y=by, view_w=bw, view_h=bh, mat=mat, style=style)
            out.append(
                _base_node(
                    "image",
                    name=el_name,
                    x=round(bx, 2),
                    y=round(by, 2),
                    w=max(4.0, round(bw, 2)),
                    h=max(4.0, round(bh, 2)),
                    opacity=round(op, 3),
                    src=src,
                    fit="contain",
                    intent=f"Approximated SVG <{tag}> embedded as image",
                )
            )
        return out

    children = _walk(root, base_mat, {}, 0)
    stem = Path(filename).stem or "Figma SVG"
    role, preset = _guess_frame_role_preset(fw, fh)
    frame = _make_frame(name=stem, x=0, y=0, w=fw, h=fh, role=role, preset=preset)
    frame["children"] = children
    pages = [{"id": _uid("pg"), "name": stem, "nodes": [frame]}]

    theme = _build_figma_theme(stem, color_counts, font_counts, source_label=Path(filename).name)
    rep.append(f"Imported SVG: 1 frame ({fw:.0f}x{fh:.0f}px), {len(children)} top-level element(s).")
    if approx_paths:
        rep.append(
            f"Warning: {approx_paths} complex SVG element(s) (e.g. <path>) were embedded as self-contained SVG image nodes."
        )
    if unresolved_imgs:
        rep.append(
            f"Warning: {unresolved_imgs} external/non-inline SVG <image> reference(s) were left as placeholders."
        )

    bp = normalize_blueprint(
        {
            "schema": "blueprint-studio/2",
            "meta": {
                "name": stem,
                "slug": slugify(stem),
                "version": "1.0.0",
                "description": f"Imported from SVG ({Path(filename).name})",
                "source": {"kind": "figma", "format": "svg", "fileName": Path(filename).name},
            },
            "brief": {
                "idea": f"Starter blueprint imported from SVG ({Path(filename).name}). Edit layers, bind data, and build outputs.",
            },
            "theme": theme,
            "pages": pages,
            "pipeline": {"engine": "duckdb", "nodes": [], "edges": []},
        }
    )
    c = _count_elements(bp)
    rep.append(
        f"Summary: {c['pages']} page(s), {c['frames']} frame(s), {c['text']} text node(s), "
        f"{c['shapes']} shape(s), {c['images']} image(s), {approx_paths + unresolved_imgs} unsupported/approximated item(s)."
    )
    return bp, rep


# ---------------------------------------------------------------------------
# 4. Figma REST API URL parser & fetcher
# ---------------------------------------------------------------------------


def parse_figma_file_key(file_url_or_key: str) -> str:
    """Extract and validate a Figma file key from a Figma HTTPS URL or raw file key.

    Rejects non-Figma URLs, non-HTTPS schemes, embedded credentials, and invalid keys.
    """
    raw = str(file_url_or_key or "").strip()
    if not raw:
        raise FigmaImportError("Figma URL or file key is required.")

    # Reject anything that looks like a URL with scheme, host, slashes, or dots unless valid Figma HTTPS URL
    if "://" in raw or "/" in raw or "." in raw or ":" in raw or "?" in raw or "#" in raw:
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme.lower() != "https":
            raise FigmaImportError("Only HTTPS Figma URLs (https://www.figma.com/...) or raw file keys are supported.")
        if parsed.username or parsed.password:
            raise FigmaImportError("Figma URL must not contain embedded credentials.")
        host = (parsed.hostname or "").lower()
        if host not in _FIGMA_HOSTS:
            raise FigmaImportError(f"Non-Figma URL rejected: host {host!r} is not figma.com.")
        parts = [p for p in parsed.path.split("/") if p]
        if any(p == ".." for p in parts):
            raise FigmaImportError("Invalid Figma URL path.")
        if len(parts) < 2 or parts[0].lower() not in _FIGMA_URL_PREFIXES:
            raise FigmaImportError(
                "Unsupported Figma URL path; expected /file/<key>, /design/<key>, /board/<key>, /proto/<key>, or /slides/<key>."
            )
        key = parts[1]
        if not _FIGMA_KEY_RE.match(key):
            raise FigmaImportError(f"Invalid Figma file key in URL: {key!r}.")
        return key

    if not _FIGMA_KEY_RE.match(raw):
        raise FigmaImportError("Invalid Figma file key format.")
    return raw


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any) -> Any:
        raise FigmaImportError(f"Unexpected HTTP redirect ({code}) from Figma API.")


def _figma_api_get_json(path: str, token: str, *, timeout: int = 30) -> dict[str, Any]:
    """GET a JSON document from api.figma.com without following redirects."""
    req = urllib.request.Request(
        f"https://api.figma.com{path}",
        headers={
            "X-Figma-Token": token,
            "Accept": "application/json",
            "User-Agent": "BlueprintStudio",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=max(1, int(timeout))) as resp:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_API_RESPONSE_BYTES:
                    raise FigmaImportError(
                        f"Figma API response exceeded maximum size limit ({MAX_API_RESPONSE_BYTES} bytes)."
                    )
                chunks.append(chunk)
            raw = b"".join(chunks)
    except FigmaImportError:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise FigmaImportError("Figma API authentication failed (check your personal access token).") from None
        if exc.code == 404:
            raise FigmaImportError("Figma file or image resource was not found or is not accessible.") from None
        if exc.code == 429:
            raise FigmaImportError("Figma API rate limit exceeded; retry later.") from None
        raise FigmaImportError(f"Figma API returned HTTP {exc.code}.") from None
    except urllib.error.URLError as exc:
        raise FigmaImportError(f"Unable to reach Figma API: {exc.reason}") from None
    except OSError as exc:
        raise FigmaImportError(f"Network error contacting Figma API: {exc}") from None

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FigmaImportError(f"Invalid JSON returned by Figma API: {exc}") from None
    if not isinstance(payload, dict):
        raise FigmaImportError("Figma API returned an unexpected response shape.")
    return payload


def _validate_figma_asset_url(url: Any) -> str | None:
    """Return an HTTPS Figma/S3 asset URL, or None for unsafe/unsupported URLs."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            return None
        if parsed.username is not None or parsed.password is not None or parsed.port not in (None, 443):
            return None
        host = parsed.hostname.lower()
    except ValueError:
        return None
    if host in _FIGMA_ASSET_EXACT_HOSTS or _FIGMA_ASSET_HOST_RE.match(host):
        return parsed.geturl()
    return None


def _is_raster_image(blob: bytes) -> bool:
    """Return True for PNG/JPEG/GIF/WebP bytes (never SVG or HTML)."""
    return bool(
        blob.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8", b"GIF8"))
        or (blob.startswith(b"RIFF") and len(blob) >= 12 and blob[8:12] == b"WEBP")
    )


def _download_figma_asset(
    url: Any,
    *,
    max_bytes: int = MAX_FIGMA_ASSET_BYTES,
    timeout: int = 30,
) -> bytes | None:
    """Download a Figma-hosted image without sending the Figma API token.

    The URL is validated against Figma/S3 HTTPS hosts and redirects are
    rejected. The caller validates image magic bytes before embedding.
    """
    safe_url = _validate_figma_asset_url(url)
    if safe_url is None:
        return None
    req = urllib.request.Request(
        safe_url,
        headers={"User-Agent": "BlueprintStudio", "Accept": "image/*"},
        method="GET",
    )
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=max(1, int(timeout))) as resp:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
    except Exception:
        return None


def _collect_rest_assets(document: dict[str, Any]) -> tuple[set[str], list[str]]:
    """Collect used image refs and rasterizable node ids from REST JSON."""
    image_refs: set[str] = set()
    raster_ids: list[str] = []
    seen_raster: set[str] = set()
    visited = 0
    image_fill_types = {
        "FRAME",
        "COMPONENT",
        "SYMBOL",
        "INSTANCE",
        "SECTION",
        "COMPONENT_SET",
        "RECTANGLE",
        "ROUNDED_RECTANGLE",
        "ELLIPSE",
    }

    def walk(node: dict[str, Any], depth: int = 0, inside_raster: bool = False) -> None:
        nonlocal visited
        if visited >= MAX_FIGMA_NODES or depth > MAX_KIWI_DEPTH:
            return
        if not isinstance(node, dict) or node.get("visible") is False:
            return
        visited += 1
        fig_type = str(node.get("type") or "").upper()
        node_id = str(node.get("id") or "")
        if not inside_raster and fig_type in _RASTER_FALLBACK_TYPES and node_id:
            bb = node.get("absoluteBoundingBox")
            width = float(bb.get("width", 0) or 0) if isinstance(bb, dict) else 0.0
            height = float(bb.get("height", 0) or 0) if isinstance(bb, dict) else 0.0
            if width > 0 and height > 0 and node_id not in seen_raster:
                seen_raster.add(node_id)
                raster_ids.append(node_id)
            inside_raster = True
        if not inside_raster and fig_type in image_fill_types:
            paints = node.get("fills")
            if isinstance(paints, list):
                for paint in paints:
                    if not isinstance(paint, dict) or paint.get("visible") is False:
                        continue
                    if str(paint.get("type") or "").upper() == "IMAGE":
                        ref = paint.get("imageRef")
                        if isinstance(ref, str) and ref:
                            image_refs.add(ref)
        children = node.get("children")
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    walk(child, depth + 1, inside_raster)

    root = document.get("document") if isinstance(document.get("document"), dict) else document
    raw_canvases = [
        child
        for child in (root.get("children") if isinstance(root.get("children"), list) else [])
        if isinstance(child, dict)
        and str(child.get("type") or "").upper() in ("CANVAS", "PAGE")
    ]
    visible_canvases = [
        canvas
        for canvas in raw_canvases
        if not canvas.get("internalOnly") and str(canvas.get("name") or "") != "Internal Only Canvas"
    ]
    canvases = visible_canvases or raw_canvases or [root]
    for canvas in canvases:
        children = canvas.get("children") if isinstance(canvas, dict) else None
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    walk(child)
        elif canvas is not root:
            walk(canvas)
    return image_refs, raster_ids


def _consume_budget(
    budget: dict[str, int],
    size: int,
    warnings: list[str],
    *,
    limit: int,
) -> bool:
    # Charge the base64-expanded size because the data URL is embedded in JSON.
    encoded_size = ((size + 2) // 3) * 4
    if budget["bytes"] + encoded_size > limit:
        if not budget.get("warned"):
            warnings.append("Figma asset budget reached; some assets were skipped.")
            budget["warned"] = 1
        return False
    budget["bytes"] += encoded_size
    return True


def _fetch_figma_image_fills(
    file_key: str,
    token: str,
    image_refs: set[str],
    *,
    timeout: int,
    budget: dict[str, int],
    warnings: list[str],
    limit: int = MAX_FIGMA_TOTAL_EMBED_BYTES,
) -> dict[str, bytes]:
    """Fetch used Figma image fills and return {image_ref_lower: bytes}."""
    if not image_refs:
        return {}
    try:
        payload = _figma_api_get_json(
            f"/v1/files/{urllib.parse.quote(file_key, safe='')}/images",
            token,
            timeout=timeout,
        )
    except FigmaImportError as exc:
        warnings.append(f"Figma image fills unavailable: {exc}")
        return {}
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    images = meta.get("images") if isinstance(meta.get("images"), dict) else {}
    needed = {ref.lower() for ref in image_refs}
    result: dict[str, bytes] = {}
    for ref, url in images.items():
        ref_text = str(ref)
        if ref_text.lower() not in needed:
            continue
        if len(result) >= MAX_FIGMA_IMAGE_FILLS:
            warnings.append(f"Figma image fills were capped at {MAX_FIGMA_IMAGE_FILLS}.")
            break
        remaining = max(0, limit - budget["bytes"])
        if remaining <= 0:
            break
        blob = _download_figma_asset(
            url,
            max_bytes=min(MAX_IMAGE_EMBED_BYTES, remaining),
            timeout=timeout,
        )
        if not blob or not _is_raster_image(blob):
            warnings.append(f"Figma image fill {ref_text[:12]} could not be downloaded as a raster image.")
            continue
        if not _consume_budget(budget, len(blob), warnings, limit=limit):
            continue
        result[ref_text.lower()] = blob
    missing = len(image_refs) - len(result)
    if missing:
        warnings.append(f"{missing} Figma image fill(s) had no downloadable image and remain placeholders.")
    return result


def _fetch_figma_node_renders(
    file_key: str,
    token: str,
    node_ids: list[str],
    *,
    scale: int = 2,
    max_nodes: int = MAX_FIGMA_NODE_RENDERS,
    timeout: int,
    budget: dict[str, int],
    warnings: list[str],
    limit: int = MAX_FIGMA_TOTAL_EMBED_BYTES,
) -> dict[str, bytes]:
    """Render Figma nodes to PNG via /v1/images and return {node_id: png_bytes}."""
    unique_ids = list(dict.fromkeys(str(node_id) for node_id in node_ids if node_id))
    if len(unique_ids) > max_nodes:
        warnings.append(f"Figma node rendering was capped at {max_nodes} node(s).")
        unique_ids = unique_ids[:max_nodes]
    result: dict[str, bytes] = {}
    for offset in range(0, len(unique_ids), FIGMA_IMAGE_BATCH_SIZE):
        if budget["bytes"] >= limit:
            break
        batch = unique_ids[offset : offset + FIGMA_IMAGE_BATCH_SIZE]
        batch_set = set(batch)
        query = urllib.parse.urlencode(
            {
                "ids": ",".join(batch),
                "format": "png",
                "scale": str(scale),
                "use_absolute_bounds": "true",
                "contents_only": "true",
            }
        )
        try:
            payload = _figma_api_get_json(
                f"/v1/images/{urllib.parse.quote(file_key, safe='')}?{query}",
                token,
                timeout=timeout,
            )
        except FigmaImportError as exc:
            warnings.append(f"Figma node rendering unavailable for one batch: {exc}")
            continue
        if payload.get("err"):
            warnings.append(f"Figma node rendering error: {str(payload.get('err'))[:200]}")
            continue
        images = payload.get("images") if isinstance(payload.get("images"), dict) else {}
        for node_id, url in images.items():
            if node_id not in batch_set or node_id in result:
                continue
            remaining = max(0, limit - budget["bytes"])
            if remaining <= 0:
                break
            blob = _download_figma_asset(
                url,
                max_bytes=min(MAX_FIGMA_ASSET_BYTES, remaining),
                timeout=timeout,
            )
            if not blob or not blob.startswith(b"\x89PNG\r\n\x1a\n"):
                warnings.append(f"Figma node {node_id} could not be rendered as a PNG.")
                continue
            if not _consume_budget(budget, len(blob), warnings, limit=limit):
                continue
            result[node_id] = blob
    return result


def figma_api_import(
    file_url_or_key: str,
    token: str,
    *,
    timeout: int = 30,
    include_reference: bool = True,
    imports_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Fetch a Figma file and convert it to an editable Blueprint.

    Image fills and complex vector nodes are fetched best-effort from Figma's
    image endpoints. When ``imports_dir`` and ``workspace_dir`` are supplied,
    top-level frames also get a source-reference render and fidelity report.
    The personal access token is sent only to api.figma.com and is never
    logged, returned, or stored.
    """
    file_key = parse_figma_file_key(file_url_or_key)
    tok = str(token or "").strip()
    if not tok:
        raise FigmaImportError("A Figma personal access token is required.")

    payload = _figma_api_get_json(
        f"/v1/files/{urllib.parse.quote(file_key, safe='')}",
        tok,
        timeout=timeout,
    )
    doc_name = str(payload.get("name") or file_key)
    warnings: list[str] = []
    budget = {"bytes": 0}
    image_refs, raster_ids = _collect_rest_assets(payload)
    image_fills = _fetch_figma_image_fills(
        file_key,
        tok,
        image_refs,
        timeout=timeout,
        budget=budget,
        warnings=warnings,
    )
    node_renders = _fetch_figma_node_renders(
        file_key,
        tok,
        raster_ids,
        scale=2,
        timeout=timeout,
        budget=budget,
        warnings=warnings,
    )
    bp, rep = figma_to_blueprint(
        payload,
        name=doc_name,
        file_key=file_key,
        images=image_fills,
        node_renders=node_renders,
        report=warnings,
    )

    if include_reference and imports_dir is not None and workspace_dir is not None:
        from .reference import attach_frame_references, reference_report_lines

        frame_by_source = {
            str(frame.get("sourceId")): frame
            for _, frame in iter_all_frames(bp)
            if frame.get("sourceId") and frame.get("visible", True)
        }
        reference_budget = {"bytes": 0}
        reference_pngs = _fetch_figma_node_renders(
            file_key,
            tok,
            list(frame_by_source),
            scale=2,
            max_nodes=40,
            timeout=timeout,
            budget=reference_budget,
            warnings=rep,
            limit=MAX_FIGMA_REFERENCE_BYTES,
        )
        frame_pngs = {
            frame_by_source[source_id]["id"]: blob
            for source_id, blob in reference_pngs.items()
            if source_id in frame_by_source
        }
        source_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        summary = attach_frame_references(
            bp,
            frame_pngs,
            source_name=doc_name,
            source_hash=source_hash,
            engine="Figma API render",
            imports_dir=imports_dir,
            workspace_dir=workspace_dir,
        )
        rep.extend(reference_report_lines(summary))
    return bp, rep


# ---------------------------------------------------------------------------
# 5. Unified dispatcher
# ---------------------------------------------------------------------------


def _extract_fig_thumbnail(data: bytes) -> bytes | None:
    """Extract a PNG preview from a ZIP-based .fig file, if present."""
    if not isinstance(data, (bytes, bytearray)) or bytes(data[:2]) != b"PK":
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(bytes(data)), "r") as zf:
            for info in zf.infolist():
                if not _safe_zip_member(info.filename) or info.is_dir():
                    continue
                name = info.filename.lstrip("./").lower()
                if name not in {"thumbnail.png", "thumbnail.jpg", "thumbnail.jpeg"}:
                    continue
                if info.file_size > MAX_IMAGE_EMBED_BYTES:
                    return None
                blob = zf.read(info)
                if blob.startswith(b"\x89PNG\r\n\x1a\n"):
                    return blob
                try:
                    from PIL import Image

                    with Image.open(io.BytesIO(blob)) as image:
                        output = io.BytesIO()
                        image.convert("RGBA").save(output, format="PNG")
                        return output.getvalue()
                except Exception:
                    return None
    except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error):
        return None
    return None


def import_figma_file(
    filename: str,
    data: bytes,
    *,
    token: str | None = None,
    include_reference: bool = True,
    imports_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Dispatch ``.fig``, ``.svg``, and Figma-exported ``.json`` into editable Blueprints.

    ``.fig`` vector nodes are rendered from their local geometry when
    CairoSVG is available. Single-frame local files can also carry a
    source-reference thumbnail/render when the caller supplies workspace
    directories and ``include_reference=True``.
    """
    del token  # Never persist or log caller tokens.

    def _attach_local_reference(
        bp: dict[str, Any],
        rep: list[str],
        image_bytes: bytes | None,
        *,
        engine: str,
        missing_note: str | None = None,
    ) -> None:
        if not include_reference or imports_dir is None or workspace_dir is None:
            return
        from .reference import attach_frame_references, reference_report_lines

        frames = [frame for _, frame in iter_all_frames(bp)]
        if len(frames) != 1:
            rep.append(
                "Local file preview is file-level; use Figma URL import for per-frame references."
            )
            return
        if not image_bytes:
            if missing_note:
                rep.append(missing_note)
            return
        summary = attach_frame_references(
            bp,
            {str(frames[0]["id"]): image_bytes},
            source_name=filename,
            source_hash=hashlib.sha256(data).hexdigest(),
            engine=engine,
            imports_dir=imports_dir,
            workspace_dir=workspace_dir,
        )
        rep.extend(reference_report_lines(summary))

    ext = Path(filename).suffix.lower()
    stem = Path(filename).stem or "Figma Design"
    if ext == ".fig":
        _, images = _extract_fig_container(data)
        message = decode_fig(data)
        bp, rep = figma_to_blueprint(
            message,
            name=stem,
            images=images,
            blobs=message.get("blobs") or [],
            source_label=filename,
        )
        _attach_local_reference(
            bp,
            rep,
            _extract_fig_thumbnail(data),
            engine="Figma .fig thumbnail",
            missing_note="Source reference: no embedded thumbnail found in .fig file.",
        )
        return bp, rep
    if ext == ".svg":
        bp, rep = import_figma_svg(filename, data)
        frames = [frame for _, frame in iter_all_frames(bp)]
        svg_png = None
        if include_reference and imports_dir is not None and workspace_dir is not None and len(frames) == 1:
            svg_png = _svg_to_png(data, float(frames[0]["w"]), float(frames[0]["h"]))
        _attach_local_reference(
            bp,
            rep,
            svg_png,
            engine="Figma SVG render",
            missing_note="Source reference: SVG preview could not be rendered (install cairosvg for reference images).",
        )
        return bp, rep
    if ext == ".json":
        if len(data) > MAX_API_RESPONSE_BYTES:
            raise FigmaImportError(f"Figma JSON exceeds size limit ({MAX_API_RESPONSE_BYTES} bytes).")
        try:
            doc = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FigmaImportError(f"Invalid Figma JSON file: {exc}") from exc
        if isinstance(doc, dict) and str(doc.get("schema") or "").startswith("blueprint-studio/"):
            raise FigmaImportError("Input JSON is already a Blueprint Studio document, not a Figma export.")
        doc_name = str(doc.get("name") or stem) if isinstance(doc, dict) else stem
        bp, rep = figma_to_blueprint(doc, name=doc_name, source_label=filename)
        if include_reference and imports_dir is not None and workspace_dir is not None:
            rep.append(
                "Source reference: not available for local Figma JSON; use Figma URL import for per-frame references."
            )
        return bp, rep
    raise FigmaImportError(f"Unsupported Figma file extension {ext!r}. Expected .fig, .svg, or .json.")

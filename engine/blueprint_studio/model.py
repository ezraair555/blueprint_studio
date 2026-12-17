"""Core data model, normalization, theme tokens, and template substitution.

Implements the Blueprint Studio v2 contract defined in ``docs/SCHEMA.md``.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import re
from pathlib import Path
from typing import Any, Iterator

from . import SCHEMA_ID

# ---------------------------------------------------------------------------
# Units & geometry constants (96 dpi CSS pixels)
# ---------------------------------------------------------------------------

DPI: float = 96.0
PT_TO_PX: float = 4.0 / 3.0
PX_TO_PT: float = 0.75

PRESETS: dict[str, tuple[int, int]] = {
    "slide-16x9": (1280, 720),
    "slide-4x3": (960, 720),
    "letter": (816, 1056),
    "letter-landscape": (1056, 816),
    "a4": (794, 1123),
    "a4-landscape": (1123, 794),
    "web": (1440, 900),
    "mobile": (390, 844),
    "sheet": (1280, 800),
}

# Role -> formats enabled by default (SCHEMA §1.1)
ROLE_FORMATS: dict[str, set[str]] = {
    "slide": {"pptx", "pdf", "html", "xlsx", "markdown"},
    "page": {"docx", "pdf", "html", "xlsx", "markdown"},
    "web": {"html", "pdf", "xlsx", "markdown"},
    "sheet": {"xlsx", "markdown"},
    "board": {"markdown"},
}

ALL_FORMATS: tuple[str, ...] = ("pdf", "pptx", "docx", "xlsx", "html", "markdown")


def px_to_pt(px: float) -> float:
    """Convert CSS pixels (96 dpi) to typographic points (72 dpi)."""
    return float(px) * PX_TO_PT


def pt_to_px(pt: float) -> float:
    """Convert typographic points (72 dpi) to CSS pixels (96 dpi)."""
    return float(pt) * PT_TO_PX


def px_to_in(px: float) -> float:
    """Convert CSS pixels (96 dpi) to inches."""
    return float(px) / DPI


def in_to_px(inches: float) -> float:
    """Convert inches to CSS pixels (96 dpi)."""
    return float(inches) * DPI


def slugify(text: str, default: str = "blueprint") -> str:
    """Return a clean snake_case identifier suitable for filenames and URLs."""
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip().lower()).strip("_")
    return s or default


def capabilities() -> dict[str, bool]:
    """Probe installed optional and core dependencies."""

    def _has(mod: str) -> bool:
        try:
            __import__(mod)
            return True
        except Exception:
            return False

    return {
        "pdf": True,
        "pptx": _has("pptx"),
        "docx": _has("docx"),
        "xlsx": _has("openpyxl"),
        "html": True,
        "markdown": True,
        "duckdb": _has("duckdb"),
        "pandas": _has("pandas"),
        "matplotlib": _has("matplotlib"),
        "pillow": _has("PIL"),
        "sqlalchemy": _has("sqlalchemy"),
        "requests": _has("requests"),
    }


# ---------------------------------------------------------------------------
# Color utilities
# ---------------------------------------------------------------------------

_HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


def normalize_hex(value: str | None) -> str | None:
    """Normalize a hex color string to uppercase ``#RRGGBB`` or return None."""
    if not value or not isinstance(value, str):
        return None
    v = value.strip()
    if v.lower() in ("transparent", "none", ""):
        return None
    m = _HEX_RE.match(v)
    if not m:
        return None
    raw = m.group(1)
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    elif len(raw) == 8:
        raw = raw[:6]
    return f"#{raw.upper()}"


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """Convert ``#RRGGBB`` to ``(r, g, b)`` integers in 0..255."""
    h = normalize_hex(hex_color) or "#000000"
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def hex_to_rgb_float(hex_color: str) -> tuple[float, float, float]:
    """Convert ``#RRGGBB`` to ``(r, g, b)`` floats in 0.0..1.0."""
    r, g, b = hex_to_rgb(hex_color)
    return r / 255.0, g / 255.0, b / 255.0


def rgb_to_hex(r: int, g: int, b: int) -> str:
    """Convert integer RGB channels (0..255) to uppercase ``#RRGGBB``."""
    return "#{:02X}{:02X}{:02X}".format(
        max(0, min(255, int(round(r)))),
        max(0, min(255, int(round(g)))),
        max(0, min(255, int(round(b)))),
    )


def mix_hex(hex1: str, hex2: str, t: float) -> str:
    """Linearly interpolate between two hex colors; ``t=0`` gives ``hex1``."""
    r1, g1, b1 = hex_to_rgb(hex1)
    r2, g2, b2 = hex_to_rgb(hex2)
    t = max(0.0, min(1.0, float(t)))
    return rgb_to_hex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t)


def relative_luminance(hex_color: str) -> float:
    """Approximate WCAG relative luminance in 0..1."""
    r, g, b = hex_to_rgb_float(hex_color)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


# ---------------------------------------------------------------------------
# Theme defaults & normalization (SCHEMA §2)
# ---------------------------------------------------------------------------


def default_theme() -> dict[str, Any]:
    """Return the built-in 'Blueprint Default' corporate theme."""
    return {
        "id": "blueprint_default",
        "name": "Blueprint Default",
        "version": "1.0",
        "description": "Clean corporate default theme for Blueprint Studio deliverables.",
        "sources": [],
        "colors": {
            "primary": "#1F3A93",
            "secondary": "#2E86DE",
            "accent1": "#1F3A93",
            "accent2": "#2E86DE",
            "accent3": "#10AC84",
            "accent4": "#F79F1F",
            "accent5": "#EE5253",
            "accent6": "#8E44AD",
            "dark1": "#0F172A",
            "light1": "#FFFFFF",
            "dark2": "#1E272E",
            "light2": "#F1F2F6",
            "background": "#FFFFFF",
            "surface": "#F5F7FA",
            "text": "#1E272E",
            "textMuted": "#57606F",
            "border": "#D2DAE2",
            "hyperlink": "#2E86DE",
            "success": "#10AC84",
            "warning": "#F79F1F",
            "danger": "#EE5253",
        },
        "chartPalette": [
            "#1F3A93",
            "#2E86DE",
            "#10AC84",
            "#F79F1F",
            "#EE5253",
            "#8E44AD",
        ],
        "fonts": {
            "heading": "Calibri Light",
            "body": "Calibri",
            "mono": "Consolas",
        },
        "typeScale": {
            "title": {"size": 36, "weight": 700, "font": "heading", "color": "token:primary"},
            "h1": {"size": 24, "weight": 700, "font": "heading", "color": "token:primary"},
            "h2": {"size": 18, "weight": 600, "font": "heading", "color": "token:text"},
            "h3": {"size": 14, "weight": 600, "font": "heading", "color": "token:text"},
            "body": {"size": 11, "weight": 400, "font": "body", "color": "token:text"},
            "caption": {"size": 9, "weight": 400, "font": "body", "color": "token:textMuted"},
        },
        "spacing": {"unit": 8, "pageMargin": 72, "slideMargin": 48},
        "shapes": {"radius": 6, "strokeWidth": 1, "shadow": False},
        "tables": {
            "headerFill": "token:primary",
            "headerText": "#FFFFFF",
            "zebraFill": "token:light2",
            "border": "token:border",
            "fontSize": 10,
        },
        "slide": {"w": 1280, "h": 720, "layouts": ["Title Slide", "Title and Content", "Blank"]},
        "page": {
            "size": "letter",
            "w": 816,
            "h": 1056,
            "margins": {"top": 96, "right": 96, "bottom": 96, "left": 96},
        },
        "logo": None,
        "templates": {"pptx": None, "docx": None, "xlsx": None},
        "voice": "Confident, concise, data-first.",
        "rules": [
            "Use primary for titles and section anchors; reserve accents for data emphasis.",
            "Keep at most 3 accent colors per slide or page.",
            "Maintain consistent margins and generous whitespace around tables and charts.",
        ],
    }


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        elif v is not None:
            out[k] = copy.deepcopy(v)
    return out


def normalize_theme(theme: dict[str, Any] | None) -> dict[str, Any]:
    """Merge a partial theme dict with Blueprint Default and sanitize fields."""
    base = default_theme()
    if not isinstance(theme, dict):
        return base
    merged = _deep_merge(base, theme)
    merged["id"] = slugify(str(merged.get("id") or merged.get("name") or "blueprint_default"))
    if not merged.get("chartPalette"):
        c = merged["colors"]
        merged["chartPalette"] = [
            c.get(f"accent{i}", base["colors"][f"accent{i}"]) for i in range(1, 7)
        ]
    # Keep nullable fields explicitly present
    if "logo" not in merged:
        merged["logo"] = None
    if "templates" not in merged or not isinstance(merged["templates"], dict):
        merged["templates"] = {"pptx": None, "docx": None, "xlsx": None}
    else:
        for k in ("pptx", "docx", "xlsx"):
            merged["templates"].setdefault(k, None)
    return merged


# ---------------------------------------------------------------------------
# Token & style resolution
# ---------------------------------------------------------------------------


def resolve_color(
    value: Any,
    theme: dict[str, Any],
    fallback: str | None = None,
) -> str | None:
    """Resolve a color token (``token:primary``), hex string, or ``transparent``.

    Returns an uppercase ``#RRGGBB`` string, or ``None`` for transparent/absent.
    """
    if value is None:
        return normalize_hex(fallback) if fallback else None
    if not isinstance(value, str):
        return normalize_hex(fallback) if fallback else None
    v = value.strip()
    if not v or v.lower() in ("transparent", "none"):
        return None
    if v.startswith("token:"):
        key = v[6:].strip()
        colors = (theme or {}).get("colors") or {}
        resolved = colors.get(key)
        if resolved is None:
            resolved = default_theme()["colors"].get(key)
        if isinstance(resolved, str) and resolved.startswith("token:"):
            return resolve_color(resolved, theme, fallback)
        return normalize_hex(resolved) or (normalize_hex(fallback) if fallback else None)
    hx = normalize_hex(v)
    if hx:
        return hx
    return normalize_hex(fallback) if fallback else None


def resolve_font(
    value: Any,
    theme: dict[str, Any],
    fallback: str = "Calibri",
) -> str:
    """Resolve ``token:heading|body|mono`` or bare token keys to a font family."""
    fonts = (theme or {}).get("fonts") or default_theme()["fonts"]
    if not value or not isinstance(value, str):
        return str(fonts.get("body") or fallback)
    v = value.strip()
    if v.startswith("token:"):
        key = v[6:].strip()
        return str(fonts.get(key) or fonts.get("body") or fallback)
    if v in ("heading", "body", "mono"):
        return str(fonts.get(v) or fallback)
    return v


def resolve_chart_palette(theme: dict[str, Any]) -> list[str]:
    """Return the theme's chart palette resolved to ``#RRGGBB`` hex strings."""
    raw = (theme or {}).get("chartPalette") or default_theme()["chartPalette"]
    out: list[str] = []
    for item in raw:
        hx = resolve_color(item, theme, fallback="#1F3A93")
        if hx:
            out.append(hx)
    return out or list(default_theme()["chartPalette"])


def resolve_text_style(node: dict[str, Any], theme: dict[str, Any]) -> dict[str, Any]:
    """Resolve effective text styling for a node.

    Resolution order (SCHEMA §1.2):
    explicit node value (non-null) -> ``theme.typeScale[textStyle]`` -> defaults.
    """
    t = theme or default_theme()
    type_scale = t.get("typeScale") or default_theme()["typeScale"]
    style_key = node.get("textStyle")
    ts = type_scale.get(style_key) if style_key else None
    body_ts = type_scale.get("body") or {"size": 11, "weight": 400, "font": "body", "color": "token:text"}

    # Font size: node.fontSize is in px; theme.typeScale.size is in pt -> convert to px.
    if node.get("fontSize") is not None:
        font_size_px = float(node["fontSize"])
    elif ts and ts.get("size") is not None:
        font_size_px = pt_to_px(float(ts["size"]))
    else:
        font_size_px = pt_to_px(float(body_ts.get("size", 11)))

    # Font family
    if node.get("fontFamily"):
        font_family = resolve_font(node["fontFamily"], t)
    elif ts and ts.get("font"):
        font_family = resolve_font(f"token:{ts['font']}" if not str(ts["font"]).startswith("token:") else ts["font"], t)
    else:
        font_family = resolve_font("token:body", t)

    # Weight
    if node.get("fontWeight") is not None:
        font_weight = int(node["fontWeight"])
    elif ts and ts.get("weight") is not None:
        font_weight = int(ts["weight"])
    else:
        font_weight = int(body_ts.get("weight", 400))

    # Color
    if node.get("color") is not None:
        color = resolve_color(node["color"], t, fallback="#1E272E")
    elif ts and ts.get("color") is not None:
        color = resolve_color(ts["color"], t, fallback="#1E272E")
    else:
        color = resolve_color(body_ts.get("color", "token:text"), t, fallback="#1E272E")

    return {
        "fontFamily": font_family,
        "fontSize": font_size_px,
        "fontSizePt": px_to_pt(font_size_px),
        "fontWeight": font_weight,
        "bold": font_weight >= 600,
        "italic": bool(node.get("italic", False)),
        "underline": bool(node.get("underline", False)),
        "color": color or "#1E272E",
        "align": str(node.get("align") or "left"),
        "valign": str(node.get("valign") or "top"),
        "lineHeight": float(node.get("lineHeight") or 1.25),
    }


# ---------------------------------------------------------------------------
# Blueprint normalization (SCHEMA §1)
# ---------------------------------------------------------------------------


def _normalize_node(node: dict[str, Any], theme: dict[str, Any]) -> dict[str, Any]:
    n = copy.deepcopy(node)
    ntype = str(n.get("type") or "rect")
    n["type"] = ntype
    n.setdefault("id", "n")
    n.setdefault("name", ntype.capitalize())
    n["x"] = float(n.get("x", 0))
    n["y"] = float(n.get("y", 0))
    n["w"] = float(n.get("w", 100))
    n["h"] = float(n.get("h", 40))
    n["rotation"] = float(n.get("rotation", 0) or 0)
    n["opacity"] = float(n.get("opacity", 1) if n.get("opacity") is not None else 1.0)
    n["visible"] = bool(n.get("visible", True))
    n["locked"] = bool(n.get("locked", False))
    n["nameCustom"] = bool(n.get("nameCustom", False))
    n["underline"] = bool(n.get("underline", False))
    n.setdefault("intent", "")
    n.setdefault("bind", None)
    n.setdefault("aiText", None)

    shapes = (theme or {}).get("shapes") or {}
    if ntype == "text":
        n.setdefault("fill", "transparent")
        n.setdefault("stroke", "transparent")
        n.setdefault("strokeWidth", 0)
    elif ntype == "line":
        n.setdefault("fill", "transparent")
        n.setdefault("stroke", "token:text")
        n.setdefault("strokeWidth", 2)
        n.setdefault("flipY", False)
        n.setdefault("arrowStart", False)
        n.setdefault("arrowEnd", False)
    elif ntype == "image":
        n.setdefault("fill", "transparent")
        n.setdefault("stroke", "transparent")
        n.setdefault("strokeWidth", 0)
        n.setdefault("src", "")
        n.setdefault("fit", "contain")
    elif ntype == "icon":
        n.setdefault("fill", "transparent")
        n.setdefault("stroke", "transparent")
        n.setdefault("strokeWidth", 0)
        n.setdefault("src", "")
        n.setdefault("icon", "chart")
        n.setdefault("color", "token:primary")
        n.setdefault("iconStroke", 2)
    elif ntype == "kpi":
        n.setdefault("fill", "token:surface")
        n.setdefault("stroke", "token:border")
        n.setdefault("strokeWidth", shapes.get("strokeWidth", 1))
        n.setdefault("radius", shapes.get("radius", 6))
        n.setdefault("text", "0")
        n.setdefault("sub", "")
        n.setdefault("delta", "")
        n.setdefault("trend", "flat")
    elif ntype == "chart":
        n.setdefault("fill", "token:background")
        n.setdefault("stroke", "token:border")
        n.setdefault("strokeWidth", shapes.get("strokeWidth", 1))
        n.setdefault("radius", shapes.get("radius", 6))
        n.setdefault("text", "")
        n.setdefault("chartType", "column")
        n.setdefault("data", {"categories": [], "series": []})
        n.setdefault("showLegend", True)
        n.setdefault("showValues", False)
    elif ntype == "table":
        tbl = (theme or {}).get("tables") or {}
        n.setdefault("fill", "token:background")
        n.setdefault("stroke", tbl.get("border", "token:border"))
        n.setdefault("strokeWidth", 1)
        n.setdefault("text", "")
        n.setdefault("columns", [])
        n.setdefault("rows", [])
        n.setdefault("headerFill", tbl.get("headerFill", "token:primary"))
        n.setdefault("headerColor", tbl.get("headerText", "#FFFFFF"))
        n.setdefault("zebra", True)
        if n.get("fontSize") is None:
            n["fontSize"] = pt_to_px(float(tbl.get("fontSize", 10)))
    elif ntype == "group":
        n["children"] = [_normalize_node(c, theme) for c in (n.get("children") or [])]
    else:
        n.setdefault("fill", "token:surface")
        n.setdefault("stroke", "token:border")
        n.setdefault("strokeWidth", shapes.get("strokeWidth", 1))

    n.setdefault("radius", shapes.get("radius", 0) if ntype in ("rect", "kpi", "chart") else 0)
    n.setdefault("shadow", bool(shapes.get("shadow", False)))
    return n


def _normalize_frame(frame: dict[str, Any], theme: dict[str, Any]) -> dict[str, Any]:
    f = copy.deepcopy(frame)
    f["type"] = "frame"
    f.setdefault("id", "f1")
    f.setdefault("name", "Frame")
    f["x"] = float(f.get("x", 0))
    f["y"] = float(f.get("y", 0))

    preset = str(f.get("preset") or "custom")
    f["preset"] = preset
    if preset in PRESETS:
        pw, ph = PRESETS[preset]
        f["w"] = float(f.get("w") or pw)
        f["h"] = float(f.get("h") or ph)
    else:
        f["w"] = float(f.get("w") or 1280)
        f["h"] = float(f.get("h") or 720)

    f.setdefault("fill", "token:background")
    role = str(f.get("role") or "")
    if not role:
        if preset.startswith("slide"):
            role = "slide"
        elif preset in ("letter", "letter-landscape", "a4", "a4-landscape"):
            role = "page"
        elif preset in ("web", "mobile"):
            role = "web"
        elif preset == "sheet":
            role = "sheet"
        else:
            role = "slide"
    f["role"] = role
    f["clip"] = bool(f.get("clip", True))
    f["notes"] = str(f.get("notes") or "")

    exp_default = {"pdf": True, "pptx": True, "docx": True, "html": True, "xlsx": True}
    exp = dict(exp_default)
    if isinstance(f.get("export"), dict):
        for k, v in f["export"].items():
            exp[k] = bool(v)
    f["export"] = exp

    f["children"] = [_normalize_node(c, theme) for c in (f.get("children") or [])]
    return f


def normalize_blueprint(doc: dict[str, Any]) -> dict[str, Any]:
    """Return a normalized copy of a blueprint document with all defaults filled."""
    if not isinstance(doc, dict):
        raise ValueError("Blueprint document must be a JSON object")
    bp = copy.deepcopy(doc)
    bp["schema"] = bp.get("schema") or SCHEMA_ID

    meta = bp.get("meta") if isinstance(bp.get("meta"), dict) else {}
    name = str(meta.get("name") or "Untitled Blueprint")
    norm_meta = copy.deepcopy(meta)
    norm_meta.update(
        {
            "name": name,
            "slug": slugify(str(meta.get("slug") or name)),
            "version": str(meta.get("version") or "1.0.0"),
            "author": str(meta.get("author") or ""),
            "description": str(meta.get("description") or ""),
            "updated": str(meta.get("updated") or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        }
    )
    bp["meta"] = norm_meta

    brief = bp.get("brief") if isinstance(bp.get("brief"), dict) else {}
    bp["brief"] = {
        "idea": str(brief.get("idea") or ""),
        "audience": str(brief.get("audience") or ""),
        "tone": str(brief.get("tone") or ""),
        "aiRules": str(brief.get("aiRules") or ""),
        "notes": str(brief.get("notes") or ""),
    }

    params = bp.get("params") if isinstance(bp.get("params"), list) else []
    norm_params = []
    for p in params:
        if isinstance(p, dict) and p.get("name"):
            norm_params.append(
                {
                    "name": str(p["name"]),
                    "type": str(p.get("type") or "string"),
                    "default": p.get("default", ""),
                    "description": str(p.get("description") or ""),
                }
            )
    bp["params"] = norm_params

    theme = normalize_theme(bp.get("theme"))
    bp["theme"] = theme

    pages_raw = bp.get("pages") if isinstance(bp.get("pages"), list) else []
    norm_pages = []
    for idx, pg in enumerate(pages_raw):
        if not isinstance(pg, dict):
            continue
        nodes = []
        for nd in pg.get("nodes") or []:
            if not isinstance(nd, dict):
                continue
            if nd.get("type") == "frame":
                nodes.append(_normalize_frame(nd, theme))
            else:
                nodes.append(_normalize_node(nd, theme))
        norm_pages.append(
            {
                "id": str(pg.get("id") or f"pg{idx + 1}"),
                "name": str(pg.get("name") or f"Page {idx + 1}"),
                "nodes": nodes,
            }
        )
    bp["pages"] = norm_pages

    bp["components"] = bp.get("components") if isinstance(bp.get("components"), list) else []

    pipe = bp.get("pipeline") if isinstance(bp.get("pipeline"), dict) else {}
    bp["pipeline"] = {
        "engine": str(pipe.get("engine") or "duckdb"),
        "nodes": list(pipe.get("nodes") or []),
        "edges": list(pipe.get("edges") or []),
    }

    metrics_raw = bp.get("metrics") if isinstance(bp.get("metrics"), list) else []
    bp["metrics"] = [dict(m) for m in metrics_raw if isinstance(m, dict)]

    outputs_raw = bp.get("outputs") if isinstance(bp.get("outputs"), dict) else {}
    outputs: dict[str, dict[str, Any]] = {}
    for fmt in ALL_FORMATS:
        entry = outputs_raw.get(fmt)
        if isinstance(entry, dict):
            merged = dict(entry)
            merged["enabled"] = bool(entry.get("enabled", True))
            outputs[fmt] = merged
        elif isinstance(entry, bool):
            outputs[fmt] = {"enabled": entry}
        else:
            outputs[fmt] = {"enabled": True}
    bp["outputs"] = outputs
    return bp


def load_blueprint(path: str | Path) -> dict[str, Any]:
    """Load and normalize a ``*.blueprint.json`` file from disk."""
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    return normalize_blueprint(data)


def load_theme(path: str | Path) -> dict[str, Any]:
    """Load and normalize a ``theme.json`` file from disk."""
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    return normalize_theme(data)


def save_json(path: str | Path, obj: Any) -> Path:
    """Write deterministic formatted JSON to disk."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Placeholder substitution: {{param}}, {{meta.name}}, {{today}}
# ---------------------------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}|\$\{\s*([a-zA-Z0-9_.-]+)\s*\}")


def coerce_param_value(raw: Any, ptype: str) -> Any:
    """Coerce a parameter value according to its schema type."""
    if raw is None:
        return None
    if ptype == "number":
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return raw
        s = str(raw).strip()
        try:
            return int(s) if re.match(r"^-?\d+$", s) else float(s)
        except ValueError:
            return raw
    if ptype == "bool":
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in ("true", "1", "yes", "y", "on"):
            return True
        if s in ("false", "0", "no", "n", "off"):
            return False
        return bool(raw)
    return str(raw)


def build_param_map(
    blueprint: dict[str, Any],
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build effective parameter dictionary including built-in tokens."""
    overrides = overrides or {}
    out: dict[str, Any] = {}
    for p in blueprint.get("params") or []:
        name = p["name"]
        ptype = p.get("type", "string")
        val = overrides[name] if name in overrides else p.get("default", "")
        out[name] = coerce_param_value(val, ptype)
    for k, v in overrides.items():
        if k not in out:
            out[k] = v
    meta = blueprint.get("meta") or {}
    out.setdefault("meta.name", meta.get("name", ""))
    out.setdefault("meta.slug", meta.get("slug", ""))
    out.setdefault("meta.version", meta.get("version", ""))
    out.setdefault("meta.author", meta.get("author", ""))
    out.setdefault("meta.description", meta.get("description", ""))
    out.setdefault("today", _dt.date.today().isoformat())
    return out


def validate_and_coerce_params(
    blueprint: dict[str, Any],
    overrides: dict[str, Any] | None = None,
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Validate & coerce runtime parameters against declared blueprint.parameters.

    Supports types: month (YYYY-MM), date (YYYY-MM-DD), int, float/number, bool, string, list.
    Enforces required, allowed/choices/enum, and (when strict=True) rejects unknown names.
    """
    declared = blueprint.get("parameters") or []
    by_name: dict[str, dict[str, Any]] = {}
    for item in declared:
        if isinstance(item, dict) and item.get("name"):
            by_name[str(item["name"]).strip()] = item

    ov = dict(overrides or {})
    if strict and by_name:
        unknown = sorted(k for k in ov if k not in by_name)
        if unknown:
            raise ValueError(f"Unknown parameter(s): {unknown!r}")

    out: dict[str, Any] = {}
    for name, spec in by_name.items():
        ptype = str(spec.get("type") or "string").strip().lower()
        required = bool(spec.get("required", False))
        raw = ov[name] if name in ov else spec.get("default")
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if required:
                raise ValueError(f"Required parameter {name!r} is missing")
            out[name] = raw
            continue
        val = _strict_coerce(name, raw, ptype)
        allowed = spec.get("allowed") or spec.get("choices") or spec.get("enum")
        if isinstance(allowed, list) and allowed:
            if isinstance(val, list):
                bad = [v for v in val if v not in allowed and str(v) not in [str(a) for a in allowed]]
                if bad:
                    raise ValueError(f"Parameter {name!r} has disallowed value(s): {bad!r} (allowed: {allowed!r})")
            elif val not in allowed and str(val) not in [str(a) for a in allowed]:
                raise ValueError(f"Parameter {name!r} value {val!r} not in allowed {allowed!r}")
        out[name] = val

    for k, v in ov.items():
        if k not in out:
            out[k] = v
    return out


def _strict_coerce(name: str, raw: Any, ptype: str) -> Any:
    if ptype == "month":
        s = str(raw).strip()
        if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", s):
            raise ValueError(f"Parameter {name!r} expected month YYYY-MM, got {raw!r}")
        return s
    if ptype == "date":
        s = str(raw).strip()
        try:
            _dt.date.fromisoformat(s)
        except ValueError as exc:
            raise ValueError(f"Parameter {name!r} expected ISO date YYYY-MM-DD, got {raw!r}") from exc
        return s
    if ptype in ("int", "integer"):
        if isinstance(raw, bool):
            raise ValueError(f"Parameter {name!r} expected int, got bool {raw!r}")
        try:
            return int(str(raw).strip())
        except ValueError as exc:
            raise ValueError(f"Parameter {name!r} expected int, got {raw!r}") from exc
    if ptype in ("float", "number"):
        if isinstance(raw, bool):
            raise ValueError(f"Parameter {name!r} expected {ptype}, got bool {raw!r}")
        try:
            f = float(str(raw).strip())
            return int(f) if ptype == "number" and isinstance(raw, int) else f
        except ValueError as exc:
            raise ValueError(f"Parameter {name!r} expected {ptype}, got {raw!r}") from exc
    if ptype in ("bool", "boolean"):
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in ("true", "1", "yes", "on"):
            return True
        if s in ("false", "0", "no", "off"):
            return False
        raise ValueError(f"Parameter {name!r} expected bool, got {raw!r}")
    if ptype == "list":
        if isinstance(raw, list):
            return list(raw)
        if isinstance(raw, str):
            return [item.strip() for item in raw.split(",") if item.strip()]
        return [raw]
    return str(raw)


def substitute_text(text: Any, param_map: dict[str, Any], *, strict: bool = False) -> str:
    """Substitute ``{{key}}`` and ``${key}`` placeholders using ``param_map``."""
    if text is None:
        return ""
    s = str(text)
    if "{{" not in s and "${" not in s:
        return s

    missing: list[str] = []

    def _repl(m: re.Match[str]) -> str:
        key = m.group(1) or m.group(2)
        if key in param_map and param_map[key] is not None:
            return str(param_map[key])
        missing.append(key)
        return m.group(0)

    res = _PLACEHOLDER_RE.sub(_repl, s)
    if strict and missing:
        raise ValueError(f"Unresolved parameter placeholder(s): {sorted(set(missing))!r}")
    return res


def _sub_node_texts(node: dict[str, Any], param_map: dict[str, Any]) -> None:
    for field in ("text", "sub", "delta"):
        if field in node and isinstance(node[field], str):
            node[field] = substitute_text(node[field], param_map)
    if node.get("type") == "table":
        node["columns"] = [substitute_text(c, param_map) for c in (node.get("columns") or [])]
        new_rows = []
        for row in node.get("rows") or []:
            new_rows.append(
                [substitute_text(cell, param_map) if isinstance(cell, str) else cell for cell in row]
            )
        node["rows"] = new_rows
    elif node.get("type") == "chart":
        data = node.get("data")
        if isinstance(data, dict):
            data["categories"] = [
                substitute_text(c, param_map) if isinstance(c, str) else c
                for c in (data.get("categories") or [])
            ]
            for s in data.get("series") or []:
                if isinstance(s, dict) and isinstance(s.get("name"), str):
                    s["name"] = substitute_text(s["name"], param_map)
    elif node.get("type") == "group":
        for child in node.get("children") or []:
            _sub_node_texts(child, param_map)


def substitute_blueprint_texts(
    blueprint: dict[str, Any],
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a copy of the blueprint with ``{{...}}`` placeholders resolved."""
    bp = copy.deepcopy(blueprint)
    pmap = build_param_map(bp, overrides)
    for page in bp.get("pages") or []:
        for node in page.get("nodes") or []:
            if node.get("type") == "frame":
                if isinstance(node.get("notes"), str):
                    node["notes"] = substitute_text(node["notes"], pmap)
                for child in node.get("children") or []:
                    _sub_node_texts(child, pmap)
            else:
                _sub_node_texts(node, pmap)
    return bp


# ---------------------------------------------------------------------------
# Node flattening & frame export routing
# ---------------------------------------------------------------------------


def flatten_nodes(
    nodes: list[dict[str, Any]],
    *,
    include_hidden: bool = False,
    include_notes: bool = False,
) -> list[dict[str, Any]]:
    """Flatten ``group`` nodes recursively into a render-ordered list.

    Per SCHEMA §1.3, children inside a ``group`` already carry frame-local
    coordinates, so no offset adjustment is needed.
    """
    result: list[dict[str, Any]] = []
    for n in nodes or []:
        if not include_hidden and not n.get("visible", True):
            continue
        ntype = n.get("type")
        if ntype == "note" and not include_notes:
            continue
        if ntype == "group":
            result.extend(
                flatten_nodes(
                    n.get("children") or [],
                    include_hidden=include_hidden,
                    include_notes=include_notes,
                )
            )
        else:
            result.append(n)
    return result


def iter_all_frames(blueprint: dict[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Yield ``(page, frame)`` for every top-level frame across all pages."""
    for page in blueprint.get("pages") or []:
        for node in page.get("nodes") or []:
            if node.get("type") == "frame":
                yield page, node


def iter_exportable_frames(
    blueprint: dict[str, Any],
    fmt: str,
    *,
    fallback: bool = True,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Return ``(page, frame)`` pairs to export for format ``fmt``.

    Follows SCHEMA §1.1 role routing and ``frame.export`` override flags:
    - ``board`` frames are exported ONLY to ``markdown``.
    - ``export[fmt] == False`` suppresses a frame for ``fmt``.
    - If ``fallback`` is True and a blueprint has no frames matching ``fmt``'s
      primary role (e.g. a slide-only blueprint rendered to DOCX), non-board
      frames with ``export[fmt] != False`` are returned so exports aren't empty.
    """
    fmt = fmt.lower()
    matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for page, frame in iter_all_frames(blueprint):
        role = str(frame.get("role") or "slide")
        allowed_roles = ROLE_FORMATS.get(role, ROLE_FORMATS["slide"])
        if fmt not in allowed_roles:
            continue
        if fmt != "markdown" and frame.get("export", {}).get(fmt, True) is False:
            continue
        matched.append((page, frame))

    if matched or not fallback or fmt == "markdown":
        return matched

    # Fallback: include non-board frames not explicitly disabled for fmt
    fb: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for page, frame in iter_all_frames(blueprint):
        role = str(frame.get("role") or "slide")
        if role == "board":
            continue
        if role == "sheet" and fmt in ("pptx", "docx"):
            continue
        if frame.get("export", {}).get(fmt, True) is False:
            continue
        fb.append((page, frame))
    return fb

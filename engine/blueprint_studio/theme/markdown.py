"""Render corporate themes to human/AI-readable ``THEME.md`` and parse them back."""

from __future__ import annotations

import json
import re
from typing import Any

from ..model import normalize_theme, pt_to_px, resolve_chart_palette, resolve_color, resolve_font

_COLOR_ROLES: list[tuple[str, str, str]] = [
    ("primary", "Primary Brand", "Slide titles, H1 headings, table headers, KPI accent bars."),
    ("secondary", "Secondary Brand", "Secondary callouts, supporting highlights, hyperlinks."),
    ("accent1", "Chart Series 1", "Primary data series in charts and visual emphasis."),
    ("accent2", "Chart Series 2", "Second data series or comparative benchmark."),
    ("accent3", "Chart Series 3 / Positive", "Third data series; positive trend indicators."),
    ("accent4", "Chart Series 4 / Caution", "Fourth data series; warning callouts."),
    ("accent5", "Chart Series 5 / Alert", "Fifth data series; negative deltas or risks."),
    ("accent6", "Chart Series 6", "Sixth data series for multi-category charts."),
    ("background", "Canvas Background", "Default slide, page, and web background."),
    ("surface", "Card / Surface", "KPI cards, callout panels, subtle containers."),
    ("text", "Primary Text", "Body copy, table cells, axis labels."),
    ("textMuted", "Muted Text", "Captions, footnotes, secondary labels, grid ticks."),
    ("border", "Border / Gridline", "Card borders, table dividers, chart gridlines."),
    ("hyperlink", "Hyperlink", "Clickable links and references."),
    ("success", "Semantic Success", "Positive KPI delta badges and pass states."),
    ("warning", "Semantic Warning", "Caution badges and threshold alerts."),
    ("danger", "Semantic Danger", "Negative KPI deltas and validation failures."),
]


def render_theme_markdown(theme: dict[str, Any]) -> str:
    """Render a Theme object into a comprehensive ``THEME.md`` instruction guide.

    Includes a ``## Machine-Readable Tokens`` section with the exact JSON fenced
    block so ``parse_theme_markdown`` can re-import the theme losslessly.
    """
    t = normalize_theme(theme)
    colors = t["colors"]
    fonts = t["fonts"]
    tscale = t["typeScale"]
    spacing = t["spacing"]
    shapes = t["shapes"]
    tables = t["tables"]
    slide = t["slide"]
    page = t["page"]
    margins = page.get("margins") or {}
    palette = resolve_chart_palette(t)
    sources = t.get("sources") or []
    rules = t.get("rules") or []

    lines: list[str] = [
        f"# {t['name']} — Corporate Theme Specification",
        "",
        f"> **Theme ID**: `{t['id']}` · **Version**: `{t.get('version', '1.0')}`",
        "",
        "This document is the authoritative visual specification for both human designers and AI agents generating presentations, reports, spreadsheets, and web artifacts.",
        "",
        "## 1. Brand Identity & Voice",
        "",
        f"- **Description**: {t.get('description') or 'Standard corporate visual identity.'}",
        f"- **Voice & Tone**: {t.get('voice') or 'Confident, concise, data-first.'}",
        f"- **Logo**: {'Embedded (' + str(t['logo'].get('placement', 'top-right')) + ')' if isinstance(t.get('logo'), dict) and t['logo'].get('src') else 'None configured'}",
        "",
        "## 2. Color Palette",
        "",
        "| Token | Hex | Role | Usage Guidance |",
        "| :--- | :--- | :--- | :--- |",
    ]

    for key, role, usage in _COLOR_ROLES:
        hx = resolve_color(f"token:{key}", t) or colors.get(key, "")
        lines.append(f"| `token:{key}` | `{hx}` | {role} | {usage} |")

    lines.extend(
        [
            "",
            "## 3. Typography",
            "",
            f"- **Heading Font (`token:heading`)**: `{fonts.get('heading')}`",
            f"- **Body Font (`token:body`)**: `{fonts.get('body')}`",
            f"- **Monospace Font (`token:mono`)**: `{fonts.get('mono')}`",
            "",
            "| Style | Font Family | Size (pt) | Size (px @ 96dpi) | Weight | Color Token |",
            "| :--- | :--- | ---: | ---: | ---: | :--- |",
        ]
    )

    for sk in ("title", "h1", "h2", "h3", "body", "caption"):
        spec = tscale.get(sk) or {}
        pt = float(spec.get("size", 11))
        px = round(pt_to_px(pt), 1)
        fam = resolve_font(f"token:{spec.get('font', 'body')}", t)
        lines.append(
            f"| `{sk}` | `{fam}` | {pt:g} pt | {px:g} px | {spec.get('weight', 400)} | `{spec.get('color', 'token:text')}` (`{resolve_color(spec.get('color'), t)}`) |"
        )

    lines.extend(
        [
            "",
            "## 4. Layout Rules per Format",
            "",
            f"- **Base Grid Unit**: `{spacing.get('unit', 8)}px`",
            f"- **Slides (PPTX)**: Canvas `{slide.get('w', 1280)}×{slide.get('h', 720)}px` ({round(slide.get('w', 1280)/96, 2)}×{round(slide.get('h', 720)/96, 2)} in), safe margin `{spacing.get('slideMargin', 48)}px`. Preferred layouts: {', '.join(f'`{l}`' for l in (slide.get('layouts') or ['Blank']))}.",
            f"- **Documents (DOCX & PDF)**: Page size `{page.get('size', 'letter')}` (`{page.get('w', 816)}×{page.get('h', 1056)}px`), margins top `{margins.get('top', 96)}px`, right `{margins.get('right', 96)}px`, bottom `{margins.get('bottom', 96)}px`, left `{margins.get('left', 96)}px`.",
            f"- **Spreadsheets (XLSX)**: Header row fill `{resolve_color(tables.get('headerFill'), t)}`, bold header text `{resolve_color(tables.get('headerText'), t)}`, frozen header panes, auto-filtered columns, `{fonts.get('body')}` {tables.get('fontSize', 10)}pt.",
            f"- **Web (HTML)**: Responsive scaled artboards using CSS custom properties (`--color-*`, `--font-*`) with print page breaks per frame.",
            "",
            "## 5. Component Rules",
            "",
            f"- **Tables**: Header fill `{tables.get('headerFill')}` (`{resolve_color(tables.get('headerFill'), t)}`), header text `{tables.get('headerText')}`, alternating zebra fill `{tables.get('zebraFill')}` (`{resolve_color(tables.get('zebraFill'), t)}`), border `{tables.get('border')}` (`{resolve_color(tables.get('border'), t)}`), base font `{tables.get('fontSize', 10)}pt`.",
            f"- **Charts**: Apply series colors strictly in order: {', '.join(f'`{c}`' for c in palette)}. Keep gridlines subtle (`{colors.get('border')}`), place legends cleanly at bottom (cartesian) or right (pie/doughnut).",
            f"- **KPI Cards**: Surface fill `{colors.get('surface')}`, border `{colors.get('border')}`, corner radius `{shapes.get('radius', 6)}px`, top accent stripe `{colors.get('primary')}`, semantic delta colors (`success` `{colors.get('success')}`, `danger` `{colors.get('danger')}`).",
            f"- **Callouts & Shapes**: Default corner radius `{shapes.get('radius', 6)}px`, stroke width `{shapes.get('strokeWidth', 1)}px`, shadow `{'on' if shapes.get('shadow') else 'off'}`.",
            f"- **Logo Placement**: {'Render in `' + str(t['logo'].get('placement', 'top-right')) + '` safe margin area.' if isinstance(t.get('logo'), dict) and t['logo'].get('src') else 'No corporate logo attached; reserve top-right header space for brand marks.'}",
            "",
            "## 6. Do / Don't Guidelines",
            "",
            "### Do",
        ]
    )
    for r in rules:
        lines.append(f"- {r}")
    if not rules:
        lines.append("- Use semantic color tokens (`token:primary`, `token:surface`) instead of hard-coded colors.")
    lines.extend(
        [
            "",
            "### Don't",
            "- Do not mix more than 3 accent colors on a single slide or section.",
            "- Do not use low-contrast text on colored surfaces or dark backgrounds.",
            "- Do not distort logos or place body text smaller than `caption` (`9pt`).",
            "",
            "## 7. Python Implementation Snippets",
            "",
            "### python-pptx",
            "```python",
            "from pptx.dml.color import RGBColor",
            "from pptx.util import Pt",
            "",
            f"PRIMARY = RGBColor.from_string('{resolve_color('token:primary', t).lstrip('#')}')",
            f"TEXT = RGBColor.from_string('{resolve_color('token:text', t).lstrip('#')}')",
            f"HEADING_FONT = {fonts.get('heading')!r}",
            f"BODY_FONT = {fonts.get('body')!r}",
            "```",
            "",
            "### python-docx",
            "```python",
            "from docx.shared import Pt, RGBColor",
            "",
            f"doc.styles['Normal'].font.name = {fonts.get('body')!r}",
            f"doc.styles['Normal'].font.size = Pt({tscale['body']['size']})",
            f"doc.styles['Heading 1'].font.name = {fonts.get('heading')!r}",
            f"doc.styles['Heading 1'].font.color.rgb = RGBColor.from_string('{resolve_color('token:primary', t).lstrip('#')}')",
            "```",
            "",
            "### openpyxl",
            "```python",
            "from openpyxl.styles import Font, PatternFill",
            "",
            f"HEADER_FILL = PatternFill('solid', fgColor='{resolve_color(tables.get('headerFill'), t).lstrip('#')}')",
            f"HEADER_FONT = Font(name={fonts.get('body')!r}, size={tables.get('fontSize', 10)}, bold=True, color='{resolve_color(tables.get('headerText'), t).lstrip('#')}')",
            "```",
            "",
            "## 8. Sources & Provenance",
            "",
        ]
    )

    if sources:
        lines.append("| Source File | Kind |")
        lines.append("| :--- | :--- |")
        for s in sources:
            if isinstance(s, dict):
                lines.append(f"| `{s.get('file', '')}` | `{s.get('kind', '')}` |")
            else:
                lines.append(f"| `{s}` | `file` |")
    else:
        lines.append("_Manually authored or default theme (no extracted sample files)._")

    lines.extend(
        [
            "",
            "## Machine-Readable Tokens",
            "",
            "```json",
            json.dumps(t, indent=2, ensure_ascii=False),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


_TOKENS_SECTION_RE = re.compile(
    r"##\s+Machine-Readable\s+Tokens\s*\r?\n(?:.*?\r?\n)*?```json\s*\r?\n(.*?)\r?\n```",
    re.DOTALL | re.IGNORECASE,
)


def parse_theme_markdown(markdown: str) -> dict[str, Any]:
    """Parse a ``THEME.md`` document back into a normalized Theme object."""
    if not isinstance(markdown, str) or not markdown.strip():
        raise ValueError("THEME.md content is empty.")
    m = _TOKENS_SECTION_RE.search(markdown)
    if not m:
        raise ValueError(
            "Could not find a ```json fenced block under '## Machine-Readable Tokens' in THEME.md."
        )
    try:
        raw = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in THEME.md Machine-Readable Tokens block: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("Machine-Readable Tokens JSON must be an object.")
    return normalize_theme(raw)

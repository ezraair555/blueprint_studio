# Acme Corporate — Corporate Theme Specification

> **Theme ID**: `acme_corporate` · **Version**: `1.0`

This document is the authoritative visual specification for both human designers and AI agents generating presentations, reports, spreadsheets, and web artifacts.

## 1. Brand Identity & Voice

- **Description**: Corporate navy and cerulean theme extracted from Acme sample templates.
- **Voice & Tone**: Confident, concise, data-first.
- **Logo**: None configured

## 2. Color Palette

| Token | Hex | Role | Usage Guidance |
| :--- | :--- | :--- | :--- |
| `token:primary` | `#1F3A93` | Primary Brand | Slide titles, H1 headings, table headers, KPI accent bars. |
| `token:secondary` | `#2E86DE` | Secondary Brand | Secondary callouts, supporting highlights, hyperlinks. |
| `token:accent1` | `#1F3A93` | Chart Series 1 | Primary data series in charts and visual emphasis. |
| `token:accent2` | `#2E86DE` | Chart Series 2 | Second data series or comparative benchmark. |
| `token:accent3` | `#10AC84` | Chart Series 3 / Positive | Third data series; positive trend indicators. |
| `token:accent4` | `#F79F1F` | Chart Series 4 / Caution | Fourth data series; warning callouts. |
| `token:accent5` | `#EE5253` | Chart Series 5 / Alert | Fifth data series; negative deltas or risks. |
| `token:accent6` | `#8E44AD` | Chart Series 6 | Sixth data series for multi-category charts. |
| `token:background` | `#FFFFFF` | Canvas Background | Default slide, page, and web background. |
| `token:surface` | `#F5F7FA` | Card / Surface | KPI cards, callout panels, subtle containers. |
| `token:text` | `#1E272E` | Primary Text | Body copy, table cells, axis labels. |
| `token:textMuted` | `#57606F` | Muted Text | Captions, footnotes, secondary labels, grid ticks. |
| `token:border` | `#D2DAE2` | Border / Gridline | Card borders, table dividers, chart gridlines. |
| `token:hyperlink` | `#2E86DE` | Hyperlink | Clickable links and references. |
| `token:success` | `#10AC84` | Semantic Success | Positive KPI delta badges and pass states. |
| `token:warning` | `#F79F1F` | Semantic Warning | Caution badges and threshold alerts. |
| `token:danger` | `#EE5253` | Semantic Danger | Negative KPI deltas and validation failures. |

## 3. Typography

- **Heading Font (`token:heading`)**: `Calibri Light`
- **Body Font (`token:body`)**: `Calibri`
- **Monospace Font (`token:mono`)**: `Consolas`

| Style | Font Family | Size (pt) | Size (px @ 96dpi) | Weight | Color Token |
| :--- | :--- | ---: | ---: | ---: | :--- |
| `title` | `Calibri Light` | 36 pt | 48 px | 700 | `token:primary` (`#1F3A93`) |
| `h1` | `Calibri Light` | 24 pt | 32 px | 700 | `token:primary` (`#1F3A93`) |
| `h2` | `Calibri Light` | 18 pt | 24 px | 600 | `token:text` (`#1E272E`) |
| `h3` | `Calibri Light` | 14 pt | 18.7 px | 600 | `token:text` (`#1E272E`) |
| `body` | `Calibri` | 11 pt | 14.7 px | 400 | `token:text` (`#1E272E`) |
| `caption` | `Calibri` | 9 pt | 12 px | 400 | `token:textMuted` (`#57606F`) |

## 4. Layout Rules per Format

- **Base Grid Unit**: `8px`
- **Slides (PPTX)**: Canvas `1280×720px` (13.33×7.5 in), safe margin `48px`. Preferred layouts: `Title Slide`, `Title and Content`, `Blank`.
- **Documents (DOCX & PDF)**: Page size `letter` (`816×1056px`), margins top `96px`, right `96px`, bottom `96px`, left `96px`.
- **Spreadsheets (XLSX)**: Header row fill `#1F3A93`, bold header text `#FFFFFF`, frozen header panes, auto-filtered columns, `Calibri` 10pt.
- **Web (HTML)**: Responsive scaled artboards using CSS custom properties (`--color-*`, `--font-*`) with print page breaks per frame.

## 5. Component Rules

- **Tables**: Header fill `token:primary` (`#1F3A93`), header text `#FFFFFF`, alternating zebra fill `token:light2` (`#F1F2F6`), border `token:border` (`#D2DAE2`), base font `10pt`.
- **Charts**: Apply series colors strictly in order: `#1F3A93`, `#2E86DE`, `#10AC84`, `#F79F1F`, `#EE5253`, `#8E44AD`. Keep gridlines subtle (`#D2DAE2`), place legends cleanly at bottom (cartesian) or right (pie/doughnut).
- **KPI Cards**: Surface fill `#F5F7FA`, border `#D2DAE2`, corner radius `6px`, top accent stripe `#1F3A93`, semantic delta colors (`success` `#10AC84`, `danger` `#EE5253`).
- **Callouts & Shapes**: Default corner radius `6px`, stroke width `1px`, shadow `off`.
- **Logo Placement**: No corporate logo attached; reserve top-right header space for brand marks.

## 6. Do / Don't Guidelines

### Do
- Use primary for titles; accents only for data.
- Max 3 accent colors per slide.
- Lead every slide with a synthesized insight headline.

### Don't
- Do not mix more than 3 accent colors on a single slide or section.
- Do not use low-contrast text on colored surfaces or dark backgrounds.
- Do not distort logos or place body text smaller than `caption` (`9pt`).

## 7. Python Implementation Snippets

### python-pptx
```python
from pptx.dml.color import RGBColor
from pptx.util import Pt

PRIMARY = RGBColor.from_string('1F3A93')
TEXT = RGBColor.from_string('1E272E')
HEADING_FONT = 'Calibri Light'
BODY_FONT = 'Calibri'
```

### python-docx
```python
from docx.shared import Pt, RGBColor

doc.styles['Normal'].font.name = 'Calibri'
doc.styles['Normal'].font.size = Pt(11)
doc.styles['Heading 1'].font.name = 'Calibri Light'
doc.styles['Heading 1'].font.color.rgb = RGBColor.from_string('1F3A93')
```

### openpyxl
```python
from openpyxl.styles import Font, PatternFill

HEADER_FILL = PatternFill('solid', fgColor='1F3A93')
HEADER_FONT = Font(name='Calibri', size=10, bold=True, color='FFFFFF')
```

## 8. Sources & Provenance

| Source File | Kind |
| :--- | :--- |
| `Acme_Executive_Template.pptx` | `pptx` |
| `Acme_Report_Standard.docx` | `docx` |

## Machine-Readable Tokens

```json
{
  "id": "acme_corporate",
  "name": "Acme Corporate",
  "version": "1.0",
  "description": "Corporate navy and cerulean theme extracted from Acme sample templates.",
  "sources": [
    {
      "file": "Acme_Executive_Template.pptx",
      "kind": "pptx"
    },
    {
      "file": "Acme_Report_Standard.docx",
      "kind": "docx"
    }
  ],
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
    "danger": "#EE5253"
  },
  "chartPalette": [
    "#1F3A93",
    "#2E86DE",
    "#10AC84",
    "#F79F1F",
    "#EE5253",
    "#8E44AD"
  ],
  "fonts": {
    "heading": "Calibri Light",
    "body": "Calibri",
    "mono": "Consolas"
  },
  "typeScale": {
    "title": {
      "size": 36,
      "weight": 700,
      "font": "heading",
      "color": "token:primary"
    },
    "h1": {
      "size": 24,
      "weight": 700,
      "font": "heading",
      "color": "token:primary"
    },
    "h2": {
      "size": 18,
      "weight": 600,
      "font": "heading",
      "color": "token:text"
    },
    "h3": {
      "size": 14,
      "weight": 600,
      "font": "heading",
      "color": "token:text"
    },
    "body": {
      "size": 11,
      "weight": 400,
      "font": "body",
      "color": "token:text"
    },
    "caption": {
      "size": 9,
      "weight": 400,
      "font": "body",
      "color": "token:textMuted"
    }
  },
  "spacing": {
    "unit": 8,
    "pageMargin": 72,
    "slideMargin": 48
  },
  "shapes": {
    "radius": 6,
    "strokeWidth": 1,
    "shadow": false
  },
  "tables": {
    "headerFill": "token:primary",
    "headerText": "#FFFFFF",
    "zebraFill": "token:light2",
    "border": "token:border",
    "fontSize": 10
  },
  "slide": {
    "w": 1280,
    "h": 720,
    "layouts": [
      "Title Slide",
      "Title and Content",
      "Blank"
    ]
  },
  "page": {
    "size": "letter",
    "w": 816,
    "h": 1056,
    "margins": {
      "top": 96,
      "right": 96,
      "bottom": 96,
      "left": 96
    }
  },
  "logo": null,
  "templates": {
    "pptx": null,
    "docx": null,
    "xlsx": null
  },
  "voice": "Confident, concise, data-first.",
  "rules": [
    "Use primary for titles; accents only for data.",
    "Max 3 accent colors per slide.",
    "Lead every slide with a synthesized insight headline."
  ]
}
```

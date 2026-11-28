"""Tests for model normalization, token resolution, substitution, and frame routing."""

from __future__ import annotations

import datetime as dt

from blueprint_studio.model import (
    capabilities,
    default_theme,
    flatten_nodes,
    iter_exportable_frames,
    normalize_blueprint,
    pt_to_px,
    resolve_color,
    resolve_font,
    resolve_text_style,
    substitute_blueprint_texts,
)


def test_tokens_and_type_scale_resolution():
    theme = default_theme()
    assert resolve_color("token:primary", theme) == "#1F3A93"
    assert resolve_color("transparent", theme) is None
    assert resolve_color("#abc", theme) == "#AABBCC"
    assert resolve_font("token:heading", theme) == "Calibri Light"
    assert resolve_font("token:mono", theme) == "Consolas"

    node = {"type": "text", "textStyle": "h1"}
    ts = resolve_text_style(node, theme)
    assert ts["fontFamily"] == "Calibri Light"
    assert abs(ts["fontSize"] - pt_to_px(24)) < 1e-6
    assert ts["fontWeight"] == 700
    assert ts["color"] == "#1F3A93"
    assert ts["underline"] is False

    # Explicit overrides win over typeScale
    node2 = {"type": "text", "textStyle": "h1", "fontSize": 40, "color": "#EE5253", "fontFamily": "Georgia"}
    ts2 = resolve_text_style(node2, theme)
    assert ts2["fontSize"] == 40.0
    assert ts2["color"] == "#EE5253"
    assert ts2["fontFamily"] == "Georgia"

    node3 = {"type": "text", "underline": True}
    assert resolve_text_style(node3, theme)["underline"] is True


def test_presets_groups_substitution_and_role_routing():
    raw = {
        "meta": {"name": "Quarterly Brief"},
        "params": [{"name": "period", "type": "string", "default": "2026-Q4"}],
        "pages": [
            {
                "id": "p1",
                "name": "Deck",
                "nodes": [
                    {
                        "id": "f1",
                        "type": "frame",
                        "name": "Slide 1",
                        "preset": "slide-16x9",
                        "children": [
                            {
                                "id": "g1",
                                "type": "group",
                                "children": [
                                    {"id": "t1", "type": "text", "text": "{{meta.name}} - {{period}} ({{today}})"},
                                    {"id": "n1", "type": "note", "text": "sticky"},
                                    {"id": "h1", "type": "rect", "visible": False},
                                ],
                            }
                        ],
                    },
                    {"id": "f2", "type": "frame", "name": "Doc 1", "preset": "letter", "role": "page", "children": []},
                    {"id": "f3", "type": "frame", "name": "Board", "role": "board", "children": []},
                    {"id": "scrap", "type": "rect", "text": "loose scrap"},
                ],
            }
        ],
    }
    bp = normalize_blueprint(raw)
    f1 = bp["pages"][0]["nodes"][0]
    assert f1["w"] == 1280 and f1["h"] == 720
    assert f1["role"] == "slide"

    flat = flatten_nodes(f1["children"])
    assert [n["id"] for n in flat] == ["t1"]

    sub = substitute_blueprint_texts(bp, overrides={"period": "2027-Q1"})
    t1 = sub["pages"][0]["nodes"][0]["children"][0]["children"][0]
    assert t1["text"] == f"Quarterly Brief - 2027-Q1 ({dt.date.today().isoformat()})"

    # Role routing: slide->pptx, page->docx, board->markdown only
    assert [f["id"] for _, f in iter_exportable_frames(bp, "pptx")] == ["f1"]
    assert [f["id"] for _, f in iter_exportable_frames(bp, "docx")] == ["f2"]
    assert [f["id"] for _, f in iter_exportable_frames(bp, "pdf")] == ["f1", "f2"]
    assert [f["id"] for _, f in iter_exportable_frames(bp, "markdown")] == ["f1", "f2", "f3"]

    caps = capabilities()
    assert caps["pdf"] is True and caps["duckdb"] is True and caps["pptx"] is True

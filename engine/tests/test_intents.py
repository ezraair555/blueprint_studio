"""Tests for deterministic AI/Developer Intent application."""

from __future__ import annotations

from blueprint_studio.intents import apply_build_intents, apply_visual_intents, visual_intent_status
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.render.markdown import render_markdown
from blueprint_studio.workflow import apply_ai_answers, collect_ai_prompts


def _blueprint_with_intent() -> dict:
    return normalize_blueprint(
        {
            "meta": {"name": "Intent Test", "slug": "intent_test"},
            "pages": [
                {
                    "id": "p1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Page 1",
                            "x": 0,
                            "y": 0,
                            "w": 816,
                            "h": 1056,
                            "role": "page",
                            "children": [
                                {
                                    "id": "chart_img",
                                    "type": "image",
                                    "name": "Wins chart",
                                    "x": 100,
                                    "y": 100,
                                    "w": 600,
                                    "h": 340,
                                    "intent": "Replace chart with a new chart on CPI for Philadelphia for 2022-2026",
                                },
                                {
                                    "id": "body",
                                    "type": "text",
                                    "name": "Body",
                                    "x": 50,
                                    "y": 500,
                                    "w": 300,
                                    "h": 20,
                                    "text": "Body copy",
                                    "fontFamily": "Calibri",
                                    "fontSize": 15,
                                },
                                {
                                    "id": "note",
                                    "type": "note",
                                    "name": "Instruction",
                                    "x": 50,
                                    "y": 900,
                                    "w": 250,
                                    "h": 80,
                                    "text": "Update the font on this page to Century Gothic and make font size 28",
                                },
                            ],
                        }
                    ],
                }
            ],
        }
    )


def test_cpi_chart_replacement_and_font_family() -> None:
    logs: list[str] = []
    result = apply_build_intents(_blueprint_with_intent(), log=logs)
    frame = result["pages"][0]["nodes"][0]
    chart = next(node for node in frame["children"] if node["type"] == "chart")
    body = next(node for node in frame["children"] if node["id"] == "body")

    assert chart["chartType"] == "line"
    assert chart["data"]["categories"] == ["2022", "2023", "2024", "2025", "2026"]
    assert chart["data"]["series"][0]["name"].startswith("Annual avg CPI-U")
    assert chart["fontFamily"] == "Century New Gothic"
    assert chart["yMin"] < chart["yMax"]
    assert body["fontFamily"] == "Century New Gothic"
    assert any("Replaced chart" in line for line in logs)
    assert any("Applied page font instruction" in line for line in logs)


def test_font_size_does_not_overflow_fixed_boxes() -> None:
    logs: list[str] = []
    result = apply_build_intents(_blueprint_with_intent(), log=logs)
    body = next(
        node
        for node in result["pages"][0]["nodes"][0]["children"]
        if node["id"] == "body"
    )
    assert body["fontSize"] < 15
    assert any("skipped" in line and "overflow" in line for line in logs)


def test_source_blueprint_is_not_mutated() -> None:
    source = _blueprint_with_intent()
    apply_build_intents(source)
    frame = source["pages"][0]["nodes"][0]
    assert any(node["type"] == "image" for node in frame["children"])
    assert all(node.get("fontFamily") != "Century New Gothic" for node in frame["children"])


def test_visual_intents_apply_to_a_copy_and_mark_source_untouched() -> None:
    source = _blueprint_with_intent()
    updated, report = apply_visual_intents(source)
    chart = next(
        node
        for node in updated["pages"][0]["nodes"][0]["children"]
        if node["id"] == "chart_img"
    )
    original = next(
        node
        for node in source["pages"][0]["nodes"][0]["children"]
        if node["id"] == "chart_img"
    )

    assert chart["type"] == "chart"
    assert chart["intentStatus"] == "applied"
    assert visual_intent_status(chart) == "applied"
    assert report[0]["status"] == "applied"
    assert original["type"] == "image"
    assert original["intent"].startswith("Replace chart")


def test_unsupported_visual_intent_enters_ai_queue_and_accepts_image_answer() -> None:
    bp = _blueprint_with_intent()
    image = bp["pages"][0]["nodes"][0]["children"][0]
    image["intent"] = "Replace chart with a photo of the stadium at night"
    prompts = collect_ai_prompts(bp)
    assert len(prompts) == 1
    assert prompts[0]["node_id"] == "chart_img"
    assert prompts[0]["kind"] == "visual"
    assert prompts[0]["output_type"] == "image"

    updated, report = apply_ai_answers(
        bp,
        {
            "answers": [
                {
                    "node_id": "chart_img",
                    "text": "",
                    "image_path": "assets/chart_img.png",
                    "citations": ["stadium-photo"],
                }
            ]
        },
    )
    node = updated["pages"][0]["nodes"][0]["children"][0]
    assert node["type"] == "image"
    assert node["src"] == "assets/chart_img.png"
    assert node["intent"] == ""
    assert node["intentStatus"] == "applied"
    assert report["applied"] == ["chart_img"]


def test_markdown_surfaces_visual_intent_and_ai_queue() -> None:
    bp = _blueprint_with_intent()
    image = bp["pages"][0]["nodes"][0]["children"][0]
    image["intent"] = "Replace chart with a photo of the stadium at night"
    markdown = render_markdown(bp)
    assert "YES · pending" in markdown
    assert "AI Visual Generation Queue" in markdown
    assert "stadium at night" in markdown

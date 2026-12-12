"""Tests for LibreOffice source references and import fidelity reports."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from blueprint_studio.importer import import_document
from blueprint_studio.model import normalize_blueprint
from blueprint_studio.reference import (
    MAX_REFERENCE_PIXELS,
    _compare_images,
    add_source_references,
    attach_frame_references,
    libreoffice_path,
    reference_report_lines,
)
from blueprint_studio.render.pdf import render_pdf


def _sample_pptx_bytes() -> bytes:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(6), Inches(1))
    box.text_frame.text = "Reference Test"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _sample_pdf_bytes(tmp_path: Path) -> bytes:
    bp = normalize_blueprint(
        {
            "meta": {"name": "Reference PDF", "slug": "reference_pdf"},
            "pages": [
                {
                    "id": "pg1",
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
                                    "id": "t1",
                                    "type": "text",
                                    "name": "Heading",
                                    "x": 60,
                                    "y": 60,
                                    "w": 600,
                                    "h": 48,
                                    "text": "Reference PDF",
                                    "fontSize": 28,
                                    "fontWeight": 700,
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )
    return render_pdf(bp, tmp_path / "source.pdf").read_bytes()


def test_pdf_reference_and_fidelity_round_trip(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    raw = _sample_pdf_bytes(tmp_path)
    bp, _ = import_document("reference.pdf", raw)
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()

    summary = add_source_references(
        bp,
        "reference.pdf",
        raw,
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )

    frame = bp["pages"][0]["nodes"][0]
    reference = frame["reference"]
    assert reference["src"].startswith("/import-files/_references/")
    assert (imports_dir / reference["path"].removeprefix("imports/")).is_file()
    assert reference["fidelity"]["score"] >= 0
    assert reference["diffSrc"].endswith("diff-001.png")
    assert (imports_dir / reference["diffSrc"].removeprefix("/import-files/")).is_file()
    assert summary["referencePages"] == 1
    assert summary["comparedFrames"] == 1
    assert summary["averageScore"] is not None
    assert reference_report_lines(summary)


def test_pptx_reference_with_libreoffice(tmp_path: Path) -> None:
    if libreoffice_path() is None:
        pytest.skip("LibreOffice is not installed")
    pytest.importorskip("pypdfium2")
    raw = _sample_pptx_bytes()
    bp, _ = import_document("deck.pptx", raw, extract_corporate_theme=False)
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()

    summary = add_source_references(
        bp,
        "deck.pptx",
        raw,
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )

    assert summary["referencePages"] == 1
    assert summary["engine"].startswith("LibreOffice")
    frame = bp["pages"][0]["nodes"][0]
    assert frame["reference"]["kind"] == "source-render"
    assert frame["reference"]["page"] == 1
    assert frame["reference"]["fidelity"]["score"] >= 0


def test_compare_images_flattens_transparency_on_white(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    rendered = tmp_path / "rendered.png"
    diff = tmp_path / "diff.png"
    Image.new("RGBA", (80, 60), (0, 0, 0, 0)).save(source)
    Image.new("RGB", (80, 60), "white").save(rendered)

    result = _compare_images(source, rendered, diff)

    assert result["score"] >= 99.9
    assert result["changedPct"] == 0.0


def test_attach_frame_references_downscales_and_sanitizes_hash(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    bp = normalize_blueprint(
        {
            "meta": {"name": "Figma Frame", "slug": "figma_frame"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Frame",
                            "x": 0,
                            "y": 0,
                            "w": 800,
                            "h": 600,
                            "role": "slide",
                            "children": [],
                        }
                    ],
                }
            ],
        }
    )
    buffer = io.BytesIO()
    Image.new("RGBA", (4000, 4000), (255, 0, 0, 128)).save(buffer, format="PNG")
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()

    summary = attach_frame_references(
        bp,
        {"f1": buffer.getvalue()},
        source_name="Figma Frame",
        source_hash="../../escape",
        engine="Figma API render",
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )

    reference = bp["pages"][0]["nodes"][0]["reference"]
    assert reference["width"] * reference["height"] <= MAX_REFERENCE_PIXELS
    assert summary["referencePages"] == 1
    asset = imports_dir / reference["path"].removeprefix("imports/")
    assert asset.is_file()
    assert ".." not in asset.parts


def test_compare_images_identical_and_changed(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    rendered = tmp_path / "rendered.png"
    diff = tmp_path / "diff.png"
    image = Image.new("RGB", (120, 80), "white")
    image.save(source)
    image.save(rendered)

    identical = _compare_images(source, rendered, diff)
    assert identical["score"] == 100.0
    assert identical["changedPct"] == 0.0

    changed = Image.new("RGB", (120, 80), "white")
    for x in range(30, 90):
        for y in range(20, 60):
            changed.putpixel((x, y), (0, 0, 0))
    changed.save(rendered)
    result = _compare_images(source, rendered, diff)
    assert result["score"] < identical["score"]
    assert result["changedPct"] > 0
    assert diff.is_file()


def test_pdf_reference_warns_when_source_has_more_pages_than_frames(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    two_page_bp = normalize_blueprint(
        {
            "meta": {"name": "Two Page", "slug": "two_page"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {"id": "f1", "type": "frame", "name": "P1", "x": 0, "y": 0, "w": 816, "h": 1056, "role": "page", "children": []},
                        {"id": "f2", "type": "frame", "name": "P2", "x": 900, "y": 0, "w": 816, "h": 1056, "role": "page", "children": []},
                    ],
                }
            ],
        }
    )
    two_page_pdf = render_pdf(two_page_bp, tmp_path / "two.pdf").read_bytes()
    one_frame_bp = normalize_blueprint(
        {
            "meta": {"name": "One Frame", "slug": "one_frame"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {"id": "f1", "type": "frame", "name": "P1", "x": 0, "y": 0, "w": 816, "h": 1056, "role": "page", "children": []},
                    ],
                }
            ],
        }
    )
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()
    summary = add_source_references(
        one_frame_bp,
        "two.pdf",
        two_page_pdf,
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )
    assert summary["referencePages"] == 2
    assert summary["comparedFrames"] == 1
    assert any("trailing source page(s)" in w for w in summary["warnings"])


def test_extra_blueprint_frames_do_not_emit_false_source_cap_warning(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    one_page_pdf = _sample_pdf_bytes(tmp_path)
    two_frame_bp = normalize_blueprint(
        {
            "meta": {"name": "Two Frames", "slug": "two_frames"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {"id": "f1", "type": "frame", "name": "F1", "x": 0, "y": 0, "w": 816, "h": 1056, "role": "page", "children": []},
                        {"id": "f2", "type": "frame", "name": "F2", "x": 900, "y": 0, "w": 816, "h": 1056, "role": "page", "children": []},
                    ],
                }
            ],
        }
    )
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()
    summary = add_source_references(
        two_frame_bp,
        "one.pdf",
        one_page_pdf,
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )
    assert summary["referencePages"] == 1
    assert summary["comparedFrames"] == 1
    assert any("Only 1 source page image(s)" in w for w in summary["warnings"])
    assert not any("Reference rendering was capped" in w for w in summary["warnings"])

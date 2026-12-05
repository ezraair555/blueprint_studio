"""Figma .fig/.svg/JSON import tests, including the local HTTP surface."""

from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from blueprint_studio.figma import (
    FigmaImportError,
    decode_fig,
    figma_to_blueprint,
    import_figma_file,
    import_figma_svg,
    parse_figma_file_key,
)
from blueprint_studio.server import create_server

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "figma"


def _walk(nodes):
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        yield node
        yield from _walk(node.get("children") or [])


def _all_nodes(bp):
    for page in bp.get("pages") or []:
        yield from _walk(page.get("nodes") or [])


def test_decode_fig_fixtures_are_readable():
    for name in ("vector.fig", "structure.fig", "stacks_wrap.fig"):
        message = decode_fig((FIXTURES / name).read_bytes())
        assert message["type"] == "NODE_CHANGES"
        assert len(message["nodeChanges"]) > 0


def test_fig_import_creates_editable_frames_and_text():
    bp, report = import_figma_file("structure.fig", (FIXTURES / "structure.fig").read_bytes())
    nodes = list(_all_nodes(bp))
    texts = [n.get("text") for n in nodes if n.get("type") == "text"]
    assert "ABC" in texts
    assert any(n.get("type") == "frame" for n in nodes)
    assert any(n.get("type") == "rect" for n in nodes)
    assert "Inter" in json.dumps(bp["theme"])
    assert any("unsupported" in line.lower() for line in report)


def test_fig_vector_becomes_reported_placeholder():
    bp, report = import_figma_file("vector.fig", (FIXTURES / "vector.fig").read_bytes())
    nodes = list(_all_nodes(bp))
    assert any(n.get("type") == "frame" for n in nodes)
    assert any("VECTOR" in str(n.get("intent") or "") for n in nodes)
    assert any("placeholder" in line.lower() for line in report)


def test_svg_import_preserves_basic_shapes_and_text():
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">
      <rect x="10" y="10" width="100" height="50" fill="#ff0000"/>
      <circle cx="200" cy="100" r="30" fill="#00ff00"/>
      <line x1="0" y1="0" x2="50" y2="50" stroke="#000000"/>
      <text x="20" y="150" font-family="Arial" font-size="20" fill="#000000">Hello Figma</text>
      <path d="M10 200 L100 250" stroke="#0000ff"/>
    </svg>"""
    bp, report = import_figma_svg("test.svg", svg)
    nodes = list(_all_nodes(bp))
    kinds = {n.get("type") for n in nodes}
    assert {"frame", "rect", "ellipse", "line", "text", "image"} <= kinds
    assert any(n.get("text") == "Hello Figma" for n in nodes)
    assert any("path" in line.lower() for line in report)


def test_synthetic_figma_rest_json_and_key_parsing():
    doc = {
        "name": "Synthetic",
        "document": {
            "children": [
                {
                    "id": "0:1",
                    "type": "CANVAS",
                    "name": "Page 1",
                    "children": [
                        {
                            "id": "1:1",
                            "type": "FRAME",
                            "name": "Hero",
                            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 800, "height": 600},
                            "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1}}],
                            "children": [
                                {
                                    "id": "1:2",
                                    "type": "TEXT",
                                    "name": "Headline",
                                    "characters": "Hello REST",
                                    "absoluteBoundingBox": {"x": 40, "y": 40, "width": 300, "height": 50},
                                    "style": {"fontFamily": "Inter", "fontSize": 32, "fontWeight": 700},
                                    "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0}}],
                                }
                            ],
                        }
                    ],
                }
            ]
        },
    }
    bp, _ = figma_to_blueprint(doc, name="Synthetic")
    nodes = list(_all_nodes(bp))
    assert any(n.get("type") == "frame" for n in nodes)
    assert any(n.get("text") == "Hello REST" for n in nodes)
    assert parse_figma_file_key("https://www.figma.com/design/AbC1234567890abcdef123456/My-File?node-id=1-2") == "AbC1234567890abcdef123456"
    assert parse_figma_file_key("AbC1234567890abcdef123456") == "AbC1234567890abcdef123456"
    with pytest.raises(FigmaImportError):
        parse_figma_file_key("https://example.com/not-figma")


def test_malformed_fig_fails_cleanly():
    with pytest.raises(FigmaImportError):
        decode_fig(b"not a figma file")
    with pytest.raises(FigmaImportError):
        import_figma_file("bad.fig", b"PK\x03\x04broken")


def _req(base_url: str, path: str, payload: dict | None = None, token: str | None = None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base_url + path, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_server_figma_import_requires_auth(tmp_path: Path):
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        raw = (FIXTURES / "vector.fig").read_bytes()
        payload = {"name": "vector.fig", "data": base64.b64encode(raw).decode("ascii")}
        status, _ = _req(base, "/api/import", payload)
        assert status == 401
        status, body = _req(base, "/api/import", payload, token=srv.auth_token)
        assert status == 200
        assert body["blueprint"]["pages"]
        status, body = _req(base, "/api/import/figma-url", {"url": "https://example.com/x", "token": "x"}, token=srv.auth_token)
        assert status == 400
    finally:
        srv.shutdown()
        srv.server_close()

def test_figma_import_round_trips_through_workflow(tmp_path: Path):
    from blueprint_studio.model import save_json
    from blueprint_studio.workflow import prepare_workflow, run_workflow, verify_workflow

    bp, _ = import_figma_file("structure.fig", (FIXTURES / "structure.fig").read_bytes())
    source = tmp_path / "figma_source.blueprint.json"
    save_json(source, bp)
    out = tmp_path / "workflow"
    prepared = prepare_workflow(source, out)
    assert prepared["ok"] is True
    theme_md = (out / "THEME.md").read_text(encoding="utf-8")
    assert "structure.fig" in theme_md
    run = run_workflow(out, formats=["html", "markdown"])
    assert run["ok"] is True
    assert verify_workflow(out)["ok"] is True

"""Figma .fig/.svg/JSON import tests, including the local HTTP surface."""

from __future__ import annotations

import base64
import io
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
    pytest.importorskip("cairosvg")
    bp, report = import_figma_file("vector.fig", (FIXTURES / "vector.fig").read_bytes())
    nodes = list(_all_nodes(bp))
    assert any(n.get("type") == "frame" for n in nodes)
    assert any("VECTOR" in str(n.get("intent") or "") for n in nodes)
    assert any("high-fidelity image fallback" in line for line in report)


def test_fig_vector_renders_locally_and_thumbnail_reference(tmp_path: Path) -> None:
    pytest.importorskip("cairosvg")
    pytest.importorskip("pypdfium2")
    data = (FIXTURES / "vector.fig").read_bytes()
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()

    bp, report = import_figma_file(
        "vector.fig",
        data,
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )

    nodes = list(_all_nodes(bp))
    image = next(n for n in nodes if n.get("type") == "image")
    assert image["src"].startswith("data:image/png;base64,")
    frame = bp["pages"][0]["nodes"][0]
    assert frame["reference"]["src"].startswith("/import-files/_references/")
    assert (imports_dir / frame["reference"]["path"].removeprefix("imports/")).is_file()
    assert frame["reference"]["fidelity"]["score"] >= 0
    assert any("Import fidelity" in line for line in report)


def test_fig_hairline_vector_stroke_is_not_dropped() -> None:
    pytest.importorskip("cairosvg")
    from blueprint_studio.figma import _fig_node_svg, _reconstruct_fig_tree

    message = decode_fig((FIXTURES / "vector.fig").read_bytes())
    root, _ = _reconstruct_fig_tree(message)
    vector_node = None

    def walk(node):
        nonlocal vector_node
        if isinstance(node, dict):
            if node.get("type") == "VECTOR" and node.get("strokeGeometry"):
                vector_node = node
                return
            for child in node.get("_children") or []:
                walk(child)

    walk(root)
    assert vector_node is not None
    vector_node["size"] = {"x": 0.0, "y": 100.0}
    assert _fig_node_svg(vector_node, message.get("blobs") or []) is not None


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
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(base_url + path, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with opener.open(req, timeout=30) as resp:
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


def test_server_figma_url_forwards_reference_workspace(tmp_path, monkeypatch):
    from blueprint_studio import server as server_module

    captured = {}

    def fake_import(url, token, **kwargs):
        captured.update(kwargs)
        return {"pages": [], "importFidelity": {"referencePages": 1}}, ["ok"]

    monkeypatch.setattr(server_module, "figma_api_import", fake_import)
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        status, body = _req(
            base,
            "/api/import/figma-url",
            {"url": "https://www.figma.com/design/AbC1234567890/Test", "token": "x"},
            token=srv.auth_token,
        )
        assert status == 200
        assert captured["imports_dir"] == srv.imports_dir
        assert captured["workspace_dir"] == srv.workspace_dir
        assert body["fidelity"] == {"referencePages": 1}
    finally:
        srv.shutdown()
        srv.server_close()


def test_server_fig_import_attaches_thumbnail_reference(tmp_path: Path) -> None:
    pytest.importorskip("cairosvg")
    pytest.importorskip("pypdfium2")
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        raw = (FIXTURES / "vector.fig").read_bytes()
        payload = {"name": "vector.fig", "data": base64.b64encode(raw).decode("ascii")}
        status, body = _req(base, "/api/import", payload, token=srv.auth_token)
        assert status == 200
        assert body["fidelity"]["referencePages"] == 1
        reference = body["blueprint"]["pages"][0]["nodes"][0]["reference"]
        assert reference["src"].startswith("/import-files/_references/")
        assert (srv.imports_dir / reference["path"].removeprefix("imports/")).is_file()
    finally:
        srv.shutdown()
        srv.server_close()

def test_figma_import_round_trips_through_workflow(tmp_path: Path):
    from blueprint_studio.model import save_json
    from blueprint_studio.workflow import (
        prepare_workflow,
        run_workflow,
        verify_workflow,
    )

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


def _png_bytes(color=(255, 255, 255), size=(64, 64)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _rest_fixture() -> dict:
    return {
        "name": "Figma Fidelity",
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
                            "name": "Poster",
                            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 800, "height": 1000},
                            "fills": [{"type": "IMAGE", "imageRef": "img_bg"}],
                            "children": [
                                {
                                    "id": "1:2",
                                    "type": "RECTANGLE",
                                    "name": "Photo",
                                    "absoluteBoundingBox": {"x": 50, "y": 50, "width": 300, "height": 200},
                                    "fills": [{"type": "IMAGE", "imageRef": "img_photo"}],
                                },
                                {
                                    "id": "1:3",
                                    "type": "VECTOR",
                                    "name": "Cocktail illustration",
                                    "absoluteBoundingBox": {"x": 50, "y": 300, "width": 300, "height": 400},
                                },
                                {
                                    "id": "1:4",
                                    "type": "TEXT",
                                    "name": "Title",
                                    "characters": "Kir Royale",
                                    "absoluteBoundingBox": {"x": 400, "y": 80, "width": 350, "height": 60},
                                    "style": {"fontFamily": "Inter", "fontSize": 32, "fontWeight": 700},
                                    "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1}}],
                                },
                            ],
                        },
                        {
                            "id": "1:99",
                            "type": "RECTANGLE",
                            "name": "Loose note",
                            "absoluteBoundingBox": {"x": 900, "y": 0, "width": 100, "height": 100},
                            "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0}}],
                        },
                    ],
                }
            ]
        },
    }


def test_figma_api_image_fills_and_raster_fallbacks(monkeypatch):
    from blueprint_studio import figma

    document = _rest_fixture()
    calls: list[str] = []

    def fake_api(path, token, *, timeout=30):
        assert token == "secret"
        if path == "/v1/files/AbC1234567890":
            return document
        if path == "/v1/files/AbC1234567890/images":
            return {
                "meta": {
                    "images": {
                        "img_bg": "https://figma-alpha-api.s3.us-west-2.amazonaws.com/bg.png",
                        "img_photo": "https://figma-alpha-api.s3.us-west-2.amazonaws.com/photo.png",
                        "unused": "https://figma-alpha-api.s3.us-west-2.amazonaws.com/unused.png",
                    }
                }
            }
        if path.startswith("/v1/images/AbC1234567890?"):
            from urllib.parse import parse_qs, urlsplit

            ids = parse_qs(urlsplit(path).query)["ids"][0].split(",")
            return {
                "images": {
                    node_id: f"https://s3-alpha-sig.figma.com/{node_id.replace(':', '_')}.png"
                    for node_id in ids
                }
            }
        raise AssertionError(path)

    def fake_download(url, *, max_bytes, timeout=30):
        calls.append(url)
        return _png_bytes()

    monkeypatch.setattr(figma, "_figma_api_get_json", fake_api)
    monkeypatch.setattr(figma, "_download_figma_asset", fake_download)

    bp, report = figma.figma_api_import(
        "AbC1234567890",
        "secret",
        include_reference=False,
    )
    nodes = list(_all_nodes(bp))
    photo = next(n for n in nodes if n.get("name") == "Photo")
    assert photo["type"] == "image"
    assert photo["src"].startswith("data:image/png;base64,")
    vector = next(n for n in nodes if n.get("name") == "Cocktail illustration")
    assert vector["type"] == "image"
    assert "rendered fallback" in vector["intent"]
    assert any(n.get("text") == "Kir Royale" for n in nodes)
    assert not any("unused" in url for url in calls)
    assert any("image fill" in line for line in report)
    assert any("high-fidelity image fallback" in line for line in report)


def test_figma_api_attaches_reference_and_fidelity(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    from blueprint_studio import figma

    document = _rest_fixture()
    png = _png_bytes()

    def fake_api(path, token, *, timeout=30):
        if path == "/v1/files/AbC1234567890":
            return document
        if path == "/v1/files/AbC1234567890/images":
            return {"meta": {"images": {}}}
        if path.startswith("/v1/images/AbC1234567890?"):
            from urllib.parse import parse_qs, urlsplit

            ids = parse_qs(urlsplit(path).query)["ids"][0].split(",")
            return {
                "images": {
                    node_id: f"https://s3-alpha-sig.figma.com/{node_id.replace(':', '_')}.png"
                    for node_id in ids
                }
            }
        raise AssertionError(path)

    monkeypatch.setattr(figma, "_figma_api_get_json", fake_api)
    monkeypatch.setattr(figma, "_download_figma_asset", lambda url, *, max_bytes, timeout=30: png)

    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()
    bp, report = figma.figma_api_import(
        "AbC1234567890",
        "secret",
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )
    frame = bp["pages"][0]["nodes"][0]
    assert frame["sourceId"] == "1:1"
    assert frame["reference"]["src"].startswith("/import-files/_references/")
    assert (imports_dir / frame["reference"]["path"].removeprefix("imports/")).is_file()
    assert frame["reference"]["fidelity"]["score"] >= 0
    assert frame["reference"]["diffSrc"].endswith("diff-001.png")
    assert bp["importFidelity"]["referencePages"] == 1
    assert bp["pages"][0]["nodes"][1].get("reference") is None
    assert any("Import fidelity" in line for line in report)


def test_figma_asset_url_validation_and_no_token_header(monkeypatch):
    from blueprint_studio import figma

    assert figma._validate_figma_asset_url("http://s3-alpha-sig.figma.com/x.png") is None
    assert figma._validate_figma_asset_url("https://169.254.169.254/latest") is None
    assert figma._validate_figma_asset_url("https://evil.example/x.png") is None
    assert figma._validate_figma_asset_url("https://s3-alpha-sig.figma.com.evil.example/x.png") is None
    assert figma._validate_figma_asset_url("https://api.figma.com/v1/files/key") is None
    assert figma._validate_figma_asset_url("https://attacker.s3.amazonaws.com/x.png") is None
    assert figma._validate_figma_asset_url("https://@s3-alpha-sig.figma.com/x.png") is None
    assert figma._validate_figma_asset_url("https://s3-alpha-sig.figma.com/x.png")
    assert figma._validate_figma_asset_url("https://figma-alpha-api.s3.us-west-2.amazonaws.com/x.png")

    seen = {}

    class FakeResponse:
        def __init__(self, data):
            self.data = data
            self.done = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            if self.done:
                return b""
            self.done = True
            return self.data

    class FakeOpener:
        def open(self, req, timeout=30):
            seen["headers"] = dict(req.headers)
            return FakeResponse(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

    monkeypatch.setattr(figma.urllib.request, "build_opener", lambda *args: FakeOpener())
    blob = figma._download_figma_asset("https://s3-alpha-sig.figma.com/x.png")
    assert blob.startswith(b"\x89PNG")
    assert not any(key.lower() == "x-figma-token" for key in seen["headers"])


def test_fig_include_reference_false_and_blueprint_json_rejected(tmp_path: Path) -> None:
    raw = (FIXTURES / "vector.fig").read_bytes()
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()
    bp, _ = import_figma_file(
        "vector.fig",
        raw,
        include_reference=False,
        imports_dir=imports_dir,
        workspace_dir=tmp_path,
    )
    assert bp.get("importFidelity") is None
    assert bp["pages"][0]["nodes"][0].get("reference") is None

    with pytest.raises(FigmaImportError, match="Blueprint Studio document"):
        import_figma_file(
            "existing.json",
            json.dumps({"schema": "blueprint-studio/2", "pages": []}).encode("utf-8"),
        )


def test_server_fig_import_respects_include_reference_false(tmp_path: Path) -> None:
    srv = create_server(host="127.0.0.1", port=0, workspace_dir=tmp_path / "workspace")
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        raw = (FIXTURES / "vector.fig").read_bytes()
        payload = {
            "name": "vector.fig",
            "data": base64.b64encode(raw).decode("ascii"),
            "includeReference": False,
        }
        status, body = _req(base, "/api/import", payload, token=srv.auth_token)
        assert status == 200
        assert "fidelity" not in body
        assert body["blueprint"]["pages"][0]["nodes"][0].get("reference") is None
    finally:
        srv.shutdown()
        srv.server_close()

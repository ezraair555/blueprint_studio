"""Stdlib HTTP server implementing the Blueprint Studio Engine API (SCHEMA §4)."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .bind import apply_bindings
from .bundle import build_bundle_zip, generate_artifacts
from .importer import import_document
from .model import (
    ALL_FORMATS,
    capabilities,
    normalize_blueprint,
    normalize_theme,
    save_json,
    slugify,
)
from .pipeline.runner import preview_datasets, preview_node, run_pipeline
from .render import render_format
from .theme.extract import extract_theme
from .theme.markdown import parse_theme_markdown, render_theme_markdown

_DATA_URL_PREFIX_RE = re.compile(r"^data:[^;]+;base64,", re.I)


def default_repo_root() -> Path:
    """Resolve the repository root (two levels above ``engine/blueprint_studio``)."""
    return Path(__file__).resolve().parents[2]


def _safe_child(base: Path, *parts: str) -> Path | None:
    """Resolve ``base / parts`` and verify it stays strictly within ``base``."""
    base_res = base.resolve()
    try:
        cand = base_res.joinpath(*parts).resolve()
    except Exception:
        return None
    if cand == base_res or base_res in cand.parents:
        return cand
    return None


class BlueprintStudioServer(ThreadingHTTPServer):
    """Multi-threaded HTTP server carrying Studio & Workspace root paths."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        studio_dir: Path | None = None,
        workspace_dir: Path | None = None,
    ) -> None:
        repo = default_repo_root()
        self.studio_dir = (studio_dir or (repo / "studio")).resolve()
        self.workspace_dir = (workspace_dir or (repo / "workspace")).resolve()
        self.output_dir = self.workspace_dir / "output"
        self.themes_dir = self.workspace_dir / "themes"
        self.projects_dir = self.workspace_dir / "projects"
        for d in (self.output_dir, self.themes_dir, self.projects_dir):
            d.mkdir(parents=True, exist_ok=True)
        super().__init__(server_address, BlueprintStudioHandler)


class BlueprintStudioHandler(BaseHTTPRequestHandler):
    """Request handler for Blueprint Studio static UI and ``/api/*`` endpoints."""

    server: BlueprintStudioServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep logs clean and concise
        return

    # ------------------------------------------------------------------
    # Response helpers
    # ------------------------------------------------------------------

    def _add_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _send_bytes(
        self,
        payload: bytes,
        content_type: str,
        status: int = HTTPStatus.OK,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self._add_cors()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, obj: Any, status: int = HTTPStatus.OK) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, "application/json; charset=utf-8", status=status)

    def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._send_json({"error": str(message)}, status=status)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        if not raw.strip():
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON request body: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError("Request body must be a JSON object.")
        return obj

    def _serve_file(self, base_dir: Path, rel_path: str) -> None:
        clean = urllib.parse.unquote(rel_path).lstrip("/")
        if not clean:
            clean = "index.html"
        # Reject explicit traversal segments before resolving
        parts = [p for p in Path(clean).parts if p not in ("", ".")]
        if any(p == ".." for p in parts):
            self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
            return
        target = _safe_child(base_dir, *parts)
        if target is None:
            self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.exists() or not target.is_file():
            self._send_error_json(f"Not found: {rel_path}", HTTPStatus.NOT_FOUND)
            return
        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix.lower() == ".md":
            ctype = "text/markdown; charset=utf-8"
        elif target.suffix.lower() == ".json":
            ctype = "application/json; charset=utf-8"
        elif ctype and ctype.startswith("text/"):
            ctype = f"{ctype}; charset=utf-8"
        self._send_bytes(target.read_bytes(), ctype or "application/octet-stream")

    # ------------------------------------------------------------------
    # HTTP Methods
    # ------------------------------------------------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._add_cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        try:
            if path == "/api/health":
                self._send_json(
                    {
                        "ok": True,
                        "version": __version__,
                        "capabilities": capabilities(),
                    }
                )
                return

            if path == "/api/themes":
                themes: list[dict[str, str]] = []
                if self.server.themes_dir.exists():
                    for d in sorted(self.server.themes_dir.iterdir()):
                        tf = d / "theme.json"
                        if d.is_dir() and tf.exists():
                            try:
                                t = json.loads(tf.read_text(encoding="utf-8"))
                                themes.append({"id": t.get("id", d.name), "name": t.get("name", d.name)})
                            except Exception:
                                continue
                self._send_json({"themes": themes})
                return

            if path.startswith("/api/themes/"):
                tid = urllib.parse.unquote(path[len("/api/themes/") :]).strip("/")
                if not tid or "/" in tid or "\\" in tid or ".." in tid:
                    self._send_error_json("Invalid theme id", HTTPStatus.BAD_REQUEST)
                    return
                tf = _safe_child(self.server.themes_dir, tid, "theme.json")
                if tf is None or not tf.exists():
                    self._send_error_json(f"Theme not found: {tid}", HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"theme": normalize_theme(json.loads(tf.read_text(encoding="utf-8")))})
                return

            if path == "/api/projects":
                projects: list[dict[str, str]] = []
                if self.server.projects_dir.exists():
                    for pf in sorted(self.server.projects_dir.glob("*.blueprint.json")):
                        try:
                            doc = json.loads(pf.read_text(encoding="utf-8"))
                            meta = doc.get("meta") or {}
                            slug = meta.get("slug") or pf.name[: -len(".blueprint.json")]
                            projects.append(
                                {
                                    "slug": slug,
                                    "name": meta.get("name", slug),
                                    "updated": meta.get("updated", ""),
                                }
                            )
                        except Exception:
                            continue
                self._send_json({"projects": projects})
                return

            if path.startswith("/api/projects/"):
                slug = urllib.parse.unquote(path[len("/api/projects/") :]).strip("/")
                if not slug or "/" in slug or "\\" in slug or ".." in slug:
                    self._send_error_json("Invalid project slug", HTTPStatus.BAD_REQUEST)
                    return
                pf = _safe_child(self.server.projects_dir, f"{slug}.blueprint.json")
                if pf is None or not pf.exists():
                    self._send_error_json(f"Project not found: {slug}", HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"blueprint": normalize_blueprint(json.loads(pf.read_text(encoding="utf-8")))})
                return

            if path.startswith("/files/"):
                self._serve_file(self.server.output_dir, path[len("/files/") :])
                return

            # Static UI from studio/
            self._serve_file(self.server.studio_dir, path)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()

            if path == "/api/generate":
                bp = normalize_blueprint(body.get("blueprint") or body)
                self._send_json({"files": generate_artifacts(bp)})
                return

            if path == "/api/render":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                req_formats = body.get("formats") or [
                    f for f in ALL_FORMATS if (bp["outputs"].get(f) or {}).get("enabled", True)
                ]
                run_pipe = bool(body.get("runPipeline", True))
                params = body.get("params") if isinstance(body.get("params"), dict) else {}

                log: list[str] = []
                datasets: dict[str, Any] = {}
                if run_pipe and (bp.get("pipeline") or {}).get("nodes"):
                    res = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir)
                    datasets = res.datasets
                    log.extend(res.log)

                bound_bp = apply_bindings(bp, datasets=datasets, param_overrides=params, log=log)
                slug = slugify(bound_bp["meta"]["slug"])
                out_dir = _safe_child(self.server.output_dir, slug)
                if out_dir is None:
                    self._send_error_json("Invalid blueprint slug", HTTPStatus.BAD_REQUEST)
                    return
                out_dir.mkdir(parents=True, exist_ok=True)

                outputs = []
                for fmt in req_formats:
                    fmt_l = str(fmt).lower()
                    if fmt_l not in ALL_FORMATS:
                        raise ValueError(f"Unsupported format: {fmt!r}")
                    file_path = render_format(
                        fmt_l,
                        bound_bp,
                        out_dir,
                        datasets=datasets,
                        base_dir=self.server.workspace_dir,
                        log=log,
                    )
                    outputs.append(
                        {
                            "format": fmt_l,
                            "file": file_path.name,
                            "url": f"/files/{urllib.parse.quote(slug)}/{urllib.parse.quote(file_path.name)}",
                            "bytes": file_path.stat().st_size,
                        }
                    )
                self._send_json({"outputs": outputs, "log": log})
                return

            if path == "/api/pipeline/run":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                preview_rows = int(body.get("previewRows", 50))
                res = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir)
                self._send_json(
                    {
                        "datasets": preview_datasets(res.datasets, preview_rows=preview_rows),
                        "log": res.log,
                    }
                )
                return

            if path == "/api/pipeline/preview":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                node_id = str(body.get("nodeId") or "").strip()
                if not node_id:
                    self._send_error_json("Missing 'nodeId'", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                preview_rows = int(body.get("previewRows", 50))
                try:
                    result = preview_node(
                        bp,
                        node_id,
                        params=params,
                        base_dir=self.server.workspace_dir,
                        preview_rows=preview_rows,
                    )
                except (ValueError, RuntimeError) as exc:
                    self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(result)
                return

            if path == "/api/theme/extract":
                name = str(body.get("name") or "Extracted Theme")
                raw_files = body.get("files") or []
                if not isinstance(raw_files, list) or not raw_files:
                    self._send_error_json("Provide at least one file in 'files'", HTTPStatus.BAD_REQUEST)
                    return
                decoded: list[tuple[str, bytes]] = []
                for item in raw_files:
                    if not isinstance(item, dict) or not item.get("name") or not item.get("data"):
                        continue
                    b64_str = _DATA_URL_PREFIX_RE.sub("", str(item["data"]).strip())
                    decoded.append((str(item["name"]), base64.b64decode(b64_str)))
                if not decoded:
                    self._send_error_json("No valid files decoded from request", HTTPStatus.BAD_REQUEST)
                    return
                theme, report = extract_theme(decoded, name=name)
                md = render_theme_markdown(theme)
                self._send_json({"theme": theme, "markdown": md, "report": report})
                return

            if path == "/api/theme/markdown":
                t_raw = body.get("theme")
                if not isinstance(t_raw, dict):
                    self._send_error_json("Missing 'theme' object", HTTPStatus.BAD_REQUEST)
                    return
                theme = normalize_theme(t_raw)
                self._send_json({"markdown": render_theme_markdown(theme)})
                return

            if path == "/api/theme/parse-markdown":
                md = body.get("markdown")
                if not isinstance(md, str):
                    self._send_error_json("Missing 'markdown' string", HTTPStatus.BAD_REQUEST)
                    return
                theme = parse_theme_markdown(md)
                self._send_json({"theme": theme})
                return

            if path == "/api/themes":
                t_raw = body.get("theme")
                if not isinstance(t_raw, dict):
                    self._send_error_json("Missing 'theme' object", HTTPStatus.BAD_REQUEST)
                    return
                theme = normalize_theme(t_raw)
                tid = slugify(theme["id"])
                theme["id"] = tid
                tdir = _safe_child(self.server.themes_dir, tid)
                if tdir is None:
                    self._send_error_json("Invalid theme id", HTTPStatus.BAD_REQUEST)
                    return
                tdir.mkdir(parents=True, exist_ok=True)
                save_json(tdir / "theme.json", theme)
                (tdir / "THEME.md").write_text(render_theme_markdown(theme), encoding="utf-8")
                self._send_json({"id": tid, "name": theme["name"], "theme": theme})
                return

            if path == "/api/projects":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                slug = slugify(bp["meta"]["slug"])
                bp["meta"]["slug"] = slug
                pf = _safe_child(self.server.projects_dir, f"{slug}.blueprint.json")
                if pf is None:
                    self._send_error_json("Invalid project slug", HTTPStatus.BAD_REQUEST)
                    return
                save_json(pf, bp)
                self._send_json(
                    {
                        "slug": slug,
                        "name": bp["meta"]["name"],
                        "updated": bp["meta"]["updated"],
                        "blueprint": bp,
                    }
                )
                return

            if path == "/api/import":
                name = str(body.get("name") or "").strip()
                data_b64 = str(body.get("data") or "").strip()
                if not name or not data_b64:
                    self._send_error_json("Provide 'name' and base64 'data'", HTTPStatus.BAD_REQUEST)
                    return
                raw = base64.b64decode(_DATA_URL_PREFIX_RE.sub("", data_b64))
                extract_flag = bool(body.get("extractTheme", True))
                bp, report = import_document(name, raw, extract_corporate_theme=extract_flag)
                self._send_json({"blueprint": bp, "report": report})
                return

            if path == "/api/bundle":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                slug = slugify(bp["meta"]["slug"])
                zbytes = build_bundle_zip(bp)
                self._send_bytes(
                    zbytes,
                    "application/zip",
                    extra_headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'},
                )
                return

            self._send_error_json(f"Unknown endpoint: {path}", HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    studio_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> BlueprintStudioServer:
    """Instantiate a configured ``BlueprintStudioServer`` without blocking."""
    return BlueprintStudioServer((host, port), studio_dir=studio_dir, workspace_dir=workspace_dir)


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    open_browser: bool = False,
    studio_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> None:
    """Start the HTTP server and block until interrupted."""
    srv = create_server(host=host, port=port, studio_dir=studio_dir, workspace_dir=workspace_dir)
    actual_port = srv.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"Blueprint Studio Engine v{__version__} listening on {url}")
    print(f"  Studio UI : {srv.studio_dir}")
    print(f"  Workspace : {srv.workspace_dir}")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Blueprint Studio server.")
    finally:
        srv.server_close()

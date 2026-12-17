"""Stdlib HTTP server implementing the Blueprint Studio Engine API (SCHEMA §4)."""

from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import re
import secrets
import sys
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .agent import validate as agent_validate
from .bind import apply_bindings
from .blocks import insert_block, list_blocks, save_block
from .bundle import build_bundle_zip, generate_artifacts
from .figma import FigmaImportError, figma_api_import, import_figma_file
from .importer import SAVE_SOURCE_EXTS as _SAVE_SOURCE_EXTS, import_document, save_import_source
from .intents import apply_visual_intents
from .library import (
    capture_scenario,
    compare_scenarios,
    list_scenarios,
    list_templates,
    load_template,
    save_template,
)
from .metrics import compute_metrics, validate_metrics
from .model import (
    ALL_FORMATS,
    capabilities,
    normalize_blueprint,
    normalize_theme,
    save_json,
    slugify,
)
from .pipeline.runner import (
    preview_datasets,
    preview_node,
    profile_datasets,
    run_pipeline,
)
from .qa import run_document_qa
from .reference import (
    REFERENCE_EXTENSIONS,
    add_source_references,
    reference_report_lines,
)
from .render import render_format
from .review import (
    list_versions,
    restore_version,
    set_review_status,
    snapshot_blueprint,
)
from .theme.extract import extract_theme
from .theme.markdown import parse_theme_markdown, render_theme_markdown
from . import airflow as airflow_engine
from . import data_rules as data_rules_engine
from . import studio_config
from . import workbench as workbench_engine
from .workflow import (
    apply_ai_answers,
    collect_ai_prompts,
    map_colors_to_tokens,
    prepare_workflow,
    run_workflow,
)

_DATA_URL_PREFIX_RE = re.compile(r"^data:[^;]+;base64,", re.IGNORECASE)
_TOKEN_QUERY_REDACT_RE = re.compile(r"([?&]token=)[^&\s\"']+")
_DISALLOWED_WORKFLOW_PATH_KEYS = frozenset(
    {"out", "outDir", "out_dir", "output", "outputDir", "output_dir", "path", "dir", "baseDir", "base_dir"}
)
_DISALLOWED_IMPORT_PATH_KEYS = frozenset(
    {
        "out",
        "outDir",
        "out_dir",
        "output",
        "outputDir",
        "output_dir",
        "path",
        "dir",
        "savePath",
        "save_path",
        "sourcePath",
        "source_path",
        "baseDir",
        "base_dir",
    }
)
AUTH_COOKIE_NAME = "bp_studio_token"
MAX_BODY_BYTES = 25 * 1024 * 1024
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_PREVIEW_ROWS = 200


class _PayloadTooLargeError(Exception):
    """Raised when a request body or decoded upload exceeds size limits."""


def _decode_upload_b64(data_str: str, *, max_bytes: int = MAX_UPLOAD_BYTES) -> bytes:
    """Decode a base64 upload string with strict validation and size cap."""
    cleaned = _DATA_URL_PREFIX_RE.sub("", data_str.strip())
    cleaned = "".join(cleaned.split())
    if not cleaned:
        raise ValueError("Empty base64 upload payload.")
    if ((len(cleaned) * 3) // 4) > max_bytes + 3:
        raise _PayloadTooLargeError(f"Decoded upload exceeds limit of {max_bytes} bytes.")
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Invalid base64 payload: {exc}") from exc
    if len(raw) > max_bytes:
        raise _PayloadTooLargeError(f"Decoded upload exceeds limit of {max_bytes} bytes.")
    return raw


def _clamp_preview_rows(value: Any, default: int = 50) -> int:
    """Parse and clamp ``previewRows`` to ``0..MAX_PREVIEW_ROWS``."""
    if value is None or value == "":
        return default
    if type(value) is bool:
        raise ValueError("Invalid previewRows value.")
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid previewRows: {value!r}") from exc
    return max(0, min(MAX_PREVIEW_ROWS, n))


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


_DATA_WORKFLOW_EXTS = frozenset(
    {".csv", ".tsv", ".parquet", ".xlsx", ".xls", ".json", ".duckdb", ".db"}
)


def _list_workspace_data_files(workspace_dir: Path) -> list[str]:
    """Return relative ``data/...`` workflow files under ``workspace_dir / 'data'``."""
    data_dir = workspace_dir / "data"
    if not data_dir.is_dir():
        return []
    found: list[str] = []
    for item in sorted(data_dir.rglob("*")):
        if not item.is_file():
            continue
        if item.suffix.lower() not in _DATA_WORKFLOW_EXTS:
            continue
        rel = item.relative_to(workspace_dir).as_posix()
        found.append(rel)
    return found


def _save_import_source(imports_dir: Path, slug: str, filename: str, raw: bytes) -> dict[str, Any]:
    """Save an uploaded CSV/Excel file safely under ``workspace/imports/<slug>/<safe-file>``."""
    return save_import_source(imports_dir, slug, filename, raw)


class BlueprintStudioServer(ThreadingHTTPServer):
    """Multi-threaded HTTP server carrying Studio & Workspace root paths."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        studio_dir: Path | None = None,
        workspace_dir: Path | None = None,
        auth_token: str | None = None,
        airflow_enabled: bool | None = None,
    ) -> None:
        repo = default_repo_root()
        self.studio_dir = (studio_dir or (repo / "studio")).resolve()
        self.workspace_dir = (workspace_dir or (repo / "workspace")).resolve()
        self.airflow_enabled = studio_config.resolve_airflow_enabled(
            self.workspace_dir,
            cli_override=airflow_enabled,
        )
        self.output_dir = self.workspace_dir / "output"
        self.themes_dir = self.workspace_dir / "themes"
        self.projects_dir = self.workspace_dir / "projects"
        self.workflows_dir = self.workspace_dir / "workflows"
        self.imports_dir = self.workspace_dir / "imports"
        self.blocks_dir = self.workspace_dir / "blocks"
        self.blueprints_dir = self.workspace_dir / "blueprints"
        self.auth_token = auth_token or secrets.token_urlsafe(32)
        for d in (self.output_dir, self.themes_dir, self.projects_dir, self.workflows_dir,
                  self.imports_dir, self.blocks_dir, self.blueprints_dir):
            d.mkdir(parents=True, exist_ok=True)
        super().__init__(server_address, BlueprintStudioHandler)


class BlueprintStudioHandler(BaseHTTPRequestHandler):
    """Request handler for Blueprint Studio static UI and ``/api/*`` endpoints."""

    server: BlueprintStudioServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        msg = format % args if args else format
        msg = _TOKEN_QUERY_REDACT_RE.sub(r"\1***", msg)
        sys.stderr.write(f"[blueprint-studio] {self.address_string()} - {msg}\n")

    # ------------------------------------------------------------------
    # Security & response helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_airflow_path(path: str) -> bool:
        return path == "/api/airflow" or path.startswith(("/api/airflow/", "/airflow-files/"))

    def _reject_if_airflow_disabled(self, path: str) -> bool:
        if self._is_airflow_path(path) and not self.server.airflow_enabled:
            self._send_json(
                {
                    "ok": False,
                    "error": (
                        "Airflow integration is disabled on this installation. "
                        "Enable it with --with-airflow, BLUEPRINT_STUDIO_AIRFLOW=1, "
                        "or workspace/studio_config.json."
                    ),
                    "airflow_enabled": False,
                },
                status=HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return True
        return False

    def _origin_matches_host(self, origin: str) -> bool:
        if "\r" in origin or "\n" in origin:
            return False
        host_hdr = (self.headers.get("Host") or "").strip().lower()
        if not host_hdr:
            return False
        try:
            parsed = urllib.parse.urlsplit(origin.strip())
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.netloc
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                return False
            origin_host = (parsed.hostname or "").lower()
            origin_port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
            host_parsed = urllib.parse.urlsplit(f"//{host_hdr}")
            req_host = (host_parsed.hostname or "").lower()
            req_port = host_parsed.port if host_parsed.port is not None else 80
        except ValueError:
            return False
        return bool(origin_host) and origin_host == req_host and origin_port == req_port

    def _check_origin(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if not self._origin_matches_host(origin):
            self._send_error_json("Cross-origin request rejected", HTTPStatus.FORBIDDEN)
            return False
        return True

    def _is_authenticated(self) -> bool:
        expected = self.server.auth_token
        auth = (self.headers.get("Authorization") or "").strip()
        if auth:
            parts = auth.split(None, 1)
            if (
                len(parts) == 2
                and parts[0].lower() == "bearer"
                and secrets.compare_digest(parts[1].strip(), expected)
            ):
                return True
        cookie_hdr = self.headers.get("Cookie") or ""
        if cookie_hdr:
            for chunk in cookie_hdr.split(";"):
                if "=" not in chunk:
                    continue
                k, v = chunk.split("=", 1)
                if k.strip() == AUTH_COOKIE_NAME:
                    val = v.strip()
                    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                        val = val[1:-1]
                    if secrets.compare_digest(val, expected):
                        return True
        return False

    def _add_cors(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        self.send_header("Vary", "Origin")
        if origin and self._origin_matches_host(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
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
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or not raw_len.strip():
            length = 0
        else:
            try:
                length = int(raw_len.strip())
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header.") from exc
        if length < 0:
            raise ValueError("Invalid Content-Length header.")
        if length > MAX_BODY_BYTES:
            raise _PayloadTooLargeError(f"Request body exceeds limit of {MAX_BODY_BYTES} bytes.")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        if not raw.strip():
            return {}
        def _reject_nonfinite(constant: str) -> None:
            raise ValueError(f"Invalid JSON request body: {constant} is not allowed")

        try:
            obj = json.loads(raw.decode("utf-8"), parse_constant=_reject_nonfinite)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON request body: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError("Request body must be a JSON object.")
        return obj

    def _serve_file(self, base_dir: Path, rel_path: str, *, sandbox: bool = True) -> None:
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
            target = _safe_child(base_dir, *parts, "index.html")
            if target is None:
                self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
                return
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
        # Rendered documents and imported files are attacker-influenced content
        # served same-origin; sandbox them so they cannot run scripts or reach
        # back into the app. The Studio UI itself (sandbox=False) uses a normal
        # same-origin app CSP so its scripts, styles, and API calls work.
        csp = (
            "sandbox allow-downloads; default-src 'none'; "
            "img-src 'self' data:; style-src 'unsafe-inline'"
            if sandbox
            else (
                "default-src 'self'; script-src 'self'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "font-src 'self' data:; connect-src 'self'; frame-src 'self' blob:; "
                "frame-ancestors 'self'"
            )
        )
        self._send_bytes(
            target.read_bytes(),
            ctype or "application/octet-stream",
            extra_headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": csp,
                "Referrer-Policy": "no-referrer",
            },
        )

    # ------------------------------------------------------------------
    # HTTP Methods
    # ------------------------------------------------------------------

    def do_OPTIONS(self) -> None:
        if not self._check_origin():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._add_cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        if not self._check_origin():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        try:
            if path == "/" and parsed.query:
                qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
                tokens = qs.get("token")
                if tokens and secrets.compare_digest(tokens[0], self.server.auth_token):
                    self.send_response(HTTPStatus.FOUND)
                    self._add_cors()
                    self.send_header(
                        "Set-Cookie",
                        f"{AUTH_COOKIE_NAME}={self.server.auth_token}; HttpOnly; SameSite=Strict; Path=/",
                    )
                    self.send_header("Location", "/")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

            # Liveness probe for monitoring: no credentials, and deliberately
            # no version/capability fingerprint, so an anonymous caller learns
            # only that the process is up. /api/health stays authenticated.
            if path == "/healthz":
                self._send_json({"ok": True})
                return

            if (
                path == "/api" or path.startswith(("/api/", "/files/", "/workflow-files/", "/import-files/", "/blueprint-files/", "/airflow-files/"))
            ) and not self._is_authenticated():
                self._send_error_json("Authentication required", HTTPStatus.UNAUTHORIZED)
                return

            if self._reject_if_airflow_disabled(path):
                return

            if path == "/api/health":
                caps = dict(capabilities())
                caps["airflow"] = bool(self.server.airflow_enabled)
                self._send_json(
                    {
                        "ok": True,
                        "version": __version__,
                        "capabilities": caps,
                        "airflow_enabled": bool(self.server.airflow_enabled),
                    }
                )
                return

            if path == "/api/data-rules":
                self._send_json(
                    data_rules_engine.read_data_rules(self.server.workspace_dir)
                )
                return

            if path == "/api/versions":
                slug = str(urllib.parse.parse_qs(parsed.query).get("slug", [""])[0] or "").strip()
                if not slug:
                    self._send_error_json("Provide 'slug' query parameter", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "slug": slug, "versions": list_versions(self.server.workspace_dir, slug)})
                return

            if path == "/api/scenarios":
                slug = str(urllib.parse.parse_qs(parsed.query).get("slug", [""])[0] or "").strip()
                if not slug:
                    self._send_error_json("Provide 'slug' query parameter", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "slug": slug, "scenarios": list_scenarios(self.server.workspace_dir, slug)})
                return

            if path == "/api/templates":
                self._send_json({"ok": True, "templates": list_templates(self.server.workspace_dir)})
                return

            if path == "/api/blocks":
                self._send_json(list_blocks(self.server.workspace_dir))
                return

            if path.startswith("/api/templates/"):
                template_id = urllib.parse.unquote(path[len("/api/templates/"):]).strip("/")
                if not template_id or "/" in template_id or "\\" in template_id or ".." in template_id:
                    self._send_error_json("Invalid template id", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "template": load_template(self.server.workspace_dir, template_id)})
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

            if path == "/api/project-folder/data-files":
                self._send_json({"ok": True, "dataFiles": _list_workspace_data_files(self.server.workspace_dir)})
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

            if path.startswith("/import-files/"):
                self._serve_file(self.server.imports_dir, path[len("/import-files/") :])
                return

            if path.startswith("/files/"):
                self._serve_file(self.server.output_dir, path[len("/files/") :])
                return

            if path.startswith("/airflow-files/"):
                self._serve_file(self.server.workspace_dir / airflow_engine.BUNDLES_DIRNAME, path[len("/airflow-files/") :])
                return

            if path == "/api/airflow/profiles":
                self._send_json(airflow_engine.list_profiles(self.server.workspace_dir))
                return

            if path == "/api/airflow/profiles/export":
                self._send_json(airflow_engine.export_profiles_portable(self.server.workspace_dir))
                return

            if path == "/api/workbench/projects":
                self._send_json({"ok": True,
                                 "projects": workbench_engine.list_projects(self.server.workspace_dir)})
                return

            if path == "/api/workbench/manifest":
                qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
                slug = (qs.get("project") or qs.get("projectId") or [""])[0].strip()
                if not slug:
                    self._send_error_json("Provide ?project=<slug>", HTTPStatus.BAD_REQUEST)
                    return
                try:
                    manifest = workbench_engine.load_manifest(self.server.workspace_dir, slug)
                except FileNotFoundError:
                    self._send_error_json(f"Workbench project not found: {slug}", HTTPStatus.NOT_FOUND)
                    return
                root = workbench_engine.project_dir(self.server.workspace_dir, slug)
                pipeline_path = root / "pipeline.py"
                blueprint = None
                if (root / "blueprint.json").exists():
                    try:
                        blueprint = json.loads((root / "blueprint.json").read_text(encoding="utf-8"))
                    except Exception:
                        blueprint = None
                theme = None
                if (root / "theme.yaml").exists():
                    try:
                        import yaml as _yaml
                        theme = _yaml.safe_load((root / "theme.yaml").read_text(encoding="utf-8"))
                    except Exception:
                        theme = None
                markdown = ""
                if (root / "blueprint.md").exists():
                    markdown = (root / "blueprint.md").read_text(encoding="utf-8")
                self._send_json({
                    "ok": True,
                    "manifest": manifest,
                    "pipeline": pipeline_path.read_text(encoding="utf-8") if pipeline_path.exists() else "",
                    "blueprint": blueprint,
                    "theme": theme,
                    "markdown": markdown,
                })
                return

            if path.startswith("/blueprint-files/"):
                rel = urllib.parse.unquote(path[len("/blueprint-files/"):]).lstrip("/")
                if "/" not in rel:
                    self._send_error_json("Invalid blueprint file path", HTTPStatus.BAD_REQUEST)
                    return
                raw_slug, subpath = rel.split("/", 1)
                if (not raw_slug or raw_slug in (".", "..") or "\\" in raw_slug
                        or "\\" in subpath or not subpath.strip("/")):
                    self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
                    return
                bp_dir = _safe_child(self.server.blueprints_dir, raw_slug)
                if bp_dir is None or bp_dir == self.server.blueprints_dir.resolve():
                    self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
                    return
                self._serve_file(bp_dir, subpath)
                return

            if path.startswith("/workflow-files/"):
                rel = urllib.parse.unquote(path[len("/workflow-files/") :]).lstrip("/")
                if "/" not in rel:
                    self._send_error_json("Invalid workflow file path", HTTPStatus.BAD_REQUEST)
                    return
                raw_slug, subpath = rel.split("/", 1)
                if (
                    not raw_slug
                    or raw_slug in (".", "..")
                    or "\\" in raw_slug
                    or "\\" in subpath
                    or not subpath.strip("/")
                ):
                    self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
                    return
                wf_dir = _safe_child(self.server.workflows_dir, raw_slug)
                if wf_dir is None or wf_dir == self.server.workflows_dir.resolve():
                    self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
                    return
                self._serve_file(wf_dir, subpath)
                return

            # Static UI from studio/
            self._serve_file(self.server.studio_dir, path, sandbox=False)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PUT(self) -> None:
        if not self._check_origin():
            return
        if not self._is_authenticated():
            self._send_error_json("Authentication required", HTTPStatus.UNAUTHORIZED)
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if self._reject_if_airflow_disabled(path):
            return
        try:
            body = self._read_json_body()
            if path == "/api/data-rules":
                try:
                    payload = data_rules_engine.save_data_rules(
                        body.get("markdown"),
                        self.server.workspace_dir,
                    )
                except ValueError as exc:
                    self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(payload)
                return
            self._send_error_json("Not found", HTTPStatus.NOT_FOUND)
        except _PayloadTooLargeError as exc:
            self._send_error_json(str(exc), HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # pragma: no cover - defensive server guard
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        if not self._check_origin():
            return
        if not self._is_authenticated():
            self._send_error_json("Authentication required", HTTPStatus.UNAUTHORIZED)
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if self._reject_if_airflow_disabled(path):
            return

        try:
            body = self._read_json_body()

            if path == "/api/generate":
                bp = normalize_blueprint(body.get("blueprint") or body)
                self._send_json(
                    {
                        "files": generate_artifacts(
                            bp,
                            data_rules_markdown=data_rules_engine.read_data_rules(
                                self.server.workspace_dir
                            )["markdown"],
                        )
                    }
                )
                return

            if path == "/api/render":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                raw_formats = body.get("formats")
                if raw_formats is None or (isinstance(raw_formats, list) and not raw_formats):
                    raw_formats = [
                        f for f in ALL_FORMATS if (bp["outputs"].get(f) or {}).get("enabled", True)
                    ]
                elif not isinstance(raw_formats, list):
                    raise ValueError("'formats' must be a list of format names.")
                req_formats: list[str] = []
                seen_formats: set[str] = set()
                for fmt in raw_formats:
                    fmt_l = str(fmt).strip().lower()
                    if fmt_l not in ALL_FORMATS:
                        raise ValueError(f"Unsupported format: {fmt!r}")
                    if fmt_l not in seen_formats:
                        seen_formats.add(fmt_l)
                        req_formats.append(fmt_l)
                        if len(req_formats) >= len(ALL_FORMATS):
                            break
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
                for fmt_l in req_formats:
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
                            "path": str(file_path),
                            "bytes": file_path.stat().st_size,
                        }
                    )
                qa_report = run_document_qa(bp, datasets=datasets, outputs=outputs)
                metric_values = compute_metrics(bp, datasets)
                self._send_json(
                    {
                        "outputs": outputs,
                        "log": log,
                        "qa": qa_report,
                        "metrics": metric_values,
                        "metricValidation": validate_metrics(bp, datasets),
                    }
                )
                return

            if path == "/api/pipeline/run":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                preview_rows = _clamp_preview_rows(body.get("previewRows", 50))
                res = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir)
                self._send_json(
                    {
                        "datasets": preview_datasets(res.datasets, preview_rows=preview_rows),
                        "log": res.log,
                    }
                )
                return

            if path == "/api/pipeline/profile":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                res = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir)
                self._send_json(
                    {
                        "ok": True,
                        "datasets": profile_datasets(res.datasets),
                        "log": res.log,
                    }
                )
                return

            if path == "/api/scenarios":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                datasets = {}
                if (bp.get("pipeline") or {}).get("nodes"):
                    datasets = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir).datasets
                record = capture_scenario(
                    bp,
                    datasets,
                    workspace_dir=self.server.workspace_dir,
                    name=str(body.get("name") or ""),
                    params=params,
                )
                self._send_json({"ok": True, "scenario": record})
                return

            if path == "/api/scenarios/compare":
                slug = str(body.get("slug") or "").strip()
                left = str(body.get("left") or "").strip()
                right = str(body.get("right") or "").strip()
                if not slug or not left or not right:
                    self._send_error_json("Provide 'slug', 'left', and 'right'", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(compare_scenarios(self.server.workspace_dir, slug, left, right))
                return

            if path == "/api/templates":
                frame = body.get("frame")
                if not isinstance(frame, dict):
                    self._send_error_json("Missing 'frame' object", HTTPStatus.BAD_REQUEST)
                    return
                record = save_template(
                    self.server.workspace_dir,
                    str(body.get("name") or ""),
                    frame,
                    description=str(body.get("description") or ""),
                )
                self._send_json({"ok": True, "template": {k: v for k, v in record.items() if k != "frame"}})
                return

            if path == "/api/metrics/validate":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                datasets = {}
                if (bp.get("pipeline") or {}).get("nodes"):
                    datasets = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir).datasets
                self._send_json(validate_metrics(bp, datasets))
                return

            if path == "/api/metrics/compute":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                datasets = {}
                if (bp.get("pipeline") or {}).get("nodes"):
                    datasets = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir).datasets
                self._send_json(
                    {
                        "ok": True,
                        "metrics": compute_metrics(bp, datasets),
                        "validation": validate_metrics(bp, datasets),
                    }
                )
                return

            if path == "/api/qa":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                datasets = {}
                if (bp.get("pipeline") or {}).get("nodes"):
                    datasets = run_pipeline(bp, params=params, base_dir=self.server.workspace_dir).datasets
                self._send_json(run_document_qa(bp, datasets=datasets))
                return

            if path == "/api/versions":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                record = snapshot_blueprint(
                    bp_raw,
                    self.server.workspace_dir,
                    message=str(body.get("message") or ""),
                    author=str(body.get("author") or ""),
                )
                self._send_json({"ok": True, "version": record})
                return

            if path == "/api/versions/restore":
                slug = str(body.get("slug") or "").strip()
                version_id = str(body.get("versionId") or body.get("version_id") or "").strip()
                if not slug or not version_id:
                    self._send_error_json("Provide 'slug' and 'versionId'", HTTPStatus.BAD_REQUEST)
                    return
                bp = restore_version(self.server.workspace_dir, slug, version_id)
                self._send_json({"ok": True, "blueprint": bp})
                return

            if path == "/api/review/status":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                updated = set_review_status(
                    bp_raw,
                    str(body.get("status") or ""),
                    reviewer=str(body.get("reviewer") or ""),
                    note=str(body.get("note") or ""),
                )
                self._send_json({"ok": True, "blueprint": updated})
                return

            if path == "/api/intents/apply":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                log: list[str] = []
                updated_bp, changes = apply_visual_intents(bp, log=log)
                self._send_json(
                    {
                        "ok": True,
                        "blueprint": updated_bp,
                        "changes": changes,
                        "log": log,
                        "appliedCount": sum(1 for item in changes if item.get("status") == "applied"),
                        "needsAiCount": sum(1 for item in changes if item.get("status") == "needs_ai"),
                    }
                )
                return

            if path == "/api/ai/prompts":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                datasets = {}
                if (bp.get("pipeline") or {}).get("nodes"):
                    datasets = run_pipeline(bp, params={}, base_dir=self.server.workspace_dir).datasets
                prompts = collect_ai_prompts(bp, datasets)
                self._send_json({"ok": True, "prompts": prompts, "count": len(prompts)})
                return

            if path == "/api/ai/apply":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                answers_raw = body.get("answers")
                if not isinstance(answers_raw, dict):
                    self._send_error_json("Missing 'answers' object", HTTPStatus.BAD_REQUEST)
                    return
                updated_bp, report = apply_ai_answers(bp_raw, answers_raw)
                self._send_json({"ok": True, "blueprint": updated_bp, "report": report})
                return

            if path == "/api/workflow/prepare":
                if any(k in body for k in _DISALLOWED_WORKFLOW_PATH_KEYS):
                    self._send_error_json("Custom output paths are not allowed", HTTPStatus.BAD_REQUEST)
                    return
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                slug = slugify(bp["meta"]["slug"])
                bp["meta"]["slug"] = slug
                wf_dir = _safe_child(self.server.workflows_dir, slug)
                if wf_dir is None:
                    self._send_error_json("Invalid blueprint slug", HTTPStatus.BAD_REQUEST)
                    return
                res = prepare_workflow(
                    bp,
                    wf_dir,
                    base_dir=self.server.workspace_dir,
                    data_rules_markdown=data_rules_engine.read_data_rules(
                        self.server.workspace_dir
                    )["markdown"],
                )
                self._send_json(
                    {
                        "ok": True,
                        "slug": slug,
                        "workflow": f"workflows/{slug}",
                        "files": res["files"],
                        "prompts": res["prompts"],
                        "sources": res["sources"],
                        "sourceWarnings": res["sourceWarnings"],
                        "manifest": res["manifest"],
                    }
                )
                return

            if path == "/api/workflow/run":
                if any(k in body for k in _DISALLOWED_WORKFLOW_PATH_KEYS):
                    self._send_error_json("Custom output paths are not allowed", HTTPStatus.BAD_REQUEST)
                    return
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                slug = slugify(bp["meta"]["slug"])
                bp["meta"]["slug"] = slug
                wf_dir = _safe_child(self.server.workflows_dir, slug)
                if wf_dir is None:
                    self._send_error_json("Invalid blueprint slug", HTTPStatus.BAD_REQUEST)
                    return
                out_dir = _safe_child(wf_dir, "output")
                if out_dir is None:
                    self._send_error_json("Invalid workflow output directory", HTTPStatus.BAD_REQUEST)
                    return

                raw_formats = body.get("formats")
                req_formats: list[str] | None = None
                if raw_formats is not None:
                    if not isinstance(raw_formats, list):
                        raise ValueError("'formats' must be a list of format names.")
                    req_formats = []
                    seen_formats: set[str] = set()
                    for fmt in raw_formats:
                        fmt_l = str(fmt).strip().lower()
                        if fmt_l not in ALL_FORMATS:
                            raise ValueError(f"Unsupported format: {fmt!r}")
                        if fmt_l not in seen_formats:
                            seen_formats.add(fmt_l)
                            req_formats.append(fmt_l)
                            if len(req_formats) >= len(ALL_FORMATS):
                                break

                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                ai_answers_raw = body.get("aiAnswers")
                if ai_answers_raw is None and "ai_answers" in body:
                    ai_answers_raw = body.get("ai_answers")
                if ai_answers_raw is not None and not isinstance(ai_answers_raw, dict):
                    self._send_error_json("'aiAnswers' must be a JSON object", HTTPStatus.BAD_REQUEST)
                    return

                res = run_workflow(
                    bp,
                    out_dir=out_dir,
                    params=params,
                    formats=req_formats,
                    ai_answers=ai_answers_raw,
                    base_dir=self.server.workspace_dir,
                )
                wf_res = wf_dir.resolve()
                outputs_with_urls: list[dict[str, Any]] = []
                for item in res.get("outputs") or []:
                    out_item = dict(item)
                    raw_p = out_item.get("path")
                    if raw_p:
                        try:
                            cand = Path(raw_p).resolve()
                            if cand.is_file() and wf_res in cand.parents:
                                rel_wf = cand.relative_to(wf_res).as_posix()
                                out_item["url"] = (
                                    f"/workflow-files/{urllib.parse.quote(slug)}/{urllib.parse.quote(rel_wf, safe='/')}"
                                )
                        except OSError:
                            pass
                    outputs_with_urls.append(out_item)
                status = HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(
                    {
                        "ok": res["ok"],
                        "slug": slug,
                        "workflow": f"workflows/{slug}",
                        "outputs": outputs_with_urls,
                        "datasets": res["datasets"],
                        "aiReport": res["aiReport"],
                        "metrics": res.get("metrics"),
                        "qa": res.get("qa"),
                        "manifest": res["manifest"],
                        "log": res["log"],
                        "errors": res["errors"],
                    },
                    status=status,
                )
                return

            if path == "/api/validate":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                result = agent_validate(bp_raw, base_dir=self.server.workspace_dir)
                self._send_json(result)
                return

            if path == "/api/theme/tokenize":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                updated_bp, report = map_colors_to_tokens(bp_raw)
                self._send_json({"ok": True, "blueprint": updated_bp, "report": report})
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
                preview_rows = _clamp_preview_rows(body.get("previewRows", 50))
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
                total_bytes = 0
                for item in raw_files:
                    if not isinstance(item, dict) or not item.get("name") or not item.get("data"):
                        continue
                    remaining = MAX_UPLOAD_BYTES - total_bytes
                    raw_bytes = _decode_upload_b64(str(item["data"]), max_bytes=max(0, remaining))
                    total_bytes += len(raw_bytes)
                    decoded.append((str(item["name"]), raw_bytes))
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
                overwrite = body.get("overwrite") is True
                if (tdir / "theme.json").exists() and not overwrite:
                    self._send_error_json(
                        f"Theme {tid!r} already exists; set 'overwrite': true to replace it.",
                        HTTPStatus.CONFLICT,
                    )
                    return
                tdir.mkdir(parents=True, exist_ok=True)
                save_json(tdir / "theme.json", theme)
                (tdir / "THEME.md").write_text(render_theme_markdown(theme), encoding="utf-8")
                self._send_json({"id": tid, "name": theme["name"], "theme": theme})
                return

            if path == "/api/blocks/insert":
                bp_raw = body.get("blueprint")
                slug = str(body.get("slug") or "").strip()
                if not isinstance(bp_raw, dict) or not slug:
                    self._send_error_json("Provide 'blueprint' and 'slug'", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(
                    insert_block(
                        bp_raw,
                        slug,
                        self.server.workspace_dir,
                        after=(str(body.get("after") or "") or None),
                        base_dir=self.server.projects_dir,
                    )
                )
                return

            if path == "/api/blocks/save":
                bp_raw = body.get("blueprint")
                node_ids = body.get("nodeIds")
                slug = str(body.get("slug") or "").strip()
                if not isinstance(bp_raw, dict) or not isinstance(node_ids, list) or not slug:
                    self._send_error_json("Provide 'blueprint', 'nodeIds' and 'slug'", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(
                    save_block(
                        bp_raw,
                        [str(i) for i in node_ids],
                        slug,
                        self.server.workspace_dir,
                        name=str(body.get("name") or "") or None,
                        description=str(body.get("description") or ""),
                        base_dir=self.server.projects_dir,
                    )
                )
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
                overwrite = body.get("overwrite") is True
                if pf.exists() and not overwrite:
                    self._send_error_json(
                        f"Project {slug!r} already exists; set 'overwrite': true to replace it.",
                        HTTPStatus.CONFLICT,
                    )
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

            if path == "/api/project-folder/sync-data":
                if any(k in body for k in _DISALLOWED_IMPORT_PATH_KEYS):
                    self._send_error_json("Custom output paths are not allowed", HTTPStatus.BAD_REQUEST)
                    return
                raw_files = body.get("files")
                if not isinstance(raw_files, list):
                    self._send_error_json("'files' must be a list", HTTPStatus.BAD_REQUEST)
                    return
                data_dir = self.server.workspace_dir / "data"
                data_dir.mkdir(parents=True, exist_ok=True)
                synced: list[str] = []
                for entry in raw_files:
                    if not isinstance(entry, dict):
                        self._send_error_json("Each file entry must be an object", HTTPStatus.BAD_REQUEST)
                        return
                    rel_raw = str(entry.get("path") or "").strip().replace("\\", "/")
                    if rel_raw.startswith("data/"):
                        rel_raw = rel_raw[len("data/") :]
                    rel_parts = [p for p in rel_raw.split("/") if p and p != "."]
                    if not rel_parts or any(p == ".." for p in rel_parts) or rel_raw.startswith("/"):
                        self._send_error_json(f"Invalid data file path: {rel_raw!r}", HTTPStatus.BAD_REQUEST)
                        return
                    target = _safe_child(data_dir, *rel_parts)
                    if target is None or target == data_dir.resolve():
                        self._send_error_json("Forbidden data file path", HTTPStatus.FORBIDDEN)
                        return
                    if target.suffix.lower() not in _DATA_WORKFLOW_EXTS:
                        continue
                    data_b64 = str(entry.get("data") or "").strip()
                    raw_bytes = _decode_upload_b64(data_b64, max_bytes=MAX_UPLOAD_BYTES)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(raw_bytes)
                    synced.append(target.relative_to(self.server.workspace_dir).as_posix())
                self._send_json(
                    {
                        "ok": True,
                        "synced": synced,
                        "dataFiles": _list_workspace_data_files(self.server.workspace_dir),
                    }
                )
                return

            if path == "/api/workbench/ingest":
                name = str(body.get("name") or "").strip()
                data_b64 = str(body.get("data") or "").strip()
                if not name or not data_b64:
                    self._send_error_json("Provide 'name' and base64 'data'", HTTPStatus.BAD_REQUEST)
                    return
                raw = _decode_upload_b64(data_b64, max_bytes=MAX_UPLOAD_BYTES)
                manifest = workbench_engine.ingest_template(
                    self.server.workspace_dir,
                    name,
                    raw,
                    project_id=str(body.get("projectId") or "").strip() or None,
                    name_hint=str(body.get("nameHint") or "").strip() or None,
                )
                root_dir = workbench_engine.project_dir(self.server.workspace_dir, manifest["project_id"])
                bp_doc = json.loads((root_dir / "blueprint.json").read_text(encoding="utf-8")) if (root_dir / "blueprint.json").exists() else None
                self._send_json({
                    "ok": True,
                    "action": "workbench_ingest",
                    "manifest": manifest,
                    "blueprint": bp_doc,
                    "theme": bp_doc.get("theme") if isinstance(bp_doc, dict) else None,
                })
                return

            if path == "/api/workbench/manifest":
                slug = str(body.get("projectId") or body.get("project") or "").strip()
                if not slug:
                    self._send_error_json("Provide 'projectId'", HTTPStatus.BAD_REQUEST)
                    return
                updates = body.get("slots") if isinstance(body.get("slots"), list) else []
                self._send_json(workbench_engine.update_slots(
                    self.server.workspace_dir, slug, updates))
                return

            if path == "/api/workbench/wiring":
                slug = str(body.get("projectId") or "").strip()
                if not slug:
                    self._send_error_json("Provide 'projectId'", HTTPStatus.BAD_REQUEST)
                    return
                data_source = str(body.get("dataSource") or "").strip() or None
                upload_name = str(body.get("dataName") or "").strip()
                upload_b64 = str(body.get("data") or "").strip()
                profile = None
                if upload_name and upload_b64:
                    raw = _decode_upload_b64(upload_b64, max_bytes=MAX_UPLOAD_BYTES)
                    profile = workbench_engine.attach_data_source(
                        self.server.workspace_dir, slug, upload_name, raw)
                    data_source = profile["path"]
                if bool(body.get("attachOnly")):
                    self._send_json({"ok": True, "action": "workbench_attach",
                                     "profile": profile,
                                     "manifest": workbench_engine.load_manifest(
                                         self.server.workspace_dir, slug)})
                    return
                answers = body.get("answers") if isinstance(body.get("answers"), dict) else None
                result = workbench_engine.generate_wiring(
                    self.server.workspace_dir, slug,
                    data_source=data_source, answers=answers,
                    mode="answers" if answers else None,
                )
                payload = {k: v for k, v in result.items() if k != "pipeline"}
                payload["pipeline"] = {"path": result["pipeline"]["path"],
                                       "slots": result["pipeline"]["slots"]}
                payload["code"] = result["pipeline"]["code"]
                self._send_json(payload)
                return

            if path == "/api/workbench/slot-binding":
                slug = str(body.get("projectId") or "").strip()
                slot_id = str(body.get("slotId") or "").strip()
                if not slug or not slot_id:
                    self._send_error_json("Provide 'projectId' and 'slotId'", HTTPStatus.BAD_REQUEST)
                    return
                patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
                theme_ov = body.get("theme") if isinstance(body.get("theme"), dict) else None
                self._send_json(workbench_engine.update_slot_binding(
                    self.server.workspace_dir, slug, slot_id, patch, theme_override=theme_ov))
                return

            if path == "/api/workbench/sync-doc":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Provide 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                slug = str(body.get("projectId") or "").strip() or None
                self._send_json(workbench_engine.sync_from_blueprint(
                    self.server.workspace_dir, bp_raw, project_id=slug))
                return

            if path == "/api/workbench/dataflow-datasets":
                slug = str(body.get("projectId") or body.get("project") or "").strip()
                if not slug:
                    self._send_error_json("Provide 'projectId'", HTTPStatus.BAD_REQUEST)
                    return
                bp_ov = body.get("blueprint") if isinstance(body.get("blueprint"), dict) else None
                params_ov = body.get("params") if isinstance(body.get("params"), dict) else None
                self._send_json(workbench_engine.profile_dataflow_datasets(
                    self.server.workspace_dir, slug, blueprint=bp_ov, params=params_ov))
                return

            if path == "/api/workbench/params":
                slug = str(body.get("projectId") or body.get("project") or "").strip()
                if not slug:
                    self._send_error_json("Provide 'projectId'", HTTPStatus.BAD_REQUEST)
                    return
                raw_params = body.get("params")
                if not isinstance(raw_params, (list, dict)):
                    self._send_error_json("Provide 'params' list or dict", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(workbench_engine.update_params(
                    self.server.workspace_dir, slug, raw_params))
                return

            if path == "/api/workbench/test-slot":
                slug = str(body.get("projectId") or "").strip()
                slot_id = str(body.get("slotId") or "").strip()
                if not slug or not slot_id:
                    self._send_error_json("Provide 'projectId' and 'slotId'", HTTPStatus.BAD_REQUEST)
                    return
                theme_ov = body.get("theme") if isinstance(body.get("theme"), dict) else None
                params_ov = body.get("params") if isinstance(body.get("params"), dict) else None
                self._send_json(workbench_engine.test_slot(
                    self.server.workspace_dir, slug, slot_id,
                    theme_override=theme_ov, params=params_ov))
                return

            if path == "/api/workbench/build":
                slug = str(body.get("projectId") or "").strip()
                if not slug:
                    self._send_error_json("Provide 'projectId'", HTTPStatus.BAD_REQUEST)
                    return
                answers = body.get("answers") if isinstance(body.get("answers"), dict) else None
                params_ov = body.get("params") if isinstance(body.get("params"), dict) else None
                formats = body.get("formats")
                if not isinstance(formats, list):
                    formats = []
                formats = [str(f).lower() for f in formats if str(f).lower() in ALL_FORMATS]
                self._send_json(workbench_engine.build_project(
                    self.server.workspace_dir, slug,
                    answers=answers, formats=formats, params=params_ov))
                return

            if path == "/api/airflow/profiles":
                action = str(body.get("action") or "upsert").strip().lower()
                if action == "set_active":
                    pid = str(body.get("profileId") or body.get("id") or "").strip()
                    if not pid:
                        self._send_error_json("Provide 'profileId'", HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(airflow_engine.set_active_profile(self.server.workspace_dir, pid))
                    return
                if action == "delete":
                    pid = str(body.get("profileId") or body.get("id") or "").strip()
                    if not pid:
                        self._send_error_json("Provide 'profileId'", HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(airflow_engine.delete_profile(self.server.workspace_dir, pid))
                    return
                if action == "import":
                    payload = body.get("payload") if isinstance(body.get("payload"), dict) else body
                    self._send_json(airflow_engine.import_profiles_portable(
                        self.server.workspace_dir, payload, replace=bool(body.get("replace", False))
                    ))
                    return
                prof_data = body.get("profile") if isinstance(body.get("profile"), dict) else body
                self._send_json(airflow_engine.upsert_profile(
                    self.server.workspace_dir, prof_data, set_active=bool(body.get("setActive", False))
                ))
                return

            if path == "/api/airflow/test":
                pid = str(body.get("profileId") or "").strip() or None
                override = body.get("profile") if isinstance(body.get("profile"), dict) else None
                self._send_json(airflow_engine.test_connection(
                    self.server.workspace_dir, profile_id=pid, profile_override=override
                ))
                return

            if path in ("/api/airflow/generate", "/api/airflow/bundle", "/api/airflow/deploy"):
                slug = str(body.get("projectId") or "").strip()
                pid = str(body.get("profileId") or "").strip() or None
                cfg_patch = body.get("config") if isinstance(body.get("config"), dict) else None
                bp_raw = body.get("blueprint") if isinstance(body.get("blueprint"), dict) else None
                wb_dir = None
                if slug:
                    cand_dir = workbench_engine.project_dir(self.server.workspace_dir, slug)
                    if (cand_dir / "blueprint.json").exists():
                        wb_dir = cand_dir
                        if bp_raw is None:
                            bp_raw = json.loads((cand_dir / "blueprint.json").read_text(encoding="utf-8"))
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Provide 'blueprint' or an existing 'projectId'", HTTPStatus.BAD_REQUEST)
                    return
                # Persist airflow config back into Workbench blueprint.json when saveConfig is true
                if bool(body.get("saveConfig", False)) and wb_dir is not None and isinstance(cfg_patch, dict):
                    merged_cfg = airflow_engine.merge_airflow_config(bp_raw, cfg_patch, project_id=slug)
                    bp_raw["airflow"] = merged_cfg
                    (wb_dir / "blueprint.json").write_text(json.dumps(bp_raw, indent=2), encoding="utf-8")
                if path == "/api/airflow/generate":
                    prof = airflow_engine.get_profile(self.server.workspace_dir, pid)
                    self._send_json(airflow_engine.generate_dag_code(
                        bp_raw, prof, cfg_patch, project_id=slug or None, is_workbench=wb_dir is not None
                    ))
                    return
                if path == "/api/airflow/bundle":
                    self._send_json(airflow_engine.build_airflow_bundle(
                        self.server.workspace_dir, bp_raw,
                        profile_id=pid, config_patch=cfg_patch,
                        project_id=slug or None, workbench_project_dir=wb_dir,
                    ))
                    return
                self._send_json(airflow_engine.deploy_to_profile(
                    self.server.workspace_dir, bp_raw,
                    profile_id=pid, config_patch=cfg_patch,
                    project_id=slug or None, workbench_project_dir=wb_dir,
                ))
                return

            if path == "/api/airflow/runs":
                dag_id = str(body.get("dagId") or "").strip()
                if not dag_id:
                    self._send_error_json("Provide 'dagId'", HTTPStatus.BAD_REQUEST)
                    return
                pid = str(body.get("profileId") or "").strip() or None
                limit = int(body.get("limit") or 10)
                self._send_json(airflow_engine.get_dag_status_and_runs(
                    self.server.workspace_dir, dag_id, profile_id=pid, limit=limit
                ))
                return

            if path == "/api/airflow/trigger":
                dag_id = str(body.get("dagId") or "").strip()
                if not dag_id:
                    self._send_error_json("Provide 'dagId'", HTTPStatus.BAD_REQUEST)
                    return
                pid = str(body.get("profileId") or "").strip() or None
                params_ov = body.get("params") if isinstance(body.get("params"), dict) else {}
                formats = body.get("formats") if isinstance(body.get("formats"), list) else None
                self._send_json(airflow_engine.trigger_dag_run(
                    self.server.workspace_dir, dag_id, profile_id=pid, params=params_ov, formats=formats
                ))
                return

            if path == "/api/airflow/mermaid/parse":
                mermaid_txt = str(body.get("mermaid") or "")
                existing_g = body.get("graph") if isinstance(body.get("graph"), dict) else None
                try:
                    parsed = airflow_engine.parse_mermaid_to_graph(mermaid_txt, existing_g)
                except ValueError as exc:
                    self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(parsed)
                return

            if path == "/api/airflow/mermaid/export":
                g_in = body.get("graph") if isinstance(body.get("graph"), dict) else airflow_engine.default_airflow_graph()
                try:
                    norm_g = airflow_engine.normalize_airflow_graph(g_in)
                except ValueError as exc:
                    self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({
                    "ok": True,
                    "graph": norm_g,
                    "mermaid": airflow_engine.graph_to_mermaid(norm_g),
                })
                return

            if path == "/api/airflow/toggle":
                dag_id = str(body.get("dagId") or "").strip()
                if not dag_id:
                    self._send_error_json("Provide 'dagId'", HTTPStatus.BAD_REQUEST)
                    return
                pid = str(body.get("profileId") or "").strip() or None
                self._send_json(airflow_engine.toggle_dag_pause(
                    self.server.workspace_dir, dag_id, is_paused=bool(body.get("isPaused", False)), profile_id=pid
                ))
                return

            if path == "/api/import":
                if any(k in body for k in _DISALLOWED_IMPORT_PATH_KEYS):
                    self._send_error_json("Custom output paths are not allowed", HTTPStatus.BAD_REQUEST)
                    return
                name = str(body.get("name") or "").strip()
                data_b64 = str(body.get("data") or "").strip()
                if not name or not data_b64:
                    self._send_error_json("Provide 'name' and base64 'data'", HTTPStatus.BAD_REQUEST)
                    return
                raw = _decode_upload_b64(data_b64, max_bytes=MAX_UPLOAD_BYTES)
                extract_flag = bool(body.get("extractTheme", True))
                save_source = bool(body.get("saveSource", False))
                ext = Path(name).suffix.lower()
                if ext in {".fig", ".svg"} or (ext == ".json" and body.get("figmaJson") is True):
                    bp, report = import_figma_file(
                        name,
                        raw,
                        include_reference=bool(body.get("includeReference", True)),
                        imports_dir=self.server.imports_dir,
                        workspace_dir=self.server.workspace_dir,
                    )
                else:
                    bp, report = import_document(name, raw, extract_corporate_theme=extract_flag)
                payload: dict[str, Any] = {"blueprint": bp, "report": report}
                if ext in REFERENCE_EXTENSIONS and bool(body.get("includeReference", True)):
                    try:
                        fidelity = add_source_references(
                            bp,
                            name,
                            raw,
                            imports_dir=self.server.imports_dir,
                            workspace_dir=self.server.workspace_dir,
                        )
                        report.extend(reference_report_lines(fidelity))
                        payload["fidelity"] = fidelity
                    except Exception as exc:
                        report.append(f"Reference rendering skipped: {exc}")
                if isinstance(bp.get("importFidelity"), dict):
                    payload["fidelity"] = bp["importFidelity"]
                if save_source and ext in _SAVE_SOURCE_EXTS:
                    source_info = _save_import_source(self.server.imports_dir, bp["meta"]["slug"], name, raw)
                    payload["source"] = source_info
                    report.append(
                        f"Saved Data Flow source: {source_info['path']} ({source_info['kind']}, {source_info['rows']} row(s))."
                    )
                self._send_json(payload)
                return

            if path == "/api/import/figma-url":
                figma_url = str(body.get("url") or "").strip()
                figma_token = str(body.get("token") or "").strip()
                if not figma_url or not figma_token:
                    self._send_error_json("Provide Figma 'url' and 'token'", HTTPStatus.BAD_REQUEST)
                    return
                bp, report = figma_api_import(
                    figma_url,
                    figma_token,
                    include_reference=bool(body.get("includeReference", True)),
                    imports_dir=self.server.imports_dir,
                    workspace_dir=self.server.workspace_dir,
                )
                payload = {"blueprint": bp, "report": report}
                if isinstance(bp.get("importFidelity"), dict):
                    payload["fidelity"] = bp["importFidelity"]
                self._send_json(payload)
                return

            if path == "/api/bundle":
                bp_raw = body.get("blueprint")
                if not isinstance(bp_raw, dict):
                    self._send_error_json("Missing 'blueprint' object", HTTPStatus.BAD_REQUEST)
                    return
                bp = normalize_blueprint(bp_raw)
                slug = slugify(bp["meta"]["slug"])
                zbytes = build_bundle_zip(
                    bp,
                    base_dir=self.server.workspace_dir,
                    data_rules_markdown=data_rules_engine.read_data_rules(
                        self.server.workspace_dir
                    )["markdown"],
                )
                self._send_bytes(
                    zbytes,
                    "application/zip",
                    extra_headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'},
                )
                return

            self._send_error_json(f"Unknown endpoint: {path}", HTTPStatus.NOT_FOUND)
        except FigmaImportError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except _PayloadTooLargeError as exc:
            self.close_connection = True
            self._send_error_json(str(exc), HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        except (ValueError, TypeError) as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    studio_dir: Path | None = None,
    workspace_dir: Path | None = None,
    auth_token: str | None = None,
    airflow_enabled: bool | None = None,
) -> BlueprintStudioServer:
    """Instantiate a configured ``BlueprintStudioServer`` without blocking."""
    return BlueprintStudioServer(
        (host, port),
        studio_dir=studio_dir,
        workspace_dir=workspace_dir,
        auth_token=auth_token,
        airflow_enabled=airflow_enabled,
    )


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    open_browser: bool = False,
    studio_dir: Path | None = None,
    workspace_dir: Path | None = None,
    airflow_enabled: bool | None = None,
) -> None:
    """Start the HTTP server and block until interrupted."""
    srv = create_server(
        host=host,
        port=port,
        studio_dir=studio_dir,
        workspace_dir=workspace_dir,
        airflow_enabled=airflow_enabled,
    )
    actual_port = srv.server_address[1]
    url = f"http://{host}:{actual_port}/?token={srv.auth_token}"
    token_path = srv.workspace_dir / ".studio-token"
    try:
        token_path.write_text(srv.auth_token + "\n", encoding="utf-8")
        token_path.chmod(0o600)
    except OSError:
        token_path = None
    print(f"Blueprint Studio Engine v{__version__} listening on {url}")
    print(f"  Studio UI : {srv.studio_dir}")
    print(f"  Workspace : {srv.workspace_dir}")
    print(f"  Airflow   : {'enabled' if srv.airflow_enabled else 'disabled (optional)'}")
    if token_path is not None:
        print(f"  Auth token: {token_path}")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Blueprint Studio server.")
    finally:
        srv.server_close()

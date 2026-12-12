"""Document renderers for Blueprint Studio (PDF, PPTX, DOCX, XLSX, HTML, Markdown)."""

from __future__ import annotations

import base64
import io
import os
import re
from pathlib import Path
from typing import Any

_DATA_URL_RE = re.compile(r"^data:([^;,]+)?(;base64)?,(.*)$", re.DOTALL)


def load_image_bytes(src: str | None, base_dir: Path | None = None) -> tuple[bytes | None, str]:
    """Load raw image bytes and guessed mime/extension from a data URL or file path."""
    if not src or not isinstance(src, str):
        return None, ""
    s = src.strip()
    if not s:
        return None, ""
    m = _DATA_URL_RE.match(s)
    if m:
        mime = (m.group(1) or "image/png").lower()
        is_b64 = bool(m.group(2))
        payload = m.group(3)
        try:
            raw = base64.b64decode(payload) if is_b64 else payload.encode("utf-8")
            return raw, mime
        except Exception:
            return None, ""
    if base_dir is None or "\x00" in s:
        return None, ""
    base_str = os.path.abspath(str(base_dir))
    cand_str = os.path.abspath(s if os.path.isabs(s) else os.path.join(base_str, s))
    try:
        inside = os.path.commonpath([base_str, cand_str]) == base_str
    except ValueError:
        return None, ""
    if not inside:
        return None, ""
    p = Path(cand_str)
    if p.exists() and p.is_file():
        ext = p.suffix.lower().lstrip(".")
        mime = {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "gif": "image/gif",
            "webp": "image/webp",
            "bmp": "image/bmp",
            "svg": "image/svg+xml",
        }.get(ext, "application/octet-stream")
        return p.read_bytes(), mime
    return None, ""


def get_image_dimensions(img_bytes: bytes) -> tuple[int, int] | None:
    """Return ``(width, height)`` of PNG or JPEG image bytes without requiring PIL."""
    if not img_bytes or len(img_bytes) < 24:
        return None
    # PNG
    if img_bytes[:8] == b"\x89PNG\r\n\x1a\n" and img_bytes[12:16] == b"IHDR":
        w = int.from_bytes(img_bytes[16:20], "big")
        h = int.from_bytes(img_bytes[20:24], "big")
        return w, h
    # JPEG
    if img_bytes[:2] == b"\xff\xd8":
        i = 2
        n = len(img_bytes)
        while i < n - 1:
            if img_bytes[i] != 0xFF:
                i += 1
                continue
            while i < n and img_bytes[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = img_bytes[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = int.from_bytes(img_bytes[i : i + 2], "big")
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    h = int.from_bytes(img_bytes[i + 3 : i + 5], "big")
                    w = int.from_bytes(img_bytes[i + 5 : i + 7], "big")
                    return w, h
                break
            i += max(2, seg_len)
    # Pillow fallback for GIF/WebP/BMP
    try:
        from PIL import Image

        with Image.open(io.BytesIO(img_bytes)) as im:
            return int(im.width), int(im.height)
    except Exception:
        return None


def logo_rect(
    frame_w: float,
    frame_h: float,
    logo: dict[str, Any] | None,
    margin: float = 28.0,
    max_w: float = 120.0,
    max_h: float = 40.0,
) -> tuple[float, float, float, float] | None:
    """Compute ``(x, y, w, h)`` in frame-local px for ``theme.logo``."""
    if not isinstance(logo, dict) or not logo.get("src"):
        return None
    w = float(logo.get("w") or max_w)
    h = float(logo.get("h") or max_h)
    placement = str(logo.get("placement") or "top-right").lower()
    if placement == "top-left":
        return (margin, margin, w, h)
    if placement == "bottom-left":
        return (margin, max(margin, frame_h - margin - h), w, h)
    if placement == "bottom-right":
        return (max(margin, frame_w - margin - w), max(margin, frame_h - margin - h), w, h)
    return (max(margin, frame_w - margin - w), margin, w, h)


def render_format(
    fmt: str,
    blueprint: dict[str, Any],
    out_dir: str | Path,
    *,
    datasets: dict[str, Any] | None = None,
    base_dir: Path | None = None,
    log: list[str] | None = None,
) -> Path:
    """Dispatch rendering for a single output format and return written file path."""
    from .docx import render_docx
    from .html import render_html
    from .markdown import render_markdown
    from .pdf import render_pdf
    from .pptx import render_pptx
    from .xlsx import render_xlsx

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    slug = (blueprint.get("meta") or {}).get("slug") or "blueprint"
    fmt = fmt.lower()
    run_log = log if log is not None else []

    # Honor supported deterministic AI/Developer Intent notes (font updates and
    # chart replacement) on a copy so the saved source blueprint is unchanged.
    from ..intents import apply_build_intents

    blueprint = apply_build_intents(blueprint, log=run_log)

    if fmt == "pdf":
        target = out_path / f"{slug}.pdf"
        render_pdf(blueprint, target, base_dir=base_dir, log=run_log)
        return target
    if fmt == "pptx":
        target = out_path / f"{slug}.pptx"
        render_pptx(blueprint, target, base_dir=base_dir, log=run_log)
        return target
    if fmt == "docx":
        target = out_path / f"{slug}.docx"
        render_docx(blueprint, target, base_dir=base_dir, log=run_log)
        return target
    if fmt == "xlsx":
        target = out_path / f"{slug}.xlsx"
        render_xlsx(blueprint, target, datasets=datasets, log=run_log)
        return target
    if fmt == "html":
        target = out_path / f"{slug}.html"
        render_html(blueprint, target, base_dir=base_dir, log=run_log)
        return target
    if fmt == "markdown":
        target = out_path / "BLUEPRINT.md"
        md = render_markdown(blueprint)
        target.write_text(md, encoding="utf-8")
        run_log.append(f"[markdown] wrote {target.name}")
        return target
    raise ValueError(f"Unsupported output format: {fmt!r}")

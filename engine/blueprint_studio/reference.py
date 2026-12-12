"""LibreOffice-backed source references and import fidelity reports.

The editable importer remains the source of design-mode nodes. This module
renders the original document to page images, attaches those images as a
non-exported reference layer, and compares the imported Blueprint's PDF render
against the source. It is intentionally best-effort: a reference failure never
blocks the editable import.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from .model import iter_all_frames, iter_exportable_frames, slugify

OFFICE_EXTENSIONS = {
    ".pptx",
    ".potx",
    ".docx",
    ".dotx",
    ".xlsx",
    ".xltx",
    ".xls",
    ".ppt",
    ".doc",
    ".odt",
    ".ods",
    ".odp",
}
REFERENCE_EXTENSIONS = OFFICE_EXTENSIONS | {".pdf"}
MAX_REFERENCE_PAGES = 40
MAX_REFERENCE_PIXELS = 8_000_000
MAX_COMPARE_PIXELS = 4_000_000


@lru_cache(maxsize=1)
def libreoffice_path() -> str | None:
    """Return a usable LibreOffice executable, including common install paths."""
    candidates: list[str] = []
    env_path = os.environ.get("LIBREOFFICE_PATH", "").strip()
    if env_path:
        candidates.append(env_path)
    for name in ("libreoffice", "soffice"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    candidates.extend(
        [
            "/snap/bin/libreoffice",
            "/usr/bin/libreoffice",
            "/usr/bin/soffice",
            "/Applications/LibreOffice.app/Contents/MacOS/soffice",
            r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        ]
    )
    for candidate in candidates:
        try:
            path = Path(candidate).expanduser()
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return None


@lru_cache(maxsize=4)
def libreoffice_version(office: str) -> str:
    """Return a short LibreOffice version string for reference metadata."""
    try:
        result = subprocess.run(
            [office, "--version"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        line = (result.stdout or result.stderr).strip().splitlines()
        return line[0][:120] if line else "LibreOffice"
    except Exception:
        return "LibreOffice"


def _public_source(imports_dir: Path, asset_dir: Path, filename: str) -> tuple[str, str]:
    """Return (workspace-relative path, authenticated URL path) for an asset."""
    rel = asset_dir.relative_to(imports_dir).as_posix()
    return f"imports/{rel}/{filename}", f"/import-files/{rel}/{filename}"


def _reference_asset_dir(imports_dir: Path, slug: str, source_hash: str) -> Path:
    """Return a safe, stable asset directory for a source hash."""
    digest = hashlib.sha256(str(source_hash).encode("utf-8")).hexdigest()[:16]
    return imports_dir / "_references" / slug / f"ref-{digest}"


def _convert_to_pdf(filename: str, data: bytes, work_dir: Path) -> tuple[Path | None, str, str | None]:
    """Convert an Office document to PDF. Returns (pdf_path, engine, warning)."""
    office = libreoffice_path()
    if office is None:
        return None, "none", "LibreOffice was not found; source reference rendering was skipped."

    staged = work_dir / f"source{Path(filename).suffix.lower()}"
    staged.write_bytes(data)
    profile = work_dir / "lo-profile"
    profile.mkdir()
    try:
        result = subprocess.run(
            [
                office,
                f"-env:UserInstallation={profile.as_uri()}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(work_dir),
                str(staged),
            ],
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
    except Exception as exc:
        return None, "none", f"LibreOffice reference rendering failed: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, "none", f"LibreOffice reference rendering failed: {detail[:500]}"
    pdfs = sorted(work_dir.glob("*.pdf"))
    if not pdfs:
        detail = (result.stderr or result.stdout).strip()
        suffix = f": {detail[:500]}" if detail else ""
        return None, "none", f"LibreOffice produced no PDF for the source reference{suffix}"
    return pdfs[0], libreoffice_version(office), None


def _rasterize_pdf(
    pdf_path: Path,
    out_dir: Path,
    stem: str,
    *,
    max_pages: int = MAX_REFERENCE_PAGES,
    warn_on_cap: bool = True,
) -> tuple[list[dict[str, Any]], str | None]:
    """Rasterize PDF pages to PNGs. Returns (page records, warning)."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return [], "pypdfium2 is not installed; source reference rendering was skipped."

    out_dir.mkdir(parents=True, exist_ok=True)
    pages: list[dict[str, Any]] = []
    document = pdfium.PdfDocument(str(pdf_path))
    try:
        total = len(document)
        for index in range(min(total, max_pages)):
            page = document[index]
            width_pt, height_pt = page.get_size()
            longest = max(float(width_pt), float(height_pt), 1.0)
            scale = max(0.75, min(2.0, 1600.0 / longest))
            image = page.render(scale=scale).to_pil().convert("RGB")
            target = out_dir / f"{stem}-{index + 1:03d}.png"
            image.save(target, format="PNG", optimize=True)
            pages.append(
                {
                    "index": index + 1,
                    "path": str(target),
                    "width": int(image.width),
                    "height": int(image.height),
                }
            )
    finally:
        document.close()
    warning = None
    if warn_on_cap and total > max_pages:
        warning = f"Reference rendering was capped at {max_pages} of {total} pages."
    return pages, warning


def _compare_images(source_path: Path, rendered_path: Path, diff_path: Path) -> dict[str, Any]:
    """Compare two page images and write a red-highlight difference image."""
    import numpy as np
    from PIL import Image

    def _flatten(image: Image.Image) -> Image.Image:
        if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
            rgba = image.convert("RGBA")
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            background.alpha_composite(rgba)
            return background.convert("RGB")
        return image.convert("RGB")

    with Image.open(source_path) as source_image:
        source = _flatten(source_image)
    with Image.open(rendered_path) as rendered_image:
        rendered = _flatten(rendered_image)
    if source.width * source.height > MAX_COMPARE_PIXELS:
        scale = (MAX_COMPARE_PIXELS / float(source.width * source.height)) ** 0.5
        source = source.resize(
            (max(1, int(source.width * scale)), max(1, int(source.height * scale))),
            Image.Resampling.LANCZOS,
        )
    if rendered.size != source.size:
        rendered = rendered.resize(source.size, Image.Resampling.LANCZOS)

    source_px = np.asarray(source, dtype=np.int16)
    rendered_px = np.asarray(rendered, dtype=np.int16)
    delta = np.abs(source_px - rendered_px)
    mean_delta = float(delta.mean())
    changed_mask = delta.max(axis=2) > 30
    changed_pct = float(changed_mask.mean() * 100.0)
    score = round(max(0.0, min(100.0, 100.0 - mean_delta / 2.55)), 1)

    gray = np.asarray(source.convert("L").convert("RGB"), dtype=np.float32) * 0.38
    gray[changed_mask] = (229.0, 80.0, 57.0)
    Image.fromarray(gray.astype("uint8")).save(diff_path, format="PNG", optimize=True)
    return {
        "score": score,
        "meanDelta": round(mean_delta, 2),
        "changedPct": round(changed_pct, 2),
        "width": int(source.width),
        "height": int(source.height),
    }


def _attach_fidelity(
    blueprint: dict[str, Any],
    frames: list[dict[str, Any]],
    source_pages: list[dict[str, Any]],
    imports_dir: Path,
    asset_dir: Path,
    workspace_dir: Path,
    warnings: list[str],
) -> dict[str, Any]:
    """Render the imported Blueprint and compare it with source page images."""
    from .render.pdf import render_pdf

    compared = 0
    scores: list[float] = []
    export_frames = [frame for _, frame in iter_exportable_frames(blueprint, "pdf")]
    export_index = {id(frame): index for index, frame in enumerate(export_frames)}
    source_by_object = {
        int(page["frame_obj_id"]): page
        for page in source_pages
        if isinstance(page.get("frame_obj_id"), int)
    }
    needed_pages = [
        export_index[id(frame)] + 1
        for frame in frames
        if id(frame) in source_by_object and id(frame) in export_index
    ]
    with tempfile.TemporaryDirectory(prefix="bp-fidelity-") as tmp:
        tmp_dir = Path(tmp)
        try:
            render_pdf(blueprint, tmp_dir / "blueprint.pdf", base_dir=workspace_dir)
        except Exception as exc:
            warnings.append(f"Fidelity comparison could not render the imported Blueprint: {exc}")
            return {"comparedFrames": 0, "scores": []}
        rendered_pages, warning = _rasterize_pdf(
            tmp_dir / "blueprint.pdf",
            tmp_dir,
            "blueprint",
            max_pages=max(needed_pages or [1]),
            warn_on_cap=False,
        )
        if warning:
            warnings.append(warning)
        for frame_index, frame in enumerate(frames):
            reference = frame.get("reference")
            if not isinstance(reference, dict):
                continue
            rendered_index = export_index.get(id(frame))
            if rendered_index is None or rendered_index >= len(rendered_pages):
                continue
            source_page = source_by_object.get(id(frame))
            if source_page is None:
                continue
            rendered_page = rendered_pages[rendered_index]
            source_index = int(source_page.get("index") or (frame_index + 1))
            diff_name = f"diff-{source_index:03d}.png"
            diff_path = asset_dir / diff_name
            try:
                metrics = _compare_images(Path(source_page["path"]), Path(rendered_page["path"]), diff_path)
            except Exception as exc:
                warnings.append(f"Fidelity comparison failed for {frame.get('name', 'frame')}: {exc}")
                continue
            _, diff_src = _public_source(imports_dir, asset_dir, diff_name)
            reference["diffSrc"] = diff_src
            reference["fidelity"] = metrics
            scores.append(float(metrics["score"]))
            compared += 1
    return {"comparedFrames": compared, "scores": scores}


def add_source_references(
    blueprint: dict[str, Any],
    filename: str,
    data: bytes,
    *,
    imports_dir: Path,
    workspace_dir: Path,
    max_pages: int = MAX_REFERENCE_PAGES,
) -> dict[str, Any]:
    """Attach non-exported source reference images and a fidelity report.

    The function mutates ``blueprint`` in place and always returns a summary.
    Failures are reported as warnings rather than raised.
    """
    ext = Path(filename).suffix.lower()
    warnings: list[str] = []
    source_hash = hashlib.sha256(data).hexdigest()
    slug = slugify(str((blueprint.get("meta") or {}).get("slug") or Path(filename).stem), default="import")
    asset_dir = _reference_asset_dir(imports_dir, slug, source_hash)
    summary: dict[str, Any] = {
        "source": filename,
        "sourceSha256": source_hash,
        "engine": "none",
        "referencePages": 0,
        "comparedFrames": 0,
        "averageScore": None,
        "minScore": None,
        "warnings": warnings,
    }

    if ext not in REFERENCE_EXTENSIONS:
        warnings.append(f"Source references are not supported for {ext or 'this file type'}.")
        blueprint["importFidelity"] = summary
        return summary

    # Snap-confined LibreOffice cannot read hidden directories and uses a
    # private /tmp. Stage all conversion work in a non-hidden home temp dir.
    with tempfile.TemporaryDirectory(prefix="bp-lo-reference-", dir=Path.home()) as tmp:
        tmp_dir = Path(tmp)
        pdf_path: Path | None = None
        engine = "none"
        if ext == ".pdf":
            pdf_path = tmp_dir / "source.pdf"
            pdf_path.write_bytes(data)
            engine = "pypdfium2"
        else:
            pdf_path, engine, warning = _convert_to_pdf(filename, data, tmp_dir)
            if warning:
                warnings.append(warning)
        if pdf_path is None:
            blueprint["importFidelity"] = summary
            return summary
        summary["engine"] = engine
        asset_dir.mkdir(parents=True, exist_ok=True)
        try:
            source_pages, warning = _rasterize_pdf(pdf_path, asset_dir, "source", max_pages=max_pages)
        except Exception as exc:
            warnings.append(f"Source reference rendering failed: {exc}")
            blueprint["importFidelity"] = summary
            return summary
        if warning:
            warnings.append(warning)
        if not source_pages:
            warnings.append("Source reference rendering produced no page images.")
            blueprint["importFidelity"] = summary
            return summary

        frames = [frame for _, frame in iter_all_frames(blueprint)]
        for index, frame in enumerate(frames):
            if index >= len(source_pages):
                break
            page = source_pages[index]
            page_name = Path(page["path"]).name
            page_path, page_src = _public_source(imports_dir, asset_dir, page_name)
            page["frame_id"] = frame["id"]
            page["frame_obj_id"] = id(frame)
            frame["reference"] = {
                "kind": "source-render",
                "src": page_src,
                "path": page_path,
                "page": index + 1,
                "width": page["width"],
                "height": page["height"],
                "engine": engine,
                "sourceSha256": source_hash,
            }
        if len(source_pages) < len(frames):
            warnings.append(
                f"Only {len(source_pages)} source page image(s) were available for {len(frames)} frame(s)."
            )
        elif len(source_pages) > len(frames):
            warnings.append(
                f"Source rendered {len(source_pages)} page(s) for {len(frames)} Blueprint frame(s); "
                f"{len(source_pages) - len(frames)} trailing source page(s) were not paired to a frame."
            )

        summary["referencePages"] = len(source_pages)
        fidelity = _attach_fidelity(
            blueprint,
            frames,
            source_pages,
            imports_dir,
            asset_dir,
            workspace_dir,
            warnings,
        )
        scores = [float(score) for score in fidelity.get("scores") or []]
        summary["comparedFrames"] = int(fidelity.get("comparedFrames") or 0)
        summary["averageScore"] = round(sum(scores) / len(scores), 1) if scores else None
        summary["minScore"] = round(min(scores), 1) if scores else None

    blueprint["importFidelity"] = summary
    return summary


def attach_frame_references(
    blueprint: dict[str, Any],
    frame_pngs: dict[str, bytes],
    *,
    source_name: str,
    source_hash: str,
    engine: str,
    imports_dir: Path,
    workspace_dir: Path,
) -> dict[str, Any]:
    """Attach pre-rendered source images keyed by Blueprint frame id.

    Used by importers that can render their own source (for example Figma's
    image API) rather than going through LibreOffice. The same fidelity
    comparison and diff assets are produced as for Office/PDF imports.
    """
    warnings: list[str] = []
    if not source_hash:
        source_hash = hashlib.sha256(b"".join(frame_pngs.values())).hexdigest()
    slug = slugify(str((blueprint.get("meta") or {}).get("slug") or source_name), default="import")
    asset_dir = _reference_asset_dir(imports_dir, slug, source_hash)
    asset_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {
        "source": source_name,
        "sourceSha256": source_hash,
        "engine": engine,
        "referencePages": 0,
        "comparedFrames": 0,
        "averageScore": None,
        "minScore": None,
        "warnings": warnings,
    }

    frames = [frame for _, frame in iter_all_frames(blueprint)]
    source_pages: list[dict[str, Any]] = []
    for frame in frames:
        blob = frame_pngs.get(str(frame.get("id")))
        if not blob:
            continue
        if not blob.startswith(b"\x89PNG\r\n\x1a\n"):
            warnings.append(f"Reference for {frame.get('name', 'frame')} was not a PNG and was skipped.")
            continue
        try:
            from PIL import Image

            with Image.open(io.BytesIO(blob)) as image:
                width, height = int(image.width), int(image.height)
                if width * height > MAX_REFERENCE_PIXELS:
                    scale = (MAX_REFERENCE_PIXELS / float(width * height)) ** 0.5
                    resized = image.convert("RGBA").resize(
                        (max(1, int(width * scale)), max(1, int(height * scale))),
                        Image.Resampling.LANCZOS,
                    )
                    buffer = io.BytesIO()
                    resized.save(buffer, format="PNG", optimize=True)
                    blob = buffer.getvalue()
                    width, height = resized.size
        except Exception as exc:
            warnings.append(f"Reference for {frame.get('name', 'frame')} could not be read: {exc}")
            continue
        page_number = len(source_pages) + 1
        page_name = f"source-{page_number:03d}.png"
        target = asset_dir / page_name
        target.write_bytes(blob)
        page_path, page_src = _public_source(imports_dir, asset_dir, page_name)
        frame["reference"] = {
            "kind": "source-render",
            "src": page_src,
            "path": page_path,
            "page": page_number,
            "width": width,
            "height": height,
            "engine": engine,
            "sourceSha256": source_hash,
        }
        source_pages.append(
            {
                "index": page_number,
                "frame_obj_id": id(frame),
                "path": str(target),
                "width": width,
                "height": height,
            }
        )

    if not source_pages:
        warnings.append("No top-level frame reference images were rendered.")
        blueprint["importFidelity"] = summary
        return summary

    summary["referencePages"] = len(source_pages)
    fidelity = _attach_fidelity(
        blueprint,
        frames,
        source_pages,
        imports_dir,
        asset_dir,
        workspace_dir,
        warnings,
    )
    scores = [float(score) for score in fidelity.get("scores") or []]
    summary["comparedFrames"] = int(fidelity.get("comparedFrames") or 0)
    summary["averageScore"] = round(sum(scores) / len(scores), 1) if scores else None
    summary["minScore"] = round(min(scores), 1) if scores else None
    blueprint["importFidelity"] = summary
    return summary


def reference_report_lines(summary: dict[str, Any]) -> list[str]:
    """Return concise import-report lines for a reference-rendering summary."""
    lines: list[str] = []
    pages = int(summary.get("referencePages") or 0)
    if pages:
        engine = str(summary.get("engine") or "local renderer")
        lines.append(f"Source reference: {pages} page image(s) rendered with {engine}.")
    compared = int(summary.get("comparedFrames") or 0)
    average = summary.get("averageScore")
    if compared and average is not None:
        minimum = summary.get("minScore")
        lines.append(
            f"Import fidelity: average {average:.1f}/100 across {compared} frame(s); "
            f"lowest {float(minimum):.1f}/100."
        )
    for warning in summary.get("warnings") or []:
        lines.append(f"Reference: {warning}")
    return lines
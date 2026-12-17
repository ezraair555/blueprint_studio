"""Local review status and version history for Blueprint Studio.

Snapshots live under ``workspace/versions/<slug>/`` with an ``index.json``.
No Git server or external service is required; restores return a normalized
blueprint that the caller can save or render.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .model import normalize_blueprint, slugify
from .workspace_lock import workspace_lock, write_json_atomic

REVIEW_STATUSES = ("draft", "in_review", "approved")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_json(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _versions_dir(workspace_dir: str | Path, slug: str) -> Path:
    root = Path(workspace_dir).expanduser().resolve()
    safe_slug = slugify(slug)
    target = (root / "versions" / safe_slug).resolve()
    if root not in target.parents and target != root:
        raise ValueError("Invalid version path.")
    return target


def _load_index(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def snapshot_blueprint(
    blueprint: dict[str, Any],
    workspace_dir: str | Path,
    *,
    message: str = "",
    author: str = "",
) -> dict[str, Any]:
    """Save a versioned blueprint snapshot and append it to the index."""
    bp = normalize_blueprint(blueprint)
    slug = slugify(bp["meta"]["slug"])
    directory = _versions_dir(workspace_dir, slug)
    directory.mkdir(parents=True, exist_ok=True)
    digest = _sha256_json(bp)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    version_id = f"{stamp}_{digest[:10]}"
    filename = f"{version_id}.json"
    target = directory / filename
    target.write_text(json.dumps(bp, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    review = bp["meta"].get("review") if isinstance(bp["meta"].get("review"), dict) else {}
    record = {
        "id": version_id,
        "slug": slug,
        "file": filename,
        "createdAt": _utc_now(),
        "message": str(message or ""),
        "author": str(author or bp["meta"].get("author") or ""),
        "status": str(review.get("status") or "draft"),
        "sha256": digest,
        "name": bp["meta"].get("name"),
        "version": bp["meta"].get("version"),
    }
    index_path = directory / "index.json"
    # Read-modify-write under a lock: two concurrent saves would otherwise
    # both load the same index and the slower write would drop the other record.
    with workspace_lock(index_path):
        index = _load_index(index_path)
        index.append(record)
        write_json_atomic(index_path, index)
    return record


def list_versions(workspace_dir: str | Path, slug: str) -> list[dict[str, Any]]:
    """Return version records newest first."""
    directory = _versions_dir(workspace_dir, slug)
    return list(reversed(_load_index(directory / "index.json")))


def restore_version(workspace_dir: str | Path, slug: str, version_id: str) -> dict[str, Any]:
    """Load a version by id, rejecting unknown ids and path escapes."""
    directory = _versions_dir(workspace_dir, slug)
    record = next((r for r in _load_index(directory / "index.json") if r.get("id") == version_id), None)
    if record is None:
        raise FileNotFoundError(f"Version {version_id!r} not found for {slug!r}.")
    filename = Path(str(record.get("file") or "")).name
    target = (directory / filename).resolve()
    if target.parent != directory.resolve() or not target.is_file():
        raise FileNotFoundError(f"Version file for {version_id!r} is missing.")
    return normalize_blueprint(json.loads(target.read_text(encoding="utf-8")))


def set_review_status(
    blueprint: dict[str, Any],
    status: str,
    *,
    reviewer: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Return a copy of ``blueprint`` with review status and history updated."""
    status = str(status or "").strip().lower()
    if status not in REVIEW_STATUSES:
        raise ValueError(f"Invalid review status {status!r}; expected one of {', '.join(REVIEW_STATUSES)}.")
    updated = copy.deepcopy(blueprint)
    meta = updated.setdefault("meta", {})
    review = meta.get("review") if isinstance(meta.get("review"), dict) else {}
    history = list(review.get("history") or [])
    entry = {
        "status": status,
        "reviewer": str(reviewer or ""),
        "note": str(note or ""),
        "at": _utc_now(),
    }
    history.append(entry)
    review.update(
        {
            "status": status,
            "reviewer": entry["reviewer"],
            "note": entry["note"],
            "updatedAt": entry["at"],
            "history": history,
        }
    )
    meta["review"] = review
    return updated

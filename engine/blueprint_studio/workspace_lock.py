"""Serialization for workspace JSON state that is read-modify-written.

``review.save_version`` appends to ``versions/<slug>/index.json`` and
``library.save_template`` scans for a free filename before writing. Both do
read → mutate → write with no lock, and the HTTP server is a
``ThreadingHTTPServer``, so two concurrent requests interleave and one record is
silently lost.

The lock is process-wide and reentrant, which covers the real deployment (one
studio process per workspace). It does not coordinate two separate processes on
the same workspace; that would need a file lock plus a retry loop.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Iterator

#: One lock per resolved workspace path, created on first use.
_LOCKS: dict[str, threading.RLock] = {}
_REGISTRY_GUARD = threading.Lock()


def _lock_for(path: str | Path) -> threading.RLock:
    key = str(Path(path).expanduser().resolve())
    with _REGISTRY_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def workspace_lock(path: str | Path) -> Iterator[None]:
    """Hold the lock guarding state under ``path`` (a workspace or one file).

    Pass the narrowest path that identifies the data being mutated — a single
    ``index.json`` rather than the whole workspace — so unrelated writes still
    run concurrently.
    """
    lock = _lock_for(path)
    with lock:
        yield


def write_json_atomic(path: str | Path, payload: Any) -> None:
    """Write ``payload`` as JSON without leaving a half-written file behind.

    A reader that opens ``index.json`` mid-write would otherwise see truncated
    JSON, and ``_load_index`` returns an empty list on a decode error — which
    turns a crash into silent data loss on the next append.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    body = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    try:
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass

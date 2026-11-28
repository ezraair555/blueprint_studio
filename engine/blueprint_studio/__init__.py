"""Blueprint Studio engine.

Turns a ``*.blueprint.json`` design document (see ``docs/SCHEMA.md``) into
production deliverables (PDF, PPTX, DOCX, XLSX, HTML, Markdown), generates a
standalone DuckDB/pandas ELT ``pipeline.py``, extracts corporate themes from
sample files and serves the Studio UI over a small HTTP API.
"""

from __future__ import annotations

__version__ = "2.0.0"
SCHEMA_ID = "blueprint-studio/2"

__all__ = ["__version__", "SCHEMA_ID", "agent"]


def __getattr__(name: str):
    """Lazily expose the agent interface without importing renderers at startup."""
    if name == "agent":
        from importlib import import_module

        return import_module(".agent", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

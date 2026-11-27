"""Corporate theme extraction and ``THEME.md`` rendering/parsing."""

from __future__ import annotations

from .extract import extract_theme, extract_theme_from_paths
from .markdown import parse_theme_markdown, render_theme_markdown

__all__ = [
    "extract_theme",
    "extract_theme_from_paths",
    "parse_theme_markdown",
    "render_theme_markdown",
]

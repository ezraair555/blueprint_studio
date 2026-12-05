"""CLI entry point for the Blueprint Studio workflow engine."""

from __future__ import annotations

from .workflow import build_parser, main

__all__ = ["build_parser", "main"]

if __name__ == "__main__":
    raise SystemExit(main())

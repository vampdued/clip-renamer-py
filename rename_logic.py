"""rename_logic.py — Backward-compatibility facade for rename_engine.

Re-exports core renaming functions so existing tests and scripts
continue to function without changes to import paths.
"""
from __future__ import annotations

from rename_engine import (
    VideoFile,
    match_heroines,
    format_filename,
    sanitize_token,
    WINDOWS_RESERVED_NAMES,
    MAX_PATH_LEN,
)

__all__ = [
    "VideoFile",
    "match_heroines",
    "format_filename",
    "sanitize_token",
    "WINDOWS_RESERVED_NAMES",
    "MAX_PATH_LEN",
]

"""file_utils.py — Backward-compatibility facade for file operations.

Re-exports NFO generation and history persistence helpers from rename_engine.
"""
from __future__ import annotations

from rename_engine import (
    save_nfo,
    load_history,
    save_history,
    load_heroine_codes,
)

__all__ = [
    "save_nfo",
    "load_history",
    "save_history",
    "load_heroine_codes",
]

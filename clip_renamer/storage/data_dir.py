"""Data Directory resolver and Portable Mode switch (0 Qt)."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

ENV_DATA_DIR = "CLIP_RENAMER_DATA_DIR"
PORTABLE_MARKER = "portable.txt"
APP_DIR_NAME = "ClipRenamer"


def default_data_root() -> Path:
    """Return the per-user default Data Directory (Windows %APPDATA% or XDG/Library)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "clip-renamer"


def _portable_dir_beside_executable() -> Path | None:
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
    marker = exe_dir / PORTABLE_MARKER
    if marker.is_file():
        return exe_dir / "data"
    return None


@dataclass(frozen=True, slots=True)
class DataDirectory:
    """Single owner of every durable file path in the application."""

    root: Path
    is_portable: bool = False

    def ensure_exists(self) -> DataDirectory:
        self.root.mkdir(parents=True, exist_ok=True)
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        self.tmdb_photos_dir.mkdir(parents=True, exist_ok=True)
        return self

    @property
    def db_path(self) -> Path:
        return self.root / "clip_renamer.db"

    @property
    def settings_path(self) -> Path:
        return self.root / "settings.json"

    @property
    def lock_path(self) -> Path:
        return self.root / "gui.lock"

    @property
    def log_path(self) -> Path:
        return self.root / "app.log"

    @property
    def thumbnails_dir(self) -> Path:
        return self.root / "thumbnails"

    @property
    def tmdb_photos_dir(self) -> Path:
        return self.root / "tmdb_photos"

    @property
    def updates_dir(self) -> Path:
        return self.root / "updates"


def resolve_data_directory(cli_data_dir: str | Path | None = None) -> DataDirectory:
    """Resolve Data Directory: --data-dir > CLIP_RENAMER_DATA_DIR > portable.txt > per-user default."""
    if cli_data_dir:
        return DataDirectory(Path(cli_data_dir).expanduser().resolve(), is_portable=False)
    env_dir = os.environ.get(ENV_DATA_DIR, "").strip()
    if env_dir:
        return DataDirectory(Path(env_dir).expanduser().resolve(), is_portable=False)
    portable = _portable_dir_beside_executable()
    if portable is not None:
        return DataDirectory(portable.resolve(), is_portable=True)
    return DataDirectory(default_data_root().resolve(), is_portable=False)

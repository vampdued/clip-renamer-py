"""Typed AppConfig persistence with shared atomic JSON writes (no V.FaP keys)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, cast

from clip_renamer.domain.template import CANONICAL_PATTERN

logger = logging.getLogger(__name__)


def atomic_write_json(path: Path, payload: dict[str, Any], *, fsync: bool = True, indent: int | None = 2) -> None:
    """Write JSON atomically using a unique temp file in the same directory + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=indent, ensure_ascii=False)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


@dataclass
class AppConfig:
    """Global user preferences stored in settings.json (ADR-0001)."""

    theme: str = "light"
    sidebar_visible: bool = True
    window_geometry: list[int] = field(default_factory=lambda: [100, 100, 1400, 860])
    window_maximized: bool = True
    splitter_sizes: list[int] = field(default_factory=lambda: [980, 380])
    visible_columns: list[str] = field(
        default_factory=lambda: [
            "original",
            "movie",
            "year",
            "resolution",
            "format",
            "platform",
            "standard",
            "cast",
            "scene",
            "preview",
        ]
    )
    active_template_preset: str = "Standard (Default)"
    active_template_pattern: str = CANONICAL_PATTERN
    custom_templates: dict[str, str] = field(default_factory=dict)
    default_collision_strategy: str = "ask"
    default_generate_nfo: bool = False
    default_include_media_format: bool = True
    tmdb_proxy_url: str = ""
    last_open_dir: str = ""
    auto_update_check: bool = True
    last_update_check_at: str = ""
    skipped_update_version: str = ""
    extra: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        extra = raw.pop("extra", {})
        merged = dict(extra)
        merged.update(raw)
        return merged

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        known = {f.name for f in cls.__dataclass_fields__.values()} - {"extra"}
        # Map legacy sidebar_expanded -> sidebar_visible once
        normalized = dict(data)
        if "sidebar_visible" not in normalized and "sidebar_expanded" in normalized:
            normalized["sidebar_visible"] = bool(normalized.pop("sidebar_expanded"))
        # Strip retired V.FaP key
        normalized.pop("library_catalogue_path", None)
        kwargs = {k: v for k, v in normalized.items() if k in known}
        extra = {k: v for k, v in normalized.items() if k not in known}
        return cls(**kwargs, extra=extra)


class SettingsStore:
    """Atomic JSON store for AppConfig with backup recovery."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> AppConfig:
        if not self.path.exists():
            return AppConfig()
        try:
            data: Any = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return AppConfig.from_dict(cast(dict[str, Any], data))
        except Exception as exc:
            logger.warning("Failed to load settings from %s: %s", self.path, exc)
            bak = self.path.with_suffix(".json.bak")
            if bak.exists():
                try:
                    data = json.loads(bak.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        return AppConfig.from_dict(cast(dict[str, Any], data))
                except Exception:
                    pass
        return AppConfig()

    def save(self, config: AppConfig) -> None:
        if self.path.exists():
            try:
                bak = self.path.with_suffix(".json.bak")
                bak.write_bytes(self.path.read_bytes())
            except OSError:
                pass
        atomic_write_json(self.path, config.to_dict(), fsync=True, indent=2)

"""settings_store.py — Deep configuration and layout store for Clip Renamer.

Provides:
- Typed AppConfig dataclass with defaults and validation.
- Thread-safe SettingsStore managing atomic file writes (.tmp -> os.replace).
- Unknown-key preservation ensuring distinct subsystems (UI, TMDB, plugins)
  never clobber each other's persisted settings.
- Automatic recovery from corrupted JSON files with .bak backup.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_COLLISION_STRATEGY = "ask"
VALID_COLLISION_STRATEGIES = {"ask", "skip", "suffix", "overwrite"}


@dataclass
class AppConfig:
    """Strongly-typed application configuration and UI layout state."""

    theme: str = "light"
    last_dir: str = field(default_factory=lambda: os.path.expanduser("~"))
    collision_strategy: str = DEFAULT_COLLISION_STRATEGY
    generate_nfo: bool = True
    tmdb_proxy_url: Optional[str] = None
    #: Path to V.FaP's catalogue.sqlite for library publishing (#23). None or
    #: blank means the library is not configured and publishing is a no-op.
    library_catalogue_path: Optional[str] = None
    win_geometry: Optional[str] = None
    win_state: Optional[str] = None
    horizontal_splitter_state: Optional[str] = None
    sidebar_visible: bool = True
    column_widths: Optional[List[int]] = None
    visible_columns: Optional[List[str]] = None
    active_template_preset: str = "Canonical (Default)"
    custom_naming_presets: Dict[str, str] = field(default_factory=dict)
    recent_projects: List[str] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict, merging extra unmodeled keys at top-level."""
        data = {
            "theme": self.theme,
            "last_dir": self.last_dir,
            "collision_strategy": self.collision_strategy,
            "generate_nfo": self.generate_nfo,
            "tmdb_proxy_url": self.tmdb_proxy_url,
            "library_catalogue_path": self.library_catalogue_path,
            "win_geometry": self.win_geometry,
            "win_state": self.win_state,
            "horizontal_splitter_state": self.horizontal_splitter_state,
            "sidebar_visible": self.sidebar_visible,
            "column_widths": self.column_widths,
            "visible_columns": self.visible_columns,
            "active_template_preset": self.active_template_preset,
            "custom_naming_presets": self.custom_naming_presets,
            "recent_projects": list(self.recent_projects),
        }
        # Merge unmodeled keys without overwriting explicit fields
        for k, v in self.extra.items():
            if k not in data:
                data[k] = v
        # Drop None values for compact representation if desired, but keep explicit fields
        return {k: v for k, v in data.items() if v is not None}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AppConfig:
        """Construct AppConfig from dict, capturing any unrecognized keys into extra."""
        known_keys = {
            "theme",
            "last_dir",
            "collision_strategy",
            "generate_nfo",
            "tmdb_proxy_url",
            "library_catalogue_path",
            "win_geometry",
            "win_state",
            "horizontal_splitter_state",
            "sidebar_visible",
            "column_widths",
            "visible_columns",
            "active_template_preset",
            "custom_naming_presets",
            "recent_projects",
        }
        kwargs: Dict[str, Any] = {}
        extra: Dict[str, Any] = {}

        for k, v in data.items():
            if k in known_keys:
                kwargs[k] = v
            else:
                extra[k] = v

        # Validate collision_strategy
        strat = kwargs.get("collision_strategy", DEFAULT_COLLISION_STRATEGY)
        if strat not in VALID_COLLISION_STRATEGIES:
            kwargs["collision_strategy"] = DEFAULT_COLLISION_STRATEGY

        kwargs["extra"] = extra
        return cls(**kwargs)


class SettingsStore:
    """Thread-safe persistent configuration store with atomic updates."""

    def __init__(self, filepath: str = "settings.json"):
        self.filepath = filepath
        self._lock = threading.RLock()
        self._config: Optional[AppConfig] = None

    @property
    def config(self) -> AppConfig:
        with self._lock:
            if self._config is None:
                self._config = self.load()
            return self._config

    def load(self) -> AppConfig:
        """Load configuration from disk. Recovers gracefully from corrupted JSON."""
        with self._lock:
            if not os.path.exists(self.filepath):
                self._config = AppConfig()
                return self._config

            try:
                with open(self.filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError(f"Root JSON is not an object: {type(data)}")
                self._config = AppConfig.from_dict(data)
                return self._config
            except (json.JSONDecodeError, ValueError, OSError) as exc:
                logger.warning(f"Corrupted or invalid settings file {self.filepath}: {exc}. Creating backup.")
                try:
                    bak_path = f"{self.filepath}.bak"
                    shutil.copy2(self.filepath, bak_path)
                except Exception as bak_exc:
                    logger.warning(f"Failed to create settings backup {bak_path}: {bak_exc}")
                self._config = AppConfig()
                return self._config

    def save(self, config: Optional[AppConfig] = None) -> bool:
        """Save configuration atomically using temp file and rename."""
        with self._lock:
            cfg = config if config is not None else self._config
            if cfg is None:
                cfg = AppConfig()
            self._config = cfg

            data = cfg.to_dict()
            dir_name = os.path.dirname(os.path.abspath(self.filepath)) or "."
            os.makedirs(dir_name, exist_ok=True)
            tmp_path = os.path.join(dir_name, f".{os.path.basename(self.filepath)}.tmp")

            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                os.replace(tmp_path, self.filepath)
                return True
            except Exception as e:
                logger.error(f"Failed to save settings to {self.filepath}: {e}")
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
                return False

    def get(self, key: str, default: Any = None) -> Any:
        """Get a setting by name, checking explicit config attributes then extra."""
        with self._lock:
            cfg = self.config
            if hasattr(cfg, key) and key != "extra":
                val = getattr(cfg, key)
                return val if val is not None else default
            return cfg.extra.get(key, default)

    def set(self, key: str, value: Any, auto_save: bool = True) -> None:
        """Set a setting by name and optionally persist immediately."""
        with self._lock:
            cfg = self.config
            if hasattr(cfg, key) and key != "extra":
                setattr(cfg, key, value)
            else:
                if value is None:
                    cfg.extra.pop(key, None)
                else:
                    cfg.extra[key] = value
            if auto_save:
                self.save(cfg)

    def update(self, auto_save: bool = True, **kwargs) -> None:
        """Update multiple configuration keys in one batch."""
        with self._lock:
            cfg = self.config
            for k, v in kwargs.items():
                if hasattr(cfg, k) and k != "extra":
                    setattr(cfg, k, v)
                else:
                    if v is None:
                        cfg.extra.pop(k, None)
                    else:
                        cfg.extra[k] = v
            if auto_save:
                self.save(cfg)


# Global store cache keyed by normalized path
_STORES: Dict[str, SettingsStore] = {}
_STORE_LOCK = threading.Lock()


def get_settings_store(filepath: Optional[str] = None) -> SettingsStore:
    """Get or create a cached SettingsStore instance for the given path."""
    path = os.path.abspath(filepath or "settings.json")
    with _STORE_LOCK:
        if path not in _STORES:
            _STORES[path] = SettingsStore(path)
        return _STORES[path]


def load_settings(filepath: Optional[str] = None) -> AppConfig:
    return get_settings_store(filepath).load()


def save_settings(config: AppConfig, filepath: Optional[str] = None) -> bool:
    return get_settings_store(filepath).save(config)

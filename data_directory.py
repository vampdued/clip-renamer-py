"""data_directory.py — Deep module owning the single Data Directory.

The application keeps every durable artefact in one directory: the SQLite
database, the TMDB cache, the Actress Codebook, settings, thumbnails, and logs.
Nothing resolves a path relative to the working directory, so the data a user
owns is always discoverable — by the app, by a backup, and by an external
consumer such as a media server.

The location is chosen by the first of these to match:

1. ``--data-dir <path>`` (or ``--data-dir=<path>``) on the command line
2. the ``CLIP_RENAMER_DATA_DIR`` environment variable
3. a **Portable Mode** marker file beside the application
4. the per-user default location

Credentials are deliberately *not* part of the Data Directory. The TMDB token
lives in the OS keyring (see ``tmdb.py``), so a portable folder carries library
data but re-authenticates once per machine.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

# --- Names of the artefacts that live in the Data Directory -----------------

DATABASE_NAME = "clip_renamer.db"
TMDB_CACHE_NAME = "tmdb_cache.db"
HEROINE_CODES_NAME = "heroine_codes.json"
HISTORY_JSON_NAME = "rename_history.json"
SETTINGS_NAME = "settings.json"
LOG_NAME = "app.log"
THUMBNAILS_DIRNAME = "thumbnails"
TMDB_PHOTOS_DIRNAME = "tmdb_photos"

#: Relative names a legacy install may have left beside the executable or in
#: the working directory. Moved into the Data Directory once, on first start.
#:
#: ``heroine_codes.json`` is deliberately *absent*: the Codebook is imported into
#: SQLite by ``LegacyDataMigrator`` (which leaves a ``.bak`` rather than moving
#: anything), so the file is left where the user put it.
LEGACY_ARTEFACTS: tuple[str, ...] = (
    DATABASE_NAME,
    f"{DATABASE_NAME}-wal",
    f"{DATABASE_NAME}-shm",
    TMDB_CACHE_NAME,
    HISTORY_JSON_NAME,
    SETTINGS_NAME,
    LOG_NAME,
    ".thumbnails",
    TMDB_PHOTOS_DIRNAME,
)

# --- Resolution inputs -----------------------------------------------------

APP_DIR_NAME = "ClipRenamer"
POSIX_DIR_NAME = "clip-renamer"
ENV_OVERRIDE = "CLIP_RENAMER_DATA_DIR"
ARG_FLAG = "--data-dir"
PORTABLE_MARKER = "clip-renamer.portable"


@dataclass(frozen=True)
class DataDirectory:
    """The single directory owning every durable artefact.

    Accepts the resolved root as a dependency so tests can point it at a
    temporary directory without touching the environment.
    """

    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(os.path.abspath(os.path.expanduser(str(self.root)))))

    def file(self, name: str) -> Path:
        """Return the path of a named artefact inside the Data Directory."""
        return self.root / name

    def ensure(self) -> "DataDirectory":
        """Create the Data Directory if it does not exist yet."""
        self.root.mkdir(parents=True, exist_ok=True)
        return self

    def __str__(self) -> str:
        return str(self.root)


def default_root(env: Optional[Dict[str, str]] = None) -> Path:
    """The per-user default Data Directory for this platform."""
    env = os.environ if env is None else env
    if sys.platform == "win32":
        base = env.get("APPDATA") or os.path.expanduser("~")
        return Path(base) / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path(os.path.expanduser("~/Library/Application Support")) / APP_DIR_NAME
    base = env.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / POSIX_DIR_NAME


def application_dir() -> Path:
    """The directory the application runs from — where the Portable Mode marker would sit."""
    if getattr(sys, "frozen", False):
        return Path(os.path.abspath(sys.executable)).parent
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0:
        return Path(os.path.abspath(argv0)).parent
    return Path(os.getcwd())


def portable_marker(app_dir: Optional[Path] = None) -> Path:
    """Path of the Portable Mode marker file."""
    return (Path(app_dir) if app_dir is not None else application_dir()) / PORTABLE_MARKER


def legacy_search_dirs(extra: Iterable[Path] = ()) -> List[Path]:
    """The places a legacy install may have left its artefacts.

    The working directory comes first (how the app used to be launched), then the
    directory the application runs from, then anything the caller adds.
    """
    directories = [Path(os.getcwd()), application_dir()]
    directories.extend(Path(path) for path in extra)
    return directories


def ephemeral_roots() -> List[str]:
    """Every location the OS may wipe, as this machine reports them.

    ``tempfile.gettempdir()`` names only the *active* temporary directory, and a
    machine can have several.  A CI runner is the clearest example: its
    ``TMP``/``TEMP`` sit on the runner's scratch disk while pytest's ``tmp_path``
    lands under ``%LOCALAPPDATA%\\Temp``.  Trusting a single root would let the
    one-time migration move a library into whichever root went unchecked.
    """
    roots = {tempfile.gettempdir()}
    for name in ("TMPDIR", "TEMP", "TMP"):
        value = os.environ.get(name)
        if value:
            roots.add(value)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.add(os.path.join(local_app_data, "Temp"))
    if os.name != "nt":
        roots.update({"/tmp", "/var/tmp", "/usr/tmp"})
    return sorted(roots)


def _resolved(path: "Path | str") -> str:
    """The real, case-normalised absolute form of *path* (junctions included)."""
    return os.path.normcase(str(Path(path).resolve()))


def is_ephemeral(root: "Path | str") -> bool:
    """Whether a Data Directory sits inside a location the OS may wipe.

    The one-time legacy migration *moves* files. Moving a user's library into a
    directory the OS may wipe is a data-loss trap, so callers must refuse to
    migrate into an ephemeral location.  Both sides are resolved first, so a
    junction or a short (8.3) name still matches the directory it points at.
    """
    try:
        candidate = _resolved(root)
        temps = [_resolved(entry) for entry in ephemeral_roots()]
    except OSError:
        return False
    return any(candidate == temp or candidate.startswith(temp + os.sep) for temp in temps)


def _path_from_argv(argv: Sequence[str]) -> Optional[str]:
    for index, token in enumerate(argv):
        if token == ARG_FLAG and index + 1 < len(argv):
            return argv[index + 1]
        if token.startswith(f"{ARG_FLAG}="):
            return token.split("=", 1)[1]
    return None


def resolve_data_dir(
    argv: Optional[Sequence[str]] = None,
    env: Optional[Dict[str, str]] = None,
    app_dir: Optional[Path] = None,
) -> DataDirectory:
    """Resolve the Data Directory. Detects the location; does not create it."""
    args = list(sys.argv[1:] if argv is None else argv)
    environment = os.environ if env is None else env
    directory = Path(app_dir) if app_dir is not None else application_dir()

    explicit = _path_from_argv(args) or environment.get(ENV_OVERRIDE)
    if explicit:
        return DataDirectory(Path(explicit))

    if (directory / PORTABLE_MARKER).exists():
        return DataDirectory(directory)

    return DataDirectory(default_root(environment))


def migrate_legacy_data(
    target: DataDirectory,
    source_dirs: Iterable[Path],
    names: Sequence[str] = LEGACY_ARTEFACTS,
) -> List[Path]:
    """Move legacy artefacts into the Data Directory, once.

    Never overwrites: an artefact already present in the target is left alone,
    and a source directory that *is* the target is skipped. Returns the paths
    that were moved.
    """
    target.ensure()
    moved: List[Path] = []
    target_key = os.path.normcase(os.path.abspath(str(target.root)))

    for source in source_dirs:
        source_path = Path(source)
        try:
            if os.path.normcase(os.path.abspath(str(source_path))) == target_key:
                continue
        except OSError:
            continue

        for name in names:
            src = source_path / name
            dst = target.root / name
            if not src.exists() or dst.exists():
                continue
            try:
                shutil.move(str(src), str(dst))
                moved.append(dst)
                logger.info("Moved legacy artefact %s -> %s", src, dst)
            except Exception as exc:  # a locked file must not stop startup
                logger.warning("Could not move legacy artefact %s: %s", src, exc)

    return moved


def locate(
    name: str,
    target: DataDirectory,
    legacy_dirs: Iterable[Path] = (),
) -> Optional[Path]:
    """Resolve a named artefact, preferring the Data Directory over any legacy copy.

    Used for artefacts that are read rather than moved — chiefly the Actress
    Codebook, which ``LegacyDataMigrator`` imports while leaving the original
    file in place.
    """
    candidate = target.file(name)
    if candidate.exists():
        return candidate
    for directory in legacy_dirs:
        legacy = Path(directory) / name
        if legacy.exists():
            return legacy
    return None


# --- Process-wide accessor -------------------------------------------------

_data_directory: Optional[DataDirectory] = None
_lock = threading.Lock()


def get_data_directory() -> DataDirectory:
    """The resolved Data Directory for this process (cached)."""
    global _data_directory
    with _lock:
        if _data_directory is None:
            _data_directory = resolve_data_dir()
        return _data_directory


def set_data_directory(directory: "DataDirectory | str | Path") -> DataDirectory:
    """Override the Data Directory for this process (startup wiring and tests)."""
    global _data_directory
    with _lock:
        _data_directory = directory if isinstance(directory, DataDirectory) else DataDirectory(Path(directory))
        return _data_directory


def reset_data_directory() -> None:
    """Forget the cached Data Directory so the next lookup re-resolves it."""
    global _data_directory
    with _lock:
        _data_directory = None

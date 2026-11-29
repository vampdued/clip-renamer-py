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
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

# --- Names of the artefacts that live in the Data Directory -----------------

DATABASE_NAME = "clip_renamer.db"
TMDB_CACHE_NAME = "tmdb_cache.db"
HISTORY_JSON_NAME = "rename_history.json"
SETTINGS_NAME = "settings.json"
LOG_NAME = "app.log"
THUMBNAILS_DIRNAME = "thumbnails"
TMDB_PHOTOS_DIRNAME = "tmdb_photos"
PROJECTS_DIRNAME = "projects"
PLANS_DIRNAME = "plans"

#: Relative names a legacy install may have left beside the executable or in
#: the working directory. Moved into the Data Directory once, on first start.
LEGACY_ARTEFACTS: tuple[str, ...] = (
    DATABASE_NAME,
    f"{DATABASE_NAME}-wal",
    f"{DATABASE_NAME}-shm",
    TMDB_CACHE_NAME,
    f"{TMDB_CACHE_NAME}-wal",
    f"{TMDB_CACHE_NAME}-shm",
    HISTORY_JSON_NAME,
    SETTINGS_NAME,
    LOG_NAME,
    "allowlist.json",
    "recovery.crproj",
    THUMBNAILS_DIRNAME,
    ".thumbnails",
    TMDB_PHOTOS_DIRNAME,
    PROJECTS_DIRNAME,
    PLANS_DIRNAME,
)

#: Database file tuples that must be migrated together atomically.
DB_TUPLES: tuple[tuple[str, ...], ...] = (
    (DATABASE_NAME, f"{DATABASE_NAME}-wal", f"{DATABASE_NAME}-shm"),
    (TMDB_CACHE_NAME, f"{TMDB_CACHE_NAME}-wal", f"{TMDB_CACHE_NAME}-shm"),
)

# --- Resolution inputs -----------------------------------------------------

APP_DIR_NAME = "ClipRenamer"
POSIX_DIR_NAME = "clip-renamer"
ENV_OVERRIDE = "CLIP_RENAMER_DATA_DIR"
ARG_FLAG = "--data-dir"
PORTABLE_MARKER_TXT = "portable.txt"
LEGACY_PORTABLE_MARKER = "clip-renamer.portable"
PORTABLE_MARKER = LEGACY_PORTABLE_MARKER  # Backward-compatible alias
PORTABLE_DATA_DIRNAME = "ClipRenamerData"

PORTABLE_TEXT_CONTENT = """\
Clip Renamer portable mode

While this file sits next to ClipRenamer.exe, Clip Renamer keeps its operational
database, settings, TMDB offline cache, poster artwork, thumbnails, logs, and
projects in the ClipRenamerData folder beside it, and writes nothing to %APPDATA%.
Copy the whole folder to move Clip Renamer with its data.

Delete this file to use the normal per-user folder instead: %APPDATA%\\ClipRenamer.
If ClipRenamerData cannot be written (for example on a read-only drive or protected
location), Clip Renamer warns you and falls back to %APPDATA%\\ClipRenamer instead.
"""


@dataclass(frozen=True)
class DataDirectory:
    """The single directory owning every durable artefact.

    Accepts the resolved root as a dependency so tests can point it at a
    temporary directory without touching the environment.
    """

    root: Path
    mode: str = "default"  # "default" | "portable" | "flag" | "env" | "fallback"
    original_target: Optional[Path] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(os.path.abspath(os.path.expanduser(str(self.root)))))
        if self.original_target is not None:
            object.__setattr__(
                self,
                "original_target",
                Path(os.path.abspath(os.path.expanduser(str(self.original_target)))),
            )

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
        resolved = Path(os.path.abspath(argv0))
        parent = resolved.parent
        # When invoked via `python -m cli` or `python -m clip_mcp`, argv[0] is
        # `<repo>/cli/__main__.py` or `<repo>/clip_mcp/__main__.py`. Resolve to
        # the application root so GUI, CLI, and MCP agree on Portable Mode.
        if resolved.name == "__main__.py" and parent.name in ("cli", "clip_mcp"):
            return parent.parent
        return parent
    return Path(os.getcwd())


def portable_marker(app_dir: Optional[Path] = None) -> Path:
    """Path of the Portable Mode marker file (portable.txt preferred, fallback to legacy marker)."""
    base = Path(app_dir) if app_dir is not None else application_dir()
    txt = base / PORTABLE_MARKER_TXT
    if txt.is_file():
        return txt
    legacy = base / LEGACY_PORTABLE_MARKER
    if legacy.is_file():
        return legacy
    return txt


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


def _test_directory_writable(target: Path) -> bool:
    """Test whether target directory can be created and written to."""
    test_file: Optional[Path] = None
    try:
        target.mkdir(parents=True, exist_ok=True)
        test_file = target / f".write_test_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        test_file.write_text("probe", encoding="utf-8")
        return True
    except (OSError, PermissionError):
        return False
    finally:
        if test_file is not None and test_file.exists():
            try:
                test_file.unlink(missing_ok=True)
            except OSError:
                # On Windows, real-time antivirus scanners may hold a transient read lock;
                # inability to immediately unlink does not negate verified write capability.
                pass


def resolve_data_dir(
    argv: Optional[Sequence[str]] = None,
    env: Optional[Dict[str, str]] = None,
    app_dir: Optional[Path] = None,
) -> DataDirectory:
    """Resolve the Data Directory. Detects the location; does not create it."""
    args = list(sys.argv[1:] if argv is None else argv)
    environment = os.environ if env is None else env
    directory = Path(app_dir) if app_dir is not None else application_dir()

    from_flag = _path_from_argv(args)
    if from_flag:
        return DataDirectory(Path(from_flag), mode="flag")

    from_env = environment.get(ENV_OVERRIDE)
    if from_env:
        return DataDirectory(Path(from_env), mode="env")

    # Portable marker detection: portable.txt takes precedence, followed by clip-renamer.portable
    has_portable_txt = (directory / PORTABLE_MARKER_TXT).is_file()
    has_legacy_marker = (directory / LEGACY_PORTABLE_MARKER).is_file()
    if has_portable_txt or has_legacy_marker:
        candidate = directory / PORTABLE_DATA_DIRNAME
        if _test_directory_writable(candidate):
            return DataDirectory(candidate, mode="portable")
        logger.warning(
            "Portable data directory %s is not writable; falling back to per-user storage.",
            candidate,
        )
        return DataDirectory(
            root=default_root(environment),
            mode="fallback",
            original_target=candidate,
        )

    return DataDirectory(default_root(environment), mode="default")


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
    if target.mode == "fallback":
        logger.info("Skipping legacy data migration because storage is in fallback mode.")
        return []

    target.ensure()
    moved: List[Path] = []
    target_key = os.path.normcase(os.path.abspath(str(target.root)))

    requested_names = set(names)
    tuple_files: set[str] = {fname for tup in DB_TUPLES for fname in tup}

    for source in source_dirs:
        source_path = Path(source)
        try:
            if os.path.normcase(os.path.abspath(str(source_path))) == target_key:
                continue
        except OSError:
            continue

        # 1. Process Database Tuples Atomically
        for db_tuple in DB_TUPLES:
            if not any(fname in requested_names for fname in db_tuple):
                continue
            existing_members = [fname for fname in db_tuple if (source_path / fname).exists()]
            if not existing_members:
                continue

            # If any member already exists in target, skip the entire tuple
            if any((target.root / fname).exists() for fname in existing_members):
                logger.info("Database tuple %s already exists in %s; skipping migration.", db_tuple[0], target.root)
                continue

            # Pre-flight check: can all existing source files be opened for read/write?
            all_accessible = True
            for fname in existing_members:
                src_file = source_path / fname
                try:
                    with open(src_file, "r+b"):
                        pass
                except (OSError, PermissionError) as exc:
                    logger.warning("Database file %s is locked or inaccessible: %s; skipping tuple.", src_file, exc)
                    all_accessible = False
                    break

            if not all_accessible:
                continue

            # Move tuple members sequentially with rollback on failure
            tuple_moved: List[tuple[Path, Path]] = []
            move_failed = False
            for fname in existing_members:
                src = source_path / fname
                dst = target.root / fname
                try:
                    shutil.move(str(src), str(dst))
                    tuple_moved.append((src, dst))
                except Exception as exc:
                    logger.warning("Failed moving %s -> %s: %s; initiating tuple rollback.", src, dst, exc)
                    move_failed = True
                    break

            if move_failed:
                # Rollback already-moved members back to source
                for src_orig, dst_target in reversed(tuple_moved):
                    try:
                        shutil.move(str(dst_target), str(src_orig))
                        logger.info("Rolled back %s -> %s", dst_target, src_orig)
                    except Exception as rb_exc:
                        logger.error("Failed to rollback %s -> %s: %s", dst_target, src_orig, rb_exc)
            else:
                for _, dst in tuple_moved:
                    moved.append(dst)
                    logger.info("Moved legacy database artefact -> %s", dst)

        # 2. Process non-tuple artefacts
        for name in names:
            if name in tuple_files:
                continue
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

    Used for artefacts that are read rather than moved.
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

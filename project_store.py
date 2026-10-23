"""project_store.py — The .crproj project file: schema, atomic I/O, and restore helpers.

A *project* is a JSON snapshot of the working set (the clips in the table with
their committed metadata) plus the *recipe* and *view* state needed to continue
where the user left off. Durable artefacts — databases, thumbnails, settings —
stay in the Data Directory and are never copied into a project file (ADR-0007).

The module is headless: no Qt, no GUI imports. The GUI composes it through
``ui.controllers.project_session.ProjectSession``.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import clip_identity
from rename_engine import VideoFile

logger = logging.getLogger(__name__)

#: Bumped whenever the document shape changes incompatibly; readers refuse
#: anything newer than they understand instead of guessing.
SCHEMA_VERSION = 1

PROJECT_SUFFIX = ".crproj"
#: Crash-recovery sidecar (in the Data Directory): a project document the
#: session keeps warm while the working state is dirty. It never replaces a
#: user file, is deleted on a clean close, and is only offered back after an
#: unclean exit (ADR-0009).
RECOVERY_NAME = "recovery.crproj"

#: A recovery sidecar belongs to exactly one OS process:
#: ``recovery.<pid>.crproj``. Two GUI instances on the same machine each keep
#: their own sidecar, so one's crash recovery can never clobber the other's.
#: The bare ``recovery.crproj`` name is the legacy single sidecar (pre-PID
#: builds); it is always treated as stale.
#:
#: On Windows the writer also records its own process creation time (a
#: FILETIME integer) in the name — ``recovery.<pid>.<created>.crproj`` — so
#: the liveness probe can tell the owner from an unrelated process that
#: recycled its PID. The value rides in the file name, not the document,
#: because the recovery scan decides liveness from the directory listing
#: before it may open any file. Names without it (and POSIX writers, which
#: have no portable creation time to record) keep the legacy shape and are
#: probed unguarded, exactly as before.
_RECOVERY_PID_RE = re.compile(r"recovery\.(\d+)(?:\.(\d+))?\.crproj\Z")

#: How far a probed process's creation time may drift from the sidecar's
#: recorded one and still count as the same process. Writer and prober read
#: the same FILETIME from the same source, so the true owner matches
#: exactly; the slack only absorbs cross-route rounding. Mirrors
#: ``instance_registry``'s 1-second tolerance (in 100ns FILETIME ticks).
_CREATION_TIME_TOLERANCE_TICKS = 10_000_000


def recovery_sidecar_name(pid: int, created_filetime: Optional[int] = None) -> str:
    """File name of the recovery sidecar owned by ``pid``.

    ``created_filetime`` (the writer's process creation FILETIME, Windows
    only) is embedded when known so a later scan can defeat PID recycling;
    without it the legacy ``recovery.<pid>.crproj`` shape is produced.
    """
    if created_filetime is None:
        return f"recovery.{int(pid)}.crproj"
    return f"recovery.{int(pid)}.{int(created_filetime)}.crproj"


def is_recovery_sidecar_path(path: str) -> bool:
    """True when ``path`` names a crash-recovery sidecar.

    Users must never Save As to one of these: the session deletes its sidecar
    on every clean close/save, which would silently eat their project file.
    """
    name = os.path.basename(str(path))
    return name == RECOVERY_NAME or _RECOVERY_PID_RE.fullmatch(name) is not None


def _sidecar_pid(name: str) -> Optional[int]:
    """Owning PID from a sidecar file name, or None for the legacy name."""
    match = _RECOVERY_PID_RE.fullmatch(name)
    return int(match.group(1)) if match else None


def _sidecar_created_filetime(name: str) -> Optional[int]:
    """Writer's process creation FILETIME from a sidecar name, if recorded.

    None for the legacy name shapes, which are probed unguarded exactly as
    before the guard existed — a missing creation time never makes a
    sidecar look *more* stale than it used to.
    """
    match = _RECOVERY_PID_RE.fullmatch(name)
    if match is None or match.group(2) is None:
        return None
    return int(match.group(2))


def _pid_alive(pid: int, created_filetime: Optional[int] = None) -> bool:
    """True when ``pid`` names a live process (cross-platform best effort).

    Used to tell a live sibling instance's recovery sidecar from a stale one.
    Never signals the target: on Windows ``os.kill(pid, 0)`` calls
    ``TerminateProcess``, so probing a PID with it would kill that process.

    On Windows, when the sidecar recorded its writer's creation time
    (``created_filetime``), the probed process must also match it: a live
    process that merely recycled the dead writer's PID is not the owner.
    POSIX has no portable process creation time, so the value is ignored
    there — the same trade-off ``instance_registry`` makes. This probe is
    THE Windows liveness implementation for the headless layer:
    ``instance_registry.is_pid_alive`` delegates here, converting its
    epoch-seconds ``started_at`` to FILETIME ticks at its own boundary.
    """
    if pid <= 0:
        return False
    if os.name == "nt":
        return _windows_pid_alive(pid, created_filetime)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, we just cannot signal it
    except OSError:
        return False
    return True


def _windows_kernel32():
    """kernel32 with the probe functions' signatures declared."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _filetime_value(filetime) -> int:
    """Combine a FILETIME struct into its 64-bit integer value."""
    return (int(filetime.dwHighDateTime) << 32) | int(filetime.dwLowDateTime)


def _windows_pid_alive(pid: int, created_filetime: Optional[int] = None) -> bool:
    """Probe a Windows PID without signalling it (GetExitCodeProcess).

    With ``created_filetime`` (recorded by the sidecar's writer), the live
    process must also have been created at that time — otherwise it is a
    different process that recycled the PID and the sidecar is stale.
    """
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_ACCESS_DENIED = 5
    STILL_ACTIVE = 259
    kernel32 = _windows_kernel32()

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # Access denied means the process exists, matching POSIX PermissionError.
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        if exit_code.value != STILL_ACTIVE:
            return False
        if created_filetime is None:
            return True
        creation = wintypes.FILETIME()
        ignored = [wintypes.FILETIME() for _ in range(3)]
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(ignored[0]),
            ctypes.byref(ignored[1]),
            ctypes.byref(ignored[2]),
        ):
            return False
        return abs(_filetime_value(creation) - int(created_filetime)) <= _CREATION_TIME_TOLERANCE_TICKS
    finally:
        kernel32.CloseHandle(handle)


def _own_process_created_filetime() -> Optional[int]:
    """This process's creation time as a FILETIME integer (Windows only).

    Recorded in the recovery sidecar's name so a later scan can tell this
    process from a future recycler of its PID. None where the value is
    unavailable (POSIX, or any probe failure): the sidecar then keeps the
    legacy name and is probed unguarded, as before the guard existed.
    """
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    try:
        kernel32 = _windows_kernel32()
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, os.getpid())
        if not handle:
            return None
        try:
            creation = wintypes.FILETIME()
            ignored = [wintypes.FILETIME() for _ in range(3)]
            if not kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(ignored[0]),
                ctypes.byref(ignored[1]),
                ctypes.byref(ignored[2]),
            ):
                return None
            return _filetime_value(creation)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        # Best effort by design: this runs while the app builds its session,
        # and any probe failure must fall back to the legacy unguarded name
        # rather than break startup.
        return None


#: How many rename hops to follow when locating a clip that moved after save.
MAX_FOLLOW_HOPS = 20

#: Media-info keys persisted per clip. Everything else on ``video.media_info``
#: is presentation scratch that a fresh probe rebuilds.
PROBE_KEYS: Tuple[str, ...] = (
    "width",
    "height",
    "video_codec",
    "duration",
    "duration_seconds",
    "resolution",
    "media_format",
)


class ProjectError(Exception):
    """Base class for project-file problems the GUI can report verbatim."""


class ProjectFormatError(ProjectError):
    """The file is missing, unreadable, or not a valid project document."""


class ProjectTooNewError(ProjectError):
    """The project was written by a newer schema than this build understands."""


@dataclass
class ProjectData:
    """In-memory shape of a project document."""

    schema_version: int = SCHEMA_VERSION
    app_version: str = ""
    saved_at: str = ""
    recipe: Dict[str, Any] = field(default_factory=dict)
    view: Dict[str, Any] = field(default_factory=dict)
    clips: List[Dict[str, Any]] = field(default_factory=list)
    #: Recovery sidecars remember which project the crashed session had open
    #: (empty = untitled). Ordinary project files leave this empty.
    session_path: str = ""

    def to_dict(self) -> Dict[str, Any]:
        document = {
            "schema_version": self.schema_version,
            "app_version": self.app_version,
            "saved_at": self.saved_at,
            "recipe": dict(self.recipe),
            "view": dict(self.view),
            "clips": [dict(clip) for clip in self.clips],
        }
        if self.session_path:
            document["session_path"] = self.session_path
        return document


class ProjectStore:
    """Reads and writes one .crproj file with atomic replace semantics."""

    def __init__(self, path: str) -> None:
        self.path = os.path.abspath(os.path.expanduser(str(path)))

    def exists(self) -> bool:
        return os.path.exists(self.path)

    def load(self) -> ProjectData:
        """Parse and validate the project document.

        Raises ProjectTooNewError for a newer schema and ProjectFormatError for
        anything else that makes the file unusable; callers treat both as
        "cannot open this project".
        """
        if not os.path.exists(self.path):
            raise ProjectFormatError(f"Project file not found: {self.path}")
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProjectFormatError(f"Not a readable project file: {self.path}") from exc
        if not isinstance(raw, dict):
            raise ProjectFormatError(f"Project file root must be an object: {self.path}")
        version = raw.get("schema_version", 0)
        if not isinstance(version, int) or isinstance(version, bool):
            raise ProjectFormatError("Project schema_version must be an integer.")
        if version > SCHEMA_VERSION:
            raise ProjectTooNewError(
                f"This project was saved by a newer version (schema {version}; "
                f"this build understands up to {SCHEMA_VERSION})."
            )
        recipe = raw.get("recipe")
        view = raw.get("view")
        clips = raw.get("clips")
        if clips is None:
            clips = []
        if not isinstance(clips, list):
            raise ProjectFormatError("Project 'clips' must be a list.")
        return ProjectData(
            schema_version=SCHEMA_VERSION,
            app_version=_as_str(raw.get("app_version")),
            saved_at=_as_str(raw.get("saved_at")),
            recipe=recipe if isinstance(recipe, dict) else {},
            view=view if isinstance(view, dict) else {},
            clips=[clip for clip in clips if isinstance(clip, dict)],
            session_path=_as_str(raw.get("session_path")),
        )

    def save(self, data: ProjectData, app_version: Optional[str] = None) -> None:
        """Write the project document atomically (.tmp file -> os.replace).

        The payload is fsync'd before the rename so an OS crash or power loss
        cannot tear the file mid-write; without it, only a *process* kill is
        crash-safe.
        """
        if app_version is not None:
            data.app_version = str(app_version)
        data.schema_version = SCHEMA_VERSION
        data.saved_at = datetime.now().isoformat(timespec="seconds")
        directory = os.path.dirname(self.path)
        tmp_path = os.path.join(directory, f".{os.path.basename(self.path)}.tmp")
        try:
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as handle:
                json.dump(data.to_dict(), handle, indent=2, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
        except OSError as exc:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            raise ProjectError(f"Could not write project file: {self.path}") from exc


# ---------------------------------------------------------------------------
# Clip mapping
# ---------------------------------------------------------------------------


def clip_to_dict(video: VideoFile) -> Dict[str, Any]:
    """Project a VideoFile into the durable clip record."""
    media = getattr(video, "media_info", None) or {}
    thumbnail = getattr(video, "thumbnail_path", None)
    if thumbnail and not os.path.exists(str(thumbnail)):
        thumbnail = None
    return {
        "path": _as_str(video.filepath),
        "file_size": _safe_file_size(video.filepath),
        "clip_id": _as_str(getattr(video, "clip_id", "")) or None,
        # 0 = unknown (old project, legacy row, or unrecorded clip). Never
        # infer this from a timestamp: an exact token is what makes stale and
        # conflict distinguishable.
        "record_revision": _as_revision(getattr(video, "record_revision", 0)),
        "original_basename_no_ext": _as_str(getattr(video, "original_basename_no_ext", "")),
        "movie_name": _as_str(getattr(video, "movie_name", "")),
        "year": _as_str(getattr(video, "year", "")),
        "tmdb_movie_id": _as_optional_int(getattr(video, "tmdb_movie_id", None)),
        "media_type": _as_str(getattr(video, "media_type", "")),
        "content_type": _as_str(getattr(video, "content_type", "")),
        "source": _as_str(getattr(video, "source", "")),
        "scene_tag": _as_str(getattr(video, "scene_tag", "")),
        "heroines": [_as_str(h) for h in (getattr(video, "heroines", None) or [])],
        "media_info": {key: media[key] for key in PROBE_KEYS if key in media},
        "thumbnail_path": thumbnail,
    }


def clip_from_dict(data: Mapping[str, Any]) -> VideoFile:
    """Rebuild a VideoFile from a durable clip record."""
    video = VideoFile(_as_str(data.get("path")))
    # Older project files predate these fields; the path-derived identity and
    # revision 0 (unknown) remain the safe defaults.
    stored_clip_id = clip_identity.normalize_clip_id(data.get("clip_id"))
    if stored_clip_id is not None:
        video.clip_id = stored_clip_id
    video.record_revision = _as_revision(data.get("record_revision"))
    # Older project files predate the field: fall back to the path-derived name.
    # A non-string value is corrupt, not provenance: never stringify it.
    original_basename = data.get("original_basename_no_ext")
    if isinstance(original_basename, str) and original_basename:
        video.original_basename_no_ext = original_basename
    video.movie_name = _as_str(data.get("movie_name"))
    video.year = _as_str(data.get("year"))
    video.tmdb_movie_id = _as_optional_int(data.get("tmdb_movie_id"))
    video.media_type = _as_str(data.get("media_type"))
    video.content_type = _as_str(data.get("content_type"))
    video.source = _as_str(data.get("source"))
    video.scene_tag = _as_str(data.get("scene_tag"))
    heroines = data.get("heroines")
    if isinstance(heroines, (list, tuple)):
        video.heroines = [text for text in (_as_str(h) for h in heroines) if text]
    media = data.get("media_info")
    if isinstance(media, dict):
        video.media_info = {key: media[key] for key in PROBE_KEYS if key in media}
    thumbnail = data.get("thumbnail_path")
    if thumbnail and os.path.exists(str(thumbnail)):
        video.thumbnail_path = str(thumbnail)
    return video


# ---------------------------------------------------------------------------
# Restore helpers (pure: filesystem access goes through injectable callables)
# ---------------------------------------------------------------------------


def build_rename_map(pairs: Sequence[Tuple[str, str]]) -> Dict[str, str]:
    """Collapse (src, dst) rename history into a normcased lookup, last write wins."""
    rename_map: Dict[str, str] = {}
    for src, dst in pairs:
        if src and dst:
            rename_map[_norm(src)] = dst
    return rename_map


def resolve_existing_path(
    path: str,
    rename_map: Mapping[str, str],
    exists: Callable[[str], bool] = os.path.exists,
    expected_size: Optional[int] = None,
    getsize: Callable[[str], int] = os.path.getsize,
) -> Optional[str]:
    """Follow history renames from ``path`` until a file that exists is found.

    Returns the reachable path, or None when the chain dead-ends. A cycle, or a
    chain longer than ``MAX_FOLLOW_HOPS``, counts as dead-ended.

    When ``expected_size`` is given, a *followed* path (anything other than the
    original) is only accepted if its size matches: without this, a rename
    record ``A -> B`` would silently retarget the clip at an unrelated file
    the user later created at ``B`` — and a subsequent rename would then move
    the wrong file on disk.
    """
    original = path
    current = path
    for _ in range(MAX_FOLLOW_HOPS):
        if exists(current):
            if expected_size is not None and _norm(current) != _norm(original):
                try:
                    if getsize(current) != expected_size:
                        return None
                except OSError:
                    return None
            return current
        nxt = rename_map.get(_norm(current))
        if not nxt or _norm(nxt) == _norm(current):
            return None
        current = nxt
    return None


def find_relink_candidates(
    missing: Sequence[Tuple[str, Optional[int]]],
    folder: str,
) -> Dict[str, str]:
    """Suggest replacements for missing clips by scanning ``folder``.

    A file matches when its name equals the missing clip's name (case
    insensitively) and, when the stored size is known, its size is identical.
    Returns {missing_path: found_path} for every clip that found a match.
    """
    index: Dict[str, List[Tuple[str, Optional[int]]]] = {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if not entry.is_file():
                        continue
                except OSError:
                    continue
                index.setdefault(os.path.normcase(entry.name), []).append((entry.path, _safe_file_size(entry.path)))
    except OSError:
        return {}

    found: Dict[str, str] = {}
    for missing_path, wanted_size in missing:
        for candidate_path, candidate_size in index.get(os.path.normcase(os.path.basename(str(missing_path))), []):
            if wanted_size is None or candidate_size == wanted_size:
                found[str(missing_path)] = candidate_path
                break
    return found


def push_recent(recent: Sequence[str], path: str, limit: int = 5) -> List[str]:
    """Move ``path`` to the front of the recent list, deduplicated and capped."""
    target = os.path.abspath(os.path.expanduser(str(path)))
    norm_target = _norm(target)
    result = [str(entry) for entry in recent if _norm(entry) != norm_target]
    result.insert(0, target)
    return result[: max(1, int(limit))]


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _as_str(value: Any) -> str:
    return "" if value is None else str(value)


def _as_revision(value: Any) -> int:
    """Non-negative integer revision; anything unknown/corrupt becomes 0."""
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, number)


def _as_optional_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _norm(path: Optional[str]) -> str:
    return "" if path is None else os.path.normcase(os.path.normpath(str(path)))


def _safe_file_size(path: str) -> Optional[int]:
    try:
        return int(os.path.getsize(path))
    except OSError:
        return None

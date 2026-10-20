"""project_session.py — The active project file: its lock, dirty state, and recovery sidecar.

One open project at a time (ADR-0007, ADR-0009): the session holds the
per-project ``QLockFile``, routes explicit saves, and tracks whether the
in-memory working state still matches the file on disk. Nothing is ever
written to a project file except an explicit save; while the state is dirty a
per-process *recovery sidecar* (``recovery.<pid>.crproj``) is kept warm so an
unclean exit never loses work, and it is deleted the moment the state is
saved or the session ends cleanly. Sidecars are per-PID so two concurrent
instances never share one. The module knows nothing about clips or
widgets — the window binds a snapshot provider and calls :meth:`mark_dirty`
when content changes.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QLockFile, QObject, QTimer, Signal

from project_store import (
    RECOVERY_NAME,
    ProjectData,
    ProjectError,
    ProjectStore,
    _sidecar_pid,
    recovery_sidecar_name,
)

logger = logging.getLogger(__name__)

#: Suffix of the per-project lock file (`My Project.crproj.lock`).
LOCK_SUFFIX = ".lock"


def _pid_alive(pid: int) -> bool:
    """True when ``pid`` names a live process (cross-platform best effort)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) is a Unix idiom: on Windows any non-console signal
        # calls TerminateProcess, so probing a PID with it kills that process.
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, we just cannot signal it
    except OSError:
        return False
    return True


def _windows_pid_alive(pid: int) -> bool:
    """Probe a Windows PID without signalling it (GetExitCodeProcess)."""
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


class ProjectLockedError(ProjectError):
    """Another Clip Renamer instance already holds this project open."""


@dataclass
class RecoveryInfo:
    """What a stale recovery sidecar says about the session that wrote it."""

    path: str  # the sidecar file itself
    session_path: str  # the project file the crashed session had open ("" = untitled)
    saved_at: str  # when the sidecar was last written
    clip_count: int


class ProjectSession(QObject):
    """One open project: active store, exclusive lock, dirty state, recovery."""

    saved = Signal(str)  # path just written by an explicit save
    dirty_changed = Signal(bool)

    def __init__(
        self,
        projects_dir: str,
        app_version: str = "",
        recovery_path: Optional[str] = None,
        recovery_ms: int = 2000,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.projects_dir = os.path.abspath(os.path.expanduser(str(projects_dir)))
        self.app_version = str(app_version)
        # Each OS process owns its own sidecar (recovery.<pid>.crproj): two
        # GUI instances never share one, so a crash offer always shows *this*
        # session's unsaved work. An explicit path (tests, embedders) keeps
        # the legacy single-file behavior.
        self.recovery_path = os.path.abspath(
            os.path.expanduser(
                str(recovery_path or os.path.join(self.projects_dir, recovery_sidecar_name(os.getpid())))
            )
        )
        self._store: Optional[ProjectStore] = None
        self._lock: Optional[QLockFile] = None
        self._snapshot_provider: Optional[Callable[[], ProjectData]] = None
        self._dirty = False
        self._recovery_timer = QTimer(self)
        self._recovery_timer.setSingleShot(True)
        self._recovery_timer.setInterval(max(0, int(recovery_ms)))
        self._recovery_timer.timeout.connect(self._on_recovery_timer)
        os.makedirs(self.projects_dir, exist_ok=True)

    # -- state ---------------------------------------------------------------

    @property
    def path(self) -> Optional[str]:
        return self._store.path if self._store is not None else None

    @property
    def is_open(self) -> bool:
        return self._store is not None

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def bind_snapshot(self, provider: Callable[[], ProjectData]) -> None:
        """Bind the callable that collects the current in-memory project state."""
        self._snapshot_provider = provider

    def _snapshot(self) -> ProjectData:
        if self._snapshot_provider is None:
            return ProjectData(app_version=self.app_version)
        return self._snapshot_provider()

    # -- dirty state & crash recovery ----------------------------------------

    def mark_dirty(self) -> None:
        """Remember that the working state differs from the file; keep the sidecar warm.

        Repeated calls coalesce: the sidecar write only happens after a short
        quiet period.
        """
        if self._snapshot_provider is None:
            return
        self._set_dirty(True)
        self._recovery_timer.start()

    def clear_dirty(self) -> None:
        """The working state matches the file (or was discarded): drop the sidecar."""
        self._recovery_timer.stop()
        self._set_dirty(False)
        self._discard_recovery()

    def _on_recovery_timer(self) -> None:
        self._write_recovery()

    def _write_recovery(self) -> None:
        if not self._dirty or self._snapshot_provider is None:
            return
        try:
            data = self._snapshot()
            data.session_path = self.path or ""
            ProjectStore(self.recovery_path).save(data, app_version=self.app_version)
        except Exception as exc:  # a background write must never crash the app
            logger.warning("Could not write recovery sidecar: %s", exc)

    def recovery_available(self) -> Optional[RecoveryInfo]:
        """Inspect stale sidecars left by dead instances. None when nothing to offer.

        Scans the sidecar directory for ``recovery.<pid>.crproj`` files (plus
        the legacy bare ``recovery.crproj``) and offers the newest one whose
        owner is gone. Sidecars of live processes are skipped; unreadable
        candidates belonging to *other* processes are ignored, never deleted.
        A corrupt sidecar at this session's own path keeps the legacy
        behavior: it is discarded.
        """
        own = os.path.abspath(self.recovery_path)
        directory = os.path.dirname(own)
        try:
            names = os.listdir(directory)
        except OSError:
            return None
        best: Optional[RecoveryInfo] = None
        best_key: tuple = ()
        for name in names:
            if name != RECOVERY_NAME and _sidecar_pid(name) is None:
                continue
            path = os.path.join(directory, name)
            is_own = os.path.abspath(path) == own
            pid = _sidecar_pid(name)
            if not is_own and pid is not None and _pid_alive(pid):
                continue  # another live instance's sidecar — not stale
            try:
                data = ProjectStore(path).load()
            except ProjectError as exc:
                if is_own:
                    logger.warning("Discarding unreadable recovery sidecar: %s", exc)
                    self._discard_recovery()
                else:
                    logger.warning("Ignoring unreadable recovery sidecar %s: %s", path, exc)
                continue
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                mtime = 0.0
            key = (data.saved_at or "", mtime)
            if best is None or key > best_key:
                best_key = key
                best = RecoveryInfo(
                    path=path,
                    session_path=data.session_path,
                    saved_at=data.saved_at,
                    clip_count=len(data.clips),
                )
        return best

    def discard_recovery(self, info: Optional[RecoveryInfo] = None) -> None:
        """Drop a stale sidecar without adopting it (the user declined it)."""
        self._discard_recovery(info.path if info is not None else None)

    def recover(self, info: Optional[RecoveryInfo] = None) -> ProjectData:
        """Adopt a stale sidecar's session: its state and its identity.

        A sidecar that belonged to a named project comes back as that project
        (still dirty — nothing is written to it until the user saves); an
        untitled sidecar comes back untitled. The sidecar is consumed either
        way. Defaults to this session's own sidecar path (tests, embedders).
        """
        data = ProjectStore(info.path if info is not None else self.recovery_path).load()
        target = data.session_path
        if target:
            lock = self._acquire(target)
            if lock is not self._lock:
                self._release()
            self._store = ProjectStore(target)
            self._lock = lock
        else:
            self._release()
            self._store = None
        self._recovery_timer.stop()
        self._discard_recovery(info.path if info is not None else None)
        self._set_dirty(True)
        return data

    def _discard_recovery(self, path: Optional[str] = None) -> None:
        try:
            target = path or self.recovery_path
            if os.path.exists(target):
                os.remove(target)
        except OSError as exc:
            logger.warning("Could not delete recovery sidecar: %s", exc)

    def _set_dirty(self, value: bool) -> None:
        if self._dirty != value:
            self._dirty = value
            self.dirty_changed.emit(value)

    # -- lifecycle -----------------------------------------------------------

    def open(self, path: str) -> ProjectData:
        """Load ``path`` and make it the active project (acquires its lock)."""
        store = ProjectStore(path)
        data = store.load()
        lock = self._acquire(store.path)
        if lock is not self._lock:
            self._release()
        self._recovery_timer.stop()
        self._store = store
        self._lock = lock
        self._set_dirty(False)
        self._discard_recovery()
        return data

    def new_session(self) -> None:
        """Start an untitled session: no file, no lock, nothing on disk yet."""
        self._recovery_timer.stop()
        self._release()
        self._store = None
        self._set_dirty(False)
        self._discard_recovery()

    def save(self) -> Optional[str]:
        """Write the bound snapshot to the active project. Explicit saves only.

        Returns the path written, or None when the session is untitled (the
        window then routes to *Save Project As…*).
        """
        if self._store is None:
            return None
        self._recovery_timer.stop()
        self._store.save(self._snapshot(), app_version=self.app_version)
        self._set_dirty(False)
        self._discard_recovery()
        self.saved.emit(self._store.path)
        return self._store.path

    def save_as(self, path: str) -> str:
        """Write the current snapshot to ``path`` and make it the active project."""
        store = ProjectStore(path)
        new_lock = self._acquire(store.path)
        try:
            store.save(self._snapshot(), app_version=self.app_version)
        except Exception:
            if new_lock is not self._lock:
                self._release_lock(new_lock)
            raise
        if new_lock is not self._lock:
            self._release()
        self._recovery_timer.stop()
        self._store = store
        self._lock = new_lock
        self._set_dirty(False)
        self._discard_recovery()
        self.saved.emit(store.path)
        return store.path

    def close(self) -> None:
        """Clean exit: drop the recovery sidecar and release the project lock.

        Nothing is written here — whether to save is the user's decision, taken
        by the window before this is called.
        """
        self._recovery_timer.stop()
        self._discard_recovery()
        self._set_dirty(False)
        self._release()
        self._store = None

    # -- locking -------------------------------------------------------------

    def _acquire(self, path: str) -> QLockFile:
        if self._lock is not None and _norm(path) == _norm(self.path or ""):
            return self._lock  # re-opening the same file: keep the existing lock
        lock = QLockFile(f"{os.path.abspath(path)}{LOCK_SUFFIX}")
        if not lock.tryLock(0):
            info = lock.getLockInfo()
            holder = ""
            if info is not None and info[0]:
                holder = f" (PID {info[0]}" + (f", {info[1]})" if info[1] else ")")
            raise ProjectLockedError(f"This project is already open in another instance{holder}: {path}")
        return lock

    def _release(self) -> None:
        if self._lock is not None:
            lock, self._lock = self._lock, None
            self._release_lock(lock)

    @staticmethod
    def _release_lock(lock: QLockFile) -> None:
        try:
            lock.unlock()
        except Exception:
            pass


def _norm(path: Optional[str]) -> str:
    return "" if path is None else os.path.normcase(os.path.normpath(str(path)))

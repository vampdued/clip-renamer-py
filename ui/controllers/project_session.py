"""project_session.py — The active project file: its lock and debounced autosave.

The session owns exactly one open project at a time (ADR-0007): it holds the
per-project ``QLockFile``, routes saves to the active file, and coalesces bursty
edits into a debounced autosave. It knows nothing about clips or widgets — the
window binds a snapshot provider and calls :meth:`mark_dirty` when state changes.
"""

from __future__ import annotations

import logging
import os
import shutil
from typing import Callable, Optional

from PySide6.QtCore import QLockFile, QObject, QTimer, Signal

from project_store import (
    ProjectData,
    ProjectError,
    ProjectStore,
    SCRATCH_BACKUP_NAME,
    SCRATCH_NAME,
)

logger = logging.getLogger(__name__)

#: Suffix of the per-project lock file (`My Project.crproj.lock`).
LOCK_SUFFIX = ".lock"


class ProjectLockedError(ProjectError):
    """Another Clip Renamer instance already holds this project open."""


class ProjectSession(QObject):
    """One open project: active store, exclusive lock, debounced autosave."""

    saved = Signal(str)  # path just written

    def __init__(
        self,
        projects_dir: str,
        app_version: str = "",
        autosave_ms: int = 1200,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.projects_dir = os.path.abspath(os.path.expanduser(str(projects_dir)))
        self.app_version = str(app_version)
        self._store: Optional[ProjectStore] = None
        self._lock: Optional[QLockFile] = None
        self._snapshot_provider: Optional[Callable[[], ProjectData]] = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(max(0, int(autosave_ms)))
        self._timer.timeout.connect(self._on_autosave_timer)
        os.makedirs(self.projects_dir, exist_ok=True)

    # -- state ---------------------------------------------------------------

    @property
    def path(self) -> Optional[str]:
        return self._store.path if self._store is not None else None

    @property
    def is_open(self) -> bool:
        return self._store is not None

    @property
    def is_scratch(self) -> bool:
        return self._store is not None and _norm(self.path) == _norm(self.scratch_path())

    def scratch_path(self) -> str:
        return os.path.join(self.projects_dir, SCRATCH_NAME)

    def bind_snapshot(self, provider: Callable[[], ProjectData]) -> None:
        """Bind the callable that collects the current in-memory project state."""
        self._snapshot_provider = provider

    def _snapshot(self) -> ProjectData:
        if self._snapshot_provider is None:
            return ProjectData(app_version=self.app_version)
        return self._snapshot_provider()

    # -- autosave ------------------------------------------------------------

    def mark_dirty(self) -> None:
        """Schedule a save shortly; repeated calls coalesce into one write."""
        if self._store is not None and self._snapshot_provider is not None:
            self._timer.start()

    def clear_dirty(self) -> None:
        """Cancel a pending autosave without writing."""
        self._timer.stop()

    def save_now(self) -> Optional[str]:
        """Write the bound snapshot to the active project immediately."""
        if self._store is None:
            return None
        self._timer.stop()
        self._store.save(self._snapshot(), app_version=self.app_version)
        self.saved.emit(self._store.path)
        return self._store.path

    def _on_autosave_timer(self) -> None:
        try:
            self.save_now()
        except Exception as exc:  # a background save must never crash the app
            logger.warning("Autosave failed: %s", exc)

    # -- lifecycle -----------------------------------------------------------

    def open(self, path: str) -> ProjectData:
        """Load ``path`` and make it the active project (acquires its lock)."""
        store = ProjectStore(path)
        data = store.load()
        lock = self._acquire(store.path)
        if lock is not self._lock:
            self._release()
        self._timer.stop()
        self._store = store
        self._lock = lock
        return data

    def open_scratch(self) -> ProjectData:
        """Open the scratch session, creating an empty one when absent."""
        path = self.scratch_path()
        if not os.path.exists(path):
            ProjectStore(path).save(ProjectData(), app_version=self.app_version)
        return self.open(path)

    def new_scratch(self) -> ProjectData:
        """Start a fresh scratch session, archiving the old one when it held clips."""
        try:
            self.save_now()
        except ProjectError as exc:
            logger.warning("Could not save the previous project: %s", exc)
        self.archive_scratch()
        path = self.scratch_path()
        ProjectStore(path).save(ProjectData(), app_version=self.app_version)
        return self.open(path)

    def archive_scratch(self) -> Optional[str]:
        """Copy the scratch file to scratch-backup.crproj when it holds clips."""
        if not self.is_scratch:
            return None
        path = self.scratch_path()
        try:
            data = ProjectStore(path).load()
        except ProjectError:
            return None
        if not data.clips:
            return None
        backup = os.path.join(self.projects_dir, SCRATCH_BACKUP_NAME)
        try:
            shutil.copy2(path, backup)
        except OSError as exc:
            logger.warning("Could not archive scratch session: %s", exc)
            return None
        return backup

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
        self._timer.stop()
        self._store = store
        self._lock = new_lock
        self.saved.emit(store.path)
        return store.path

    def close(self) -> None:
        """Flush pending edits, then release the project lock."""
        try:
            self.save_now()
        except Exception as exc:
            logger.warning("Could not save project on close: %s", exc)
        finally:
            self._timer.stop()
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

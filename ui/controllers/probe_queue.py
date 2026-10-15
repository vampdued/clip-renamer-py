"""ui.controllers.probe_queue — Bounded, cancellable background media probing queue."""

from __future__ import annotations

import collections
import os
import threading
from typing import Any, Dict, Iterable, List, Optional, Set

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from media_utils import ToolAvailability, probe_media


class ProbeWorkerSignals(QObject):
    """Signals emitted from background probe worker runnables."""

    finished = Signal(dict)


class BoundedProbeRunnable(QRunnable):
    """QRunnable wrapping probe_media with cooperative cancellation token."""

    def __init__(
        self,
        filepath: str,
        use_standard_res: bool,
        include_media_format: bool,
        probe_enabled: bool,
        thumb_enabled: bool,
        cache_dir: Optional[str],
        tools: Optional[ToolAvailability],
        cancel_token: threading.Event,
    ) -> None:
        super().__init__()
        self.filepath = filepath
        self.use_standard_res = use_standard_res
        self.include_media_format = include_media_format
        self.probe_enabled = probe_enabled
        self.thumb_enabled = thumb_enabled
        self.cache_dir = cache_dir
        self.tools = tools
        self.cancel_token = cancel_token
        self.signals = ProbeWorkerSignals()

    def run(self) -> None:
        # Check cancellation before starting expensive subprocesses
        if self.cancel_token.is_set():
            return

        result = probe_media(
            filepath=self.filepath,
            cache_dir=self.cache_dir,
            probe_enabled=self.probe_enabled,
            extract_thumbnail=self.thumb_enabled,
            use_standard_res=self.use_standard_res,
            tools=self.tools,
        )

        # Check cancellation before dispatching result
        if self.cancel_token.is_set():
            return

        payload: Dict[str, Any] = {
            "filepath": result.filepath,
            "media_info": result.media_info,
            "thumbnail_path": result.thumbnail_path,
            "errors": result.errors,
            "warnings": result.warnings,
            "ffmpeg_missing": result.ffmpeg_missing,
            "ffprobe_missing": result.ffprobe_missing,
        }
        self.signals.finished.emit(payload)


class MediaProbeQueue(QObject):
    """Bounded, cancellable media probe task scheduler."""

    probe_started = Signal(str)
    probe_completed = Signal(dict)
    progress_updated = Signal(int, int)  # (completed_in_batch, total_in_batch)
    queue_drained = Signal()

    def __init__(
        self,
        max_workers: Optional[int] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        if max_workers is None:
            max_workers = min(4, max(1, os.cpu_count() or 2))
        self._max_workers = max(1, max_workers)

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(self._max_workers)

        self._lock = threading.Lock()
        self._queue: collections.deque = collections.deque()
        self._active_tokens: Dict[str, threading.Event] = {}
        self._pending_filepaths: Set[str] = set()

        self._total_in_batch: int = 0
        self._completed_in_batch: int = 0

    @property
    def max_workers(self) -> int:
        return self._max_workers

    def is_busy(self) -> bool:
        with self._lock:
            return bool(self._active_tokens or self._queue)

    def pending_count(self) -> int:
        with self._lock:
            return len(self._queue)

    def active_count(self) -> int:
        with self._lock:
            return len(self._active_tokens)

    def enqueue(
        self,
        filepath: str,
        use_standard_res: bool = True,
        include_media_format: bool = True,
        probe_enabled: bool = True,
        thumb_enabled: bool = True,
        cache_dir: Optional[str] = None,
        tools: Optional[ToolAvailability] = None,
    ) -> None:
        """Enqueues a single media probe task."""
        self.enqueue_batch(
            filepaths=[filepath],
            use_standard_res=use_standard_res,
            include_media_format=include_media_format,
            probe_enabled=probe_enabled,
            thumb_enabled=thumb_enabled,
            cache_dir=cache_dir,
            tools=tools,
        )

    def enqueue_batch(
        self,
        filepaths: List[str],
        use_standard_res: bool = True,
        include_media_format: bool = True,
        probe_enabled: bool = True,
        thumb_enabled: bool = True,
        cache_dir: Optional[str] = None,
        tools: Optional[ToolAvailability] = None,
    ) -> None:
        """Enqueues a batch of media probe tasks and starts scheduling."""
        if not filepaths:
            return

        with self._lock:
            # If queue was idle, reset batch counters
            if not self._active_tokens and not self._queue:
                self._total_in_batch = 0
                self._completed_in_batch = 0

            added_count = 0
            for fp in filepaths:
                norm = os.path.normpath(fp)
                if norm in self._pending_filepaths or norm in self._active_tokens:
                    continue
                cancel_token = threading.Event()
                task_spec = (
                    norm,
                    use_standard_res,
                    include_media_format,
                    probe_enabled,
                    thumb_enabled,
                    cache_dir,
                    tools,
                    cancel_token,
                )
                self._queue.append(task_spec)
                self._pending_filepaths.add(norm)
                added_count += 1

            self._total_in_batch += added_count

        if added_count > 0:
            self.progress_updated.emit(self._completed_in_batch, self._total_in_batch)
            self._schedule_next()

    def cancel_filepath(self, filepath: str) -> None:
        """Cancels a specific pending or active probe task."""
        norm = os.path.normpath(filepath)
        with self._lock:
            # If active, signal token to discard result
            token = self._active_tokens.pop(norm, None)
            if token is not None:
                token.set()

            # If pending in queue, remove it
            if norm in self._pending_filepaths:
                self._pending_filepaths.discard(norm)
                self._queue = collections.deque(item for item in self._queue if item[0] != norm)
                self._total_in_batch = max(0, self._total_in_batch - 1)

        self._check_drained()

    def cancel_filepaths(self, filepaths: Iterable[str]) -> None:
        """Cancels multiple pending or active probe tasks."""
        norm_set = {os.path.normpath(fp) for fp in filepaths}
        with self._lock:
            for norm in norm_set:
                token = self._active_tokens.pop(norm, None)
                if token is not None:
                    token.set()
                if norm in self._pending_filepaths:
                    self._pending_filepaths.discard(norm)

            if norm_set:
                self._queue = collections.deque(item for item in self._queue if item[0] not in norm_set)
                self._total_in_batch = max(
                    0, self._total_in_batch - len(norm_set.intersection(self._pending_filepaths))
                )

        self._check_drained()

    def cancel_all(self) -> None:
        """Cancels all active and pending probe tasks."""
        with self._lock:
            for token in self._active_tokens.values():
                token.set()
            self._active_tokens.clear()
            self._pending_filepaths.clear()
            self._queue.clear()
            self._total_in_batch = 0
            self._completed_in_batch = 0

        self.queue_drained.emit()

    def _schedule_next(self) -> None:
        """Pulls tasks from queue up to max_workers and submits to pool."""
        tasks_to_start = []
        with self._lock:
            available_slots = self._max_workers - len(self._active_tokens)
            while available_slots > 0 and self._queue:
                task = self._queue.popleft()
                fp = task[0]
                token = task[7]
                self._pending_filepaths.discard(fp)
                if token.is_set():
                    continue
                self._active_tokens[fp] = token
                tasks_to_start.append(task)
                available_slots -= 1

        for task in tasks_to_start:
            fp, standard_res, inc_fmt, p_en, t_en, c_dir, tools, token = task
            worker = BoundedProbeRunnable(
                filepath=fp,
                use_standard_res=standard_res,
                include_media_format=inc_fmt,
                probe_enabled=p_en,
                thumb_enabled=t_en,
                cache_dir=c_dir,
                tools=tools,
                cancel_token=token,
            )
            # Route completion signal back through main thread
            worker.signals.finished.connect(self._on_worker_finished)
            self.probe_started.emit(fp)
            self._pool.start(worker)

        self._check_drained()

    @Slot(dict)
    def _on_worker_finished(self, payload: Dict[str, Any]) -> None:
        """Handles completion of a worker runnable."""
        fp = payload.get("filepath", "")
        norm = os.path.normpath(fp) if fp else ""
        token = None

        with self._lock:
            token = self._active_tokens.pop(norm, None)
            is_cancelled = token.is_set() if token else False
            if not is_cancelled:
                self._completed_in_batch += 1

        if not is_cancelled:
            self.probe_completed.emit(payload)
            self.progress_updated.emit(self._completed_in_batch, self._total_in_batch)

        self._schedule_next()

    def _check_drained(self) -> None:
        """Emits queue_drained if no workers and no pending tasks remain."""
        with self._lock:
            drained = not self._active_tokens and not self._queue
        if drained:
            self.queue_drained.emit()

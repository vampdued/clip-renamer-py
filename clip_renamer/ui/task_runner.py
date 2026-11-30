"""Unified bounded background TaskRunner with generation tokens, chunked signals, and deterministic shutdown."""

from __future__ import annotations

import contextlib
import os
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _LaneSignals(QObject):
    finished = Signal(str, int, object)  # lane, generation, result
    failed = Signal(str, int, str)  # lane, generation, error_msg
    progress = Signal(str, int, int, int)  # lane, generation, done, total


class _TaskRunnable(QRunnable):
    def __init__(
        self,
        lane: str,
        generation: int,
        cancel_event: threading.Event,
        fn: Callable[[threading.Event], Any],
        signals: _LaneSignals,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._lane = lane
        self._gen = generation
        self._cancel = cancel_event
        self._fn = fn
        self._signals = signals

    def run(self) -> None:
        if self._cancel.is_set():
            return
        try:
            result = self._fn(self._cancel)
        except Exception as exc:
            if not self._cancel.is_set():
                with contextlib.suppress(RuntimeError):
                    self._signals.failed.emit(self._lane, self._gen, str(exc))
            return
        if not self._cancel.is_set():
            with contextlib.suppress(RuntimeError):
                self._signals.finished.emit(self._lane, self._gen, result)


class TaskRunner(QObject):
    """Single bounded worker pool replacing MediaProbeQueue, TmdbEnrichmentWorker, SeqJob, and FilePresenceWorker."""

    task_finished = Signal(str, object)  # lane, result
    task_failed = Signal(str, str)  # lane, error
    task_progress = Signal(str, int, int)  # lane, done, total

    def __init__(self, parent: QObject | None = None, *, max_workers: int | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max_workers or min(4, os.cpu_count() or 2))
        self._signals = _LaneSignals(self)
        self._signals.finished.connect(self._on_finished)
        self._signals.failed.connect(self._on_failed)
        self._signals.progress.connect(self._on_progress)
        self._generations: dict[str, int] = {}
        self._active_generations: dict[str, int] = {}
        self._cancel_events: dict[str, threading.Event] = {}

    def submit(self, lane: str, fn: Callable[[threading.Event], Any]) -> int:
        """Cancel any prior task on `lane`, bump its monotonic generation, and run `fn(cancel_event)`."""
        prev = self._cancel_events.get(lane)
        if prev is not None:
            prev.set()
        gen = self._generations.get(lane, 0) + 1
        self._generations[lane] = gen
        self._active_generations[lane] = gen
        cancel = threading.Event()
        self._cancel_events[lane] = cancel
        self._pool.start(_TaskRunnable(lane, gen, cancel, fn, self._signals))
        return gen

    def active_lanes(self, *, exclude: tuple[str, ...] = ()) -> list[str]:
        """Return currently running task lane names excluding any listed in `exclude`."""
        return [lane for lane in self._active_generations if lane not in exclude]

    def is_busy(self, *, exclude: tuple[str, ...] = ()) -> bool:
        """Return True if any non-excluded task lane is currently running."""
        return bool(self.active_lanes(exclude=exclude))

    def lane_generation(self, lane: str) -> int:
        """Return the latest monotonic generation token assigned to `lane`."""
        return self._generations.get(lane, 0)

    def cancel_lane(self, lane: str) -> None:
        ev = self._cancel_events.get(lane)
        if ev is not None:
            ev.set()
        self._generations[lane] = self._generations.get(lane, 0) + 1
        self._active_generations.pop(lane, None)

    def cancel_all(self) -> None:
        for lane in list(self._cancel_events.keys()):
            self.cancel_lane(lane)

    def emit_progress(self, lane: str, generation: int, done: int, total: int) -> None:
        if self._generations.get(lane) == generation:
            with contextlib.suppress(RuntimeError):
                self._signals.progress.emit(lane, generation, done, total)

    def _on_finished(self, lane: str, generation: int, result: Any) -> None:
        if self._generations.get(lane) == generation:
            self._active_generations.pop(lane, None)
            self.task_finished.emit(lane, result)

    def _on_failed(self, lane: str, generation: int, error_msg: str) -> None:
        if self._generations.get(lane) == generation:
            self._active_generations.pop(lane, None)
            self.task_failed.emit(lane, error_msg)

    def _on_progress(self, lane: str, generation: int, done: int, total: int) -> None:
        if self._generations.get(lane) == generation:
            self.task_progress.emit(lane, done, total)

    def shutdown(self, timeout_ms: int = 3000) -> bool:
        """Deterministically cancel all lanes and await the private QThreadPool."""
        self.cancel_all()
        self._pool.clear()
        return self._pool.waitForDone(timeout_ms)

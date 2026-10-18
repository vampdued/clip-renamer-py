"""seq_worker.py — the one background-task pattern for the whole app.

A seq-guarded QRunnable: the caller bumps a sequence counter per request and
each job carries the seq it was started with. The receiver ignores any result
whose seq is stale, so a slow earlier request can never overwrite a newer one.

Usage:
    signals = SeqSignals(self)
    signals.done.connect(lambda seq, result: ...)
    signals.failed.connect(lambda seq, err: ...)
    self._seq += 1
    start_seq_job(self._seq, lambda: do_network_thing(), signals)
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class SeqSignals(QObject):
    """Delivery channel for one family of background jobs."""

    done = Signal(int, object)  # (seq, result)
    failed = Signal(int, str)  # (seq, error message)


class SeqJob(QRunnable):
    """Runs ``fn`` on a worker thread, delivering (seq, result) or (seq, error)."""

    def __init__(self, seq: int, fn: Callable[[], Any], signals: SeqSignals):
        super().__init__()
        self._seq = seq
        self._fn = fn
        self._signals = signals

    def run(self) -> None:  # runs on a worker thread
        try:
            result = self._fn()
        except Exception as exc:
            self._emit(self._signals.failed, self._seq, str(exc))
        else:
            self._emit(self._signals.done, self._seq, result)

    @staticmethod
    def _emit(signal, *args: Any) -> None:
        # The receiver may be deleted while the job is still running (e.g. a
        # dialog closed mid-request). Treat that as a cancelled request rather
        # than letting Qt print "Signal source has been deleted".
        try:
            signal.emit(*args)
        except RuntimeError:
            pass


def start_seq_job(
    seq: int,
    fn: Callable[[], Any],
    signals: SeqSignals,
    pool: Optional[QThreadPool] = None,
) -> None:
    """Starts ``fn`` on the (global) thread pool, guarded by ``seq``."""
    (pool or QThreadPool.globalInstance()).start(SeqJob(seq, fn, signals))

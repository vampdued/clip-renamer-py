"""ui/controllers/presence_worker.py — Asynchronous, chunked file presence verification."""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, List, Optional, Tuple

from PySide6.QtCore import QObject, QRunnable, Signal

logger = logging.getLogger(__name__)


class PresenceSignals(QObject):
    """Signals emitted during background file presence checking."""

    presence_updated = Signal(str, bool)  # (clip_id, is_online)
    batch_completed = Signal(int)  # count checked in batch


class FilePresenceWorker(QRunnable):
    """QRunnable checking file existence in chunks of 50 with cooperative cancellation."""

    def __init__(
        self,
        items: List[Tuple[str, str]],  # (clip_id, file_path)
        signals: PresenceSignals,
        cancel_token: Optional[threading.Event] = None,
        chunk_size: int = 50,
    ) -> None:
        super().__init__()
        self.items = list(items)
        self.signals = signals
        self.cancel_token = cancel_token or threading.Event()
        self.chunk_size = max(1, chunk_size)

    def run(self) -> None:
        for i in range(0, len(self.items), self.chunk_size):
            if self.cancel_token.is_set():
                return

            chunk = self.items[i : i + self.chunk_size]
            for clip_id, path in chunk:
                if self.cancel_token.is_set():
                    return
                try:
                    is_online = bool(path and os.path.exists(path))
                except Exception as exc:
                    logger.debug("Error checking path %s: %s", path, exc)
                    is_online = False

                self._emit(self.signals.presence_updated, clip_id, is_online)

            self._emit(self.signals.batch_completed, len(chunk))

    @staticmethod
    def _emit(signal: Any, *args: Any) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

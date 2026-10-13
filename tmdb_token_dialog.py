"""Reusable dialog for configuring a TMDB v4 Read Access Token.

The token remains in the masked line edit after loading/saving, but is never
written to application settings or included in status/error text.  Connection
checks run on a worker thread and deliberately do not save the token.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

import tmdb


_CHECK_TIMEOUT = 10.0


class _TokenCheckWorker(QObject):
    """Run one token check away from the GUI thread."""

    finished = Signal(str)

    def __init__(self, token: str, timeout: float):
        super().__init__()
        self._token = token
        self._timeout = timeout

    @Slot()
    def run(self) -> None:
        try:
            tmdb.verify_token(self._token, timeout=self._timeout)
        except tmdb.TmdbAuthError:
            self.finished.emit("auth")
        except tmdb.TmdbNetworkError:
            self.finished.emit("network")
        except tmdb.TmdbError:
            self.finished.emit("error")
        except Exception:
            # Do not expose arbitrary backend/HTTP exception text in the UI.
            self.finished.emit("error")
        else:
            self.finished.emit("success")


class TmdbTokenDialog(QDialog):
    """Configure, clear, and check a TMDB Read Access Token.

    ``parent`` is optional so the dialog can be used by settings windows or
    by a small standalone integration.  The owning window can call
    ``exec()``/``open()`` as usual; no application-specific callbacks are
    required.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("TMDB Read Access Token")
        self.setModal(True)

        self._saved_token: Optional[str] = None
        self._check_generation = 0
        self._check_thread: Optional[QThread] = None
        self._check_worker: Optional[_TokenCheckWorker] = None
        self._closing = False

        self._build_ui()
        self._load_saved_token()

    def _build_ui(self) -> None:
        intro = QLabel(
            "Paste a TMDB Read Access Token (v4). This is not the legacy "
            "v3 API key."
        )
        intro.setWordWrap(True)

        self.token_edit = QLineEdit(self)
        self.token_edit.setObjectName("tmdbTokenEdit")
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText("Paste your TMDB Read Access Token")
        self.token_edit.setClearButtonEnabled(True)
        self.token_edit.textChanged.connect(self._on_token_changed)

        self.check_button = QPushButton("Check connection", self)
        self.check_button.setObjectName("tmdbCheckButton")
        self.check_button.clicked.connect(self._check_connection)

        token_row = QHBoxLayout()
        token_row.setContentsMargins(0, 0, 0, 0)
        token_row.addWidget(self.token_edit, 1)
        token_row.addWidget(self.check_button)

        form = QFormLayout()
        form.addRow("Read Access Token:", token_row)

        self.status_label = QLabel(self)
        self.status_label.setObjectName("tmdbTokenStatus")
        self.status_label.setWordWrap(True)

        self.save_button = QPushButton("Save token", self)
        self.save_button.setObjectName("tmdbSaveButton")
        self.save_button.clicked.connect(self._save_token)

        self.clear_button = QPushButton("Clear saved token", self)
        self.clear_button.setObjectName("tmdbClearButton")
        self.clear_button.clicked.connect(self._clear_token)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(self.clear_button, QDialogButtonBox.ButtonRole.ResetRole)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.status_label)
        layout.addWidget(buttons)
        self.resize(560, 170)

        # Useful stable aliases for integrations that prefer "input" naming.
        self.token_input = self.token_edit

    def _load_saved_token(self) -> None:
        # get_token is intentionally best-effort so this dialog remains usable
        # when a machine has no configured keyring backend.
        saved = tmdb.get_token()
        self._saved_token = saved.strip() if saved else None
        if self._saved_token:
            self.token_edit.setText(self._saved_token)
            self._set_status("Token loaded from the OS keyring.", "saved")
        else:
            self._set_status("No token is saved.", "neutral")

    def _set_status(self, text: str, kind: str = "neutral") -> None:
        self.status_label.setText(text)
        colors = {
            "success": "#18794e",
            "auth": "#b42318",
            "network": "#9a6700",
            "error": "#b42318",
            "saved": "#18794e",
            "unsaved": "#6b4f00",
            "neutral": "",
        }
        color = colors.get(kind, "")
        self.status_label.setStyleSheet(f"color: {color};" if color else "")

    def _on_token_changed(self, _text: str) -> None:
        # Editing while a check is running makes its eventual result stale.
        self._check_generation += 1
        current = self.token_edit.text().strip()
        if not current:
            self._set_status("No token is entered.", "neutral")
        elif self._saved_token and current == self._saved_token:
            self._set_status("Token is saved in the OS keyring.", "saved")
        else:
            self._set_status("Unsaved token changes.", "unsaved")

    @Slot()
    def _save_token(self) -> None:
        value = self.token_edit.text().strip()
        if not value:
            self._set_status("Enter a TMDB Read Access Token first.", "error")
            return
        try:
            tmdb.set_token(value)
        except tmdb.TmdbError:
            self._set_status("Could not save or verify the token in the OS keyring.", "error")
            return
        self._saved_token = value
        self._set_status("Token saved and verified in the OS keyring.", "saved")

    @Slot()
    def _clear_token(self) -> None:
        try:
            tmdb.clear_token()
        except tmdb.TmdbError:
            self._set_status("Could not verify clearing the saved token.", "error")
            return
        self._saved_token = None
        self.token_edit.clear()
        self._set_status("Saved and unsaved token text cleared.", "saved")

    @Slot()
    def _check_connection(self) -> None:
        value = self.token_edit.text().strip()
        if not value:
            self._set_status("Enter a token before checking the connection.", "error")
            return
        if self._check_thread is not None and self._check_thread.isRunning():
            return

        self._check_generation += 1
        generation = self._check_generation
        self.check_button.setEnabled(False)
        self._set_status("Checking TMDB connection…", "neutral")

        thread = QThread(self)
        worker = _TokenCheckWorker(value, _CHECK_TIMEOUT)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(
            lambda result, gen=generation: self._check_finished(gen, result)
        )
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._thread_finished)
        self._check_thread = thread
        self._check_worker = worker
        thread.start()

    @Slot(str)
    def _check_finished(self, generation: int, result: str) -> None:
        if self._closing or generation != self._check_generation:
            return
        messages = {
            "success": ("Connection successful — token accepted by TMDB.", "success"),
            "auth": ("Authentication failed — TMDB rejected this token.", "auth"),
            "network": ("Network error — TMDB could not be reached.", "network"),
            "error": ("Connection check failed.", "error"),
        }
        message, kind = messages.get(result, messages["error"])
        self._set_status(message, kind)

    @Slot()
    def _thread_finished(self) -> None:
        sender = self.sender()
        if sender is self._check_thread:
            self._check_thread = None
            self._check_worker = None
            if not self._closing:
                self.check_button.setEnabled(True)

    def _invalidate_checks(self) -> None:
        self._closing = True
        self._check_generation += 1

    def reject(self) -> None:
        self._invalidate_checks()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._invalidate_checks()
        super().closeEvent(event)


__all__ = ["TmdbTokenDialog"]

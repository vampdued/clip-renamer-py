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
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
)

import tmdb
from design_system import DSButton, DSDialog, DSLineEdit


_CHECK_TIMEOUT = 10.0

# Status kinds map onto the shared QSS [status] label styling
_STATUS_PROPERTY = {
    "success": "success",
    "saved": "success",
    "auth": "error",
    "error": "error",
    "network": "warn",
    "unsaved": "warn",
    "neutral": "",
}


class _TokenCheckWorker(QObject):
    """Run one token or worker check away from the GUI thread."""

    finished = Signal(str, str)  # (kind, message)

    def __init__(self, token: str, proxy_url: str, timeout: float, tmdb_client=None):
        super().__init__()
        self._token = token
        self._proxy_url = proxy_url
        self._timeout = timeout
        self._client = tmdb_client or tmdb.get_default_client()

    @Slot()
    def run(self) -> None:
        if self._proxy_url:
            try:
                data = self._client.verify_worker(self._proxy_url, timeout=self._timeout)
                token_ok = data.get("token_configured")
                contract = data.get("contract_version")
                suffix = f" (contract v{contract})" if contract else ""
                if token_ok:
                    self.finished.emit("success", f"Worker connected{suffix}! TMDB Token active at the edge.")
                else:
                    self.finished.emit(
                        "unsaved",
                        "Worker connected, but TMDB_TOKEN is not set in Cloudflare. "
                        "The app will use a local token if one is configured.",
                    )
                return
            except tmdb.TmdbNetworkError:
                self.finished.emit("network", "Could not reach Cloudflare Worker.")
                return
            except Exception as exc:
                self.finished.emit("error", f"Worker check failed: {exc}")
                return

        if not self._token:
            self.finished.emit("error", "Enter a TMDB Read Access Token or Cloudflare Worker URL first.")
            return

        try:
            self._client.verify_token(self._token, timeout=self._timeout)
            self.finished.emit("success", "Connection successful — token accepted by TMDB.")
        except tmdb.TmdbAuthError:
            self.finished.emit("auth", "Authentication failed — TMDB rejected this token.")
        except tmdb.TmdbNetworkError:
            self.finished.emit("network", "Network error — TMDB could not be reached.")
        except Exception:
            self.finished.emit("error", "Connection check failed.")


class TmdbTokenDialog(DSDialog):
    """Configure, clear, and check a TMDB Read Access Token or Cloudflare Worker URL."""

    def __init__(self, parent=None):
        super().__init__(
            title="TMDB API & Cloudflare Worker Settings",
            subtitle="Connect Clip Renamer Pro to TMDB for actress search and portraits.",
            icon_name="link",
            parent=parent,
        )
        self._client = getattr(parent, "tmdb_client", None) or tmdb.get_default_client()

        self._saved_token: Optional[str] = None
        self._saved_proxy: Optional[str] = None
        self._check_generation = 0
        self._check_thread: Optional[QThread] = None
        self._check_worker: Optional[_TokenCheckWorker] = None
        self._closing = False

        self._build_ui()
        self._load_saved_token()

    def _build_ui(self) -> None:
        intro = QLabel(
            "Configure a TMDB Read Access Token (v4) or a Cloudflare Worker gateway URL. "
            "A Worker URL takes precedence: the app will not send your local token through it."
        )
        intro.setWordWrap(True)
        intro.setProperty("class", "hint-label")

        self.token_edit = DSLineEdit(parent=self)
        self.token_edit.setObjectName("tmdbTokenEdit")
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText("Paste your TMDB Read Access Token (optional if using Worker)")
        self.token_edit.setClearButtonEnabled(True)
        self.token_edit.textChanged.connect(self._on_token_changed)

        self.proxy_edit = DSLineEdit(parent=self)
        self.proxy_edit.setObjectName("tmdbProxyEdit")
        self.proxy_edit.setPlaceholderText("e.g. https://clip-renamer-tmdb-worker.yourname.workers.dev (optional)")
        self.proxy_edit.setClearButtonEnabled(True)
        self.proxy_edit.textChanged.connect(self._on_token_changed)

        self.check_button = DSButton("Check connection", icon_name="refresh", callback=self._check_connection)
        self.check_button.setObjectName("tmdbCheckButton")

        token_row = QHBoxLayout()
        token_row.setContentsMargins(0, 0, 0, 0)
        token_row.addWidget(self.token_edit, 1)

        proxy_row = QHBoxLayout()
        proxy_row.setContentsMargins(0, 0, 0, 0)
        proxy_row.addWidget(self.proxy_edit, 1)

        check_row = QHBoxLayout()
        check_row.addStretch(1)
        check_row.addWidget(self.check_button)

        form = QFormLayout()
        form.addRow("Read Access Token:", token_row)
        form.addRow("Cloudflare Worker URL:", proxy_row)
        form.addRow("", check_row)

        self.status_label = QLabel(self)
        self.status_label.setObjectName("tmdbTokenStatus")
        self.status_label.setWordWrap(True)

        self.save_button = DSButton("Save settings", variant="primary", callback=self._save_token)
        self.save_button.setObjectName("tmdbSaveButton")

        self.clear_button = DSButton("Clear all", variant="danger", callback=self._clear_token)
        self.clear_button.setObjectName("tmdbClearButton")

        self.content_layout.addWidget(intro)
        self.content_layout.addLayout(form)
        self.content_layout.addWidget(self.status_label)
        self.content_layout.addStretch(1)

        self.footer_layout.addWidget(self.clear_button)
        self.add_action_button("Close", callback=self.reject)
        self.footer_layout.addWidget(self.save_button)
        self.set_preferred_size(560, 360)
        self.setMinimumSize(480, 300)

        # Useful stable aliases
        self.token_input = self.token_edit

    def _load_saved_token(self) -> None:
        saved = self._client.get_token()
        self._saved_token = saved.strip() if saved else None
        if self._saved_token:
            self.token_edit.setText(self._saved_token)

        saved_proxy = self._client.get_proxy_url()
        self._saved_proxy = saved_proxy.strip() if saved_proxy else None
        if self._saved_proxy:
            self.proxy_edit.setText(self._saved_proxy)

        if self._saved_proxy and self._saved_token:
            self._set_status("Worker URL and Token loaded. The Worker URL overrides the token.", "saved")
        elif self._saved_proxy:
            self._set_status("Cloudflare Worker URL loaded from settings.", "saved")
        elif self._saved_token:
            self._set_status("Token loaded from the OS keyring.", "saved")
        else:
            self._set_status("No token or Worker proxy is configured.", "neutral")

    def _set_status(self, text: str, kind: str = "neutral") -> None:
        self.status_label.setText(text)
        self.status_label.setProperty("status", _STATUS_PROPERTY.get(kind, ""))
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def _on_token_changed(self, _text: str) -> None:
        self._check_generation += 1
        curr_tok = self.token_edit.text().strip()
        curr_proxy = self.proxy_edit.text().strip()
        if not curr_tok and not curr_proxy:
            self._set_status("No token or Worker URL entered.", "neutral")
        elif curr_tok == (self._saved_token or "") and curr_proxy == (self._saved_proxy or ""):
            self._set_status("Saved settings are active.", "saved")
        else:
            self._set_status("Unsaved configuration changes.", "unsaved")

    @Slot()
    def _save_token(self) -> None:
        tok_val = self.token_edit.text().strip()
        proxy_val = self.proxy_edit.text().strip()
        if not tok_val and not proxy_val:
            self._set_status("Enter a TMDB Token or Cloudflare Worker URL first.", "error")
            return

        # Save proxy URL to the Data Directory settings via the client
        try:
            self._client.set_proxy_url(proxy_val or None)
        except tmdb.TmdbError as exc:
            self._set_status(str(exc), "error")
            return
        self._saved_proxy = self._client.get_proxy_url()

        # Save token if entered
        if tok_val:
            try:
                self._client.set_token(tok_val)
                self._saved_token = tok_val
            except tmdb.TmdbError:
                self._set_status("Could not save or verify token in OS keyring.", "error")
                return

        if self._saved_proxy and self._saved_token:
            self._set_status("Settings saved. The Worker URL overrides the local token.", "saved")
        else:
            self._set_status("Settings saved successfully.", "saved")

    @Slot()
    def _clear_token(self) -> None:
        try:
            self._client.clear_token()
        except Exception:
            pass
        self._client.set_proxy_url(None)
        self._saved_token = None
        self._saved_proxy = None
        self.token_edit.clear()
        self.proxy_edit.clear()
        self._set_status("All TMDB tokens and Worker proxy settings cleared.", "saved")

    @Slot()
    def _check_connection(self) -> None:
        tok_val = self.token_edit.text().strip()
        proxy_val = self.proxy_edit.text().strip()
        if not tok_val and not proxy_val:
            self._set_status("Enter a Token or Worker URL before checking connection.", "error")
            return
        if self._check_thread is not None and self._check_thread.isRunning():
            return

        self._check_generation += 1
        generation = self._check_generation
        self.check_button.setEnabled(False)
        self._set_status("Checking connection…", "neutral")

        thread = QThread(self)
        worker = _TokenCheckWorker(tok_val, proxy_val, _CHECK_TIMEOUT, tmdb_client=self._client)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(lambda kind, msg, gen=generation: self._check_finished(gen, kind, msg))
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._thread_finished)
        self._check_thread = thread
        self._check_worker = worker
        thread.start()

    @Slot(str, str)
    def _check_finished(self, generation: int, kind: str, message: str) -> None:
        if self._closing or generation != self._check_generation:
            return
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

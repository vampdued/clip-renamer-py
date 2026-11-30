"""Software Update dialog using DSDialog & TaskRunner for non-blocking check, download, and SHA-256 verification."""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QWidget,
)

from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.core.updater import RELEASES_HTML_URL, PreparedUpdate, UpdateCheckResult
from clip_renamer.design_system import DSButton, DSDialog
from clip_renamer.ui.copy_format import format_file_size, format_local_timestamp, humanize_error
from clip_renamer.ui.task_runner import TaskRunner

_MODE_LABELS = {
    "installer": "Installed (Windows Setup)",
    "portable": "Portable Bundle",
    "source": "Python / Source",
}


class UpdateDialog(DSDialog):
    """Modal update checker, release notes viewer, and verified installer/portable downloader."""

    def __init__(
        self,
        core: ClipRenamerCore,
        task_runner: TaskRunner,
        *,
        initial_result: UpdateCheckResult | None = None,
        on_prepared_update: Callable[[PreparedUpdate], bool] | None = None,
        on_version_skipped: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(title="Software Updates", parent=parent)
        self.set_preferred_size(560, 440)
        self.core = core
        self.task_runner = task_runner
        self._result: UpdateCheckResult | None = initial_result
        self._on_prepared_update = on_prepared_update
        self._on_version_skipped = on_version_skipped
        self._downloading = False
        self._checking = False
        self._active_gen: int | None = None

        self.status_label = QLabel("")
        self.status_label.setProperty("class", "section-title")
        self.status_label.setWordWrap(True)
        self.content_layout.addWidget(self.status_label)

        mode_name = _MODE_LABELS.get(self.core.updater.install_mode, self.core.updater.install_mode)
        self.meta_label = QLabel(f"Installed: v{self.core.updater.current_version}  ·  {mode_name}")
        self.content_layout.addWidget(self.meta_label)

        self.notes_view = QPlainTextEdit()
        self.notes_view.setReadOnly(True)
        self.notes_view.setObjectName("UpdateNotesView")
        self.content_layout.addWidget(self.notes_view, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("FileLoadProgressBar")
        self.progress_bar.setVisible(False)
        self.content_layout.addWidget(self.progress_bar)

        self.progress_detail = QLabel("")
        self.progress_detail.setVisible(False)
        self.progress_detail.setWordWrap(True)
        self.content_layout.addWidget(self.progress_detail)

        opt_row = QHBoxLayout()
        self.auto_check_box = QCheckBox("Check for updates automatically every 24 hours")
        self.auto_check_box.setChecked(self.core.config.auto_update_check)
        self.auto_check_box.toggled.connect(self._on_auto_check_toggled)
        opt_row.addWidget(self.auto_check_box, 1)
        self.content_layout.addLayout(opt_row)

        self.skip_btn = self.add_action_button("Skip This Version", variant="ghost", callback=self._on_skip_clicked)
        self.open_web_btn = self.add_action_button(
            "Open Releases", variant="default", callback=self._on_open_releases_clicked
        )
        self.check_again_btn = self.add_action_button("Check Again", variant="default", callback=self.start_check)
        self.close_btn = self.add_action_button("Close", variant="default", callback=self._on_close_or_cancel)
        self.install_btn: DSButton = self.add_action_button(
            "Download && Install", variant="primary", callback=self._on_install_clicked
        )

        self.task_runner.task_finished.connect(self._on_task_finished)
        self.task_runner.task_failed.connect(self._on_task_failed)
        self.task_runner.task_progress.connect(self._on_task_progress)

        if initial_result is not None:
            self._apply_result(initial_result)
        else:
            self.start_check()

    def _on_auto_check_toggled(self, checked: bool) -> None:
        self.core.config.auto_update_check = bool(checked)
        self.core.settings_store.save(self.core.config)

    def start_check(self) -> None:
        if self._downloading:
            return
        self._checking = True
        self.status_label.setText("Checking for updates…")
        self.notes_view.setPlainText("Contacting GitHub Releases (vampdued/clip-renamer-py)…")
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.progress_detail.setVisible(False)
        self.skip_btn.setVisible(False)
        self.install_btn.setVisible(False)
        self.check_again_btn.setEnabled(False)
        self.close_btn.setText("Close")

        def _job(_cancel: threading.Event) -> UpdateCheckResult:
            result = self.core.updater.check_for_updates(self.core.config, respect_skip=False)
            self.core.settings_store.save(self.core.config)
            return result

        self._active_gen = self.task_runner.submit("update_check", _job)

    def _apply_result(self, result: UpdateCheckResult) -> None:
        self._result = result
        self._checking = False
        self._downloading = False
        self.progress_bar.setVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_detail.setVisible(False)
        self.check_again_btn.setEnabled(True)
        self.close_btn.setText("Close")

        when = format_local_timestamp(result.release.published_at)
        mode_name = _MODE_LABELS.get(result.install_mode, result.install_mode)
        meta_parts = [f"Installed: v{result.current_version}", mode_name]
        if when:
            meta_parts.append(f"Published: {when}")
        self.meta_label.setText("  ·  ".join(meta_parts))

        if result.status == "up_to_date":
            self.status_label.setText(f"Clip Renamer is up to date (v{result.current_version})")
            self.notes_view.setPlainText(
                result.release.body or f"You are running the latest stable release (v{result.current_version})."
            )
            self.skip_btn.setVisible(False)
            self.install_btn.setVisible(False)
            return

        if result.install_mode == "source":
            self.status_label.setText(f"Update available: v{result.latest_version}")
            notes = result.release.body or "See the GitHub release page for changelog details."
            self.notes_view.setPlainText(
                f"{notes}\n\n"
                "Running from source or Python environment.\n"
                "Upgrade via uv/pip or pull the latest changes:\n"
                "  pip install --upgrade clip-renamer\n"
                "  uv tool upgrade clip-renamer"
            )
            self.skip_btn.setVisible(True)
            self.install_btn.setVisible(True)
            self.install_btn.setText("View Release on GitHub")
            self.install_btn.setEnabled(True)
            return

        notes = result.release.body or f"Clip Renamer v{result.latest_version} is ready to install."
        if result.asset is not None and result.checksum_asset is not None:
            size_text = format_file_size(result.asset.size) if result.asset.size > 0 else "unknown size"
            self.status_label.setText(f"Update available: v{result.latest_version} ({size_text})")
            self.notes_view.setPlainText(
                f"{notes}\n\nPackage: {result.asset.name}\nVerification: SHA-256 checksum via SHA256SUMS.txt"
            )
            self.skip_btn.setVisible(True)
            self.install_btn.setVisible(True)
            self.install_btn.setText("Download && Install")
            self.install_btn.setEnabled(True)
        else:
            self.status_label.setText(f"Update available: v{result.latest_version}")
            self.notes_view.setPlainText(
                f"{notes}\n\n"
                f"Automatic package or SHA256SUMS.txt for {result.install_mode} mode is missing on this release. "
                "Open Releases in your browser to download manually."
            )
            self.skip_btn.setVisible(True)
            self.install_btn.setVisible(True)
            self.install_btn.setText("View Release on GitHub")
            self.install_btn.setEnabled(True)

    def _on_skip_clicked(self) -> None:
        if self._result is None:
            return
        version = self._result.latest_version
        self.core.config.skipped_update_version = version
        self.core.settings_store.save(self.core.config)
        if self._on_version_skipped is not None:
            self._on_version_skipped(version)
        self.accept()

    def _on_open_releases_clicked(self) -> None:
        url = self._result.release.html_url if self._result is not None else RELEASES_HTML_URL
        QDesktopServices.openUrl(QUrl(url))

    def _on_install_clicked(self) -> None:
        if self._result is None:
            return
        if self._result.install_mode == "source" or self._result.asset is None or self._result.checksum_asset is None:
            self._on_open_releases_clicked()
            return
        if self._downloading:
            return

        if self.task_runner.is_busy(exclude=("update_check", "update_download")):
            QMessageBox.information(
                self,
                "Background Tasks Running",
                "Please wait for active media scans or TMDB lookups to finish before installing the update.",
            )
            return

        self._downloading = True
        self.status_label.setText(f"Downloading Clip Renamer v{self._result.latest_version}…")
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.progress_detail.setVisible(True)
        self.progress_detail.setText("Fetching SHA256SUMS.txt and starting download…")
        self.install_btn.setEnabled(False)
        self.skip_btn.setEnabled(False)
        self.check_again_btn.setEnabled(False)
        self.close_btn.setText("Cancel")

        result_snapshot = self._result
        updates_dir = self.core.data_dir.updates_dir

        def _download_job(cancel_event: threading.Event) -> PreparedUpdate:
            def _progress(done: int, total: int) -> None:
                gen = self.task_runner.lane_generation("update_download")
                self.task_runner.emit_progress("update_download", gen, done, total)

            return self.core.updater.download_and_verify(
                result_snapshot,
                updates_dir,
                on_progress=_progress,
                cancel_event=cancel_event,
            )

        self._active_gen = self.task_runner.submit("update_download", _download_job)

    def _on_task_progress(self, lane: str, done: int, total: int) -> None:
        if lane != "update_download" or not self._downloading:
            return
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
            self.progress_detail.setText(
                f"Downloaded {format_file_size(done)} of {format_file_size(total)} (verifying SHA-256 next)…"
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_detail.setText(f"Downloaded {format_file_size(done)}…")

    def _on_task_finished(self, lane: str, result: object) -> None:
        if lane == "update_check" and self._checking and isinstance(result, UpdateCheckResult):
            self._apply_result(result)
        elif lane == "update_download" and self._downloading and isinstance(result, PreparedUpdate):
            self._downloading = False
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self.progress_detail.setText("SHA-256 verified. Preparing to restart and update…")
            if self._on_prepared_update is not None and not self._on_prepared_update(result):
                # Cancelled or deferred by user (e.g. unsaved Inspector edits prompt)
                if self._result is not None:
                    self._apply_result(self._result)
                return
            self.accept()

    def _on_task_failed(self, lane: str, error: str) -> None:
        if lane == "update_check" and self._checking:
            self._checking = False
            self.progress_bar.setVisible(False)
            self.progress_detail.setVisible(False)
            self.check_again_btn.setEnabled(True)
            self.status_label.setText("Unable to check for updates")
            self.notes_view.setPlainText(
                f"{humanize_error(error)}\n\nYou can check and download releases directly at:\n{RELEASES_HTML_URL}"
            )
            self.skip_btn.setVisible(False)
            self.install_btn.setVisible(False)
        elif lane == "update_download" and self._downloading:
            self._downloading = False
            self.progress_bar.setVisible(False)
            self.progress_detail.setVisible(False)
            self.check_again_btn.setEnabled(True)
            self.skip_btn.setEnabled(True)
            self.install_btn.setEnabled(True)
            self.close_btn.setText("Close")
            self.status_label.setText("Update download failed")
            QMessageBox.warning(self, "Update Failed", humanize_error(error))

    def _on_close_or_cancel(self) -> None:
        if self._downloading:
            self.task_runner.cancel_lane("update_download")
            self._downloading = False
            if self._result is not None:
                self._apply_result(self._result)
            else:
                self.reject()
            return
        self.reject()

    def reject(self) -> None:
        if self._checking:
            self.task_runner.cancel_lane("update_check")
        if self._downloading:
            self.task_runner.cancel_lane("update_download")
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._checking:
            self.task_runner.cancel_lane("update_check")
        if self._downloading:
            self.task_runner.cancel_lane("update_download")
        super().closeEvent(event)

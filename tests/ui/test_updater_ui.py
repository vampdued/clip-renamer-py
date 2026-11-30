"""UI tests for UpdateDialog, status bar update pill, About button, and restart safety guardrails."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from clip_renamer.core.errors import ExternalServiceError
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.core.updater import PreparedUpdate
from clip_renamer.storage.data_dir import DataDirectory
from clip_renamer.ui.dialogs import AboutDialog, UpdateDialog
from clip_renamer.ui.main_window import MainWindow


class _MockUpdateTransport:
    def __init__(self, payload: dict[str, Any] | None = None, *, fail: bool = False) -> None:
        self._payload = payload or {}
        self._fail = fail

    def fetch_latest_release(self) -> dict[str, Any]:
        if self._fail:
            raise ExternalServiceError("Network offline")
        return self._payload

    def fetch_text(self, url: str) -> str:
        raise ExternalServiceError("Unused in UI check test")

    def download_file(
        self,
        url: str,
        dest_path: Path,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        raise ExternalServiceError("Unused in UI check test")


def _app() -> QApplication:
    inst = QApplication.instance()
    return inst if isinstance(inst, QApplication) else QApplication([])


def test_background_update_check_shows_pill_and_handles_failure_silently(tmp_path: Path) -> None:
    app = _app()

    data_dir = DataDirectory(tmp_path / "data_ok").ensure_exists()
    core = ClipRenamerCore(
        data_dir=data_dir,
        update_transport=_MockUpdateTransport(
            {
                "tag_name": "v9.9.9",
                "html_url": "https://github.com/vampdued/clip-renamer-py/releases/tag/v9.9.9",
                "body": "New features",
                "published_at": "2026-12-01T12:00:00Z",
                "draft": False,
                "prerelease": False,
                "assets": [],
            }
        ),
    )
    win = MainWindow(core)
    try:
        win._maybe_start_background_update_check()
        deadline = time.monotonic() + 3.0
        while win.update_status_btn.isHidden() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert not win.update_status_btn.isHidden()
        assert "v9.9.9" in win.update_status_btn.text()

        # Skipping clears the indicator and persists skipped version
        win._on_version_skipped("9.9.9")
        assert win.update_status_btn.isHidden()
    finally:
        win.shutdown()
        core.close()

    # Failing background check must remain silent (no visible pill, no crash)
    fail_dir = DataDirectory(tmp_path / "data_fail").ensure_exists()
    fail_core = ClipRenamerCore(data_dir=fail_dir, update_transport=_MockUpdateTransport(fail=True))
    fail_win = MainWindow(fail_core)
    try:
        fail_win._maybe_start_background_update_check()
        deadline = time.monotonic() + 1.5
        while fail_win._bg_update_check_active and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert not fail_win._bg_update_check_active
        assert fail_win.update_status_btn.isHidden()
    finally:
        fail_win.shutdown()
        fail_core.close()


def test_update_dialog_about_button_and_apply_guardrails(tmp_path: Path, monkeypatch: Any) -> None:
    app = _app()
    data_dir = DataDirectory(tmp_path / "data_ui").ensure_exists()
    sample = tmp_path / "sample.mkv"
    sample.write_bytes(b"video")

    core = ClipRenamerCore(
        data_dir=data_dir,
        update_transport=_MockUpdateTransport(
            {
                "tag_name": "v9.9.9",
                "html_url": "https://github.com/vampdued/clip-renamer-py/releases/tag/v9.9.9",
                "body": "Changelog line",
                "published_at": "2026-12-01T12:00:00Z",
                "draft": False,
                "prerelease": False,
                "assets": [],
            }
        ),
    )
    core.invoke_command("clips.stage", paths=[str(sample)])
    win = MainWindow(core)
    try:
        # About dialog accepts check-updates callback
        called: list[bool] = []
        about = AboutDialog(win, on_check_updates=lambda: called.append(True))
        assert hasattr(about, "check_updates_btn")
        about.check_updates_btn.click()
        assert called == [True]
        about.close()

        # UpdateDialog fetches, renders notes, and toggles auto_update_check
        res = core.updater.check_for_updates(core.config, respect_skip=False)
        dlg = UpdateDialog(core, win.task_runner, initial_result=res, parent=win)
        assert "v9.9.9" in dlg.status_label.text()
        assert "Changelog line" in dlg.notes_view.toPlainText()
        dlg.auto_check_box.setChecked(False)
        assert core.config.auto_update_check is False
        dlg.close()

        # Inspector unsaved-edits guardrail blocks restart if user chooses Cancel
        win.table_view.selectRow(0)
        app.processEvents()
        assert not win.inspector.has_unsaved_edits()
        win.inspector.scene_edit.setText("Unsaved Scene")
        assert win.inspector.has_unsaved_edits()

        prepared = PreparedUpdate(
            version="9.9.9",
            install_mode="installer",
            download_path=tmp_path / "ClipRenamer-9.9.9-setup.exe",
            sha256="a" * 64,
        )
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Cancel)
        assert win.apply_prepared_update(prepared) is False

        # Busy TaskRunner lane also blocks restart cleanly
        win.inspector.bind([])
        gate = threading.Event()
        win.task_runner.submit("probe", lambda _c: gate.wait(2.0))
        monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
        assert win.task_runner.is_busy(exclude=("update_check", "update_download"))
        assert win.apply_prepared_update(prepared) is False
        gate.set()
        deadline = time.monotonic() + 2.0
        while win.task_runner.is_busy() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
    finally:
        win.shutdown()
        core.close()

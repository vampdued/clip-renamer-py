"""Offscreen PySide6 tests for Backup, Restore, Export, Import dialogs and Library integration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import SpatialTokens
from clip_renamer.domain.clip import Actress, Clip
from clip_renamer.domain.identity import mint_clip_id
from clip_renamer.storage.data_dir import DataDirectory
from clip_renamer.ui.dialogs import (
    BackupDialog,
    ExportExchangeDialog,
    ImportExchangeDialog,
    LibraryDialog,
    RestoreBackupDialog,
)
from clip_renamer.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_exchange_and_backup_dialogs_and_library_buttons(qapp: QApplication, tmp_path: Path, monkeypatch) -> None:
    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=False)
    try:
        cid = mint_clip_id()
        core.clip_repo.upsert_many(
            [
                Clip(
                    clip_id=cid,
                    current_path=str(tmp_path / "clip.mkv"),
                    original_path=str(tmp_path / "clip.mkv"),
                    original_basename="clip",
                    filename="clip.mkv",
                    movie_title="Demo",
                    year=2025,
                    cast=("TMDB53975",),
                )
            ]
        )
        core.catalog.upsert(Actress(id=None, canonical_name="Pooja Hegde", code="TMDB53975", tmdb_id=53975))

        win = MainWindow(core)
        action_texts = [a.text() for a in win.menuBar().actions()[0].menu().actions()]
        assert "Export Data…" in action_texts
        assert "Import Data…" in action_texts
        assert "Backup Data…" in action_texts
        assert "Restore Backup…" in action_texts

        # LibraryDialog exposes matching-height Export/Import buttons on both tabs
        lib = LibraryDialog(core, win)
        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        for btn in (lib.export_clips_btn, lib.import_clips_btn, lib.export_cast_btn, lib.import_cast_btn):
            assert btn.height() == ctrl_h

        # Export dialog -> JSON export
        export_path = tmp_path / "ui_export.json"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(export_path), ""))
        monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)

        exp_dlg = ExportExchangeDialog(core, parent=win)
        exp_dlg._run_export()
        assert export_path.is_file()
        payload = json.loads(export_path.read_text(encoding="utf-8"))
        assert payload["clips"][0]["clip_id"] == cid

        # Backup + Restore dialogs
        bak_path = tmp_path / "ui_backup.zip"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(bak_path), ""))
        bak_dlg = BackupDialog(core, parent=win)
        bak_dlg._run_backup()
        assert bak_path.is_file()

        rst_dlg = RestoreBackupDialog(core, on_restored=win._on_backup_restored, parent=win)
        rst_dlg.path_edit.setText(str(bak_path))
        rst_dlg._run_restore()
        assert (core.data_dir.root / "clip_renamer.db.pre_restore.bak").is_file()

        # Import dialog -> Dry Run preview
        imp_dlg = ImportExchangeDialog(core, parent=win)
        imp_dlg.path_edit.setText(str(export_path))
        imp_dlg._run_preview()
        assert "Dry-run preview" in imp_dlg.preview_box.toPlainText()

        win.close()
    finally:
        core.close()

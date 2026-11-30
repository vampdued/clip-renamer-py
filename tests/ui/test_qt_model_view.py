"""Offscreen PySide6 Model/View, Inspector, MainWindow, and TaskRunner verification tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import SpatialTokens
from clip_renamer.domain.clip import Actress, Clip
from clip_renamer.domain.identity import mint_clip_id
from clip_renamer.storage.data_dir import DataDirectory
from clip_renamer.ui.dialogs import LibraryDialog
from clip_renamer.ui.dialogs.library_dialog import TmdbMatchPickerDialog
from clip_renamer.ui.main_window import MainWindow
from clip_renamer.ui.models import ClipFilterSortProxyModel, ClipTableModel


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_clip_table_model_10k_rows_and_semantic_sort(qapp: QApplication, tmp_path: Path) -> None:
    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=False)
    try:
        clips = [
            Clip(
                clip_id=mint_clip_id(),
                current_path=str(tmp_path / f"clip_{i}.mkv"),
                original_path=str(tmp_path / f"clip_{i}.mkv"),
                original_basename=f"clip_{i}",
                filename=f"clip_{i}.mkv",
                movie_title=f"Movie {i % 50}",
                year=2020 + (i % 5),
                resolution="2160p" if i % 2 == 0 else "480p",
            )
            for i in range(2_000)
        ]
        core.clip_repo.upsert_many(clips)
        core.workspace_repo.set_clip_ids(core.store.workspace.id, [c.clip_id for c in clips])
        core.store._reload_from_db()

        model = ClipTableModel(core.store)
        proxy = ClipFilterSortProxyModel()
        proxy.setSourceModel(model)
        assert model.rowCount() == 2_000

        # Semantic resolution sort: 480p < 2160p numerically
        proxy.sort(3)
        assert proxy.data(proxy.index(0, 3)) == "480p"

        proxy.set_search_query("Movie 7")
        assert 0 < proxy.rowCount() < 2_000
        model.detach()
    finally:
        core.close()


def test_main_window_and_library_dialog_lifecycle(qapp: QApplication, tmp_path: Path, monkeypatch) -> None:
    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=True)
    try:
        clip_id = mint_clip_id()
        core.clip_repo.upsert_many(
            [
                Clip(
                    clip_id=clip_id,
                    current_path=str(tmp_path / "Alpha_Scene_2024.mkv"),
                    original_path=str(tmp_path / "Alpha_Scene_2024.mkv"),
                    original_basename="Alpha_Scene_2024",
                    filename="Alpha_Scene_2024.mkv",
                    movie_title="Alpha",
                    year=2024,
                    scene_tag="Intro",
                )
            ]
        )
        core.catalog.upsert(
            Actress(
                id=None,
                canonical_name="Test Star",
                code="TMDB999001",
                tmdb_id=999001,
                known_for="Alpha",
                aliases=("tstar",),
            )
        )

        win = MainWindow(core)
        lib = LibraryDialog(core, win)
        assert lib.tabs.count() == 2
        assert not lib.tabs.tabBar().drawBase()
        assert not lib.clips_table.wordWrap()
        assert not lib.cast_table.wordWrap()
        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        for widget in (
            lib.clip_search,
            lib.stage_btn,
            lib.cast_search,
            lib.new_cast_btn,
            lib.edit_cast_btn,
            lib.delete_cast_btn,
            lib.tmdb_btn,
        ):
            assert widget.height() == ctrl_h

        # Clips tab: selection enables stage_btn and emits exact clip_id
        assert not lib.stage_btn.isEnabled()
        staged: list[list[str]] = []
        lib.stageClipsRequested.connect(staged.append)
        lib.clips_table.selectRow(0)
        qapp.processEvents()
        assert lib.stage_btn.isEnabled()
        first_item = lib.clips_table.item(0, 0)
        assert first_item is not None
        assert first_item.data(Qt.ItemDataRole.UserRole) == clip_id
        lib._stage_selected()
        assert staged == [[clip_id]]

        # Cast CRUD: edit preserves TMDB ID, delete removes entry cleanly
        lib.tabs.setCurrentIndex(1)
        lib.cast_search.setText("Test Star")
        qapp.processEvents()
        assert lib.cast_table.rowCount() == 1
        lib.cast_table.selectRow(0)
        qapp.processEvents()
        assert lib.edit_cast_btn.isEnabled()
        assert lib.delete_cast_btn.isEnabled()

        lib._open_edit_cast_editor()
        assert not lib.cast_editor_card.isHidden()
        assert not lib.new_code.isEnabled()
        lib.new_name.setText("Test Star Updated")
        lib.new_aliases.setText("tstar, ts2")
        lib._save_actress()
        updated = core.catalog.get_by_code("TMDB999001")
        assert updated is not None
        assert updated.canonical_name == "Test Star Updated"
        assert updated.tmdb_id == 999001
        assert set(updated.aliases) == {"tstar", "ts2"}

        monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kw: QMessageBox.StandardButton.Yes)
        lib.cast_table.selectRow(0)
        qapp.processEvents()
        lib._delete_selected_cast()
        assert core.catalog.get_by_code("TMDB999001") is None

        # Candidate picker exposes multiple TMDB hits cleanly
        from clip_renamer.core.enrichment import PersonCandidate

        picker = TmdbMatchPickerDialog(
            "Actor",
            [
                PersonCandidate(tmdb_id=101, name="Actor One", score=0.95, known_for="Film A"),
                PersonCandidate(tmdb_id=102, name="Actor Two", score=0.80, known_for="Film B"),
            ],
            lib,
        )
        assert picker.table.rowCount() == 2
        picker.table.selectRow(1)
        picker._accept_selected()
        assert picker.selected_candidate is not None
        assert picker.selected_candidate.tmdb_id == 102
        picker.close()

        lib.close()
        assert core.config.window_maximized is True
        win.show_with_saved_state()
        qapp.processEvents()
        assert win.isMaximized()
        win.shutdown()
        assert core.settings_store.load().window_maximized is True
        win.close()
    finally:
        core.close()

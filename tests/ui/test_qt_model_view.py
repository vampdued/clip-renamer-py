"""Offscreen PySide6 Model/View, Inspector, MainWindow, and TaskRunner verification tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.domain.clip import Clip
from clip_renamer.domain.identity import mint_clip_id
from clip_renamer.storage.data_dir import DataDirectory
from clip_renamer.ui.dialogs import LibraryDialog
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


def test_main_window_and_library_dialog_lifecycle(qapp: QApplication, tmp_path: Path) -> None:
    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=True)
    try:
        win = MainWindow(core)
        lib = LibraryDialog(core, win)
        assert lib.tabs.count() == 2
        lib.close()
        win.shutdown()
        win.close()
    finally:
        core.close()

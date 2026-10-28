"""tests/test_database_dialog.py — Tests for consolidated DatabaseManagerDialog and LibraryConnectionView."""

import sqlite3
import pytest
from PySide6.QtWidgets import QApplication

from database import ActivityRepository, ActressRepository, AppDatabase, ClipRepository, HistoryRepository
from tests.test_library_publisher import LIBRARY_SCHEMA
from ui.dialogs.database_dialog import DatabaseManagerDialog, LibraryConnectionView


app = QApplication.instance() or QApplication([])


@pytest.fixture
def test_db_env(tmp_path):
    db_file = tmp_path / "test_app.db"
    app_db = AppDatabase(db_file)
    clip_repo = ClipRepository(app_db)
    history_repo = HistoryRepository(app_db, clip_repo=clip_repo)
    activity_repo = ActivityRepository(app_db)
    actress_repo = ActressRepository(app_db)
    actress_repo.apply_codebook_entry("Samantha", {"code": "SAM", "aliases": ["Sam"]})

    return {
        "clip_repo": clip_repo,
        "history_repo": history_repo,
        "activity_repo": activity_repo,
        "actress_repo": actress_repo,
        "heroine_data": {"Samantha": {"code": "SAM", "aliases": ["Sam"]}},
        "tmp_path": tmp_path,
    }


def test_library_connection_view_unconfigured(tmp_path):
    view = LibraryConnectionView(library_path=None)
    assert "Not Configured" in view.status_pill.text()
    assert not view.clear_btn.isEnabled()
    assert not view.test_btn.isEnabled()


def test_library_connection_view_valid_sqlite(tmp_path):
    cat_path = tmp_path / "catalogue.sqlite"
    conn = sqlite3.connect(cat_path)
    conn.executescript(LIBRARY_SCHEMA)
    conn.execute("INSERT INTO titles (name, year, created_at, updated_at) VALUES ('Sample Movie', 2024, 1000, 1000)")
    conn.execute(
        "INSERT INTO scenes (title_id, title, video_path, created_at, updated_at) "
        "VALUES (1, 'Opening Scene', '/fake/path.mp4', 1000, 1000)"
    )
    conn.commit()
    conn.close()

    view = LibraryConnectionView(library_path=str(cat_path))
    assert view.status_pill.text() == "Connected"
    assert view.clear_btn.isEnabled()
    assert view.test_btn.isEnabled()
    assert "1" in view.metrics_info_label.text()


def test_database_manager_dialog_tabs_and_delegation(test_db_env):
    dlg = DatabaseManagerDialog(
        clip_repo=test_db_env["clip_repo"],
        history_repo=test_db_env["history_repo"],
        activity_repo=test_db_env["activity_repo"],
        heroine_data=test_db_env["heroine_data"],
        actress_repo=test_db_env["actress_repo"],
        initial_tab=0,
    )

    assert dlg.tabs.current_index() == 0
    assert dlg.stack.currentIndex() == 0

    # Switch to Performers tab
    dlg.tabs.set_current_index(1)
    assert dlg.stack.currentIndex() == 1
    assert hasattr(dlg, "actresses_view")
    assert "Samantha" in dlg.actresses_view.heroine_data

    # Switch to Library tab
    dlg.tabs.set_current_index(2)
    assert dlg.stack.currentIndex() == 2
    assert hasattr(dlg, "library_view")

    # Initial delegation states
    assert dlg.get_staged_records() == []
    assert not dlg.has_actress_changes()
    assert dlg.get_heroine_data() == test_db_env["heroine_data"]

    dlg.close()


def test_database_manager_initial_tab_deep_link(test_db_env):
    dlg_actresses = DatabaseManagerDialog(
        clip_repo=test_db_env["clip_repo"],
        history_repo=test_db_env["history_repo"],
        activity_repo=test_db_env["activity_repo"],
        heroine_data=test_db_env["heroine_data"],
        actress_repo=test_db_env["actress_repo"],
        initial_tab=1,
    )
    assert dlg_actresses.tabs.current_index() == 1
    assert dlg_actresses.stack.currentIndex() == 1
    dlg_actresses.close()

    dlg_lib = DatabaseManagerDialog(
        clip_repo=test_db_env["clip_repo"],
        history_repo=test_db_env["history_repo"],
        activity_repo=test_db_env["activity_repo"],
        heroine_data=test_db_env["heroine_data"],
        actress_repo=test_db_env["actress_repo"],
        initial_tab=2,
    )
    assert dlg_lib.tabs.current_index() == 2
    assert dlg_lib.stack.currentIndex() == 2
    dlg_lib.close()

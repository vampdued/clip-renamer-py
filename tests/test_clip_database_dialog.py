"""tests/test_clip_database_dialog.py — GUI component tests for ClipDatabaseDialog and PublishPreflightDialog."""

from __future__ import annotations

import os
import sys
import pytest
from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

app = QApplication.instance() or QApplication([])

from control_plane import build_control_plane_from_handles
from database.activity_repo import ActivityRepository
from database.clip_repo import CastMember, ClipRecordModel, ClipRepository
from database.connection import AppDatabase
from database.history_repo import HistoryRepository
from data_directory import DataDirectory
from library_publisher import PreflightCandidate, PublishPreflightReport
from ui.dialogs.clip_database_dialog import ClipDatabaseDialog
from ui.dialogs.publish_preflight_dialog import PublishPreflightDialog


@pytest.fixture
def dialog_env(tmp_path):
    """Sets up an isolated database with seeded clips and a local QThreadPool."""
    db_path = os.path.join(tmp_path, "test_clip_db.db")
    db = AppDatabase(db_path)
    clip_repo = ClipRepository(db)
    history_repo = HistoryRepository(db, clip_repo)
    activity_repo = ActivityRepository(db)

    # Seed 3 test clips
    c1 = clip_repo.upsert(
        ClipRecordModel(
            path=str(tmp_path / "clip1.mkv"),
            filename="Aravinda.Sametha.2018.Anaganaganaga.mkv",
            movie_title="Aravinda Sametha Veera Raghava",
            year="2018",
            scene_tag="Anaganaganaga",
            resolution="1080p",
            media_format="mkv",
            source="BDREMUX",
            cast=[CastMember(code="HN587", name="Pooja Hegde", tmdb_person_id=587753)],
            size_bytes=104857600,
        )
    )
    c2 = clip_repo.upsert(
        ClipRecordModel(
            path=str(tmp_path / "clip2.mkv"),
            filename="Aravinda.Sametha.2018.Peniviti.mkv",
            movie_title="Aravinda Sametha Veera Raghava",
            year="2018",
            scene_tag="Peniviti",
            resolution="1080p",
            media_format="mkv",
            source="WEB-DL",
            size_bytes=52428800,
        )
    )
    c3 = clip_repo.upsert(
        ClipRecordModel(
            path=str(tmp_path / "clip3.mp4"),
            filename="Ala.Vaikunthapurramuloo.2020.Samajavaragamana.mp4",
            movie_title="Ala Vaikunthapurramuloo",
            year="2020",
            scene_tag="Samajavaragamana",
            resolution="1080p",
            media_format="mp4",
            source="BDREMUX",
            cast=[CastMember(code="HN587", name="Pooja Hegde", tmdb_person_id=587753)],
            size_bytes=83886080,
        )
    )

    thread_pool = QThreadPool()
    thread_pool.setMaxThreadCount(2)

    plane = build_control_plane_from_handles(
        data_dir=DataDirectory(tmp_path / "data"),
        db=db,
        clip_repo=clip_repo,
        history_repo=history_repo,
        activity_repo=activity_repo,
        actor="user",
    )

    yield {
        "db": db,
        "clip_repo": clip_repo,
        "history_repo": history_repo,
        "activity_repo": activity_repo,
        "clips": [c1, c2, c3],
        "thread_pool": thread_pool,
        "plane": plane,
    }

    thread_pool.waitForDone(2000)
    db.close()


def test_clip_database_dialog_init_and_table_population(dialog_env):
    """Test dialog creation, layout initialization, and table population."""
    pool = dialog_env["thread_pool"]
    dlg = ClipDatabaseDialog(
        clip_repo=dialog_env["clip_repo"],
        history_repo=dialog_env["history_repo"],
        activity_repo=dialog_env["activity_repo"],
        thread_pool=pool,
        plane=dialog_env["plane"],
    )
    try:
        assert dlg.table.rowCount() == 3
        assert dlg.table.columnCount() == 9
        assert dlg.total_records_count == 3
        assert "Page 1 of 1 (3 total)" in dlg.page_label.text()

        # Check column values
        row0_title = dlg.table.item(0, 2).text()
        assert row0_title in ["Aravinda Sametha Veera Raghava", "Ala Vaikunthapurramuloo"]
    finally:
        dlg.cancel_token.set()
        dlg.close()
        pool.waitForDone(2000)


def test_clip_database_dialog_search_filter(dialog_env):
    """Test debounced search input filtering records."""
    pool = dialog_env["thread_pool"]
    dlg = ClipDatabaseDialog(
        clip_repo=dialog_env["clip_repo"],
        history_repo=dialog_env["history_repo"],
        activity_repo=dialog_env["activity_repo"],
        thread_pool=pool,
        plane=dialog_env["plane"],
    )
    try:
        dlg.search_input.setText("Samajavaragamana")
        # Trigger timeout directly to test search logic without waiting
        dlg._on_search_timer_timeout()

        assert dlg.table.rowCount() == 1
        assert dlg.table.item(0, 4).text() == "Samajavaragamana"
        assert dlg.table.item(0, 2).text() == "Ala Vaikunthapurramuloo"

        # Clear search
        dlg.search_input.setText("")
        dlg._on_search_timer_timeout()
        assert dlg.table.rowCount() == 3
    finally:
        dlg.cancel_token.set()
        dlg.close()
        pool.waitForDone(2000)


def test_clip_database_dialog_detail_drawer_and_save(dialog_env):
    """Test single row selection, form population, dirty tracking, and save commit."""
    pool = dialog_env["thread_pool"]
    dlg = ClipDatabaseDialog(
        clip_repo=dialog_env["clip_repo"],
        history_repo=dialog_env["history_repo"],
        activity_repo=dialog_env["activity_repo"],
        thread_pool=pool,
        plane=dialog_env["plane"],
    )
    try:
        # Row 0 is auto-selected on initial load
        assert dlg.empty_view.isHidden()
        assert not dlg.single_view.isHidden()
        assert dlg.selected_record is not None

        # Verify fields populated
        rec = dlg.selected_record
        assert dlg.title_input.text() == rec.movie_title
        assert dlg.scene_input.text() == rec.scene_tag
        assert dlg.dirty_state is False
        assert dlg.save_btn.isEnabled() is False

        # Edit scene tag
        dlg.scene_input.setText("UpdatedSceneTag")
        assert dlg.dirty_state is True
        assert dlg.save_btn.isEnabled() is True

        # Commit edit
        dlg.save_single_edit()
        assert dlg.dirty_state is False
        assert dlg.save_btn.isEnabled() is False

        # Verify updated in database
        updated_in_db = dialog_env["clip_repo"].get_by_path(rec.path)
        assert updated_in_db is not None
        assert updated_in_db.scene_tag == "UpdatedSceneTag"
        assert updated_in_db.revision == rec.revision + 1

        # Verify undo history row recorded
        edits = dialog_env["history_repo"].list_data_edits()
        assert len(edits) >= 1
        assert edits[0].operation == "clip.edit"
        assert edits[0].inverse["fields"]["scene"] == rec.scene_tag  # plane inverse keys are agent names
    finally:
        dlg.cancel_token.set()
        dlg.close()
        pool.waitForDone(2000)


def test_clip_database_dialog_multi_selection_mode(dialog_env):
    """Test multi-selection mode displays batch summary in detail drawer."""
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    pool = dialog_env["thread_pool"]
    dlg = ClipDatabaseDialog(
        clip_repo=dialog_env["clip_repo"],
        history_repo=dialog_env["history_repo"],
        activity_repo=dialog_env["activity_repo"],
        thread_pool=pool,
        plane=dialog_env["plane"],
    )
    try:
        # Select rows 0 and 1 using range selection
        dlg.table.setRangeSelected(QTableWidgetSelectionRange(0, 0, 1, dlg.table.columnCount() - 1), True)

        assert dlg.empty_view.isHidden()
        assert dlg.single_view.isHidden()
        assert not dlg.multi_view.isHidden()
        assert "clips selected" in dlg.multi_summary_label.text()
    finally:
        dlg.cancel_token.set()
        dlg.close()
        pool.waitForDone(2000)


def test_clip_database_dialog_staging_bridge(dialog_env):
    """Test staging selected records to hand off to the main window."""
    pool = dialog_env["thread_pool"]
    dlg = ClipDatabaseDialog(
        clip_repo=dialog_env["clip_repo"],
        history_repo=dialog_env["history_repo"],
        activity_repo=dialog_env["activity_repo"],
        thread_pool=pool,
        plane=dialog_env["plane"],
    )
    try:
        dlg.table.selectRow(0)
        dlg.stage_selected()

        staged = dlg.get_staged_records()
        assert len(staged) == 1
        assert staged[0].path == dlg.displayed_records[0].path
    finally:
        dlg.cancel_token.set()
        dlg.close()
        pool.waitForDone(2000)


def test_presence_badge_is_painted_by_the_stylesheet(dialog_env):
    """The pill must not carry its own stylesheet (it would leak onto the labels)."""
    dlg = ClipDatabaseDialog(
        clip_repo=dialog_env["clip_repo"],
        history_repo=dialog_env["history_repo"],
        activity_repo=dialog_env["activity_repo"],
        thread_pool=dialog_env["thread_pool"],
        plane=dialog_env["plane"],
    )
    try:
        for state, expected in ((True, "online"), (False, "offline"), (None, "unknown")):
            dlg._update_presence_badge(state)
            assert dlg.presence_badge.property("presence") == expected
            assert dlg.presence_badge.styleSheet() == ""
            assert dlg.presence_text.styleSheet() == ""
            assert not dlg.presence_dot.pixmap().isNull()
    finally:
        dlg.close()


def test_publish_preflight_dialog(dialog_env):
    """Test PublishPreflightDialog displays summary cards, candidates table, and buttons."""
    rec = dialog_env["clips"][0]
    candidate1 = PreflightCandidate(
        record=rec,
        action="create_title_and_scene",
        duplicate_pending=False,
    )
    candidate2 = PreflightCandidate(
        record=dialog_env["clips"][1],
        action="conflict_skip",
        conflict_reason="Target path conflict",
    )
    report = PublishPreflightReport(
        candidates=[candidate1, candidate2],
        total_ready=1,
        total_conflicts=1,
        total_adoptions=0,
    )

    dlg = PublishPreflightDialog(report)
    try:
        assert dlg.table.rowCount() == 2
        assert dlg.confirm_btn.isEnabled() is True

        # Check candidate actions in table
        assert dlg.table.item(0, 2).text() == "Create New"
        assert dlg.table.item(1, 2).text() == "Conflict (Skip)"
    finally:
        dlg.close()

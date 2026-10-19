"""Integration tests: the window autosaves, restores, and follows renames via .crproj."""

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from data_directory import DataDirectory
from database.history_repo import RenameBatchModel, RenameItemModel
from project_store import ProjectStore
from rename_engine import VideoFile


@pytest.fixture
def app_factory(tmp_path):
    """Builds windows on one Data Directory; probing and relink dialogs are stubbed."""
    from rename_app import ClipRenamerApp

    created = []

    def make(*, relink_decisions=({}, [])):
        window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
        window._queue_probe_batch = lambda filepaths: None
        window._resolve_missing_clips = lambda missing: relink_decisions
        window._restore_last_project()  # run the deferred startup immediately
        created.append(window)
        return window

    yield make
    for window in created:
        window.close()


def _add_clip(window, path, *, movie="Round Trip", heroines=None):
    video = VideoFile(str(path))
    video.movie_name = movie
    if heroines:
        video.heroines = list(heroines)
    window.table_controller.add_video(video)
    return video


def test_autosave_and_reopen_round_trip(app_factory, tmp_path):
    clip = tmp_path / "Raw Clip 2020.mkv"
    clip.write_bytes(b"0123456789")

    window = app_factory()
    assert window.project_session.is_scratch
    _add_clip(window, clip, heroines=["Alice"])
    window.search_edit.setText("round")
    window._apply_project_recipe(
        {"collision_strategy": "suffix", "generate_nfo": False, "template_preset": "Canonical (Default)"}
    )
    window.save_project()

    project_path = window.project_session.path
    assert project_path and os.path.exists(project_path)
    stored = ProjectStore(project_path).load()
    assert stored.recipe["collision_strategy"] == "suffix"
    assert stored.recipe["generate_nfo"] is False
    assert stored.view["filter_text"] == "round"
    assert stored.clips[0]["movie_name"] == "Round Trip"
    assert stored.clips[0]["heroines"] == ["Alice"]
    assert stored.clips[0]["file_size"] == 10

    window.close()

    reopened = app_factory()
    assert reopened.last_project_path == project_path
    clips = reopened.table_controller.clips
    assert len(clips) == 1
    assert clips[0].filepath == str(clip)
    assert clips[0].movie_name == "Round Trip"
    assert clips[0].heroines == ["Alice"]
    assert clips[0].missing is False
    assert reopened.collision_strategy == "suffix"
    assert reopened.generate_nfo is False
    assert reopened.search_edit.text() == "round"
    assert "Scratch Session" in reopened.windowTitle()


def test_debounced_autosave_writes_scratch_without_explicit_save(app_factory, tmp_path):
    from PySide6.QtTest import QTest

    clip = tmp_path / "Debounce.mkv"
    clip.write_bytes(b"x")

    window = app_factory()
    _add_clip(window, clip, movie="Debounced")
    QTest.qWait(1600)  # longer than the 1.2 s project autosave debounce

    stored = ProjectStore(window.project_session.scratch_path()).load()
    assert [c["movie_name"] for c in stored.clips] == ["Debounced"]


def test_reopen_follows_renames_recorded_after_save(app_factory, tmp_path):
    original = tmp_path / "Original 2021.mkv"
    original.write_bytes(b"1234567890")
    renamed = tmp_path / "Original 2021 renamed.mkv"

    window = app_factory()
    _add_clip(window, original, movie="Follow Me")
    window.save_project()
    window.close()

    # The file is renamed by something else (the CLI/MCP or the user), and the
    # rename lands in history after the project was saved.
    os.rename(original, renamed)
    batch = RenameBatchModel(
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"),
        total_files=1,
        items=[RenameItemModel(src_path=str(original), dst_path=str(renamed), status="success")],
    )
    window.history_repo.record_batch(batch)

    reopened = app_factory()
    clips = reopened.table_controller.clips
    assert [clip.filepath for clip in clips] == [str(renamed)]
    assert clips[0].missing is False
    assert clips[0].movie_name == "Follow Me"


def test_new_project_resets_and_archives_the_scratch(app_factory, tmp_path):
    clip = tmp_path / "Archived.mkv"
    clip.write_bytes(b"x")

    window = app_factory()
    _add_clip(window, clip, movie="Archived Movie")
    window.save_project()

    window.new_project()
    assert window.table_controller.row_count() == 0
    assert window.project_session.is_scratch

    backup = os.path.join(window.project_session.projects_dir, "scratch-backup.crproj")
    assert os.path.exists(backup)
    assert ProjectStore(backup).load().clips[0]["path"] == str(clip)


def test_keep_as_missing_clips_fail_planning_with_a_clear_status(app_factory, tmp_path):
    clip = tmp_path / "Vanishing.mkv"
    clip.write_bytes(b"x")

    window = app_factory()
    _add_clip(window, clip, movie="Vanishing")
    window.save_project()
    window.close()

    os.remove(clip)  # the file disappears while the project still lists it

    reopened = app_factory()
    clips = reopened.table_controller.clips
    assert len(clips) == 1
    assert clips[0].missing is True

    plan = reopened.rename_engine.plan_batch(clips, options=reopened._rename_options())
    assert plan.items[0].status == "missing"
    assert plan.pending_items == []
    assert plan.missing_count == 1

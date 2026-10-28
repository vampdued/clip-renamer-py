"""Integration tests: explicit-save project lifecycle, dirty prompts, and recovery."""

import os
import sys
import time

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from data_directory import DataDirectory
from database.history_repo import RenameBatchModel, RenameItemModel
from project_store import ProjectData, ProjectStore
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
        window._maybe_offer_recovery()  # run the deferred startup immediately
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
    video.media_info = {
        "resolution": "1080p",
        "duration": "00:01:00",
        "video_codec": "h264",
        "media_format": "SDR",
    }
    window.table_controller.add_video(video)
    return video


def _stub_prompt_click(monkeypatch, label):
    """Answer the unsaved-changes prompt by clicking the named button."""
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)

    def clicked(self):
        for button in self.buttons():
            if button.text() == label:
                return button
        return self.buttons()[0] if self.buttons() else None

    monkeypatch.setattr(QMessageBox, "clickedButton", clicked)


def _stub_save_dialog(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(path), "")))


def test_launch_is_blank_and_save_as_then_reopen_restores_the_snapshot(app_factory, tmp_path, monkeypatch):
    clip = tmp_path / "Raw Clip 2020.mkv"
    clip.write_bytes(b"0123456789")
    project_path = tmp_path / "Saved Project.crproj"

    window = app_factory()
    # Every launch is a fresh untitled session — nothing auto-reopens.
    assert window.table_controller.row_count() == 0
    assert window.project_session.path is None
    assert window.project_session.is_dirty is False
    assert "Untitled" in window.windowTitle()

    _add_clip(window, clip, heroines=["Alice"])
    assert window.project_session.is_dirty is True
    assert "Untitled *" in window.windowTitle()  # the title marks unsaved work

    window.search_edit.setText("round")
    window._apply_project_recipe(
        {"collision_strategy": "suffix", "generate_nfo": False, "template_preset": "Canonical (Default)"}
    )

    _stub_save_dialog(monkeypatch, project_path)
    window.save_project()  # Ctrl+S: an untitled session routes through Save As

    assert window.project_session.path == os.path.abspath(str(project_path))
    assert window.project_session.is_dirty is False
    assert "*" not in window.windowTitle()
    stored = ProjectStore(str(project_path)).load()
    assert stored.recipe["collision_strategy"] == "suffix"
    assert stored.recipe["generate_nfo"] is False
    assert stored.view["filter_text"] == "round"
    assert stored.clips[0]["movie_name"] == "Round Trip"
    assert stored.clips[0]["heroines"] == ["Alice"]
    assert stored.clips[0]["file_size"] == 10
    assert stored.clips[0]["media_info"]["resolution"] == "1080p"

    # Browsing after the save never re-dirties the session.
    window.search_edit.setText("")
    window.table_controller.set_sort_state(0, 1)
    assert window.project_session.is_dirty is False

    window.close()  # clean close: no prompt, no recovery sidecar
    assert not os.path.exists(window.project_session.recovery_path)

    # A fresh launch stays blank; opening the project explicitly restores it.
    reopened = app_factory()
    assert reopened.table_controller.row_count() == 0
    assert reopened.project_session.path is None

    probes = []
    reopened._queue_probe_batch = lambda filepaths: probes.extend(filepaths)
    reopened._open_project_path(str(project_path))

    clips = reopened.table_controller.clips
    assert len(clips) == 1
    assert clips[0].filepath == str(clip)
    assert clips[0].movie_name == "Round Trip"
    assert clips[0].heroines == ["Alice"]
    assert clips[0].missing is False
    assert clips[0].media_info["resolution"] == "1080p"  # displayed exactly as saved
    assert probes == []  # stored data is authoritative on open
    assert reopened.collision_strategy == "suffix"
    assert reopened.generate_nfo is False
    assert reopened.search_edit.text() == "round"
    assert reopened.project_session.is_dirty is False  # opening is not an edit
    assert "Saved Project" in reopened.windowTitle()
    assert "*" not in reopened.windowTitle()


def test_unsaved_changes_prompt_flows(app_factory, tmp_path, monkeypatch):
    clip = tmp_path / "Prompt.mkv"
    clip.write_bytes(b"x")
    target = tmp_path / "Prompted Save.crproj"

    window = app_factory()
    _add_clip(window, clip)
    assert window.project_session.is_dirty is True

    # Cancel aborts the action: the working set survives.
    _stub_prompt_click(monkeypatch, "Cancel")
    window.new_project()
    assert window.table_controller.row_count() == 1
    assert window.project_session.is_dirty is True

    # Don't Save abandons the work and starts the fresh session.
    _stub_prompt_click(monkeypatch, "Don't Save")
    window.new_project()
    assert window.table_controller.row_count() == 0
    assert window.project_session.path is None
    assert window.project_session.is_dirty is False
    assert not os.path.exists(window.project_session.recovery_path)

    # Save routes an untitled session through Save As, then proceeds.
    _add_clip(window, clip)
    _stub_save_dialog(monkeypatch, target)
    _stub_prompt_click(monkeypatch, "Save")
    window.new_project()
    assert window.table_controller.row_count() == 0
    assert [c["path"] for c in ProjectStore(str(target)).load().clips] == [str(clip)]


def test_close_prompts_on_dirty_work_and_cancel_keeps_the_window(app_factory, tmp_path, monkeypatch):
    clip = tmp_path / "Close Me.mkv"
    clip.write_bytes(b"x")

    window = app_factory()
    _add_clip(window, clip)

    _stub_prompt_click(monkeypatch, "Cancel")
    window.close()
    assert window._closing is False  # the window stayed alive
    assert window.project_session.is_dirty is True

    _stub_prompt_click(monkeypatch, "Don't Save")
    window.close()
    assert window._closing is True
    assert window.project_session.is_dirty is False
    assert not os.path.exists(window.project_session.recovery_path)


def test_recovery_offer_restores_the_crashed_session_with_identity(app_factory, tmp_path, monkeypatch):
    clip = tmp_path / "Crash.mkv"
    clip.write_bytes(b"x")
    clip2 = tmp_path / "Crash 2.mkv"
    clip2.write_bytes(b"y")
    project_path = tmp_path / "Crashed Project.crproj"

    crashed = app_factory()
    _add_clip(crashed, clip, movie="Saved State")
    _stub_save_dialog(monkeypatch, project_path)
    crashed.save_project()

    _add_clip(crashed, clip2, movie="Unsaved Work")  # staged but never saved
    crashed.project_session._write_recovery()  # the warm sidecar
    crashed.project_session._release()  # the process dies; the OS drops its lock

    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    fresh = app_factory()  # startup offers the sidecar; here the user accepts

    assert [v.movie_name for v in fresh.table_controller.clips] == ["Saved State", "Unsaved Work"]
    assert fresh.project_session.path == os.path.abspath(str(project_path))
    assert fresh.project_session.is_dirty is True  # nothing written until Ctrl+S
    assert "Crashed Project *" in fresh.windowTitle()
    assert not os.path.exists(fresh.project_session.recovery_path)

    fresh.save_project()  # Ctrl+S overwrites the project in place
    assert fresh.project_session.is_dirty is False
    stored = ProjectStore(str(project_path)).load()
    assert [c["movie_name"] for c in stored.clips] == ["Saved State", "Unsaved Work"]


def test_recovery_offer_can_be_declined(app_factory, tmp_path, monkeypatch):
    window = app_factory()
    sidecar = window.project_session.recovery_path
    ProjectStore(sidecar).save(ProjectData(clips=[{"path": str(tmp_path / "gone.mkv")}]))

    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.No))
    window._maybe_offer_recovery()

    assert window.table_controller.row_count() == 0
    assert window.project_session.path is None
    assert not os.path.exists(sidecar)


def test_recipe_and_field_changes_mark_dirty_but_browsing_does_not(app_factory, tmp_path, monkeypatch):
    clip = tmp_path / "Dirty Rules.mkv"
    clip.write_bytes(b"x")
    project_path = tmp_path / "Dirty Rules.crproj"

    window = app_factory()
    video = _add_clip(window, clip)
    _stub_save_dialog(monkeypatch, project_path)
    window.save_project()
    assert window.project_session.is_dirty is False

    window.search_edit.setText("dirty")  # browsing…
    window.table_controller.set_sort_state(1, 1)
    assert window.project_session.is_dirty is False

    window.set_collision_strategy("skip")  # …but recipe changes are content
    assert window.project_session.is_dirty is True

    window.project_session.clear_dirty()
    before = window._snapshot_fields(video)
    video.movie_name = "Typed By Hand"
    window._record_field_changes([(video, before, window._snapshot_fields(video))], "Movie edit")
    assert window.project_session.is_dirty is True


def test_probe_results_never_dirty_a_saved_project(app_factory, tmp_path, monkeypatch):
    clip = tmp_path / "Probed.mkv"
    clip.write_bytes(b"x")
    project_path = tmp_path / "Probed.crproj"

    window = app_factory()
    _add_clip(window, clip, movie="Probed")
    _stub_save_dialog(monkeypatch, project_path)
    window.save_project()
    assert window.project_session.is_dirty is False

    window._pending_probe_jobs = 1
    window._batch_background_errors = []
    window._batch_background_warnings = []
    window._on_async_probe_complete(
        {
            "filepath": str(clip),
            "media_info": {"resolution": "2160p", "video_codec": "h265"},
            "thumbnail_path": None,
            "errors": [],
            "warnings": [],
        }
    )

    assert window.table_controller.clips[0].media_info["resolution"] == "2160p"
    assert window.project_session.is_dirty is False  # fresh probe data never saves itself


def test_open_follows_renames_recorded_after_save(app_factory, tmp_path, monkeypatch):
    original = tmp_path / "Original 2021.mkv"
    original.write_bytes(b"1234567890")
    renamed = tmp_path / "Original 2021 renamed.mkv"
    project_path = tmp_path / "Renamed Clips.crproj"

    window = app_factory()
    video = _add_clip(window, original, movie="Follow Me")
    video.original_basename_no_ext = "import-time name"
    _stub_save_dialog(monkeypatch, project_path)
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
    reopened._open_project_path(str(project_path))
    clips = reopened.table_controller.clips
    assert [clip.filepath for clip in clips] == [str(renamed)]
    assert clips[0].missing is False
    assert clips[0].movie_name == "Follow Me"
    # Following the rename moves the path; the persisted, filename-divergent
    # import-time provenance must survive the save -> reopen -> follow trip.
    assert clips[0].original_basename_no_ext == "import-time name"


def test_open_refreshes_provenance_when_relinking_to_a_different_file(app_factory, tmp_path, monkeypatch):
    original = tmp_path / "Original Name.mkv"
    original.write_bytes(b"1234567890")
    replacement = tmp_path / "Replacement Name.mkv"
    replacement.write_bytes(b"1234567890")
    project_path = tmp_path / "Relinked.crproj"

    window = app_factory()
    video = _add_clip(window, original, movie="Relink Me")
    video.original_basename_no_ext = "import-time name"
    _stub_save_dialog(monkeypatch, project_path)
    window.save_project()
    window.close()
    os.remove(original)

    reopened = app_factory()
    seen_provenance = []

    def resolve(missing):
        seen_provenance.extend(clip.original_basename_no_ext for clip, _size in missing)
        return {str(original): str(replacement)}, []

    reopened._resolve_missing_clips = resolve
    reopened._open_project_path(str(project_path))
    clips = reopened.table_controller.clips
    assert [clip.filepath for clip in clips] == [str(replacement)]
    # The divergent value survived save -> reopen, then relinking replaced it.
    assert seen_provenance == ["import-time name"]
    assert clips[0].original_basename_no_ext == "Replacement Name"


def test_keep_as_missing_clips_fail_planning_with_a_clear_status(app_factory, tmp_path, monkeypatch):
    clip = tmp_path / "Vanishing.mkv"
    clip.write_bytes(b"x")
    project_path = tmp_path / "Vanishing.crproj"

    window = app_factory()
    _add_clip(window, clip, movie="Vanishing")
    _stub_save_dialog(monkeypatch, project_path)
    window.save_project()
    window.close()

    os.remove(clip)  # the file disappears while the project still lists it

    reopened = app_factory()
    reopened._open_project_path(str(project_path))  # the relink stub keeps every clip
    clips = reopened.table_controller.clips
    assert len(clips) == 1
    assert clips[0].missing is True

    plan = reopened.rename_engine.plan_batch(clips, options=reopened._rename_options())
    assert plan.items[0].status == "missing"
    assert plan.pending_items == []
    assert plan.missing_count == 1


def test_untitled_empty_session_recipe_changes_never_mark_dirty(app_factory):
    """Changing template preset or settings on an empty untitled workspace stays clean."""
    window = app_factory()
    assert window.project_session.path is None
    assert window.table_controller.row_count() == 0
    assert window.project_session.is_dirty is False

    # Switching presets on empty table must not dirty untitled session
    presets = list(window.all_naming_presets.keys())
    alt_preset = presets[1] if len(presets) > 1 else presets[0]
    window._on_preset_changed(alt_preset)
    assert window.project_session.is_dirty is False
    assert "*" not in window.windowTitle()

    # Changing collision strategy must not dirty untitled session
    window.set_collision_strategy("overwrite")
    assert window.project_session.is_dirty is False
    assert "*" not in window.windowTitle()


def test_untitled_session_clearing_all_clips_resets_dirty(app_factory, tmp_path):
    """Adding clips dirties untitled session; clearing them all reverts dirty state."""
    clip = tmp_path / "Temporary.mkv"
    clip.write_bytes(b"x")

    window = app_factory()
    assert window.project_session.is_dirty is False

    _add_clip(window, clip)
    assert window.project_session.is_dirty is True
    assert "Untitled *" in window.windowTitle()

    # Clear all clips
    window.table_controller.clear()
    assert window.project_session.is_dirty is False
    assert "*" not in window.windowTitle()

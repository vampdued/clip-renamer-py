"""tests/test_working_set_undo.py — GUI regression tests for copilot working-set update & undo integration."""

import os
import sys
import threading
import time

import pytest
from PySide6.QtWidgets import QApplication, QDialog

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from data_directory import DataDirectory
from database.activity_repo import ActivityEvent
from rename_app import ClipRenamerApp, VideoFile

app = QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path):
    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    win._queue_probe_batch = lambda filepaths: None
    yield win
    win.close()


def _add_clip(win, path: str, clip_id: str = "cr_testclip01", movie: str = "Original Movie", year: str = "2020"):
    video = VideoFile(path)
    video.clip_id = clip_id
    video.movie_name = movie
    video.year = year
    video.source = "WEB-DL"
    video.heroines = ["Original Actress"]
    video.scene_tag = "Scene 1"
    video.media_info = {"resolution": "1080p", "media_format": "AVC"}
    win._add_video_to_table(video)
    return video


def test_apply_working_set_update_success_and_undo(window):
    """apply_working_set_update updates fields, updates proposed name, and supports Ctrl+Z undo/redo."""
    v1 = _add_clip(window, "C:/videos/clip1.mp4", clip_id="cr_1111111111", movie="Old Movie", year="2021")

    updates = [
        {
            "clip_id": "cr_1111111111",
            "movie": "New Copilot Movie",
            "year": "2024",
            "source": "BDREMUX",
            "heroines": ["Heroine One", "Heroine Two"],
            "scene": "Climax",
            "tmdb_movie_id": 99999,
        }
    ]

    res = window.apply_working_set_update(updates, preserve_focused=True)
    assert res["status"] == "success"
    assert res["updated_count"] == 1
    assert res["preserved_conflicts"] == []
    assert res["unmatched_items"] == []

    # Verify updated values on VideoFile
    assert v1.movie_name == "New Copilot Movie"
    assert v1.year == "2024"
    assert v1.source == "BDREMUX"
    assert v1.heroines == ["Heroine One", "Heroine Two"]
    assert v1.scene_tag == "Climax"
    assert v1.tmdb_movie_id == 99999
    assert window.undo_stack.can_undo is True

    # Undo
    window.undo_session_command()
    assert v1.movie_name == "Old Movie"
    assert v1.year == "2021"
    assert v1.source == "WEB-DL"
    assert v1.heroines == ["Original Actress"]
    assert v1.scene_tag == "Scene 1"

    # Redo
    window.redo_session_command()
    assert v1.movie_name == "New Copilot Movie"
    assert v1.year == "2024"
    assert v1.source == "BDREMUX"


def test_apply_working_set_focus_protection(window):
    """When a clip has focused input in inspector, preserve_focused=True skips it."""
    v1 = _add_clip(window, "C:/videos/clip_focus.mp4", clip_id="cr_2222222222", movie="Original Focused", year="2022")

    # Show window and activate for focus handling in headless
    window.show()
    window.activateWindow()
    app.processEvents()

    # Bind clip and focus movie edit field
    window.inspector_panel.bind([v1])
    window.inspector_panel.movie_edit.setFocus()
    app.processEvents()
    assert window.inspector_panel.is_editing_clip(v1) is True

    # Attempt update with preserve_focused=True
    updates = [{"clip_id": "cr_2222222222", "movie": "Should Not Overwrite"}]
    res = window.apply_working_set_update(updates, preserve_focused=True)
    assert res["preserved_conflicts"] == ["cr_2222222222"]
    assert v1.movie_name == "Original Focused"

    # Now attempt with preserve_focused=False
    res_force = window.apply_working_set_update(updates, preserve_focused=False)
    assert res_force["preserved_conflicts"] == []
    assert res_force["updated_count"] == 1
    assert v1.movie_name == "Should Not Overwrite"


def test_apply_working_set_unmatched_items(window):
    """Unmatched items by clip_id or path are reported in unmatched_items list."""
    res = window.apply_working_set_update(
        [
            {"clip_id": "cr_nonexistent_id", "movie": "Ghost Movie"},
            {"path": "C:/nonexistent/file.mp4", "movie": "Ghost Movie 2"},
        ]
    )
    assert res["status"] == "success"
    assert res["updated_count"] == 0
    assert "cr_nonexistent_id" in res["unmatched_items"]
    assert "C:/nonexistent/file.mp4" in res["unmatched_items"]


def test_serve_working_set_update_modal_rejection(window, monkeypatch):
    """When a modal dialog is active, working_set_update slot aborts with gui_busy."""
    mock_modal = QDialog()
    monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: mock_modal))

    holder = {}
    done = threading.Event()
    window._serve_working_set_update_request(
        updates=[{"clip_id": "cr_test", "movie": "Busy"}],
        preserve_focused=True,
        deadline=time.monotonic() + 2.0,
        holder=holder,
        done=done,
    )

    assert done.is_set()
    assert "error" in holder
    assert holder["error"]["code"] == "gui_busy"


def test_serve_working_set_update_deadline_expired(window):
    """When deadline has passed before slot execution, slot aborts with timeout."""
    holder = {}
    done = threading.Event()
    window._serve_working_set_update_request(
        updates=[{"clip_id": "cr_test", "movie": "Late"}],
        preserve_focused=True,
        deadline=time.monotonic() - 1.0,  # Expired
        holder=holder,
        done=done,
    )

    assert done.is_set()
    assert "error" in holder
    assert holder["error"]["code"] == "timeout"


def test_get_working_set_state(window):
    """get_working_set_state serializes active table clips and project metadata."""
    _add_clip(window, "C:/videos/clip_state1.mp4", clip_id="cr_state00001", movie="Alpha Movie", year="2020")
    _add_clip(window, "C:/videos/clip_state2.mp4", clip_id="cr_state00002", movie="Beta Movie", year="2021")

    state = window.get_working_set_state()
    assert state["total_count"] == 2
    assert len(state["clips"]) == 2
    assert state["clips"][0]["clip_id"] == "cr_state00001"
    assert state["clips"][0]["movie"] == "Alpha Movie"
    assert state["clips"][1]["clip_id"] == "cr_state00002"
    assert state["clips"][1]["movie"] == "Beta Movie"

    # Test filtering by paths
    filtered = window.get_working_set_state(paths=["C:/videos/clip_state2.mp4"])
    assert filtered["total_count"] == 2  # Total in working set
    assert len(filtered["clips"]) == 1
    assert filtered["clips"][0]["clip_id"] == "cr_state00002"


def test_copilot_update_records_exactly_one_row_and_poll_skips_it(window, monkeypatch):
    """Undo-migration Step 4: the GUI row is the sanctioned single writer.

    One bridge application yields exactly one gui.copilot_update row, and
    the poll still skips it — for the recorded row itself and for a
    remote-shaped copy, so the skip rests on the operation name, not on
    the own-instance rule (which does not apply to actor "copilot").
    """
    v1 = _add_clip(window, "C:/videos/clip1.mp4", clip_id="cr_1111111111", movie="Old Movie", year="2021")
    res = window.apply_working_set_update(
        [{"clip_id": "cr_1111111111", "movie": "New Copilot Movie"}], preserve_focused=True
    )
    assert res["status"] == "success"
    assert v1.movie_name == "New Copilot Movie"

    rows = [e for e in window.activity_repo.since(0) if e.operation == "gui.copilot_update"]
    assert len(rows) == 1
    row = rows[0]
    assert row.actor == "copilot"
    assert row.affected.get("clip_ids") == ["cr_1111111111"]
    assert row.affected.get("paths") == ["C:/videos/clip1.mp4"]

    calls = []
    monkeypatch.setattr(window, "_handle_remote_activity_event", calls.append)
    window._poll_apply_rescan(row)
    window._poll_apply_rescan(
        ActivityEvent(
            actor="copilot",
            operation="gui.copilot_update",
            summary="test",
            instance_id="some-other-window",
            affected=dict(row.affected),
        )
    )
    assert calls == []

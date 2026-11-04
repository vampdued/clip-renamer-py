"""tests/test_session_field_undo.py — Undo-migration Step 3: field-edit undo via data-edit ops.

Pins (decided policy):
- A record-backed field undo goes through ``op_undo_data_edit`` + hydrate,
  so the RECORD is restored, not just the table.
- A stack-order refusal falls back to the memory applier PLUS a visible
  warning — divergence disclosed, never silent.
- Bulk undo is per-clip with a SINGLE warning for all failures, mirroring
  how bulk edit presents partial saves. Never force-undo.
- No data-edit row (cell edits, record-less clips) → memory applier,
  exactly as today.
- Redo round-trips through the new ``op_redo_data_edit`` from the stored
  forward payloads — ``op_undo``'s contract untouched.
"""

import os
import sys

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import op_clip_edit, op_undo_data_edit
from data_directory import DataDirectory
from database.clip_repo import ClipRecordModel
from rename_app import ClipRenamerApp, VideoFile
from ui.controllers.undo_commands import ClipFieldsCommand, ClipFieldState

app = QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path):
    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    win._queue_probe_batch = lambda filepaths: None
    yield win
    win.close()


@pytest.fixture
def warnings(monkeypatch):
    """Captured QMessageBox.warning calls as (title, text) pairs."""
    seen = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *a, **k: seen.append((a[1], a[2])) or QMessageBox.StandardButton.Ok),
    )
    return seen


def _seed(win, tmp_path, name, title):
    """A table clip aligned with its record (via the production hydrate)."""
    path = tmp_path / name
    path.write_text("x")
    video = VideoFile(str(path))
    video.media_info = {"resolution": "1080p"}
    win._add_video_to_table(video)
    win.clip_repo.upsert(
        ClipRecordModel(
            path=str(path),
            filename=name,
            movie_title=title,
            year="2019",
            scene_tag="Scene",
            source="WEB-DL",
        )
    )
    win.metadata_reconciler.hydrate(video, win.clip_repo.get_by_path(str(path)))
    return video


def _inspector_edit(win, video, **values):
    """One inspector write + its session command, exactly as update_selected_from_form does."""
    before = win._snapshot_fields(video)
    win._apply_clip_fields(video, values)
    after = win._snapshot_fields(video)
    ok, error, edit_id = win._write_inspector_edit(video, before, after)
    assert ok, error
    changed = win._changed_fields(before, win._snapshot_fields(video))
    assert changed
    win._record_field_changes(
        [(video, {n: before[n] for n in changed}, changed)],
        "Inspector edit",
        data_edit_ids=[edit_id],
    )
    return edit_id


def _title(win, video):
    return win.clip_repo.get_by_path(video.filepath).movie_title


def test_field_undo_restores_record_and_redo_reapplies(window, tmp_path, warnings):
    video = _seed(window, tmp_path, "a.mkv", "Stored Title")
    edit_id = _inspector_edit(window, video, movie="New Title")
    assert _title(window, video) == "New Title"
    assert video.movie_name == "New Title"

    window.undo_session_command()
    assert _title(window, video) == "Stored Title"  # the record, not just the table
    assert video.movie_name == "Stored Title"
    assert warnings == []
    assert window.undo_stack.can_redo
    assert window.history_repo.get_data_edit(edit_id).is_undone is True

    window.redo_session_command()
    assert _title(window, video) == "New Title"
    assert video.movie_name == "New Title"
    assert warnings == []
    assert window.history_repo.get_data_edit(edit_id).is_undone is False
    redos = [e for e in window.activity_repo.since(0) if e.operation == "redo"]
    assert any(e.details.get("data_edit_id") == edit_id for e in redos)


def test_stack_order_refusal_falls_back_to_memory_with_warning(window, tmp_path, warnings):
    video = _seed(window, tmp_path, "a.mkv", "Stored Title")
    edit_id = _inspector_edit(window, video, movie="Middle Title")
    # A newer edit on top (another window / copilot): op-level, no session command.
    record = window.clip_repo.get_by_path(video.filepath)
    op_clip_edit(
        window._build_plane(),
        src=video.filepath,
        expected_revision=record.revision,
        fields={"title": "Newest Title"},
        confirmed=True,
    )
    assert _title(window, video) == "Newest Title"

    window.undo_session_command()
    assert _title(window, video) == "Newest Title"  # refused, never force-undone
    assert video.movie_name == "Stored Title"  # table fell back to memory
    assert window.history_repo.get_data_edit(edit_id).is_undone is False
    assert len(warnings) == 1
    title, text = warnings[0]
    assert "record" in text.lower()
    assert "a.mkv" in text  # the refused clip, named like bulk-edit failures


def test_bulk_undo_partial_single_warning(window, tmp_path, warnings):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    b = _seed(window, tmp_path, "b.mkv", "B Title")
    changes, ids = [], []
    for video, new in ((a, "A2"), (b, "B2")):
        before = window._snapshot_fields(video)
        window._apply_clip_fields(video, {"movie": new})
        after = window._snapshot_fields(video)
        ok, error, edit_id = window._write_inspector_edit(video, before, after)
        assert ok, error
        changed = window._changed_fields(before, window._snapshot_fields(video))
        changes.append((video, {n: before[n] for n in changed}, changed))
        ids.append(edit_id)
    window._record_field_changes(changes, "Bulk edit (2 clips)", data_edit_ids=ids)
    # Newer edit on top of B only.
    record_b = window.clip_repo.get_by_path(b.filepath)
    op_clip_edit(
        window._build_plane(),
        src=b.filepath,
        expected_revision=record_b.revision,
        fields={"title": "B Newest"},
        confirmed=True,
    )

    window.undo_session_command()
    assert _title(window, a) == "A Title"  # reverted via the op
    assert a.movie_name == "A Title"
    assert _title(window, b) == "B Newest"  # refused, record kept
    assert b.movie_name == "B Title"  # table fell back
    assert len(warnings) == 1  # ONE warning for the whole bulk


def test_record_less_edit_undo_stays_memory_only(window, tmp_path, warnings):
    path = tmp_path / "free.mkv"
    path.write_text("x")
    video = VideoFile(str(path))
    video.media_info = {"resolution": "1080p"}
    window._add_video_to_table(video)
    before_title = window._snapshot_fields(video)["movie"]
    window._push_command(
        ClipFieldsCommand(
            label="Movie edit",
            before=[ClipFieldState(video, {"movie": before_title})],
            after=[ClipFieldState(video, {"movie": "Edited"})],
            applier=window._apply_clip_fields,
        )
    )
    window._apply_clip_fields(video, {"movie": "Edited"})
    assert video.movie_name == "Edited"

    window.undo_session_command()
    assert video.movie_name == before_title
    assert warnings == []
    assert window.history_repo.list_data_edits() == []

    window.redo_session_command()
    assert video.movie_name == "Edited"


def test_undo_of_already_undone_edit_hydrates_without_warning(window, tmp_path, warnings):
    video = _seed(window, tmp_path, "a.mkv", "Stored Title")
    edit_id = _inspector_edit(window, video, movie="New Title")
    # Undone out-of-band (History dialog / MCP); this window's memory still shows the edit.
    op_undo_data_edit(window._build_plane(), edit_id, confirmed=True)
    assert _title(window, video) == "Stored Title"
    assert video.movie_name == "New Title"

    window.undo_session_command()
    assert video.movie_name == "Stored Title"  # hydrated from the record
    assert warnings == []

"""tests/test_undo_cross_seam.py — Phase 1 pin (F-119): session undo vs data-edit undo.

test_undo_app.py proves external *rename batches* join/drop from the GUI
UndoStack, and test_phase7 covers op_undo_data_edit — but nothing ever
performs clip.edit/codebook.edit via the control plane and then asserts the
GUI session stack's resulting state (or the reverse). These two undo
mechanisms must never double-apply or silently diverge on one record.

Pinned behavior (current, deliberate seam):
- an MCP data edit does NOT join the session UndoStack (the poll only
  rebuilds history + Phase-4 rescans paths); Ctrl+Z stays a no-op for it.
- the GUI History-dialog path (_undo_data_edit_entry -> op_undo_data_edit)
  restores values AND the revision token, never touches the session stack,
  and the plane refuses a second undo of the same edit (AlreadyUndoneError).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from control_plane import (
    ACTOR_MCP,
    AlreadyUndoneError,
    build_control_plane,
    op_clip_edit,
    op_undo_data_edit,
)
from data_directory import DataDirectory
from database.clip_repo import ClipRecordModel
from rename_app import ClipRenamerApp

CLIP_PATH = "/tmp/xseam_a.mp4"


@pytest.fixture
def window(tmp_path):
    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    # main() sets this after _register_gui_instance; tests simulate it.
    win.gui_instance_id = "gui-1"
    win._queue_probe_batch = lambda filepaths: None
    yield win
    win.close()


def _seed_record(window):
    window.clip_repo.upsert(ClipRecordModel(path=CLIP_PATH, movie_title="Original"))
    return window.clip_repo.get_by_path(CLIP_PATH)


def _mcp_edit(window, record_id, revision, title):
    """One confirmed MCP-side clip.edit on the window's data dir. Returns the op result."""
    plane = build_control_plane(data_dir=window.data_dir, actor=ACTOR_MCP)
    try:
        return op_clip_edit(
            plane,
            record_id=record_id,
            expected_revision=revision,
            fields={"title": title},
            confirmed=True,
        )
    finally:
        plane.db.close()


def test_mcp_data_edit_does_not_join_the_session_stack(window):
    rec = _seed_record(window)
    out = _mcp_edit(window, rec.record_id, rec.revision, "MCP Title")
    assert out["revision"] == rec.revision + 1
    assert out["data_edit_id"] is not None

    window._poll_activity_events()

    # The seam as built: data edits are not session-undoable. Ctrl+Z must not
    # grow a command for them...
    assert not window.undo_stack.can_undo
    # ...and pressing it must not disturb the MCP edit (no double-apply).
    window.undo_session_command()
    again = window.clip_repo.get_by_record_id(rec.record_id)
    assert again.movie_title == "MCP Title"
    assert again.revision == rec.revision + 1
    assert not window.undo_stack.can_undo


def test_gui_history_undo_covers_mcp_edit_without_session_double_apply(window):
    rec = _seed_record(window)
    out = _mcp_edit(window, rec.record_id, rec.revision, "MCP Title")
    edit_id = out["data_edit_id"]
    window._poll_activity_events()

    # The History-dialog path undoes the MCP edit through the plane's
    # revision-checked inverse — the same path the MCP/CLI undo uses.
    window._undo_data_edit_entry(edit_id)

    reverted = window.clip_repo.get_by_record_id(rec.record_id)
    assert reverted.movie_title == "Original"
    assert reverted.revision == rec.revision  # values AND token restored
    # The dialog path never touches the session stack either.
    assert not window.undo_stack.can_undo
    window.undo_session_command()  # still a safe no-op
    assert window.clip_repo.get_by_record_id(rec.record_id).movie_title == "Original"

    # The plane refuses to undo the same edit twice: no double-apply, ever.
    plane = build_control_plane(data_dir=window.data_dir, actor=ACTOR_MCP)
    try:
        with pytest.raises(AlreadyUndoneError):
            op_undo_data_edit(plane, edit_id, confirmed=True)
    finally:
        plane.db.close()

"""tests/test_batch_undo_plane.py — Undo-migration Step 1: batch undo via op_undo.

Pins (study §Step 1): session batch undo (Ctrl+Z) and History-dialog batch
undo must emit the control plane's ``"undo"`` row (with ``details.batch_id``)
instead of the legacy ``"gui.undo"`` row, so other windows rebuild History
*and* drop their mirrored session commands on undo — neither happens today.

One correction to the study, pinned here: the study claimed the own window
"still self-skips" its undo row, but only ``_poll_apply_rescan`` skips own
user events — ``_poll_apply_undo_stack`` has no such check, and
``UndoStack.drop`` removes from BOTH branches. Without an own-skip there,
the window's own poll tick would drop its just-undone command from the redo
branch and kill Ctrl+Y. So the own-skip in ``_poll_apply_undo_stack`` is
part of this step, pinned by test_poll_keeps_own_command_on_own_undo_event.
"""

import os
import sys

import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from data_directory import DataDirectory
from database.activity_repo import ActivityEvent
from database.history_repo import RenameBatchModel, RenameItemModel
from rename_app import ClipRenamerApp
from ui.controllers.undo_commands import RenameBatchCommand

app = QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path):
    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    win._queue_probe_batch = lambda filepaths: None
    # Unregistered id: _build_plane stamps it, and op_undo is called WITHOUT
    # the targeting instance_id arg, so no registry lookup ever happens.
    win.gui_instance_id = "gui-1"
    yield win
    win.close()


def _seed_batch(win, tmp_path):
    """One applied batch whose dst file really exists, so undo moves it back."""
    orig = tmp_path / "orig.mkv"
    renamed = tmp_path / "renamed.mkv"
    renamed.write_text("x")
    batch = win.history_repo.record_batch(
        RenameBatchModel(
            timestamp="2026-11-04T00:00:00",
            total_files=1,
            items=[
                RenameItemModel(
                    src_path=str(orig),
                    dst_path=str(renamed),
                    status="renamed",
                )
            ],
        )
    )
    return batch.id, orig, renamed


def _ops(win, operation):
    return [e for e in win.activity_repo.since(0) if e.operation == operation]


def _batch_command(win, batch_id):
    """A session command built exactly as the production sites build one."""
    return RenameBatchCommand(
        label=f"Rename batch #{batch_id}",
        batch_id=batch_id,
        undo_fn=win._undo_batch_via_plane,
        redo_fn=win.rename_engine.reapply_batch,
        sync_fn=win._sync_table_after_batch_state_change,
    )


def test_session_batch_undo_records_plane_undo_row(window, tmp_path):
    win = window
    batch_id, orig, renamed = _seed_batch(win, tmp_path)
    win._push_command(_batch_command(win, batch_id))

    win.undo_session_command()

    assert not renamed.exists()
    assert orig.exists()
    assert win.undo_stack.can_redo
    undos = _ops(win, "undo")
    assert len(undos) == 1
    assert undos[0].details.get("batch_id") == batch_id
    assert undos[0].actor == "user"
    assert undos[0].instance_id == "gui-1"
    assert _ops(win, "gui.undo") == []


def test_poll_keeps_own_command_on_own_undo_event(window, tmp_path):
    """Own 'undo' row must not drop the just-undone command's redo branch."""
    win = window
    batch_id, orig, renamed = _seed_batch(win, tmp_path)
    win._push_command(_batch_command(win, batch_id))
    win.undo_session_command()
    assert win.undo_stack.can_redo

    own_event = ActivityEvent(
        actor="user",
        operation="undo",
        summary="test",
        instance_id="gui-1",
        details={"batch_id": batch_id},
    )
    win._poll_apply_undo_stack(own_event)

    assert win.undo_stack.can_redo
    win.redo_session_command()
    assert renamed.exists()
    assert not orig.exists()


def test_history_batch_undo_records_plane_undo_row(window, tmp_path):
    win = window
    batch_id, orig, renamed = _seed_batch(win, tmp_path)
    win.rename_history = win.load_history()

    win.undo_history_entry(batch_id, "batch")

    assert not renamed.exists()
    assert orig.exists()
    undos = _ops(win, "undo")
    assert len(undos) == 1
    assert undos[0].details.get("batch_id") == batch_id
    assert _ops(win, "gui.undo") == []


def test_poll_drops_remote_mirror_and_rebuilds_history(window, tmp_path):
    win = window
    batch_id, _orig, _renamed = _seed_batch(win, tmp_path)
    win._push_command(_batch_command(win, batch_id))
    assert win.undo_stack.can_undo

    remote_event = ActivityEvent(
        actor="user",
        operation="undo",
        summary="test",
        instance_id="some-other-window",
        details={"batch_id": batch_id},
    )
    win._poll_apply_undo_stack(remote_event)
    assert not win.undo_stack.can_undo

    win.rename_history = []
    assert win._poll_apply_history(remote_event, False) is True
    assert any(entry.get("id") == batch_id for entry in win.rename_history)

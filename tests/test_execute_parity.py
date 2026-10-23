"""tests/test_execute_parity.py — Phase 1 pin (F-123): GUI execute vs op_execute parity.

rename_app._execute_plan calls engine.execute_plan directly; control_plane
op_execute wraps the same call with confirm-gating, read-only refusal,
"ask"->"skip" coercion and activity-feed emission. The two doors were tested
as two independent seams — nothing asserted they produce equivalent
batch/activity shapes. This drives the same file through both doors (in two
isolated environments) and pins the equivalence.

Deliberately NOT pinned: the operation names ("execute" vs "gui.execute" —
actor namespacing is by design) and the destination filename (each door uses
its own template policy).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import ACTOR_MCP, build_control_plane, op_execute, op_plan
from data_directory import DataDirectory
from rename_app import ClipRenamerApp
from rename_engine import VideoFile

FILENAME = "Parity.S01E01.1080p.mp4"


def _one_clip(clips_dir):
    p = clips_dir / FILENAME
    p.write_bytes(b"\x00" * 64)
    return str(p)


def _plane_side(tmp_path):
    """Drive op_plan -> op_execute. Returns (moves, renamed, batch_items)."""
    clips = tmp_path / "p_clips"
    clips.mkdir(parents=True)
    src = _one_clip(clips)
    data = tmp_path / "p_data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    try:
        plan = op_plan(plane, files=[src], movie="Parity", year="2020")
        res = op_execute(plane, plan, confirmed=True)
        assert res["renamed"] == 1, res
        assert res["batch_id"] is not None

        batch = plane.history_repo.get_batch(res["batch_id"])
        assert batch is not None

        rows = [e for e in plane.activity_repo.since(0) if e.operation == "execute"]
        assert len(rows) == 1, "op_execute must emit exactly one activity row"
        row = rows[0]
        assert row.details["batch_id"] == res["batch_id"]
        return row.affected["moves"], res["renamed"], len(batch.items)
    finally:
        plane.db.close()


def _gui_side(tmp_path):
    """Drive window._plan_rows -> window._execute_plan. Returns (moves, renamed, batch_items)."""
    clips = tmp_path / "g_clips"
    clips.mkdir(parents=True)
    src = _one_clip(clips)
    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "g_data"))
    window._queue_probe_batch = lambda filepaths: None
    try:
        window.table_controller.add_video(VideoFile(src))
        plan = window._plan_rows([0])
        assert plan.pending_items, "GUI plan built nothing for the clip"
        window._execute_plan(plan, confirm=False)

        batches = window.history_repo.get_all_batches()
        assert len(batches) == 1, "GUI execute must record exactly one batch"
        # The GUI door joins the session stack (Ctrl+Z) like the poll expects.
        assert window.undo_stack.can_undo

        rows = [e for e in window.activity_repo.since(0) if e.operation == "gui.execute"]
        assert len(rows) == 1, "GUI execute must emit exactly one activity row"
        return rows[0].affected["moves"], 1, len(batches[0].items)
    finally:
        window.close()


def _assert_move_shape(moves, door):
    assert isinstance(moves, list) and len(moves) == 1, f"{door}: {moves!r}"
    move = moves[0]
    assert set(move.keys()) == {"old", "new"}, f"{door}: {move!r}"
    assert all(isinstance(v, str) and v for v in move.values()), f"{door}: {move!r}"
    assert os.path.exists(move["new"]), f"{door}: dst missing: {move['new']}"
    assert not os.path.exists(move["old"]), f"{door}: src still present: {move['old']}"


def test_gui_execute_and_op_execute_agree(tmp_path, monkeypatch):
    # _execute_plan ends with a modal RenameSummaryDialog.exec() — irrelevant
    # to the parity pin and fatal headless. Stub it: the batch, history, undo
    # stack and activity assertions below are the contract.
    from PySide6.QtWidgets import QDialog

    class _NoopSummaryDialog:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("rename_app.RenameSummaryDialog", _NoopSummaryDialog)

    plane_moves, plane_renamed, plane_items = _plane_side(tmp_path / "plane")
    gui_moves, gui_renamed, gui_items = _gui_side(tmp_path / "gui")

    # Same batch shape through both doors...
    assert (plane_renamed, plane_items) == (gui_renamed, gui_items) == (1, 1)
    # ...and the same activity-row move contract: exactly one {old,new} pair,
    # with the file really moved on disk.
    _assert_move_shape(plane_moves, "op_execute")
    _assert_move_shape(gui_moves, "gui._execute_plan")

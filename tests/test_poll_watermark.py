"""tests/test_poll_watermark.py — Phase 3 pin (F-073): per-event watermarking.

The 1s activity poll used to advance _last_activity_id past the whole batch
before running any of its four jobs — a tick that partially failed silently
dropped those events forever (the only live data-loss bug the council found).
The poll now advances the watermark only past events it fully handled; a
failed event stops the tick and is retried next tick. Every handler is
retry-safe (history/codebook rebuilds are idempotent; the undo-stack push is
batch_id-idempotent).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import ACTOR_MCP, build_control_plane, op_codebook_add
from data_directory import DataDirectory
from rename_app import ClipRenamerApp


def _two_codebook_events(tmp_path):
    data = tmp_path / "data"
    window = ClipRenamerApp(data_dir=DataDirectory(data))
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    try:
        op_codebook_add(plane, name="Watermark Alpha", code="HN901", confirmed=True)
        op_codebook_add(plane, name="Watermark Beta", code="HN902", confirmed=True)
    finally:
        plane.db.close()
    events = window.activity_repo.since(window._last_activity_id)
    assert len(events) >= 2, "expected two fresh activity events"
    return window, events


def test_poll_watermark_holds_on_handler_failure(tmp_path, monkeypatch):
    window, events = _two_codebook_events(tmp_path)
    try:
        initial = window._last_activity_id

        calls = {"n": 0}
        orig = window._poll_apply_codebook

        def flaky(ev, reloaded):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated codebook failure")
            return orig(ev, reloaded)

        monkeypatch.setattr(window, "_poll_apply_codebook", flaky)
        window._poll_activity_events()

        # The first event failed: the watermark must not have advanced.
        assert window._last_activity_id == initial
        assert calls["n"] == 1

        # Failure cleared: the next tick retries and completes the batch.
        monkeypatch.undo()
        window._poll_activity_events()
        assert window._last_activity_id == events[-1].id
    finally:
        window.close()


def test_poll_undo_push_is_idempotent_on_retry(tmp_path, monkeypatch):
    """A retried tick must not push the same external batch twice."""
    data = tmp_path / "data"
    clips = tmp_path / "clips"
    clips.mkdir(parents=True)
    src = clips / "Clip.mp4"
    src.write_bytes(b"\x00" * 64)
    window = ClipRenamerApp(data_dir=DataDirectory(data))
    try:
        plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
        try:
            from control_plane import op_execute, op_plan

            plan = op_plan(plane, files=[str(src)], movie="Retry", year="2020")
            res = op_execute(plane, plan, confirmed=True)
            assert res["renamed"] == 1
        finally:
            plane.db.close()

        # Fail the rescan for the first event only, then let the tick retry.
        calls = {"n": 0}
        orig = window._poll_apply_rescan

        def flaky(ev):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated rescan failure")
            return orig(ev)

        monkeypatch.setattr(window, "_poll_apply_rescan", flaky)
        window._poll_activity_events()
        monkeypatch.undo()
        window._poll_activity_events()

        from rename_app import RenameBatchCommand

        batch_cmds = [
            cmd for cmd in (*window.undo_stack._undo, *window.undo_stack._redo) if isinstance(cmd, RenameBatchCommand)
        ]
        assert len(batch_cmds) == 1, f"expected one batch command, got {len(batch_cmds)}"
    finally:
        window.close()

"""tests/test_live_rescan.py — Phase 4: cross-instance live rescan.

The GUI's 1s activity poll detects execute/undo/data-edit events from OTHER
instances and refreshes only what changed:

- instance_id filtering: own-instance event -> no rescan; other-instance
  (CLI/MCP, or another GUI even with actor="user") -> rescan
- moves: the row's path reference is swapped old->new BEFORE re-probing (the
  old src path no longer exists on disk — never marked "missing"); undo
  moves apply reversed
- staged-edit conflict: a staged row touched by an event gets a stale badge
  (edits intact, no stomp); the status-bar "Reload stale row(s)" button
  applies the deferred change on click
- codebook_*/template_* events refresh their surfaces when open; no crash
  when dialogs are closed
- malformed/empty affected_json -> toast only, table untouched

Offscreen Qt driving: feed rows are recorded directly against the window's
activity_repo and the poll handler is invoked — no second GUI is needed.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication

from data_directory import DataDirectory
from rename_app import ClipRenamerApp
from rename_engine import VideoFile


@pytest.fixture
def gui_window(tmp_path):
    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    # main() sets this after _register_gui_instance; tests simulate it.
    window.gui_instance_id = "gui-1"
    yield window
    window.close()


class _ProbeStub:
    """Records enqueue_batch calls instead of spawning probe workers.

    Kwargs are recorded too (``call_kwargs``): availability flags ride in
    them, and a stub that discards them leaves copy errors in the window's
    ToolAvailability construction structurally untestable.
    """

    def __init__(self):
        self.batches = []
        self.call_kwargs = []

    def enqueue_batch(self, filepaths, **kwargs):
        self.batches.append([os.path.normpath(p) for p in filepaths])
        self.call_kwargs.append(kwargs)

    def pending_count(self):
        return 0

    def active_filepaths(self):
        return []


@pytest.fixture
def probe_stub(gui_window, monkeypatch):
    stub = _ProbeStub()
    monkeypatch.setattr(gui_window, "probe_queue", stub)
    # Keep the rescan hermetic: no backend-tool detection dialogs.
    monkeypatch.setattr(gui_window, "_ensure_backend_tools_detected", lambda: None)
    return stub


def _add_clip(window, path, movie="Alpha"):
    video = VideoFile(path)
    video.movie_name = movie
    window.table_controller.add_video(video)
    return video


def _record(window, actor, operation, affected, instance_id=None, summary="test event"):
    return window.activity_repo.record(actor, operation, summary, affected=affected, instance_id=instance_id)


def _probed_paths(probe_stub):
    return [p for batch in probe_stub.batches for p in batch]


# ---------------------------------------------------------------------------
# instance_id filtering
# ---------------------------------------------------------------------------


def test_own_instance_event_does_not_rescan(gui_window, probe_stub):
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    _record(
        gui_window,
        "user",
        "gui.execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id="gui-1",
    )
    gui_window._poll_activity_events()

    assert video.filepath == "/tmp/live_a.mp4"
    assert probe_stub.batches == []


def test_cli_execute_event_rescans(gui_window, probe_stub):
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id=None,  # CLI/MCP rows carry no instance_id
    )
    gui_window._poll_activity_events()

    assert video.filepath == os.path.normpath("/tmp/live_b.mp4")
    # Swapped BEFORE re-probing: the queue sees the new path, never the old.
    assert _probed_paths(probe_stub) == [os.path.normpath("/tmp/live_b.mp4")]


def test_rescan_probe_reports_ffprobe_availability_not_ffmpeg(gui_window, probe_stub):
    """Regression pin (reviewer SHOULD-FIX): _enqueue_rescan_probe built its
    ToolAvailability with ffprobe copied from ffmpeg_available, so on a
    machine with exactly one tool present the rescan probed with the wrong
    availability. The stub now records kwargs so this stays testable."""
    gui_window.ffmpeg_available = False
    gui_window.ffprobe_available = True
    _add_clip(gui_window, "/tmp/live_a.mp4")
    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()

    assert probe_stub.call_kwargs, "expected a rescan probe enqueue"
    tools = probe_stub.call_kwargs[-1]["tools"]
    assert tools.ffmpeg is False
    assert tools.ffprobe is True
    assert probe_stub.call_kwargs[-1]["probe_enabled"] is True
    # The row repaints from the clip: Original column + path UserRole.
    row = gui_window.table_controller.row_for_path("/tmp/live_b.mp4")
    assert row == 0
    item = gui_window.table_controller.table.item(0, gui_window.table_controller.COL_ORIGINAL)
    assert item.text() == "live_b.mp4"


def test_other_gui_user_event_rescans(gui_window, probe_stub):
    """The multi-GUI case: actor='user' from GUI #2 must refresh GUI #1."""
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    _record(
        gui_window,
        "user",
        "gui.execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id="gui-2",
    )
    gui_window._poll_activity_events()

    assert video.filepath == os.path.normpath("/tmp/live_b.mp4")
    assert _probed_paths(probe_stub) == [os.path.normpath("/tmp/live_b.mp4")]


def test_undo_moves_apply_reversed(gui_window, probe_stub):
    video = _add_clip(gui_window, "/tmp/live_b.mp4")
    _record(
        gui_window,
        "mcp",
        "undo",
        {"moves": [{"old": "/tmp/live_b.mp4", "new": "/tmp/live_a.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()

    assert video.filepath == os.path.normpath("/tmp/live_a.mp4")
    assert _probed_paths(probe_stub) == [os.path.normpath("/tmp/live_a.mp4")]


def test_move_for_unknown_path_is_noop(gui_window, probe_stub):
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/ghost.mp4", "new": "/tmp/ghost_b.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()  # no crash, no-op

    assert video.filepath == "/tmp/live_a.mp4"
    assert probe_stub.batches == []
    assert gui_window.table_controller.row_count() == 1


# ---------------------------------------------------------------------------
# staged-edit conflict: stale badge, never stomped
# ---------------------------------------------------------------------------


def _stage_inspector_edit(gui_window, movie="Alpha Remastered"):
    gui_window.table_controller.table.selectRow(0)
    QApplication.instance().processEvents()
    panel = gui_window.inspector_panel
    panel.movie_edit.setText(movie)
    QApplication.instance().processEvents()
    assert gui_window._snapshot_staged_edits() != {}


def test_staged_row_gets_stale_badge_not_stomped(gui_window, probe_stub):
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    _stage_inspector_edit(gui_window)
    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()

    # Not stomped: path reference untouched, staged form values intact.
    assert video.filepath == "/tmp/live_a.mp4"
    assert gui_window.inspector_panel.movie_edit.text() == "Alpha Remastered"
    assert gui_window.table_controller.is_row_stale(0)
    assert probe_stub.batches == []  # deferred, not re-probed
    # One-click reload is offered (isHidden: explicit state — the offscreen
    # window itself is never show()n, so isVisible() would be False anyway).
    assert not gui_window._stale_reload_btn.isHidden()
    assert os.path.normpath("/tmp/live_a.mp4") in gui_window._stale_moves


def test_reload_stale_row_applies_deferred_change(gui_window, probe_stub):
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    _stage_inspector_edit(gui_window)
    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()
    assert gui_window.table_controller.is_row_stale(0)

    gui_window._stale_reload_btn.click()
    QApplication.instance().processEvents()

    # The deferred remote change is applied by explicit consent.
    assert video.filepath == os.path.normpath("/tmp/live_b.mp4")
    assert not gui_window.table_controller.is_row_stale(0)
    assert _probed_paths(probe_stub) == [os.path.normpath("/tmp/live_b.mp4")]
    assert gui_window._stale_reload_btn.isHidden()
    # The inspector was rebound onto the fresh clip: staged form cleared.
    assert gui_window._snapshot_staged_edits() == {}


def test_chained_rename_while_stale_extends_deferred_entry(gui_window, probe_stub):
    """old->new1 is deferred while staged, then a second remote rename new1->new2.

    The second event's old matches the deferred *target*, not any row — it
    must extend the deferred entry (old->new2) rather than being dropped, so
    the later one-click reload lands on a path that actually exists on disk.
    """
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    _stage_inspector_edit(gui_window)
    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()
    assert gui_window._stale_moves[os.path.normpath("/tmp/live_a.mp4")] == "/tmp/live_b.mp4"

    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/live_b.mp4", "new": "/tmp/live_c.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()

    # Chained, not dropped: the deferred entry's target advanced to new2.
    assert gui_window._stale_moves == {os.path.normpath("/tmp/live_a.mp4"): "/tmp/live_c.mp4"}
    assert video.filepath == "/tmp/live_a.mp4"  # row untouched while staged
    assert gui_window.table_controller.is_row_stale(0)
    assert probe_stub.batches == []  # still deferred, never re-probed

    gui_window._stale_reload_btn.click()
    QApplication.instance().processEvents()

    # The reload lands on new2 — the path that actually exists on disk.
    assert video.filepath == os.path.normpath("/tmp/live_c.mp4")
    assert _probed_paths(probe_stub) == [os.path.normpath("/tmp/live_c.mp4")]


def test_stale_reload_button_pruned_on_row_removal(gui_window, probe_stub):
    """Removing a stale-deferred row retires its phantom reload offer."""
    _add_clip(gui_window, "/tmp/live_a.mp4")
    _stage_inspector_edit(gui_window)
    _record(
        gui_window,
        "cli",
        "execute",
        {"moves": [{"old": "/tmp/live_a.mp4", "new": "/tmp/live_b.mp4"}]},
        instance_id=None,
    )
    gui_window._poll_activity_events()
    assert not gui_window._stale_reload_btn.isHidden()

    gui_window.table_controller.remove_selected_clips()
    QApplication.instance().processEvents()

    # The deferred entry's row is gone: pruned, button hidden — no phantom.
    assert gui_window._stale_moves == {}
    assert gui_window._stale_reload_btn.isHidden()


def test_staged_row_paths_event_deferred(gui_window, probe_stub):
    """clip_edit-shaped {paths} events obey the same conflict rule."""
    _add_clip(gui_window, "/tmp/live_a.mp4")
    _stage_inspector_edit(gui_window)
    _record(
        gui_window,
        "mcp",
        "clip.edit",
        {"paths": ["/tmp/live_a.mp4"]},
        instance_id=None,
    )
    gui_window._poll_activity_events()

    assert gui_window.table_controller.is_row_stale(0)
    assert probe_stub.batches == []
    assert gui_window._stale_moves[os.path.normpath("/tmp/live_a.mp4")] is None

    gui_window._stale_reload_btn.click()
    QApplication.instance().processEvents()
    assert not gui_window.table_controller.is_row_stale(0)
    assert _probed_paths(probe_stub) == [os.path.normpath("/tmp/live_a.mp4")]


# ---------------------------------------------------------------------------
# paths events without conflicts
# ---------------------------------------------------------------------------


def test_paths_event_reprobes(gui_window, probe_stub):
    _add_clip(gui_window, "/tmp/live_a.mp4")
    _record(
        gui_window,
        "mcp",
        "clip.edit",
        {"paths": ["/tmp/live_a.mp4"]},
        instance_id=None,
    )
    gui_window._poll_activity_events()

    assert _probed_paths(probe_stub) == [os.path.normpath("/tmp/live_a.mp4")]
    assert not gui_window.table_controller.is_row_stale(0)


# ---------------------------------------------------------------------------
# codebook / template surfaces
# ---------------------------------------------------------------------------


class _ActressDialogStub:
    def __init__(self, refresh_ok=True):
        self.refresh_ok = refresh_ok
        self.refresh_calls = 0

    def refresh_from_repo(self):
        self.refresh_calls += 1
        return self.refresh_ok


def test_codebook_event_refreshes_open_dialog(gui_window):
    dlg = _ActressDialogStub()
    gui_window._actress_dialog = dlg
    _record(
        gui_window,
        "user",
        "gui.codebook_edit",
        {"codebook_ids": [7]},
        instance_id="gui-2",
    )
    gui_window._poll_activity_events()  # no crash

    assert dlg.refresh_calls >= 1
    # Cache rebuilt from the repo (the single source of truth).
    assert gui_window.heroine_data == gui_window._heroine_data_from_repo()


def test_codebook_staged_dialog_keeps_edits_and_toasts(gui_window):
    dlg = _ActressDialogStub(refresh_ok=False)  # user has staged edits
    gui_window._actress_dialog = dlg
    _record(
        gui_window,
        "user",
        "gui.codebook_edit",
        {"codebook_ids": [7]},
        instance_id="gui-2",
    )
    gui_window._poll_activity_events()  # no crash, no stomp

    assert dlg.refresh_calls >= 1
    assert "unsaved" in gui_window.statusBar().currentMessage()


def test_codebook_event_no_crash_when_dialog_closed(gui_window):
    gui_window._actress_dialog = None
    _record(
        gui_window,
        "cli",
        "codebook_add",
        {"codebook_ids": [3]},
        instance_id=None,
    )
    gui_window._poll_activity_events()  # no crash


def test_template_event_reloads_presets(gui_window):
    # Simulate the other instance's save: write straight to the settings file.
    gui_window.settings_store.update(custom_naming_presets={"Remote Preset": "{movie} [{year}]"})
    assert "Remote Preset" not in gui_window.all_naming_presets
    _record(
        gui_window,
        "user",
        "gui.template_save",
        {"templates": ["Remote Preset"]},
        instance_id="gui-2",
    )
    gui_window._poll_activity_events()

    assert "Remote Preset" in gui_window.all_naming_presets
    combo_items = [gui_window.preset_combo.itemText(i) for i in range(gui_window.preset_combo.count())]
    assert "Remote Preset" in combo_items


def test_template_event_no_crash_without_changes(gui_window):
    _record(
        gui_window,
        "cli",
        "template_edit",
        {"templates": ["Canonical (Default)"]},
        instance_id=None,
    )
    gui_window._poll_activity_events()  # no crash


# ---------------------------------------------------------------------------
# malformed / empty affected shapes: toast only, never wipe the table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "affected",
    [
        {},
        {"moves": "not-a-list"},
        {"moves": [{"old": "", "new": ""}]},
        {"moves": [{"bogus": 1}]},
        {"moves": [None, 42]},
        {"paths": [None, 42, ""]},
        {"bogus_key": [1, 2]},
    ],
)
def test_malformed_affected_is_toast_only(gui_window, probe_stub, affected):
    video = _add_clip(gui_window, "/tmp/live_a.mp4")
    before = gui_window.table_controller.row_count()
    _record(gui_window, "cli", "execute", affected, instance_id=None)
    gui_window._poll_activity_events()  # no crash

    assert gui_window.table_controller.row_count() == before
    assert video.filepath == "/tmp/live_a.mp4"
    assert probe_stub.batches == []
    assert not gui_window.table_controller.is_row_stale(0)
    # The event still toasted (the poll's status-bar toast).
    assert gui_window.statusBar().currentMessage() != ""


# (A NULL affected_json row is unrepresentable: the schema enforces NOT NULL
# and ActivityRepository.since coerces falsy values to {} — covered above.)

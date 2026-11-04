"""Phase 1 gate (unified-plane design, item 16): instance-id stamping.

Every migrated GUI path must stamp the window's instance id and actor
``"user"`` on the activity row it emits, so the window's own 1-second poll
skips its own writes (``_poll_apply_rescan``: own id + ``"user"`` actor)
instead of rescanning them as remote work.

Harness notes (stated, per item 16):

* Real offscreen ``ClipRenamerApp`` windows are used for the three migrated
  paths (codebook pick, clip-edit dialog save, template dialog save). The
  clip-edit case drives the real ``ClipDatabaseDialog`` on the window's own
  repos, not the window's database-manager menu entry (which opens a modal
  manager) — the save call site is identical, the menu chrome is not under
  test. The template case stubs only the modal dialog class, exactly as
  ``test_phase1d_templates.py`` does; the window-side diff/save code runs.
* Windows are registered with the real instance registry in test setup
  (``instance_registry.register_instance``) and unregistered in teardown, so
  the ids the ops resolve are genuine registry ids, not fakes. Registration
  lands in the test session's throwaway registry (see ``tests/conftest.py``),
  never the user's real one.
* Two-window substitution, recorded here as item 16 requires: two live
  windows in ONE process cannot hold distinct registry ids — the registry id
  is ``{pid}-{started_at}``, so a second in-process registration returns the
  first window's id. And ``main()``'s ``QLockFile`` admits only one primary
  window per data dir in production. The two-window case is therefore covered
  two ways instead of by two registered windows: (a) poll-logic unit tests
  below, driving ``_poll_apply_rescan`` with own vs remote vs targeted-CLI
  events; (b) a real two-window construction test in which both windows are
  built directly (``ClipRenamerApp.__init__`` takes no ``QLockFile`` — only
  ``main()`` acquires it, so constructing directly IS the QLockFile bypass,
  used in test setup only) and the second window's poll picks up the first
  window's pick through the operation-based codebook reload. The
  instance-scoped rescan dispatch itself is proven only by (a) — that is the
  coverage gap a live second window on a real desktop would still need to
  close (see the final test's docstring).
"""

import os
import sys

import pytest
from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication, QDialog

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import rename_app as rename_app_module
from data_directory import DataDirectory
from database.activity_repo import ActivityEvent
from database.clip_repo import ClipRecordModel
from instance_registry import register_instance, unregister_instance
from rename_app import ClipRenamerApp
from ui.dialogs.clip_database_dialog import ClipDatabaseDialog

app = QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path):
    """One registered window: ``gui_instance_id`` is a genuine registry id."""
    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    win._queue_probe_batch = lambda filepaths: None
    instance_id = register_instance(data_dir=win.data_dir.root)
    win.gui_instance_id = instance_id
    yield win, instance_id
    unregister_instance(instance_id)
    win.close()


def _latest_event(win, operation):
    events = [e for e in win.activity_repo.since(0) if e.operation == operation]
    assert len(events) == 1, events
    return events[0]


def test_build_plane_stamps_actor_user_and_instance_id(window):
    win, instance_id = window
    plane = win._build_plane()
    assert plane.actor == "user"
    assert plane.instance_id == instance_id


def test_codebook_pick_stamps_user_and_instance_id(window):
    win, instance_id = window
    # source="cache" skips the TMDB-enrichment background job: the pick
    # write itself is what is under test.
    win._on_person_chosen({"name": "Shadow Actress", "tmdb_id": 424242, "profile_path": "/p.jpg", "source": "cache"})
    assert win.actress_repo.get_by_name("Shadow Actress") is not None
    event = _latest_event(win, "codebook_add")
    assert event.actor == "user"
    assert event.instance_id == instance_id
    assert event.affected.get("codebook_ids")


def test_clip_dialog_save_stamps_user_and_instance_id(window, tmp_path):
    win, instance_id = window
    path = str(tmp_path / "clip.mkv")
    record = win.clip_repo.upsert(
        ClipRecordModel(path=path, filename="clip.mkv", movie_title="Stored Title", year="2019")
    )
    pool = QThreadPool()
    dlg = ClipDatabaseDialog(
        clip_repo=win.clip_repo,
        history_repo=win.history_repo,
        activity_repo=win.activity_repo,
        thread_pool=pool,
        plane=win._build_plane(),
        instance_id=instance_id,
    )
    try:
        dlg.selected_record = record
        dlg.title_input.setText("Shadow Title")
        dlg.save_single_edit()
    finally:
        dlg.close()
        pool.waitForDone(2000)
    assert win.clip_repo.get_by_path(path).movie_title == "Shadow Title"
    event = _latest_event(win, "clip.edit")
    assert event.actor == "user"
    assert event.instance_id == instance_id
    assert path in (event.affected.get("paths") or [])


def test_template_dialog_save_stamps_user_and_instance_id(window, monkeypatch):
    win, instance_id = window

    class _StubDialog:
        def __init__(self, **kwargs):
            self._presets = dict(kwargs.get("custom_presets") or {})

        def exec(self):
            return QDialog.DialogCode.Accepted

        def get_custom_presets(self):
            return {**self._presets, "Shadow Preset": "{title}"}

        def get_preset_name(self):
            return "Canonical (Default)"

        def get_pattern(self):
            return "{title} ({year})"

    monkeypatch.setattr(rename_app_module, "TemplateBuilderDialog", _StubDialog)
    win.show_template_dialog()

    assert win.custom_naming_presets.get("Shadow Preset") == "{title}"
    event = _latest_event(win, "template.add")
    assert event.actor == "user"
    assert event.instance_id == instance_id
    assert event.affected.get("templates") == ["Shadow Preset"]


# --- Poll self-skip: two-window substitution (see module docstring) --------


def _rescan_event(win, instance_id, actor, operation="codebook_add"):
    return ActivityEvent(
        actor=actor,
        operation=operation,
        summary="test",
        instance_id=instance_id,
        affected={"codebook_ids": [1]},
    )


def test_poll_skips_own_user_event(window, monkeypatch):
    """Own window's pick must not be rescanned as remote work."""
    win, instance_id = window
    calls = []
    monkeypatch.setattr(win, "_handle_remote_activity_event", calls.append)
    win._poll_apply_rescan(_rescan_event(win, instance_id, "user"))
    assert calls == []


def test_poll_dispatches_remote_user_event(window, monkeypatch):
    """Another window's pick on the same feed IS remote work."""
    win, _instance_id = window
    calls = []
    monkeypatch.setattr(win, "_handle_remote_activity_event", calls.append)
    win._poll_apply_rescan(_rescan_event(win, "some-other-window", "user"))
    assert len(calls) == 1


def test_poll_dispatches_targeted_cli_event_with_own_instance_id(window, monkeypatch):
    """The actor check is load-bearing: a CLI/MCP call targeted at this window
    carries this window's instance id yet is still external work and must
    rescan — only own-id AND actor "user" together mean 'already applied'."""
    win, instance_id = window
    calls = []
    monkeypatch.setattr(win, "_handle_remote_activity_event", calls.append)
    win._poll_apply_rescan(_rescan_event(win, instance_id, "cli"))
    assert len(calls) == 1


def test_poll_ignores_copilot_update_events(window, monkeypatch):
    win, _instance_id = window
    calls = []
    monkeypatch.setattr(win, "_handle_remote_activity_event", calls.append)
    win._poll_apply_rescan(_rescan_event(win, "some-other-window", "cli", "gui.copilot_update"))
    assert calls == []


def test_second_window_poll_sees_first_window_pick(tmp_path):
    """Real two-window shape (QLockFile bypass in test setup only).

    Both windows are constructed directly on one data dir: ``__init__`` takes
    no ``QLockFile`` (only ``main()`` does), so no lock blocks the second
    window here. The first window picks an actress; the second window's poll
    — watermarked before the pick — reloads its codebook cache through the
    operation-based codebook path and sees the pick.

    GAP, stated plainly: both windows share ``gui_instance_id=None`` here
    (in-process registration cannot mint distinct ids — see the module
    docstring), so this test proves cross-window feed visibility, NOT the
    instance-scoped rescan dispatch between two distinct live windows. That
    dispatch is proven only by the poll-logic unit tests above; a live
    second window on a real desktop is still the unclosed check.
    """
    from data_directory import DataDirectory as _DD

    first = ClipRenamerApp(data_dir=_DD(tmp_path / "data"))
    first._queue_probe_batch = lambda filepaths: None
    second = ClipRenamerApp(data_dir=_DD(tmp_path / "data"))
    second._queue_probe_batch = lambda filepaths: None
    try:
        assert "Second Window Actress" not in second.heroine_data
        first._on_person_chosen({"name": "Second Window Actress", "tmdb_id": 434343, "source": "cache"})
        second._poll_activity_events()
        assert "Second Window Actress" in second.heroine_data
        assert second.actress_repo.get_by_name("Second Window Actress") is not None
    finally:
        second.close()
        first.close()

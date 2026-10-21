"""Tests for ui.controllers.project_session: locks, explicit saves, and recovery."""

import os
import sys
import time

import pytest
from PySide6.QtTest import QTest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from project_store import ProjectData, ProjectStore
from ui.controllers.project_session import ProjectLockedError, ProjectSession

RECOVERY_MS = 30


def _session(tmp_path, **kwargs):
    kwargs.setdefault("recovery_path", str(tmp_path / "recovery.crproj"))
    kwargs.setdefault("recovery_ms", RECOVERY_MS)
    return ProjectSession(str(tmp_path / "projects"), app_version="test", **kwargs)


def _go_dirty(session, clip="clip.mkv", timeout_ms=2000):
    session.bind_snapshot(lambda: ProjectData(clips=[{"path": clip}]))
    session.mark_dirty()
    # The sidecar write is debounced (recovery_ms); wait for it to land instead
    # of assuming a fixed delay survives a loaded machine.
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        QTest.qWait(25)
        if os.path.exists(session.recovery_path):
            return


def test_untitled_session_starts_blank_and_saves_nowhere(tmp_path):
    session = _session(tmp_path)
    assert session.path is None
    assert session.is_open is False
    assert session.is_dirty is False
    assert session.save() is None  # the window routes untitled saves through Save As
    assert not os.path.exists(session.recovery_path)


def test_save_as_persists_and_locks_against_a_second_session(tmp_path):
    session = _session(tmp_path)
    session.bind_snapshot(lambda: ProjectData(clips=[{"path": "a.mkv"}], recipe={"r": 1}))
    target = str(tmp_path / "Named Project.crproj")

    saved = session.save_as(target)
    assert saved == os.path.abspath(target)
    assert session.path == os.path.abspath(target)
    assert session.is_dirty is False
    stored = ProjectStore(target).load()
    assert stored.clips == [{"path": "a.mkv"}]
    assert stored.recipe == {"r": 1}
    assert "session_path" not in stored.to_dict()  # ordinary projects carry no identity

    other = _session(tmp_path)
    with pytest.raises(ProjectLockedError):
        other.open(target)
    session.close()
    other.open(target)  # the lock is free again
    other.close()


def test_mark_dirty_keeps_a_recovery_sidecar_and_save_clears_it(tmp_path):
    session = _session(tmp_path)
    _go_dirty(session)

    assert session.is_dirty is True
    assert os.path.exists(session.recovery_path)
    info = session.recovery_available()
    assert info is not None
    assert info.session_path == ""  # untitled
    assert info.clip_count == 1
    assert ProjectStore(session.recovery_path).load().clips == [{"path": "clip.mkv"}]

    # An explicit save ends the dirty state and removes the sidecar.
    target = str(tmp_path / "Saved.crproj")
    session.save_as(target)
    assert session.is_dirty is False
    assert not os.path.exists(session.recovery_path)
    assert session.recovery_available() is None
    session.close()


def test_close_discards_the_sidecar_and_releases_the_lock(tmp_path):
    session = _session(tmp_path)
    target = str(tmp_path / "Held.crproj")
    session.bind_snapshot(lambda: ProjectData(clips=[{"path": "a.mkv"}]))
    session.save_as(target)
    _go_dirty(session, clip="b.mkv")
    assert os.path.exists(session.recovery_path)

    session.close()  # a clean close never saves and never leaves a sidecar
    assert not os.path.exists(session.recovery_path)
    assert ProjectStore(target).load().clips == [{"path": "a.mkv"}]

    other = _session(tmp_path)
    other.open(target)  # the lock is free again
    other.close()


def test_recover_remembers_the_named_project_and_stays_dirty(tmp_path):
    target = str(tmp_path / "Crashed.crproj")
    ProjectStore(target).save(ProjectData(clips=[{"path": "old.mkv"}]))
    ProjectStore(str(tmp_path / "recovery.crproj")).save(ProjectData(clips=[{"path": "work.mkv"}], session_path=target))

    session = _session(tmp_path)
    info = session.recovery_available()
    assert info is not None
    assert info.session_path == target
    assert info.clip_count == 1

    data = session.recover()
    assert [clip["path"] for clip in data.clips] == ["work.mkv"]
    assert session.path == os.path.abspath(target)  # identity preserved
    assert session.is_open is True
    assert session.is_dirty is True  # nothing is written until Ctrl+S
    assert not os.path.exists(session.recovery_path)

    session.bind_snapshot(lambda: ProjectData(clips=[{"path": "work.mkv"}]))
    session.save()  # Ctrl+S overwrites the project with the recovered work
    assert ProjectStore(target).load().clips == [{"path": "work.mkv"}]
    assert session.is_dirty is False
    session.close()


def test_recover_untitled_sidecar_comes_back_untitled(tmp_path):
    ProjectStore(str(tmp_path / "recovery.crproj")).save(ProjectData(clips=[{"path": "u.mkv"}]))

    session = _session(tmp_path)
    data = session.recover()
    assert [clip["path"] for clip in data.clips] == ["u.mkv"]
    assert session.path is None
    assert session.is_dirty is True
    session.close()


def test_recovery_available_discards_a_corrupt_sidecar(tmp_path):
    path = tmp_path / "recovery.crproj"
    path.write_text("{not json", encoding="utf-8")

    session = _session(tmp_path)
    assert session.recovery_available() is None
    assert not path.exists()


def test_open_rejects_corrupt_project_without_stealing_the_current_one(tmp_path):
    session = _session(tmp_path)
    target = str(tmp_path / "Good.crproj")
    session.bind_snapshot(lambda: ProjectData())
    session.save_as(target)

    corrupt = tmp_path / "corrupt.crproj"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(Exception):
        session.open(str(corrupt))

    # The good project is still the active one.
    assert session.path == os.path.abspath(target)
    session.close()


def test_recovery_sidecar_name_is_per_process():
    from project_store import _pid_alive, _sidecar_pid, is_recovery_sidecar_path, recovery_sidecar_name

    assert recovery_sidecar_name(1234) == "recovery.1234.crproj"
    assert _sidecar_pid("recovery.1234.crproj") == 1234
    assert _sidecar_pid("recovery.crproj") is None
    assert _sidecar_pid("notes.crproj") is None
    assert is_recovery_sidecar_path("recovery.crproj") is True
    assert is_recovery_sidecar_path("recovery.1234.crproj") is True
    assert is_recovery_sidecar_path("myproject.crproj") is False
    # Must not terminate the pytest process on Windows: os.kill(pid, 0) is a
    # Unix idiom and Windows would TerminateProcess the probed PID.
    assert _pid_alive(os.getpid()) is True
    assert _pid_alive(999999999) is False


def test_recovery_sidecar_name_round_trips_creation_time():
    from project_store import (
        _sidecar_created_filetime,
        _sidecar_pid,
        is_recovery_sidecar_path,
        recovery_sidecar_name,
    )

    created = 133_500_000_000_000_000
    name = recovery_sidecar_name(1234, created)
    assert name == "recovery.1234.133500000000000000.crproj"
    # The scanner recovers exactly what the writer recorded.
    assert _sidecar_pid(name) == 1234
    assert _sidecar_created_filetime(name) == created
    assert is_recovery_sidecar_path(name) is True
    # Legacy shapes record nothing and stay unguarded.
    assert _sidecar_created_filetime("recovery.1234.crproj") is None
    assert _sidecar_created_filetime("recovery.crproj") is None
    assert _sidecar_created_filetime("notes.crproj") is None


def test_recovery_available_offers_guarded_sidecar_of_dead_owner(tmp_path):
    from project_store import recovery_sidecar_name

    dead_path = tmp_path / recovery_sidecar_name(999999999, 133_500_000_000_000_000)
    ProjectStore(str(dead_path)).save(ProjectData(clips=[{"path": "old.mkv"}]))

    session = _session(tmp_path)
    try:
        info = session.recovery_available()
        assert info is not None
        assert info.path == str(dead_path)
        assert info.clip_count == 1
    finally:
        session.close()
        dead_path.unlink(missing_ok=True)


@pytest.mark.skipif(os.name != "nt", reason="creation-time matching is Windows-only")
def test_recovery_available_skips_live_owner_with_matching_creation_time(tmp_path):
    from project_store import _own_process_created_filetime, recovery_sidecar_name

    created = _own_process_created_filetime()
    assert created is not None  # the guard is live on Windows, not inert
    live_path = tmp_path / recovery_sidecar_name(os.getpid(), created)
    ProjectStore(str(live_path)).save(ProjectData(clips=[{"path": "live.mkv"}]))

    session = _session(tmp_path)
    try:
        assert session.recovery_available() is None
    finally:
        session.close()
        live_path.unlink(missing_ok=True)


@pytest.mark.skipif(os.name != "nt", reason="creation-time matching is Windows-only")
def test_recovery_available_offers_sidecar_of_recycled_pid(tmp_path):
    from project_store import recovery_sidecar_name

    # Named for *this* live process but with a bogus creation time: on
    # Windows the probe sees a live PID whose creation time does not match
    # the recording — a recycler — so the sidecar counts as stale.
    recycled_path = tmp_path / recovery_sidecar_name(os.getpid(), 1)
    ProjectStore(str(recycled_path)).save(ProjectData(clips=[{"path": "stale.mkv"}]))

    session = _session(tmp_path)
    try:
        info = session.recovery_available()
        assert info is not None
        assert info.path == str(recycled_path)
    finally:
        session.close()
        recycled_path.unlink(missing_ok=True)


def test_recovery_available_skips_live_owners_and_offers_stale(tmp_path):
    from project_store import recovery_sidecar_name

    dead_path = tmp_path / recovery_sidecar_name(999999999)
    ProjectStore(str(dead_path)).save(ProjectData(clips=[{"path": "old.mkv"}]))
    live_path = tmp_path / recovery_sidecar_name(os.getpid())
    ProjectStore(str(live_path)).save(ProjectData(clips=[{"path": "live.mkv"}]))

    session = _session(tmp_path)
    try:
        info = session.recovery_available()
        assert info is not None
        assert info.path == str(dead_path)
        assert info.clip_count == 1
    finally:
        session.close()
        dead_path.unlink(missing_ok=True)
        live_path.unlink(missing_ok=True)


def test_recover_and_discard_use_the_offered_sidecar(tmp_path):
    from project_store import recovery_sidecar_name

    dead_path = tmp_path / recovery_sidecar_name(999999999)
    ProjectStore(str(dead_path)).save(ProjectData(clips=[{"path": "w.mkv"}]))

    session = _session(tmp_path)
    try:
        info = session.recovery_available()
        assert info is not None
        data = session.recover(info)
        assert [c["path"] for c in data.clips] == ["w.mkv"]
        assert not dead_path.exists()
    finally:
        session.close()
        dead_path.unlink(missing_ok=True)

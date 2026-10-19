"""Tests for ui.controllers.project_session: locking, debounced autosave, archiving."""

import os
import sys

import pytest
from PySide6.QtTest import QTest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from project_store import ProjectData, ProjectStore
from ui.controllers.project_session import ProjectLockedError, ProjectSession


def _session(tmp_path, **kwargs):
    return ProjectSession(str(tmp_path / "projects"), app_version="test", **kwargs)


def test_open_scratch_creates_file_and_locks_against_second_session(tmp_path):
    first = _session(tmp_path)
    data = first.open_scratch()
    assert data.clips == []
    assert os.path.exists(first.scratch_path())
    assert first.is_scratch and first.is_open

    second = _session(tmp_path)
    with pytest.raises(ProjectLockedError):
        second.open_scratch()

    first.close()
    second.open_scratch()  # the lock is free again
    second.close()


def test_mark_dirty_autosaves_the_bound_snapshot(tmp_path):
    session = _session(tmp_path, autosave_ms=30)
    state = {"clip": "first.mkv"}
    session.bind_snapshot(lambda: ProjectData(clips=[{"path": state["clip"]}], recipe={"r": 1}))
    session.open_scratch()

    state["clip"] = "second.mkv"
    session.mark_dirty()
    QTest.qWait(200)  # longer than autosave_ms; processes events so the timer fires

    stored = ProjectStore(session.scratch_path()).load()
    assert stored.clips == [{"path": "second.mkv"}]
    assert stored.recipe == {"r": 1}
    session.close()


def test_close_flushes_pending_autosave_and_releases_lock(tmp_path):
    session = _session(tmp_path)
    state = {"clip": "a.mkv"}
    session.bind_snapshot(lambda: ProjectData(clips=[{"path": state["clip"]}]))
    session.open_scratch()

    state["clip"] = "b.mkv"
    session.mark_dirty()  # pending, not yet written
    session.close()

    assert ProjectStore(session.scratch_path()).load().clips == [{"path": "b.mkv"}]
    _session(tmp_path).open_scratch()  # lock released


def test_save_as_moves_the_lock_and_persists(tmp_path):
    session = _session(tmp_path)
    session.bind_snapshot(lambda: ProjectData(clips=[{"path": "a.mkv"}]))
    session.open_scratch()

    target = str(tmp_path / "Named Project.crproj")
    saved = session.save_as(target)
    assert saved == os.path.abspath(target)
    assert session.path == os.path.abspath(target)
    assert not session.is_scratch
    assert ProjectStore(target).load().clips == [{"path": "a.mkv"}]

    # The scratch lock was dropped; the new file is now exclusively held.
    other = _session(tmp_path)
    other.open_scratch()
    with pytest.raises(ProjectLockedError):
        other.open(target)
    session.close()
    other.close()


def test_new_scratch_archives_non_empty_previous_scratch(tmp_path):
    session = _session(tmp_path)
    session.bind_snapshot(lambda: ProjectData(clips=[{"path": "kept.mkv"}]))
    session.open_scratch()
    session.save_now()

    fresh = session.new_scratch()
    assert fresh.clips == []

    backup = os.path.join(str(tmp_path / "projects"), "scratch-backup.crproj")
    assert os.path.exists(backup)
    assert ProjectStore(backup).load().clips == [{"path": "kept.mkv"}]
    session.close()


def test_open_rejects_corrupt_project_without_stealing_the_current_one(tmp_path):
    session = _session(tmp_path)
    session.open_scratch()

    corrupt = tmp_path / "corrupt.crproj"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(Exception):
        session.open(str(corrupt))

    # The scratch session is still the active project.
    assert session.is_scratch
    session.close()

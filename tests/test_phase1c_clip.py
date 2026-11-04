"""Phase 1c (unified-plane design): clip-edit plane routing, undo vocabulary,
and the working-set confirm gate.

Covers the plane-level contracts the dialog and inspector adapters rely on:
forward payloads beside inverses, kind-routed undo, per-record bulk rows,
and the confirm gate on agent-driven working-set updates. The window-level
inspector adapter is covered by test_undo_app.py's existing inspector/bulk
tests plus the preservation and failure-restore tests here.
"""

import os
import sys

import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import (
    ConfirmationRequiredError,
    NotFoundError,
    ReadOnlyError,
    build_control_plane,
    op_clip_edit,
    op_undo,
    op_working_set_update,
)
from database.clip_repo import CastMember, ClipRecordModel

app = QApplication.instance() or QApplication([])


@pytest.fixture
def plane(tmp_path):
    p = build_control_plane(data_dir=str(tmp_path / "data"))
    p.clip_repo.upsert(
        ClipRecordModel(
            path=str(tmp_path / "a.mkv"),
            filename="A.mkv",
            movie_title="Stored Title",
            year="2019",
            scene_tag="Scene",
            source="WEB-DL",
            cast=[CastMember(code="HN587", name="Pooja Hegde", tmdb_person_id=587753)],
        )
    )
    p.clip_repo.upsert(
        ClipRecordModel(
            path=str(tmp_path / "b.mkv"),
            filename="B.mkv",
            movie_title="Second",
            year="2020",
            scene_tag="Other",
            source="BDREMUX",
        )
    )
    yield p
    p.db.close()


def _rev(plane, path):
    return plane.clip_repo.get_by_path(path).revision


def test_bulk_rows_are_per_record_and_independently_undoable(plane, tmp_path):
    """Bulk rows stay per-record in the store (item 8, as the schema allows).

    Correction to the first attempt: ``data_edit_history.batch_uuid`` is
    UNIQUE, so N bulk rows cannot share one batch id — the shared-uuid
    attempt failed on the constraint and was reverted. What item 8's
    grouping actually rests on in Phase 1 is the session stack: a bulk
    edit pushes ONE ClipFieldsCommand (proven by test_undo_app's bulk
    test), while the store keeps one row per record, each undoable on its
    own in History. Grouped History undo (schema v10, see
    test_grouped_history_undo.py) layers grouping on top WITHOUT touching
    ``batch_uuid``: bulk rows share one ``undo_group_id`` and undo as one
    History step, while per-row undo still works exactly as here.
    """
    a = op_clip_edit(
        plane,
        src=str(tmp_path / "a.mkv"),
        expected_revision=_rev(plane, str(tmp_path / "a.mkv")),
        fields={"title": "A2"},
        confirmed=True,
    )
    b = op_clip_edit(
        plane,
        src=str(tmp_path / "b.mkv"),
        expected_revision=_rev(plane, str(tmp_path / "b.mkv")),
        fields={"title": "B2"},
        confirmed=True,
    )
    edits = plane.history_repo.list_data_edits()
    assert len({e.batch_uuid for e in edits}) == len(edits)  # each row its own uuid
    op_undo(plane, batch_id=a["data_edit_id"], confirmed=True, kind="data_edit")
    assert plane.clip_repo.get_by_path(str(tmp_path / "a.mkv")).movie_title == "Stored Title"
    assert plane.clip_repo.get_by_path(str(tmp_path / "b.mkv")).movie_title == "B2"  # untouched
    assert b["data_edit_id"] != a["data_edit_id"]


def test_forward_payloads_and_kind_routed_undo(plane, tmp_path):
    path = str(tmp_path / "a.mkv")
    result = op_clip_edit(
        plane,
        src=path,
        expected_revision=_rev(plane, path),
        fields={"title": "New Title", "scene": "NewScene"},
        confirmed=True,
    )
    row = plane.history_repo.get_data_edit(result["data_edit_id"])
    assert row.forward["fields"] == {"title": "New Title", "scene": "NewScene"}
    assert row.inverse["fields"]["title"] == "Stored Title"
    assert row.inverse["fields"]["scene"] == "Scene"

    op_undo(plane, batch_id=result["data_edit_id"], confirmed=True, kind="data_edit")
    assert plane.clip_repo.get_by_path(path).movie_title == "Stored Title"

    with pytest.raises(NotFoundError):
        # The same id in the batch table addresses nothing: kind routing
        # never lets a data-edit id silently become a rename batch.
        op_undo(plane, batch_id=result["data_edit_id"], confirmed=True, kind="batch")


def test_working_set_update_is_confirm_gated(plane):
    updates = [{"path": "/tmp/x.mkv", "fields": {"title": "Nope"}}]
    with pytest.raises(ConfirmationRequiredError):
        op_working_set_update(plane, updates=updates)
    with pytest.raises(NotFoundError):
        # Confirmed: the gate passes and the call reaches the (absent) live
        # GUI lookup, which is the not_found it should surface.
        op_working_set_update(plane, updates=updates, confirmed=True)


def test_working_set_update_blocked_on_read_only_plane(plane):
    import dataclasses

    ro = dataclasses.replace(plane, read_only=True)
    with pytest.raises(ReadOnlyError):
        op_working_set_update(ro, updates=[], confirmed=True)


# --- Window-level inspector adapter ------------------------------------------


@pytest.fixture
def window(tmp_path):
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp, VideoFile

    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    win._queue_probe_batch = lambda filepaths: None
    clip = tmp_path / "clip.mkv"
    clip.write_text("x")
    video = VideoFile(str(clip))
    video.movie_name = "Stored Title"
    video.year = "2019"
    video.scene_tag = "Scene"
    video.heroines = ["Pooja Hegde"]
    win._add_video_to_table(video)
    win._record_clip(video, current_path=video.filepath)
    yield win, video
    win.close()


def test_inspector_blank_fields_preserve_stored_values(window, monkeypatch):
    win, video = window
    from ui.inspector_panel import ClipEdit

    win.file_table.selectRow(0)
    monkeypatch.setattr(win.inspector_panel, "collect", lambda: ClipEdit(movie="", year="2021", heroines=[]))
    win.update_selected_from_form()

    record = win.clip_repo.get_by_path(video.filepath)
    assert record.movie_title == "Stored Title"  # blank did not wipe it
    assert record.year == "2021"
    assert video.movie_name == "Stored Title"
    assert video.year == "2021"


def test_inspector_failure_restores_working_set(window, monkeypatch):
    import rename_app as rename_app_module
    from control_plane import RevisionMismatchError
    from ui.inspector_panel import ClipEdit

    win, video = window
    win.file_table.selectRow(0)
    monkeypatch.setattr(win.inspector_panel, "collect", lambda: ClipEdit(movie="Changed", year="2022"))

    def _boom(*args, **kwargs):
        raise RevisionMismatchError("stale", current_revision=99, current_values={})

    monkeypatch.setattr(rename_app_module, "op_clip_edit", _boom)
    win.update_selected_from_form()

    assert video.movie_name == "Stored Title"  # restored, no phantom value
    assert video.year == "2019"
    record = win.clip_repo.get_by_path(video.filepath)
    assert record.movie_title == "Stored Title" and record.year == "2019"

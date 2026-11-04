"""tests/test_grouped_history_undo.py — Grouped History undo.

Pins (user-approved: all current data is temp/dev only, so the schema
change is free — no migration burden):
- A bulk edit is one History step, matching the session (one
  ClipFieldsCommand for N clips): its N per-record rows share one
  ``undo_group_id`` and collapse to ONE dialog row.
- Group undo reverts every row (per-record stack order still enforced);
  partial failure collects into ONE warning, never force-undo.
- Group redo round-trips through the per-row redo path.
- Singletons (NULL group, incl. all pre-group rows) render and behave
  exactly as today; the per-row ``batch_uuid`` stays unique per row.
"""

import os
import sys
import uuid

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import (
    ConfirmationRequiredError,
    NotFoundError,
    NotUndoneError,
    op_clip_edit,
    op_redo_data_edit_group,
    op_undo_data_edit_group,
)
from data_directory import DataDirectory
from database.clip_repo import ClipRecordModel
from database.history_repo import DataEditModel
from rename_app import ClipRenamerApp, VideoFile
from ui.dialogs.history_dialog import KIND_DATA_EDIT, KIND_DATA_EDIT_GROUP, RenameHistoryDialog
from ui.inspector_panel import ClipEdit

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


def _rev(win, video):
    return win.clip_repo.get_by_path(video.filepath).revision


def _title(win, video):
    return win.clip_repo.get_by_path(video.filepath).movie_title


def _bulk_via_gui(win, monkeypatch):
    """Drive the production bulk path: select all + one inspector apply."""
    win.file_table.selectAll()
    monkeypatch.setattr(win.inspector_panel, "collect", lambda: ClipEdit(source="SRC"))
    win.apply_bulk_edit()


def _group_edit_ids(win, gid):
    return [e.id for e in win.history_repo.list_data_edits_by_group(gid)]


def test_migration_adds_undo_group_id_column_and_ledger_row(window):
    cols = {r[1] for r in window.history_repo.db.fetchall("PRAGMA table_info(data_edit_history)")}
    assert "undo_group_id" in cols
    rows = window.history_repo.db.fetchall("SELECT version, name FROM schema_migrations ORDER BY version")
    assert (10, "data_edit_undo_groups") in [(r[0], r[1]) for r in rows]


def test_bulk_edit_mints_shared_group_id(window, tmp_path, monkeypatch):
    _seed(window, tmp_path, "a.mkv", "A Title")
    _seed(window, tmp_path, "b.mkv", "B Title")
    _bulk_via_gui(window, monkeypatch)

    edits = window.history_repo.list_data_edits()
    assert len(edits) == 2
    groups = {e.undo_group_id for e in edits}
    assert len(groups) == 1 and groups.pop() is not None  # one shared group
    assert len({e.batch_uuid for e in edits}) == 2  # per-row uuid untouched


def test_dialog_collapses_group_to_one_row():
    gid = str(uuid.uuid4())
    edits = [
        {
            "id": 1,
            "created_at": "2026-11-04T10:00:00",
            "actor": "user",
            "operation": "clip.edit",
            "target": "a.mkv",
            "summary": "Edited clip 'a.mkv'",
            "is_undone": False,
            "undo_group_id": gid,
        },
        {
            "id": 2,
            "created_at": "2026-11-04T10:00:01",
            "actor": "user",
            "operation": "clip.edit",
            "target": "b.mkv",
            "summary": "Edited clip 'b.mkv'",
            "is_undone": False,
            "undo_group_id": gid,
        },
        {
            "id": 3,
            "created_at": "2026-11-04T10:00:02",
            "actor": "user",
            "operation": "clip.edit",
            "target": "c.mkv",
            "summary": "Edited clip 'c.mkv'",
            "is_undone": False,
            "undo_group_id": None,
        },
    ]
    dialog = RenameHistoryDialog(history_data=[], undo_callback=lambda *a: None, data_edits=edits)
    keys = []
    for row in range(dialog.summary_table.rowCount()):
        item = dialog.summary_table.item(row, 0)
        keys.append(item.data(Qt.ItemDataRole.UserRole))
    assert dialog.summary_table.rowCount() == 2
    assert (KIND_DATA_EDIT_GROUP, gid) in keys
    assert (KIND_DATA_EDIT, 3) in keys
    group_row = next(r for r in range(dialog.summary_table.rowCount()) if keys[r][0] == KIND_DATA_EDIT_GROUP)
    assert "2 edits" in dialog.summary_table.item(group_row, 2).text()
    dialog.summary_table.selectRow(group_row)
    assert dialog.undo_button.isEnabled() is True
    assert "a.mkv" in dialog.details_text.toPlainText() and "b.mkv" in dialog.details_text.toPlainText()
    dialog.close()


def test_group_undo_reverts_all_rows(window, tmp_path):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    b = _seed(window, tmp_path, "b.mkv", "B Title")
    gid = str(uuid.uuid4())
    plane = window._build_plane()
    for video, new in ((a, "A2"), (b, "B2")):
        op_clip_edit(
            plane,
            src=video.filepath,
            expected_revision=_rev(window, video),
            fields={"title": new},
            confirmed=True,
            undo_group_id=gid,
        )
    result = op_undo_data_edit_group(plane, gid, confirmed=True)
    assert result["undone_count"] == 2 and result["failed"] == []
    assert _title(window, a) == "A Title" and _title(window, b) == "B Title"
    assert all(window.history_repo.get_data_edit(i).is_undone for i in _group_edit_ids(window, gid))


def test_group_undo_partial_single_warning(window, tmp_path, monkeypatch, warnings):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    b = _seed(window, tmp_path, "b.mkv", "B Title")
    _bulk_via_gui(window, monkeypatch)
    gid = next(e.undo_group_id for e in window.history_repo.list_data_edits() if e.undo_group_id)
    assert gid is not None
    # Newer edit on top of B only: B's group row is now out of order.
    record_b = window.clip_repo.get_by_path(b.filepath)
    op_clip_edit(
        window._build_plane(),
        src=b.filepath,
        expected_revision=record_b.revision,
        fields={"title": "B Newest"},
        confirmed=True,
    )
    window.undo_history_entry(gid, KIND_DATA_EDIT_GROUP)
    assert window.clip_repo.get_by_path(a.filepath).source == "WEB-DL"  # reverted
    assert window.clip_repo.get_by_path(b.filepath).source == "SRC"  # refused, kept
    assert len(warnings) == 1  # ONE warning for the whole group
    assert "b.mkv" in warnings[0][1]


def test_singleton_rows_unaffected(window, tmp_path):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    plane = window._build_plane()
    edit_id = op_clip_edit(
        plane,
        src=a.filepath,
        expected_revision=_rev(window, a),
        fields={"title": "A2"},
        confirmed=True,
    )["data_edit_id"]
    row = window.history_repo.get_data_edit(edit_id)
    assert row.undo_group_id is None
    dialog = RenameHistoryDialog(
        history_data=[],
        undo_callback=lambda *a: None,
        data_edits=[row.to_dict()],
    )
    assert dialog.summary_table.rowCount() == 1
    item = dialog.summary_table.item(0, 0)
    assert item.data(Qt.ItemDataRole.UserRole) == (KIND_DATA_EDIT, edit_id)
    dialog.close()


def test_group_undo_requires_confirmation(window, tmp_path):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    gid = str(uuid.uuid4())
    op_clip_edit(
        window._build_plane(),
        src=a.filepath,
        expected_revision=_rev(window, a),
        fields={"title": "A2"},
        confirmed=True,
        undo_group_id=gid,
    )
    with pytest.raises(ConfirmationRequiredError):
        op_undo_data_edit_group(window._build_plane(), gid, confirmed=False)


def test_group_redo_round_trip(window, tmp_path):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    b = _seed(window, tmp_path, "b.mkv", "B Title")
    gid = str(uuid.uuid4())
    plane = window._build_plane()
    for video, new in ((a, "A2"), (b, "B2")):
        op_clip_edit(
            plane,
            src=video.filepath,
            expected_revision=_rev(window, video),
            fields={"title": new},
            confirmed=True,
            undo_group_id=gid,
        )
    op_undo_data_edit_group(plane, gid, confirmed=True)
    assert _title(window, a) == "A Title" and _title(window, b) == "B Title"
    result = op_redo_data_edit_group(plane, gid, confirmed=True)
    assert result["redone_count"] == 2 and result["failed"] == []
    assert _title(window, a) == "A2" and _title(window, b) == "B2"
    assert all(not window.history_repo.get_data_edit(i).is_undone for i in _group_edit_ids(window, gid))
    with pytest.raises(NotUndoneError):
        op_redo_data_edit_group(plane, gid, confirmed=True)  # nothing undone left


def test_group_redo_mixed_operations_partial(window, tmp_path):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    gid = str(uuid.uuid4())
    plane = window._build_plane()
    op_clip_edit(
        plane,
        src=a.filepath,
        expected_revision=_rev(window, a),
        fields={"title": "A2"},
        confirmed=True,
        undo_group_id=gid,
    )
    # A non-clip.edit row sharing the group (fabricated: redo has no path for it).
    other = window.history_repo.record_data_edit(
        DataEditModel(
            operation="template.add",
            target="template:Demo",
            revision_type="sha256",
            revision_before=None,
            revision_after="deadbeef",
            summary="Added preset",
            actor="user",
            undo_group_id=gid,
            is_undone=True,
        )
    )
    op_undo_data_edit_group(plane, gid, confirmed=True)
    result = op_redo_data_edit_group(plane, gid, confirmed=True)
    assert result["redone_count"] == 1
    assert len(result["failed"]) == 1 and result["failed"][0]["id"] == other.id
    assert _title(window, a) == "A2"


def test_session_bulk_undo_still_one_step(window, tmp_path, monkeypatch):
    a = _seed(window, tmp_path, "a.mkv", "A Title")
    b = _seed(window, tmp_path, "b.mkv", "B Title")
    _bulk_via_gui(window, monkeypatch)
    assert window.undo_stack.undo_label == "Bulk edit (2 clips)"
    assert window.clip_repo.get_by_path(a.filepath).source == "SRC"
    window.undo_session_command()  # one Ctrl+Z reverts both, as before
    assert window.clip_repo.get_by_path(a.filepath).source == "WEB-DL"
    assert window.clip_repo.get_by_path(b.filepath).source == "WEB-DL"
    edits = window.history_repo.list_data_edits()
    assert all(e.is_undone for e in edits)


def test_unknown_group_undo_is_not_found(window):
    with pytest.raises(NotFoundError):
        op_undo_data_edit_group(window._build_plane(), "no-such-group", confirmed=True)

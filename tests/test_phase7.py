"""tests/test_phase7.py — Phase 7: undo extension for data edits.

- ID routing: the kind discriminator (batch vs data_edit); a numeric
  collision across the two id spaces refuses as ambiguous (never positional
  priority); unknown ids are a clean not_found.
- Inverse round-trips for clip.edit / codebook.edit / template.edit /
  template.add via op_undo, the MCP undo tool, and the CLI undo verb —
  values AND revision tokens restored (undo is a stack per record).
- Out-of-order contract: undoing a non-top edit fails the revision check and
  names the newer id to undo first; top-down undo then succeeds.
- Double-undo -> already_undone; undo requires confirm; --read-only refuses.
- Feed: undo emits activity_events with the Phase 4 dispatcher affected keys.
- GUI History dialog (offscreen): data-edit rows shown, kind-tagged
  selection, undo button routes (undo_id, kind) to the callback; undo works
  from the GUI window through the same op path.
"""

import json

import pytest
from PySide6.QtWidgets import QMessageBox

from cli.__main__ import main as cli_main
from clip_mcp.server import tool_undo
from control_plane import (
    ACTOR_CLI,
    ACTOR_MCP,
    AlreadyUndoneError,
    ConfirmationRequiredError,
    ControlPlaneError,
    NotFoundError,
    ReadOnlyError,
    RevisionMismatchError,
    _all_presets,
    build_control_plane,
    op_clip_edit,
    op_codebook_add,
    op_codebook_edit,
    op_template_add,
    op_template_edit,
    op_templates_detail,
    op_undo,
    op_undo_data_edit,
)
from database import ActressModel
from database.clip_repo import ClipRecordModel
from database.history_repo import RenameBatchModel


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    # One seeded actress so cast resolution produces real codes.
    plane.actress_repo.upsert(ActressModel(canonical_name="Rashmika Mandanna", code="HN26"))
    yield plane
    plane.db.close()


@pytest.fixture
def ro_cp(cp):
    """A read-only plane on the SAME data dir: --read-only must kill undo."""
    plane = build_control_plane(data_dir=str(cp.data_dir.root), read_only=True, actor=ACTOR_CLI)
    yield plane
    plane.db.close()


def _seed_clip(cp, path="/tmp/p7/clip1.mp4", **fields):
    fields.setdefault("filename", "clip1.mp4")
    fields.setdefault("movie_title", "Original Title")
    record = ClipRecordModel(path=path, **fields)
    return cp.clip_repo.upsert(record)


def _latest_event(cp, operation="undo"):
    events = [e for e in cp.activity_repo.since(0) if e.operation == operation]
    assert events, "expected an undo activity event"
    return events[-1]


# ---------------------------------------------------------------------------
# Inverse round-trips (op_undo)
# ---------------------------------------------------------------------------


def test_clip_edit_undo_roundtrip_restores_values_and_revision(cp):
    rec = _seed_clip(cp)
    assert rec.revision == 1
    edit = op_clip_edit(
        cp, src=rec.path, expected_revision=1, fields={"title": "New Title", "year": "2024"}, confirmed=True
    )
    eid = edit["data_edit_id"]
    assert edit["revision"] == 2

    result = op_undo(cp, eid, confirmed=True)  # no kind: auto-routes to the data edit
    assert result["data_edit_id"] == eid
    assert result["kind"] == "data_edit"
    assert result["operation"] == "clip.edit"
    assert result["undone"] is True

    cur = cp.clip_repo.get_by_path(rec.path)
    assert cur.movie_title == "Original Title"
    assert cur.year == ""
    assert cur.revision == 1  # the pre-edit token is restored: undo is a stack
    assert cp.history_repo.get_data_edit(eid).is_undone is True

    event = _latest_event(cp)
    assert event.actor == ACTOR_MCP
    assert event.affected == {"paths": [rec.path]}


def test_clip_edit_undo_restores_cast(cp):
    rec = _seed_clip(cp)
    edit = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"cast": ["Rashmika Mandanna"]}, confirmed=True)
    mid = cp.clip_repo.get_by_path(rec.path)
    assert [m.code for m in mid.cast] == ["HN26"]

    op_undo(cp, edit["data_edit_id"], confirmed=True)
    cur = cp.clip_repo.get_by_path(rec.path)
    assert cur.cast == []
    assert cur.revision == 1


def test_codebook_edit_undo_roundtrip(cp):
    added = op_codebook_add(cp, name="Test Star", code="HN99", aliases=["TS"], confirmed=True)
    entry_id = added["added"]["id"]
    rev = added["added"]["revision"]
    edit = op_codebook_edit(
        cp, entry_id=entry_id, expected_revision=rev, fields={"name": "Renamed Star", "aliases": ["RS"]}, confirmed=True
    )
    eid = edit["data_edit_id"]

    result = op_undo(cp, eid, confirmed=True)
    assert result["operation"] == "codebook.edit"

    cur = cp.actress_repo.get_by_id(entry_id)
    assert cur.canonical_name == "Test Star"
    assert cur.aliases == ["TS"]
    assert cur.revision == rev
    # The resolver sees the restored entry immediately.
    assert cp.actress_repo.get_by_name("Test Star") is not None

    event = _latest_event(cp)
    assert event.affected == {"codebook_ids": [entry_id]}


def test_template_edit_undo_roundtrip(cp):
    op_template_add(cp, name="P7 Preset", pattern="{title} ({year})", confirmed=True)
    detail = op_templates_detail(cp)
    rev = next(p["revision"] for p in detail["presets"] if p["name"] == "P7 Preset")
    edit = op_template_edit(cp, name="P7 Preset", expected_revision=rev, pattern="{title} [{year}]", confirmed=True)
    eid = edit["data_edit_id"]

    result = op_undo(cp, eid, confirmed=True)
    assert result["operation"] == "template.edit"

    assert _all_presets(cp)["P7 Preset"] == "{title} ({year})"
    event = _latest_event(cp)
    assert event.affected == {"templates": ["P7 Preset"]}


def test_template_add_undo_removes_preset(cp):
    added = op_template_add(cp, name="P7 Temp", pattern="{title}", confirmed=True)
    assert "P7 Temp" in _all_presets(cp)

    result = op_undo(cp, added["data_edit_id"], confirmed=True)
    assert result["operation"] == "template.add"
    assert "P7 Temp" not in _all_presets(cp)

    event = _latest_event(cp)
    assert event.affected == {"templates": ["P7 Temp"]}


def test_template_add_undo_refuses_when_preset_edited_after(cp):
    """The SHA pre-check: the preset changed after creation, so removing it
    would silently delete newer content — undo the template.edit first."""
    added = op_template_add(cp, name="P7 Temp2", pattern="{title}", confirmed=True)
    add_id = added["data_edit_id"]
    detail = op_templates_detail(cp)
    rev = next(p["revision"] for p in detail["presets"] if p["name"] == "P7 Temp2")
    edit = op_template_edit(cp, name="P7 Temp2", expected_revision=rev, pattern="{title}!", confirmed=True)

    with pytest.raises(RevisionMismatchError) as excinfo:
        op_undo(cp, add_id, confirmed=True)
    assert str(edit["data_edit_id"]) in str(excinfo.value)  # names the newer id
    assert "P7 Temp2" in _all_presets(cp)  # not removed

    op_undo(cp, edit["data_edit_id"], confirmed=True)
    assert _all_presets(cp)["P7 Temp2"] == "{title}"
    op_undo(cp, add_id, confirmed=True)
    assert "P7 Temp2" not in _all_presets(cp)


# ---------------------------------------------------------------------------
# Out-of-order contract
# ---------------------------------------------------------------------------


def test_out_of_order_undo_refuses_naming_newer_id_then_unwinds(cp):
    rec = _seed_clip(cp)
    first = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "Edit One"}, confirmed=True)
    second = op_clip_edit(cp, src=rec.path, expected_revision=2, fields={"title": "Edit Two"}, confirmed=True)
    id_first, id_second = first["data_edit_id"], second["data_edit_id"]

    # Undoing the older edit first must FAIL the revision check (expected 2,
    # found 3) and name the newer id — undo is a stack, not a time machine.
    with pytest.raises(RevisionMismatchError) as excinfo:
        op_undo(cp, id_first, confirmed=True)
    assert str(id_second) in str(excinfo.value)
    assert excinfo.value.code == "revision_mismatch"
    mid = cp.clip_repo.get_by_path(rec.path)
    assert mid.movie_title == "Edit Two" and mid.revision == 3

    # Top-down unwind: newer first, then the older — both OK, tokens restored.
    op_undo(cp, id_second, confirmed=True)
    mid = cp.clip_repo.get_by_path(rec.path)
    assert mid.movie_title == "Edit One" and mid.revision == 2

    op_undo(cp, id_first, confirmed=True)
    cur = cp.clip_repo.get_by_path(rec.path)
    assert cur.movie_title == "Original Title" and cur.revision == 1


def test_out_of_order_template_edit_names_newer_id(cp):
    op_template_add(cp, name="P7 Stack", pattern="v1", confirmed=True)
    d1 = op_templates_detail(cp)
    r1 = next(p["revision"] for p in d1["presets"] if p["name"] == "P7 Stack")
    e1 = op_template_edit(cp, name="P7 Stack", expected_revision=r1, pattern="v2", confirmed=True)
    d2 = op_templates_detail(cp)
    r2 = next(p["revision"] for p in d2["presets"] if p["name"] == "P7 Stack")
    e2 = op_template_edit(cp, name="P7 Stack", expected_revision=r2, pattern="v3", confirmed=True)

    with pytest.raises(RevisionMismatchError) as excinfo:
        op_undo(cp, e1["data_edit_id"], confirmed=True)
    assert str(e2["data_edit_id"]) in str(excinfo.value)

    op_undo(cp, e2["data_edit_id"], confirmed=True)
    assert _all_presets(cp)["P7 Stack"] == "v2"
    op_undo(cp, e1["data_edit_id"], confirmed=True)
    assert _all_presets(cp)["P7 Stack"] == "v1"


def test_double_undo_is_clean_already_undone(cp):
    rec = _seed_clip(cp)
    edit = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "X"}, confirmed=True)
    op_undo(cp, edit["data_edit_id"], confirmed=True)

    with pytest.raises(AlreadyUndoneError) as excinfo:
        op_undo(cp, edit["data_edit_id"], confirmed=True)
    assert excinfo.value.code == "already_undone"
    assert "already been undone" in str(excinfo.value).lower() or "already undone" in str(excinfo.value).lower()
    # No double-apply: the record is untouched by the refused undo.
    assert cp.clip_repo.get_by_path(rec.path).movie_title == "Original Title"


# ---------------------------------------------------------------------------
# ID routing
# ---------------------------------------------------------------------------


def test_unknown_id_is_clean_not_found(cp):
    with pytest.raises(NotFoundError) as excinfo:
        op_undo(cp, 424242, confirmed=True)
    assert excinfo.value.code == "not_found"
    with pytest.raises(NotFoundError):
        op_undo(cp, 424242, confirmed=True, kind="batch")
    with pytest.raises(NotFoundError):
        op_undo(cp, 424242, confirmed=True, kind="data_edit")
    with pytest.raises(ControlPlaneError) as excinfo:
        op_undo(cp, 1, confirmed=True, kind="bogus")
    assert excinfo.value.code == "usage"


def test_id_collision_refuses_ambiguous_and_routes_with_kind(cp):
    """Both tables start their id sequences at 1: a batch id and a data-edit
    id collide by construction. Auto-routing must refuse as ambiguous; an
    explicit kind must route each correctly (never a batch mistaken for a
    data edit or vice versa)."""
    batch = cp.history_repo.record_batch(RenameBatchModel(timestamp="2026-10-19T00:00:00", total_files=0))
    assert batch.id == 1
    rec = _seed_clip(cp)
    edit = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "Collide"}, confirmed=True)
    assert edit["data_edit_id"] == 1

    with pytest.raises(ControlPlaneError) as excinfo:
        op_undo(cp, 1, confirmed=True)
    assert excinfo.value.code == "ambiguous"
    assert "kind='batch'" in str(excinfo.value) and "kind='data_edit'" in str(excinfo.value)

    # kind="batch": the rename-batch path (no items -> nothing to restore).
    batch_result = op_undo(cp, 1, confirmed=True, kind="batch")
    assert batch_result["batch_id"] == 1
    assert batch_result["success_count"] == 0
    # The data edit is untouched by the batch undo.
    assert cp.clip_repo.get_by_path(rec.path).movie_title == "Collide"
    assert cp.history_repo.get_data_edit(1).is_undone is False

    # kind="data_edit": the inverse path.
    edit_result = op_undo(cp, 1, confirmed=True, kind="data_edit")
    assert edit_result["data_edit_id"] == 1
    assert edit_result["kind"] == "data_edit"
    assert cp.clip_repo.get_by_path(rec.path).movie_title == "Original Title"


def test_batch_only_id_still_routes_without_kind(cp):
    """Back-compat: an id that exists only as a batch needs no kind."""
    batch = cp.history_repo.record_batch(RenameBatchModel(timestamp="2026-10-19T00:00:00", total_files=0))
    result = op_undo(cp, batch.id, confirmed=True)
    assert result["batch_id"] == batch.id


# ---------------------------------------------------------------------------
# Safety gates
# ---------------------------------------------------------------------------


def test_undo_requires_confirm(cp):
    rec = _seed_clip(cp)
    edit = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "X"}, confirmed=True)
    with pytest.raises(ConfirmationRequiredError):
        op_undo(cp, edit["data_edit_id"])
    with pytest.raises(ConfirmationRequiredError):
        op_undo_data_edit(cp, edit["data_edit_id"])


def test_undo_refused_in_read_only(cp, ro_cp):
    rec = _seed_clip(cp)
    edit = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "X"}, confirmed=True)
    with pytest.raises(ReadOnlyError):
        op_undo(ro_cp, edit["data_edit_id"], confirmed=True)
    with pytest.raises(ReadOnlyError):
        op_undo_data_edit(ro_cp, edit["data_edit_id"], confirmed=True)


# ---------------------------------------------------------------------------
# MCP tool + CLI verb
# ---------------------------------------------------------------------------


def test_mcp_undo_tool_data_edit(cp):
    rec = _seed_clip(cp)
    edit = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "MCP"}, confirmed=True)
    eid = edit["data_edit_id"]

    payload = json.loads(tool_undo(cp, eid, confirm=True))
    assert payload["data_edit_id"] == eid
    assert payload["kind"] == "data_edit"
    assert cp.clip_repo.get_by_path(rec.path).movie_title == "Original Title"

    # Unknown id: clean not_found, no traceback.
    payload = json.loads(tool_undo(cp, 424242, confirm=True))
    assert payload["error"]["code"] == "not_found"

    # Confirm gate inherited.
    payload = json.loads(tool_undo(cp, eid, confirm=False))
    assert payload["error"]["code"] == "confirmation_required"

    # kind discriminator inherited.
    rec2 = _seed_clip(cp, path="/tmp/p7/clip2.mp4")
    edit2 = op_clip_edit(cp, src=rec2.path, expected_revision=1, fields={"title": "MCP2"}, confirmed=True)
    payload = json.loads(tool_undo(cp, edit2["data_edit_id"], confirm=True, kind="data_edit"))
    assert payload["data_edit_id"] == edit2["data_edit_id"]


def _run_cli(argv, capsys):
    code = cli_main(argv)
    out = capsys.readouterr()
    try:
        payload = json.loads(out.out) if out.out.strip() else None
    except json.JSONDecodeError:
        payload = None
    return code, payload, out.err


def test_cli_undo_data_edit(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    try:
        rec = ClipRecordModel(path="/tmp/p7c/clip1.mp4", filename="clip1.mp4", movie_title="CLI Orig")
        plane.clip_repo.upsert(rec)
        edit = op_clip_edit(plane, src=rec.path, expected_revision=1, fields={"title": "CLI Edit"}, confirmed=True)
        eid = edit["data_edit_id"]
    finally:
        plane.db.close()

    code, payload, _ = _run_cli(["--data-dir", str(data), "undo", "--batch-id", str(eid), "--yes"], capsys)
    assert code == 0
    assert payload["data_edit_id"] == eid
    assert payload["kind"] == "data_edit"

    # Unknown id -> exit 2, not_found on stderr JSON.
    code, _, err = _run_cli(["--data-dir", str(data), "undo", "--batch-id", "424242", "--yes"], capsys)
    assert code == 2
    assert json.loads(err)["error"]["code"] == "not_found"

    # Missing --yes -> exit 2, confirmation_required.
    code, _, err = _run_cli(["--data-dir", str(data), "undo", "--batch-id", str(eid)], capsys)
    assert code == 2
    assert json.loads(err)["error"]["code"] == "confirmation_required"

    # --kind data_edit routes explicitly.
    plane2 = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    try:
        edit2 = op_clip_edit(plane2, src=rec.path, expected_revision=1, fields={"title": "CLI Edit 2"}, confirmed=True)
    finally:
        plane2.db.close()
    code, payload, _ = _run_cli(
        ["--data-dir", str(data), "undo", "--batch-id", str(edit2["data_edit_id"]), "--yes", "--kind", "data_edit"],
        capsys,
    )
    assert code == 0
    assert payload["data_edit_id"] == edit2["data_edit_id"]


# ---------------------------------------------------------------------------
# GUI History dialog (offscreen)
# ---------------------------------------------------------------------------


def _batch_dict(batch_id, undone=False):
    return {
        "id": batch_id,
        "timestamp": "2026-10-19T10:00:00",
        "renames": [{"src": "/a.mp4", "dst": "/b.mp4"}],
        "is_undone": undone,
    }


def _edit_dict(edit_id, operation="clip.edit", undone=False):
    return {
        "id": edit_id,
        "kind": "data_edit",
        "operation": operation,
        "target": "/tmp/p7/clip1.mp4",
        "actor": "mcp",
        "summary": "Edited clip 'clip1.mp4' (title)",
        "forward": {"fields": {"title": "X"}},
        "created_at": "2026-10-19T10:05:00",
        "is_undone": undone,
    }


def test_history_dialog_shows_data_edit_rows_and_undo_routes_kind(monkeypatch):
    from ui.dialogs.history_dialog import KIND_BATCH, KIND_DATA_EDIT, RenameHistoryDialog

    calls = []
    dialog = RenameHistoryDialog(
        [_batch_dict(7)],
        lambda undo_id, kind: calls.append((undo_id, kind)),
        data_edits=[_edit_dict(3), _edit_dict(4, operation="template.add", undone=True)],
    )
    try:
        assert dialog.summary_table.rowCount() == 3
        kinds = [dialog.summary_table.item(r, 1).text() for r in range(3)]
        assert kinds == ["Rename batch", "Data edit", "Data edit"]
        # Newest first within each section: batch 7, then edits 4, 3.
        from PySide6.QtCore import Qt

        keys = [dialog.summary_table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in range(3)]
        assert keys == [(KIND_BATCH, 7), (KIND_DATA_EDIT, 4), (KIND_DATA_EDIT, 3)]
        summaries = [dialog.summary_table.item(r, 2).text() for r in range(3)]
        assert "mcp: clip.edit" in summaries[2]
        assert "undone" in summaries[1]

        # Selecting the live data-edit row enables undo with kind routing.
        dialog.summary_table.selectRow(2)
        assert dialog.undo_button.isEnabled()
        assert "clip.edit" in dialog.details_text.toPlainText()

        # The already-undone data-edit row cannot be undone again.
        dialog.summary_table.selectRow(1)
        assert not dialog.undo_button.isEnabled()
        assert "already been undone" in dialog.details_text.toPlainText()

        # Undo click asks for confirmation, then calls back with (id, kind).
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        dialog.summary_table.selectRow(2)
        dialog.on_undo_clicked()
        assert calls == [(3, KIND_DATA_EDIT)]

        # refresh() accepts fresh rows for both sections.
        dialog.refresh([_batch_dict(8)], [_edit_dict(5)])
        assert dialog.summary_table.rowCount() == 2
    finally:
        dialog.close()


def test_gui_window_undo_data_edit_entry(tmp_path):
    """End-to-end through the real window: the History dialog's undo path for
    a data edit restores the record via the same op the MCP uses."""
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "wdata"))
    try:
        plane = build_control_plane(data_dir=str(window.data_dir.root), actor=ACTOR_MCP)
        try:
            rec = ClipRecordModel(path="/tmp/p7w/clip1.mp4", filename="clip1.mp4", movie_title="W Orig")
            plane.clip_repo.upsert(rec)
            edit = op_clip_edit(plane, src=rec.path, expected_revision=1, fields={"title": "W Edit"}, confirmed=True)
        finally:
            plane.db.close()

        window._undo_data_edit_entry(edit["data_edit_id"])
        cur = window.clip_repo.get_by_path(rec.path)
        assert cur.movie_title == "W Orig"
        assert cur.revision == 1
        assert window.history_repo.get_data_edit(edit["data_edit_id"]).is_undone is True
        # The undo landed in the feed with the dispatcher shape.
        events = [e for e in window.activity_repo.since(0) if e.operation == "undo"]
        assert events and events[-1].affected == {"paths": [rec.path]}
        assert events[-1].actor == "user"
    finally:
        window.close()

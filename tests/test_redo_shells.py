"""MCP + CLI shells for redo (thin shells over op_redo_data_edit).

The plane op already existed since undo-migration Step 3 (clip.edit only,
expects the revision token the undo restored, refuses out-of-order edits
rather than clobbering newer changes, confirm-gated, read-only-blocked),
but agents never had a tool or verb for it. These tests pin the shells
only: the op itself is covered by tests/test_session_field_undo.py.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from cli.__main__ import main as cli_main
from clip_mcp.server import tool_redo
from control_plane import (
    build_control_plane,
    op_clip_edit,
    op_template_add,
    op_undo_data_edit,
)
from database.clip_repo import ClipRecordModel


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
        )
    )
    yield p
    p.db.close()


@pytest.fixture
def workdir(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return data


def _title(plane, path):
    return plane.clip_repo.get_by_path(path).movie_title


def _edit(plane, path, title):
    return op_clip_edit(
        plane,
        src=path,
        expected_revision=plane.clip_repo.get_by_path(path).revision,
        fields={"title": title},
        confirmed=True,
    )["data_edit_id"]


def _run_cli(argv, capsys):
    """Run the CLI in-process, returning (exit_code, stdout_json, stderr_json)."""
    code = cli_main(argv)
    out = capsys.readouterr()
    try:
        payload = json.loads(out.out) if out.out.strip() else None
    except json.JSONDecodeError:
        payload = None
    try:
        err = json.loads(out.err) if out.err.strip() else None
    except json.JSONDecodeError:
        err = None
    return code, payload, err


def test_mcp_redo_round_trip(plane, tmp_path):
    path = str(tmp_path / "a.mkv")
    edit_id = _edit(plane, path, "New Title")
    op_undo_data_edit(plane, edit_id, confirmed=True)
    assert _title(plane, path) == "Stored Title"
    assert plane.history_repo.get_data_edit(edit_id).is_undone is True

    out = json.loads(tool_redo(plane, edit_id=edit_id, confirm=True))
    assert out["redone"] is True
    assert out["data_edit_id"] == edit_id
    assert out["operation"] == "clip.edit"
    assert _title(plane, path) == "New Title"
    assert plane.history_repo.get_data_edit(edit_id).is_undone is False

    # The redone row is undoable again through the plane.
    op_undo_data_edit(plane, edit_id, confirmed=True)
    assert _title(plane, path) == "Stored Title"


def test_mcp_redo_without_confirm_is_refused(plane, tmp_path):
    path = str(tmp_path / "a.mkv")
    edit_id = _edit(plane, path, "New Title")
    op_undo_data_edit(plane, edit_id, confirmed=True)

    out = json.loads(tool_redo(plane, edit_id=edit_id))
    assert out["error"]["code"] == "confirmation_required"
    assert _title(plane, path) == "Stored Title"
    assert plane.history_repo.get_data_edit(edit_id).is_undone is True


def test_mcp_redo_not_undone_is_refused(plane, tmp_path):
    path = str(tmp_path / "a.mkv")
    edit_id = _edit(plane, path, "New Title")

    out = json.loads(tool_redo(plane, edit_id=edit_id, confirm=True))
    assert out["error"]["code"] == "not_undone"
    assert _title(plane, path) == "New Title"


def test_mcp_redo_out_of_order_is_refused(plane, tmp_path):
    path = str(tmp_path / "a.mkv")
    first = _edit(plane, path, "Middle Title")
    op_undo_data_edit(plane, first, confirmed=True)
    assert _title(plane, path) == "Stored Title"
    # A newer edit on top (another window / copilot): the record moved off
    # the token the undo restored, so redo of the older edit must refuse.
    _edit(plane, path, "Newer Title")

    out = json.loads(tool_redo(plane, edit_id=first, confirm=True))
    assert out["error"]["code"] == "revision_mismatch"
    assert _title(plane, path) == "Newer Title"


def test_mcp_redo_unknown_id_is_not_found(plane):
    out = json.loads(tool_redo(plane, edit_id=999999, confirm=True))
    assert out["error"]["code"] == "not_found"


def test_mcp_redo_non_clip_edit_is_usage(plane):
    added = op_template_add(plane, name="Shell", pattern="{title}", confirmed=True)
    edit_id = added["data_edit_id"]
    op_undo_data_edit(plane, edit_id, confirmed=True)

    out = json.loads(tool_redo(plane, edit_id=edit_id, confirm=True))
    assert out["error"]["code"] == "usage"


def test_cli_redo_passes_confirm_through(workdir, capsys, tmp_path):
    plane = build_control_plane(data_dir=str(workdir))
    try:
        path = str(tmp_path / "a.mkv")
        plane.clip_repo.upsert(
            ClipRecordModel(
                path=path,
                filename="A.mkv",
                movie_title="Stored Title",
                year="2019",
                scene_tag="Scene",
                source="WEB-DL",
            )
        )
        edit_id = _edit(plane, path, "New Title")
        op_undo_data_edit(plane, edit_id, confirmed=True)
    finally:
        plane.db.close()

    # Without --yes the verb refuses and the edit stays undone: args.yes is
    # the only confirmation channel, so this proves the verb passes it through.
    code, _, err = _run_cli(
        ["--data-dir", str(workdir), "redo", "--edit-id", str(edit_id)],
        capsys,
    )
    assert code == 2
    assert err["error"]["code"] == "confirmation_required"

    code, payload, _ = _run_cli(
        ["--data-dir", str(workdir), "redo", "--edit-id", str(edit_id), "--yes"],
        capsys,
    )
    assert code == 0
    assert payload["redone"] is True
    assert payload["data_edit_id"] == edit_id

    plane = build_control_plane(data_dir=str(workdir))
    try:
        assert _title(plane, path) == "New Title"
        assert plane.history_repo.get_data_edit(edit_id).is_undone is False
    finally:
        plane.db.close()

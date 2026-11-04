"""MCP + CLI shells for template delete (thin shells over op_template_delete).

The plane op already existed since Phase 1d (factory-immutable, unknown ->
not_found, SHA-256 revision-checked, confirm-gated, read-only-blocked), but
agents never had a tool or verb for it. These tests pin the shells only: the
op itself is covered by tests/test_phase1d_templates.py.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from cli.__main__ import main as cli_main
from clip_mcp.server import tool_template_delete
from control_plane import (
    build_control_plane,
    op_template_add,
    op_templates_detail,
    op_undo_data_edit,
)


@pytest.fixture
def plane(tmp_path):
    p = build_control_plane(data_dir=str(tmp_path / "data"))
    yield p
    p.db.close()


@pytest.fixture
def workdir(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return data


def _add(plane, name="Shell", pattern="{title}"):
    op_template_add(plane, name=name, pattern=pattern, confirmed=True)


def _revision(plane, name):
    for e in op_templates_detail(plane)["presets"]:
        if e["name"] == name:
            return e["revision"]
    raise AssertionError(f"preset {name!r} missing")


def _names(plane):
    return [e["name"] for e in op_templates_detail(plane)["presets"]]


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


def test_mcp_delete_success_and_undo_restore(plane):
    _add(plane)
    rev = _revision(plane, "Shell")
    out = json.loads(tool_template_delete(plane, name="Shell", expected_revision=rev, confirm=True))
    assert out["deleted"] == "Shell"
    assert out["revision_before"] == rev
    assert "data_edit_id" in out
    assert "Shell" not in _names(plane)

    # The captured inverse restores the preset through the plane.
    op_undo_data_edit(plane, out["data_edit_id"], confirmed=True)
    assert "Shell" in _names(plane)


def test_mcp_delete_without_confirm_is_refused(plane):
    _add(plane)
    rev = _revision(plane, "Shell")
    out = json.loads(tool_template_delete(plane, name="Shell", expected_revision=rev))
    assert out["error"]["code"] == "confirmation_required"
    assert "Shell" in _names(plane)


def test_mcp_delete_factory_preset_is_usage_error(plane):
    out = json.loads(tool_template_delete(plane, name="Canonical (Default)", expected_revision="0" * 64, confirm=True))
    assert out["error"]["code"] == "usage"


def test_mcp_delete_unknown_preset_is_not_found(plane):
    out = json.loads(tool_template_delete(plane, name="No Such Preset", expected_revision="0" * 64, confirm=True))
    assert out["error"]["code"] == "not_found"


def test_cli_delete_passes_confirm_through(workdir, capsys):
    code, payload, _ = _run_cli(
        ["--data-dir", str(workdir), "template", "add", "--name", "Shell", "--pattern", "{title}", "--yes"],
        capsys,
    )
    assert code == 0
    assert payload["added"]["name"] == "Shell"

    plane = build_control_plane(data_dir=str(workdir))
    try:
        rev = _revision(plane, "Shell")
    finally:
        plane.db.close()

    # Without --yes the verb refuses and the preset survives: args.yes is the
    # only confirmation channel, so this proves the verb passes it through.
    code, _, err = _run_cli(
        [
            "--data-dir",
            str(workdir),
            "template",
            "delete",
            "--name",
            "Shell",
            "--expected-revision",
            rev,
        ],
        capsys,
    )
    assert code == 2
    assert err["error"]["code"] == "confirmation_required"

    code, payload, _ = _run_cli(
        [
            "--data-dir",
            str(workdir),
            "template",
            "delete",
            "--name",
            "Shell",
            "--expected-revision",
            rev,
            "--yes",
        ],
        capsys,
    )
    assert code == 0
    assert payload["deleted"] == "Shell"

    plane = build_control_plane(data_dir=str(workdir))
    try:
        assert "Shell" not in _names(plane)
    finally:
        plane.db.close()

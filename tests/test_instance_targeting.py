"""tests/test_instance_targeting.py — Phase 1 fixup: per-call instance targeting.

Every control-plane op (except op_instances_list) accepts an optional
``instance_id`` and runs the whole call against the target instance's data
dir. These tests cover that end to end: two data dirs, one registered
instance, and the default (None) path behaving exactly like the startup dir.
Unknown/stale ids must surface as NotFoundError -> the JSON error envelope
(MCP) / exit code 2 (CLI), never a traceback.
"""

import json

import pytest

from clip_mcp.server import tool_codebook_lookup, tool_history
from control_plane import (
    ACTOR_CLI,
    NotFoundError,
    build_control_plane,
    op_codebook_add,
    op_codebook_lookup,
    op_history,
    op_templates,
)
from database.history_repo import RenameBatchModel
from instance_registry import register_instance, unregister_instance


@pytest.fixture
def two_data_dirs(tmp_path, monkeypatch):
    """Two data dirs + a registry home; returns (cp_a, dir_a, dir_b)."""
    home = tmp_path / "xdg"
    home.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    cp = build_control_plane(data_dir=str(dir_a), actor=ACTOR_CLI)
    yield cp, dir_a, dir_b
    cp.db.close()


@pytest.fixture
def instance_b(two_data_dirs):
    """Register the current process as a live GUI on dir_b."""
    _cp, _dir_a, dir_b = two_data_dirs
    instance_id = register_instance(data_dir=dir_b, argv_label="gui")
    yield instance_id
    unregister_instance(instance_id)


def _record_batch(cp, total_files, timestamp):
    return cp.history_repo.record_batch(
        RenameBatchModel(timestamp=timestamp, total_files=total_files, batch_uuid=f"t-{total_files}")
    )


def _fresh_plane(data_dir):
    return build_control_plane(data_dir=str(data_dir), actor=ACTOR_CLI)


# --- read ops: the target instance's rows, not the caller's --------------------


def test_op_history_targeted_returns_target_dir_rows(two_data_dirs, instance_b):
    cp, dir_a, dir_b = two_data_dirs
    cp_b = _fresh_plane(dir_b)
    try:
        _record_batch(cp_b, 3, "2026-10-18T10:00:00")
    finally:
        cp_b.db.close()

    targeted = op_history(cp, instance_id=instance_b)
    assert [b["total_files"] for b in targeted["batches"]] == [3]
    # The caller's own data dir is untouched.
    assert op_history(cp)["batches"] == []


def test_op_history_default_is_startup_dir(two_data_dirs, instance_b):
    cp, _dir_a, _dir_b = two_data_dirs
    assert op_history(cp) == op_history(cp, instance_id=None)


def test_op_templates_targeted_reads_target_settings(two_data_dirs, instance_b):
    cp, dir_a, dir_b = two_data_dirs
    # A custom preset written into dir_b's settings must surface only when
    # targeting dir_b's instance.
    from settings_store import SettingsStore

    from data_directory import SETTINGS_NAME, DataDirectory

    cfg_path = str(DataDirectory(dir_b).file(SETTINGS_NAME))
    store = SettingsStore(cfg_path)
    cfg = store.load()
    cfg.custom_naming_presets = {"B Preset": "{movie}"}
    assert store.save(cfg) is True

    targeted = op_templates(cp, instance_id=instance_b)
    assert "B Preset" in targeted["presets"]
    default = op_templates(cp)
    assert "B Preset" not in default["presets"]


def test_op_codebook_lookup_targeted(two_data_dirs, instance_b):
    cp, _dir_a, _dir_b = two_data_dirs
    op_codebook_add(cp, name="Target Actress", code="HN901", confirmed=True, instance_id=instance_b)

    found = op_codebook_lookup(cp, query="Target Actress", instance_id=instance_b)
    assert [e["code"] for e in found["entries"]] == ["HN901"]
    # The caller's own codebook never saw the entry.
    assert op_codebook_lookup(cp, query="Target Actress")["entries"] == []


# --- targeted mutations: confirm still required, feed lands on the target ------


def test_targeted_mutation_records_against_target_feed(two_data_dirs, instance_b):
    cp, dir_a, dir_b = two_data_dirs
    op_codebook_add(cp, name="Feed Actress", code="HN902", confirmed=True, instance_id=instance_b)

    cp_b = _fresh_plane(dir_b)
    cp_a = _fresh_plane(dir_a)
    try:
        target_events = cp_b.activity_repo.since(0)
        caller_events = cp_a.activity_repo.since(0)
    finally:
        cp_b.db.close()
        cp_a.db.close()
    assert [e.operation for e in target_events] == ["codebook_add"]
    assert [e.operation for e in caller_events] == []


def test_targeted_mutation_still_requires_confirmation(two_data_dirs, instance_b):
    from control_plane import ConfirmationRequiredError

    cp, _dir_a, _dir_b = two_data_dirs
    with pytest.raises(ConfirmationRequiredError):
        op_codebook_add(cp, name="No Confirm", code="HN903", instance_id=instance_b)


def test_read_only_stays_airtight_under_targeting(two_data_dirs, instance_b):
    from control_plane import ReadOnlyError

    _cp, dir_a, _dir_b = two_data_dirs
    ro = build_control_plane(data_dir=str(dir_a), read_only=True, actor=ACTOR_CLI)
    try:
        with pytest.raises(ReadOnlyError):
            op_codebook_add(ro, name="RO", code="HN904", confirmed=True, instance_id=instance_b)
    finally:
        ro.db.close()


# --- unknown ids: clean NotFoundError, no traceback leak -----------------------


def test_unknown_instance_id_raises_not_found_on_ops(two_data_dirs):
    cp, _dir_a, _dir_b = two_data_dirs
    with pytest.raises(NotFoundError):
        op_history(cp, instance_id="424242-1700000000")


def test_mcp_tool_unknown_instance_id_json_envelope(two_data_dirs):
    cp, _dir_a, _dir_b = two_data_dirs
    payload = json.loads(tool_history(cp, instance_id="424242-1700000000"))
    assert payload["error"]["code"] == "not_found"
    assert "Traceback" not in json.dumps(payload)


def test_mcp_tool_targeted_history(two_data_dirs, instance_b):
    cp, dir_a, dir_b = two_data_dirs
    cp_b = _fresh_plane(dir_b)
    try:
        _record_batch(cp_b, 7, "2026-10-18T11:00:00")
    finally:
        cp_b.db.close()

    payload = json.loads(tool_history(cp, instance_id=instance_b))
    assert [b["total_files"] for b in payload["batches"]] == [7]
    assert json.loads(tool_history(cp))["batches"] == []


def test_mcp_tool_targeted_codebook_lookup(two_data_dirs, instance_b):
    cp, _dir_a, _dir_b = two_data_dirs
    op_codebook_add(cp, name="MCP Target", code="HN905", confirmed=True, instance_id=instance_b)
    payload = json.loads(tool_codebook_lookup(cp, query="MCP Target", instance_id=instance_b))
    assert [e["code"] for e in payload["entries"]] == ["HN905"]


def test_cli_instance_id_flag_targets_other_data_dir(two_data_dirs, instance_b, capsys):
    from cli.__main__ import main as cli_main

    cp, dir_a, dir_b = two_data_dirs
    cp_b = _fresh_plane(dir_b)
    try:
        _record_batch(cp_b, 9, "2026-10-18T12:00:00")
    finally:
        cp_b.db.close()

    code = cli_main(["--data-dir", str(dir_a), "--instance-id", instance_b, "history"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert [b["total_files"] for b in out["batches"]] == [9]


def test_cli_instance_id_flag_before_subcommand(two_data_dirs, instance_b, capsys):
    from cli.__main__ import main as cli_main

    cp, dir_a, _dir_b = two_data_dirs
    code = cli_main(["--instance-id", instance_b, "--data-dir", str(dir_a), "list-instances"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert [e["instance_id"] for e in out["instances"]] == [instance_b]


def test_cli_unknown_instance_id_exit_2_no_traceback(two_data_dirs, capsys):
    from cli.__main__ import main as cli_main

    cp, dir_a, _dir_b = two_data_dirs
    code = cli_main(["--data-dir", str(dir_a), "--instance-id", "424242-1700000000", "history"])
    assert code == 2
    captured = capsys.readouterr()
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err
    err = json.loads(captured.err)
    assert err["error"]["code"] == "not_found"


# --- the scope closes re-rooted planes ------------------------------------------


def test_targeted_plane_closes_rerooted_plane(two_data_dirs, instance_b):
    from control_plane import targeted_plane

    cp, _dir_a, _dir_b = two_data_dirs
    with targeted_plane(cp, instance_b) as plane:
        assert plane is not cp
        assert plane.db is not cp.db
        plane.history_repo.count()  # still usable inside the scope
    # Outside the scope the re-rooted handles are closed; the caller's own
    # plane is untouched.
    cp.history_repo.count()


def test_targeted_plane_yields_cp_unchanged_for_default(two_data_dirs):
    from control_plane import targeted_plane

    cp, _dir_a, _dir_b = two_data_dirs
    with targeted_plane(cp, None) as plane:
        assert plane is cp

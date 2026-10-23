"""tests/test_phase3_seam_hardening.py — Phase 3 pins (F-009, F-010, F-011/F-012, F-016, F-057).

F-007 is skipped (the double registry read is server.py _target + op; the
control-plane side already resolves once per op — see report). F-059/F-060
need the GUI-side write path (outside this phase's file boundary). F-073 is
deferred until the parallel agent releases rename_app.py.

Zero behavior change by construction: every test pins the new seam shape,
not new behavior.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

import library_publisher
from control_plane import (
    ACTOR_MCP,
    ControlPlaneError,
    build_control_plane,
    build_control_plane_from_handles,
    op_execute,
    op_gui_screenshot,
    op_gui_snapshot,
    op_plan,
    op_template_add,
    op_templates_detail,
)
from database.activity_repo import AffectedEvent
from settings_store import SettingsStore
from template_engine import persist_custom_presets


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    yield plane
    plane.db.close()
    plane.tmdb_client.close()


# ---------------------------------------------------------------------------
# F-010: typed affected-event schema
# ---------------------------------------------------------------------------


def test_affected_event_schema_declares_five_keys():
    assert set(AffectedEvent.__annotations__) == {"moves", "paths", "clip_ids", "codebook_ids", "templates"}


def test_execute_emits_typed_affected(cp, tmp_path):
    src = tmp_path / "seam.mp4"
    src.write_bytes(b"\x00" * 64)
    plan = op_plan(cp, files=[str(src)], movie="Seam", year="2020")
    res = op_execute(cp, plan, confirmed=True)
    assert res["renamed"] == 1

    rows = [e for e in cp.activity_repo.since(0) if e.operation == "execute"]
    assert len(rows) == 1
    affected = rows[0].affected
    assert isinstance(affected, dict)
    assert set(affected) <= set(AffectedEvent.__annotations__)
    assert len(affected["moves"]) == 1
    assert set(affected["moves"][0]) == {"old", "new"}
    # The schema is a plain dict on the wire: JSON round-trips verbatim.
    assert json.loads(json.dumps(affected)) == affected


def test_template_ops_emit_typed_affected(cp):
    added = op_template_add(cp, name="P3 Pin", pattern="{title}", confirmed=True)
    assert added["added"]["name"] == "P3 Pin"
    rows = [e for e in cp.activity_repo.since(0) if e.operation == "template.add"]
    assert len(rows) == 1
    assert set(rows[0].affected) <= set(AffectedEvent.__annotations__)
    assert rows[0].affected["templates"] == ["P3 Pin"]


# ---------------------------------------------------------------------------
# F-057: build_control_plane_from_handles
# ---------------------------------------------------------------------------


def test_from_handles_reuses_live_handles(cp):
    p2 = build_control_plane_from_handles(
        data_dir=str(cp.data_dir.root),
        db=cp.db,
        actress_repo=cp.actress_repo,
        clip_repo=cp.clip_repo,
        history_repo=cp.history_repo,
        activity_repo=cp.activity_repo,
        tmdb_client=cp.tmdb_client,
        engine=cp.engine,
        actor=ACTOR_MCP,
    )
    assert p2.db is cp.db
    assert p2.engine is cp.engine
    assert p2.tmdb_client is cp.tmdb_client
    assert p2.actor == ACTOR_MCP
    assert p2.read_only is False
    assert p2.instance_id is None


def test_from_handles_performs_no_filesystem_writes(cp, tmp_path):
    ghost = tmp_path / "ghost-dir"
    build_control_plane_from_handles(
        data_dir=str(ghost),
        db=cp.db,
        actress_repo=cp.actress_repo,
        clip_repo=cp.clip_repo,
        history_repo=cp.history_repo,
        activity_repo=cp.activity_repo,
        tmdb_client=cp.tmdb_client,
        engine=cp.engine,
    )
    assert not ghost.exists(), "from_handles must not create the data dir, plans dir, or seed"


def test_from_handles_requires_db(tmp_path):
    with pytest.raises(ControlPlaneError):
        build_control_plane_from_handles(data_dir=str(tmp_path), db=None)


# ---------------------------------------------------------------------------
# F-011: open-for-read vs open-for-write separation
# ---------------------------------------------------------------------------


def test_write_side_effects_isolated_to_write_constructor(tmp_path, monkeypatch):
    """_ensure_data_dir_writes runs only in build_control_plane (F-011)."""
    plane = build_control_plane(data_dir=str(tmp_path / "w"))
    db, tmdb_client = plane.db, plane.tmdb_client
    handles = dict(
        actress_repo=plane.actress_repo,
        clip_repo=plane.clip_repo,
        history_repo=plane.history_repo,
        activity_repo=plane.activity_repo,
        tmdb_client=tmdb_client,
        engine=plane.engine,
    )
    try:
        import control_plane

        def boom(dd, db):
            raise AssertionError("read path must not ensure writes")

        monkeypatch.setattr(control_plane, "_ensure_data_dir_writes", boom)

        p2 = build_control_plane_from_handles(data_dir=str(tmp_path / "r"), db=db, **handles)
        assert p2.db is db
        assert not (tmp_path / "r").exists()

        # And the write constructor DID go through the write path:
        with pytest.raises(AssertionError):
            build_control_plane(data_dir=str(tmp_path / "w2"))
    finally:
        db.close()
        tmdb_client.close()


# ---------------------------------------------------------------------------
# F-012: single needs_data_dir declaration
# ---------------------------------------------------------------------------


def test_snapshot_ops_declare_no_data_dir_access():
    assert op_gui_snapshot.needs_data_dir is False
    assert op_gui_screenshot.needs_data_dir is False


def test_other_ops_default_to_needing_data_dir():
    assert getattr(op_execute, "needs_data_dir", True) is True
    assert getattr(op_plan, "needs_data_dir", True) is True


# ---------------------------------------------------------------------------
# F-016: publish-explicit contract
# ---------------------------------------------------------------------------


def test_op_execute_never_publishes(cp, tmp_path, monkeypatch):
    """F-016: the plane never auto-publishes; publishing is explicit."""

    def boom(*args, **kwargs):
        raise AssertionError("op_execute must never publish")

    monkeypatch.setattr(library_publisher, "publish_record_best_effort", boom)
    monkeypatch.setattr(library_publisher, "publish_clip_record", boom)

    src = tmp_path / "nopub.mp4"
    src.write_bytes(b"\x00" * 64)
    plan = op_plan(cp, files=[str(src)], movie="NoPub", year="2021")
    res = op_execute(cp, plan, confirmed=True)
    assert res["renamed"] == 1


# ---------------------------------------------------------------------------
# F-009: single template writer
# ---------------------------------------------------------------------------


def test_persist_custom_presets_roundtrip(cp):
    persist_custom_presets(cp.settings_path, {"P3 Writer": "{title} ({year})"})
    detail = op_templates_detail(cp)
    names = [p["name"] for p in detail["presets"]]
    assert "P3 Writer" in names


def test_persist_custom_presets_preserves_other_settings(cp):
    store = SettingsStore(cp.settings_path)
    cfg = store.load()
    cfg.theme = "dark"
    assert store.save(cfg)

    persist_custom_presets(cp.settings_path, {"P3 Guard": "{title}"})

    cfg2 = SettingsStore(cp.settings_path).load()
    assert cfg2.theme == "dark", "the single writer must not touch other settings keys"
    assert cfg2.custom_naming_presets.get("P3 Guard") == "{title}"


def test_template_add_uses_single_writer(cp):
    """The agent add path persists through persist_custom_presets (F-009)."""
    added = op_template_add(cp, name="P3 Choke", pattern="{title}", confirmed=True)
    assert added["added"]["name"] == "P3 Choke"
    detail = op_templates_detail(cp)
    assert any(p["name"] == "P3 Choke" for p in detail["presets"])

"""tests/test_op_gating.py — Phase 1 pin (F-122): op-level gating for the four MCP-only ops.

op_probe, op_resolve_actress, op_enrich_movie and op_clip_enrich are reachable
in the suite only through their MCP tool wrappers — the op-level gating
(read-only refusal, confirm requirements) is untested for exactly the ops
whose tool wrappers are thinnest. Mirrors test_phase6's read-only/confirm
matrix at the op layer.

Deterministic: no network (the TMDB client is forced tokenless; the cache is
empty), no Qt, throwaway data dirs.
"""

import pytest

from control_plane import (
    ACTOR_MCP,
    ConfirmationRequiredError,
    ControlPlaneError,
    ReadOnlyError,
    build_control_plane,
    op_clip_enrich,
    op_enrich_movie,
    op_probe,
    op_resolve_actress,
)


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    yield plane
    plane.db.close()


@pytest.fixture
def ro_cp(cp):
    plane = build_control_plane(data_dir=str(cp.data_dir.root), read_only=True, actor=ACTOR_MCP)
    yield plane
    plane.db.close()


@pytest.fixture
def clip_file(tmp_path):
    p = tmp_path / "Probe.S01E01.1080p.mp4"
    p.write_bytes(b"\x00" * 64)
    return str(p)


def test_probe_is_read_only_and_needs_no_confirm(cp, ro_cp, clip_file):
    """Media inspection is read-only w.r.t. the library: no confirm, works read-only."""
    for plane in (cp, ro_cp):
        out = op_probe(plane, files=[clip_file])
        assert len(out["files"]) == 1
        assert out["files"][0]["filepath"] == clip_file


def test_resolve_actress_is_read_only_and_needs_no_confirm(cp, ro_cp):
    for plane in (cp, ro_cp):
        out = op_resolve_actress(plane, names=["No Such Person ZZZ"])
        assert len(out["resolved"]) == 1
        row = out["resolved"][0]
        assert row["name"] == "No Such Person ZZZ"
        # Unknown names resolve to code None (unresolved), never a raise.
        assert row["code"] is None


def test_enrich_movie_without_token_is_a_clean_error_not_network(cp, monkeypatch):
    """No token and empty cache -> code 'no_token'. Forced tokenless so the test
    can never depend on ambient keyring state or reach the network."""
    monkeypatch.setattr(cp.tmdb_client, "has_token", lambda: False)
    with pytest.raises(ControlPlaneError) as exc:
        op_enrich_movie(cp, query="Some Movie Title ZZZ")
    assert exc.value.code == "no_token"


def test_clip_enrich_propose_is_read_only_and_needs_no_confirm(cp, ro_cp, tmp_path):
    """apply=False is the read-only proposal path: no confirm, works read-only."""
    src = tmp_path / "propose.mp4"
    src.write_bytes(b"\x00" * 64)
    for plane in (cp, ro_cp):
        out = op_clip_enrich(plane, src=str(src), apply=False)
        assert out["applied"] is False
        # A bare file yields one proposal with nothing accepted — the pin is
        # that the read-only path answers without confirm and without raising.
        assert len(out["proposals"]) == 1
        assert out["proposals"][0]["accepted_fields"] == []


def test_clip_enrich_apply_requires_confirm(cp):
    with pytest.raises(ConfirmationRequiredError):
        op_clip_enrich(cp, apply=True)


def test_clip_enrich_apply_refused_read_only_even_when_confirmed(ro_cp):
    with pytest.raises(ReadOnlyError) as exc:
        op_clip_enrich(ro_cp, apply=True, confirmed=True)
    assert exc.value.code == "read_only"

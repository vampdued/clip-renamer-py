"""tests/test_dispatcher.py — Phase 3 dispatcher + authorize hook pins.

Covers the contracts draft §B: context propagation, gate precedence
(authorize > read-only > confirm), denial delivery per frontend,
nested-call inheritance, the actor-boundary exception, the allowlist
(including the permissive-not-adopted default and fail-closed corrupt
handling), conditional mutations (enrich/backfill dry runs), and the
mechanical completeness check (no unmarked direct op_* calls in
frontend code).
"""

import ast
import json
from pathlib import Path

import pytest

from control_plane import (
    ACTOR_CLI,
    ACTOR_MCP,
    ControlPlaneError,
    build_control_plane,
    op_clip_backfill,
    op_clip_enrich,
    op_template_add,
    op_templates,
)
from database.clip_repo import ClipRecordModel
from dispatcher import (
    AuthorizationDeniedError,
    RequestContext,
    ambient_context,
    dispatch,
    gui_denial_message,
    load_allowlist,
    write_default_allowlist,
)


@pytest.fixture
def cp(tmp_path):
    """An isolated control plane (actor=mcp) per test."""
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    yield plane
    plane.db.close()


@pytest.fixture
def cli_cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_CLI)
    yield plane
    plane.db.close()


def _ctx(actor, surface, confirmed=False, instance_id=None):
    return RequestContext(
        actor=actor, surface=surface, confirmed=confirmed, read_only=False, instance_id=instance_id, op_id=""
    )


def _seed_clip(cp, path="/tmp/disp/clip1.mp4", **fields):
    fields.setdefault("filename", "clip1.mp4")
    return cp.clip_repo.upsert(ClipRecordModel(path=path, **fields))


def _adopt(cp, entries):
    """Write an adopted allowlist into the plane's data dir."""
    path = Path(cp.data_dir.root) / "allowlist.json"
    path.write_text(json.dumps({"version": 1, "entries": entries}), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Gates: precedence and basics
# ---------------------------------------------------------------------------


def test_read_passes_without_confirmation(cp):
    result = dispatch(cp, op_templates, ctx=_ctx("mcp", "mcp"))
    assert "presets" in result


def test_mutation_requires_confirmation(cp):
    with pytest.raises(ControlPlaneError) as exc:
        dispatch(cp, op_template_add, ctx=_ctx("mcp", "mcp"), name="D1", pattern="{x}", confirmed=False)
    assert exc.value.code == "confirmation_required"
    result = dispatch(
        cp, op_template_add, ctx=_ctx("mcp", "mcp", confirmed=True), name="D1", pattern="{x}", confirmed=True
    )
    assert result["added"]["name"] == "D1"


def test_precedence_authorize_beats_readonly_and_confirm(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_CLI, read_only=True)
    try:
        # Adopted allowlist that permits only templates for cli: the
        # template_add mutation is denied by authorize even though the
        # plane is also read-only and the call is unconfirmed.
        _adopt(plane, [{"actor": "cli", "op_id": "templates", "surfaces": ["cli"]}])
        with pytest.raises(ControlPlaneError) as exc:
            dispatch(plane, op_template_add, ctx=_ctx("cli", "cli"), name="X", pattern="{x}", confirmed=False)
        assert exc.value.code == "authorization_denied"
    finally:
        plane.db.close()


def test_readonly_beats_confirm(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_CLI, read_only=True)
    try:
        with pytest.raises(ControlPlaneError) as exc:
            dispatch(plane, op_template_add, ctx=_ctx("cli", "cli"), name="X", pattern="{x}", confirmed=False)
        assert exc.value.code == "read_only"
    finally:
        plane.db.close()


def test_unknown_actor_denied(cp):
    with pytest.raises(AuthorizationDeniedError):
        dispatch(cp, op_templates, ctx=_ctx("root", "cli"))


def test_copilot_actor_is_usage_error(cp):
    with pytest.raises(ControlPlaneError) as exc:
        dispatch(cp, op_templates, ctx=_ctx("copilot", "gui"))
    assert exc.value.code == "usage"


def test_unregistered_fn_denied(cp):
    def not_an_op(_cp):
        return {}

    with pytest.raises(AuthorizationDeniedError):
        dispatch(cp, not_an_op, ctx=_ctx("mcp", "mcp"))


def test_op_id_is_derived_not_caller_supplied(cp):
    # A caller claiming op_id="templates" for a mutation still gates as
    # the real op: unconfirmed template_add is refused, not passed.
    ctx = RequestContext(
        actor="mcp", surface="mcp", confirmed=False, read_only=False, instance_id=None, op_id="templates"
    )
    with pytest.raises(ControlPlaneError) as exc:
        dispatch(cp, op_template_add, ctx=ctx, name="X", pattern="{x}", confirmed=False)
    assert exc.value.code == "confirmation_required"


# ---------------------------------------------------------------------------
# Nested inheritance + actor boundary + fallback
# ---------------------------------------------------------------------------


def test_nested_inherits_ambient_without_regating(cp):
    user_ctx = _ctx("user", "gui", confirmed=True)
    with ambient_context(user_ctx):
        # Read inherits and passes.
        assert "presets" in dispatch(cp, op_templates, ctx=None)
        # Mutation inherits the confirmed attestation: the funnel does
        # not re-gate, the op runs on its own confirmed param.
        result = dispatch(cp, op_template_add, ctx=None, name="N1", pattern="{x}", confirmed=True)
        assert result["added"]["name"] == "N1"


def test_nested_inherits_unconfirmed_state(cp):
    # Ambient attestation is unconfirmed: the funnel does not re-gate,
    # but the op's own gate still refuses its unconfirmed param — the
    # funnel grants nothing the outer call did not have.
    mcp_ctx = _ctx("mcp", "mcp", confirmed=False)
    with ambient_context(mcp_ctx):
        with pytest.raises(ControlPlaneError) as exc:
            dispatch(cp, op_template_add, ctx=None, name="N2", pattern="{x}", confirmed=False)
        assert exc.value.code == "confirmation_required"


def test_fallback_without_ambient(cp):
    # No ambient context: reads pass, mutations fail the confirm gate
    # even when the op param claims confirmed (draft §B.1 fallback).
    assert "presets" in dispatch(cp, op_templates, ctx=None)
    with pytest.raises(ControlPlaneError) as exc:
        dispatch(cp, op_template_add, ctx=None, name="F1", pattern="{x}", confirmed=True)
    assert exc.value.code == "confirmation_required"


def test_actor_boundary_reevaluates(cp):
    # Adopted allowlist: user may add templates, mcp may not (mcp may
    # only read templates_detail). A mutation is the right probe: reads
    # pass unless explicitly denied, so only a mutation shows the
    # actor-boundary re-evaluation.
    _adopt(
        cp,
        [
            {"actor": "user", "op_id": "template_add", "surfaces": ["gui"]},
            {"actor": "mcp", "op_id": "templates_detail", "surfaces": ["mcp"]},
        ],
    )
    mcp_ctx = _ctx("mcp", "mcp", confirmed=True)
    with ambient_context(mcp_ctx):
        # Explicit user context re-evaluates as user: allowed.
        result = dispatch(
            cp, op_template_add, ctx=_ctx("user", "gui", confirmed=True), name="B1", pattern="{x}", confirmed=True
        )
        assert result["added"]["name"] == "B1"
        # Explicit mcp context re-evaluates as mcp: denied.
        with pytest.raises(AuthorizationDeniedError):
            dispatch(
                cp, op_template_add, ctx=_ctx("mcp", "mcp", confirmed=True), name="B2", pattern="{x}", confirmed=True
            )


def test_enrich_nested_inherits_dispatched_and_direct(cp):
    record = _seed_clip(cp, path="/tmp/disp/enrich.mp4", movie_title="")
    # (a) Dispatched: CLI-style attested enrich apply nests into
    # clip-edit through the inherited context.
    result = dispatch(
        cp,
        op_clip_enrich,
        ctx=_ctx("cli", "cli", confirmed=True),
        record_id=record.record_id,
        overrides={"title": "Nested Enriched"},
        apply=True,
        confirmed=True,
    )
    assert result["applied_count"] == 1
    assert cp.clip_repo.get_by_path(record.path).movie_title == "Nested Enriched"
    # (b) Direct (never dispatched): the op sets ambient context from
    # its own invocation, so its nested commits still inherit.
    record2 = _seed_clip(cp, path="/tmp/disp/enrich2.mp4", movie_title="")
    result = op_clip_enrich(
        cp,
        record_id=record2.record_id,
        overrides={"title": "Direct Enriched"},
        apply=True,
        confirmed=True,
    )
    assert result["applied_count"] == 1
    assert cp.clip_repo.get_by_path(record2.path).movie_title == "Direct Enriched"


# ---------------------------------------------------------------------------
# Allowlist: adoption, explicit deny, corruption, default
# ---------------------------------------------------------------------------


def test_allowlist_absent_passes_everything(cli_cp):
    assert load_allowlist(cli_cp.data_dir) is None
    result = dispatch(
        cli_cp, op_template_add, ctx=_ctx("cli", "cli", confirmed=True), name="A1", pattern="{x}", confirmed=True
    )
    assert result["added"]["name"] == "A1"


def test_allowlist_denies_unlisted_mutation_passes_unlisted_read(cli_cp):
    _adopt(cli_cp, [{"actor": "cli", "op_id": "templates", "surfaces": ["cli"]}])
    assert "presets" in dispatch(cli_cp, op_templates, ctx=_ctx("cli", "cli"))
    with pytest.raises(AuthorizationDeniedError):
        dispatch(
            cli_cp, op_template_add, ctx=_ctx("cli", "cli", confirmed=True), name="A2", pattern="{x}", confirmed=True
        )


def test_allowlist_explicit_deny_read(cli_cp):
    _adopt(
        cli_cp,
        [{"actor": "cli", "op_id": "templates", "surfaces": ["cli"], "effect": "deny"}],
    )
    with pytest.raises(AuthorizationDeniedError):
        dispatch(cli_cp, op_templates, ctx=_ctx("cli", "cli"))


def test_allowlist_corrupt_denies_all(cli_cp):
    path = Path(cli_cp.data_dir.root) / "allowlist.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(AuthorizationDeniedError):
        dispatch(cli_cp, op_templates, ctx=_ctx("cli", "cli"))
    with pytest.raises(AuthorizationDeniedError):
        dispatch(
            cli_cp, op_template_add, ctx=_ctx("cli", "cli", confirmed=True), name="A3", pattern="{x}", confirmed=True
        )


def test_write_default_allowlist_permits_today(cli_cp):
    write_default_allowlist(cli_cp.data_dir)
    assert "presets" in dispatch(cli_cp, op_templates, ctx=_ctx("cli", "cli"))
    result = dispatch(
        cli_cp, op_template_add, ctx=_ctx("cli", "cli", confirmed=True), name="A4", pattern="{x}", confirmed=True
    )
    assert result["added"]["name"] == "A4"
    # The mcp surface may run its reachable ops too.
    assert "presets" in dispatch(cli_cp, op_templates, ctx=_ctx("mcp", "mcp"))


# ---------------------------------------------------------------------------
# Conditional mutations: dry runs stay reads
# ---------------------------------------------------------------------------


def test_backfill_dry_run_needs_no_confirmation(cp):
    result = dispatch(cp, op_clip_backfill, ctx=_ctx("mcp", "mcp"), apply=False, confirmed=False)
    assert "to_mint" in result or "applied" in result


def test_backfill_apply_still_needs_confirmation(cp):
    with pytest.raises(ControlPlaneError) as exc:
        dispatch(cp, op_clip_backfill, ctx=_ctx("mcp", "mcp"), apply=True, confirmed=False)
    assert exc.value.code == "confirmation_required"


# ---------------------------------------------------------------------------
# Per-frontend denial delivery
# ---------------------------------------------------------------------------


def test_gui_denial_message_is_plain_language(cli_cp):
    _adopt(cli_cp, [{"actor": "user", "op_id": "templates", "surfaces": ["gui"]}])
    with pytest.raises(ControlPlaneError) as exc:
        dispatch(
            cli_cp, op_template_add, ctx=_ctx("user", "gui", confirmed=True), name="G1", pattern="{x}", confirmed=True
        )
    assert exc.value.code == "authorization_denied"
    assert str(exc.value) == "This action isn't allowed for the current caller."
    assert gui_denial_message("read_only") == "The app is in read-only mode, so this change can't be saved."


def test_cli_denial_delivery_is_json_exit_2(cli_cp, monkeypatch, capsys):
    from cli.__main__ import main as cli_main

    _adopt(cli_cp, [{"actor": "cli", "op_id": "templates", "surfaces": ["cli"]}])
    monkeypatch.setenv("CLIP_RENAMER_DATA_DIR", str(cli_cp.data_dir.root))
    assert cli_main(["template", "add", "--name", "C1", "--pattern", "{x}", "--yes"]) == 2
    err = json.loads(capsys.readouterr().err)
    assert err["error"]["code"] == "authorization_denied"
    # The message names the denied operation, never a policy entry.
    assert "template_add" in err["error"]["message"]
    assert "allowlist" not in err["error"]["message"]


def test_mcp_denial_delivery_has_code_and_target_stamp(cp):
    from clip_mcp.server import tool_template_add, tool_templates

    _adopt(cp, [{"actor": "mcp", "op_id": "templates_detail", "surfaces": ["mcp"]}])
    # Unlisted reads pass (explicit-deny-only, §B.12) ...
    payload = json.loads(tool_templates(cp))
    assert "presets" in payload
    # ... while unlisted mutations are denied, with the target stamp.
    payload = json.loads(tool_template_add(cp, name="M1", pattern="{x}", confirm=True))
    assert payload["error"]["code"] == "authorization_denied"
    assert payload["data_dir"] == str(cp.data_dir.root)


def test_op_id_hint_covers_patched_doubles(cp):
    # Mirrors the MCP boom spy and the GUI _detail_spy: a double named
    # differently from the op still dispatches as the hinted op.
    def _detail_spy(_cp):
        return {"presets": []}

    result = dispatch(cp, _detail_spy, ctx=_ctx("mcp", "mcp"), _op_id="templates")
    assert result == {"presets": []}


def test_op_id_hint_never_overrides_real_op_name(cp):
    # A hint claiming another op is ignored when the function name
    # resolves: op_templates still runs as templates, not clip_edit.
    from control_plane import op_templates as _real_templates

    result = dispatch(cp, _real_templates, ctx=_ctx("mcp", "mcp"), _op_id="clip_edit")
    assert "presets" in result


# ---------------------------------------------------------------------------
# Completeness: no unmarked direct op_* calls in frontend code
# ---------------------------------------------------------------------------


def test_no_unmarked_direct_op_calls():
    repo = Path(__file__).resolve().parent.parent
    roots = [repo / "rename_app.py", repo / "ui", repo / "cli", repo / "clip_mcp"]
    hits = []
    for root in roots:
        files = [root] if root.is_file() else sorted(root.rglob("*.py"))
        for path in files:
            text = path.read_text(encoding="utf-8")
            tree = ast.parse(text)
            lines = text.splitlines()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.startswith("op_"):
                    if "direct-op-exception:" in lines[node.lineno - 1]:
                        continue
                    hits.append(f"{path.relative_to(repo)}:{node.lineno}: {node.func.id}")
    assert hits == []


def test_write_default_allowlist_includes_mcp_execute(tmp_path):
    """Hand-written MCP `execute` (mcp_generated=False) must be included in
    the permissive default allowlist so adopting allowlist.json does not break
    MCP renames."""
    path = write_default_allowlist(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    mcp_ops = {e["op_id"] for e in data["entries"] if e["actor"] == "mcp" and "mcp" in e["surfaces"]}
    assert "execute" in mcp_ops

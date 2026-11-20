"""tests/test_mcp.py — MCP tool tests: direct calls + stdio wire protocol."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

# CONTRACT TEST (F-113): every MCP tool is addressed here as a module-level
# function (tool_plan, tool_execute, ...). This pins clip_mcp/server.py's
# "one function per tool" shape: re-layering the tools (as methods, or
# generated from op specs) breaks ~30 call sites below even with identical
# wire behavior. Changing the tool surface is a product decision — update
# these imports in the same diff, never as drive-by cleanup.
from clip_mcp.server import (
    create_server,
    tool_clip_edit,
    tool_clip_enrich,
    tool_clip_get,
    tool_clips_list,
    tool_codebook_add,
    tool_codebook_lookup,
    tool_enrich_movie,
    tool_execute,
    tool_gui_snapshot,
    tool_history,
    tool_instances_list,
    tool_plan,
    tool_plans_saved,
    tool_probe,
    tool_resolve_actress,
    tool_settings_read,
    tool_templates,
    tool_templates_detail,
    tool_tmdb_cache,
    tool_undo,
    tool_working_set_list,
    tool_working_set_update,
)
from control_plane import ACTOR_MCP, build_control_plane
from database.clip_repo import ClipRecordModel
from version import __version__


@pytest.fixture
def cp(tmp_path):
    """An isolated control plane (actor=mcp) per test."""
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    yield plane
    plane.db.close()


@pytest.fixture
def clips(tmp_path):
    d = tmp_path / "clips"
    d.mkdir()
    p = d / "Show.S01E01.1080p.mp4"
    p.write_bytes(b"\x00" * 64)
    return d


def loads_json(text):
    return json.loads(text)


def test_tool_plan(clips, cp):
    out = tool_plan(cp, [str(clips)], movie="Test Movie", year="2022")
    payload = loads_json(out)
    assert payload["plan_id"]
    assert payload["counts"]["will_rename"] == 1
    assert payload["items"][0]["movie"] == "Test Movie"


def test_tool_plan_can_request_nfo(clips, cp):
    out = tool_plan(cp, [str(clips)], movie="Test Movie", year="2022", generate_nfo=True)
    payload = loads_json(out)
    assert payload["generate_nfo"] is True


def test_tool_plan_canonicalises_source(clips, cp):
    payload = loads_json(tool_plan(cp, [str(clips)], movie="Test Movie", year="2022", source="webdl"))
    assert payload["items"][0]["source"] == "WEB-DL"
    assert "WEB-DL" in payload["items"][0]["dst"]


def test_tool_plan_keeps_unknown_source_values(clips, cp):
    payload = loads_json(tool_plan(cp, [str(clips)], source="some tag"))
    assert payload["items"][0]["source"] == "SOME TAG"


def test_tool_results_echo_effective_data_dir(clips, cp):
    plan = loads_json(tool_plan(cp, [str(clips)]))
    assert plan["data_dir"] == str(cp.data_dir.root)
    assert loads_json(tool_history(cp))["data_dir"] == str(cp.data_dir.root)


def test_new_tools_echo_effective_data_dir(cp):
    """Issue #2 Tier 1's echo contract extends to the live-GUI tools: EVERY
    success payload — including the phases' new tools — carries data_dir."""
    assert loads_json(tool_instances_list(cp))["data_dir"] == str(cp.data_dir.root)
    assert loads_json(tool_clips_list(cp))["data_dir"] == str(cp.data_dir.root)
    assert loads_json(tool_settings_read(cp))["data_dir"] == str(cp.data_dir.root)
    assert loads_json(tool_tmdb_cache(cp))["data_dir"] == str(cp.data_dir.root)


def test_tool_clip_get_by_id_and_path(cp):
    record = cp.clip_repo.upsert(ClipRecordModel(path="/tmp/mcp/get.mp4", movie_title="Get"))

    by_id = loads_json(tool_clip_get(cp, clip_id=record.clip_id))
    by_path = loads_json(tool_clip_get(cp, path=record.path))

    assert by_id["clip"]["record_id"] == record.record_id
    assert by_id["clip"]["path"] == "/tmp/mcp/get.mp4"
    assert by_path["clip"]["clip_id"] == record.clip_id
    assert by_id["data_dir"] == str(cp.data_dir.root)
    assert by_id["instance_id"] is None


def test_tool_clip_edit_accepts_tmdb_and_content_fields(cp):
    record = cp.clip_repo.upsert(ClipRecordModel(path="/tmp/mcp/edit-content.mp4", movie_title="Old"))

    payload = loads_json(
        tool_clip_edit(
            cp,
            src=record.path,
            expected_revision=record.revision,
            tmdb_movie_id=42,
            media_type="movie",
            content_type="movie",
            confirm=True,
        )
    )

    assert payload["edited"]["tmdb_movie_id"] == 42
    assert payload["edited"]["media_type"] == "movie"
    assert payload["edited"]["content_type"] == "movie"
    updated = cp.clip_repo.get_by_path(record.path)
    assert updated.tmdb_movie_id == 42
    assert updated.content_type == "movie"
    assert updated.revision == record.revision + 1


def test_tool_clip_enrich_is_proposal_first_then_revision_checked(cp, tmp_path, monkeypatch):
    path = tmp_path / "enrich.mp4"
    path.write_bytes(b"video")
    record = cp.clip_repo.upsert(ClipRecordModel(path=str(path), movie_title=""))
    monkeypatch.setattr(cp.inspector, "get_media_info", lambda _path: {})

    proposal = loads_json(tool_clip_enrich(cp, src=str(path), overrides={"title": "Enriched Title"}))

    assert proposal["applied"] is False
    assert proposal["count"] == 1
    item = proposal["proposals"][0]
    assert item["status"] == "ready"
    assert item["record_revision"] == record.revision
    assert item["accepted_fields"] == ["title"]
    assert cp.clip_repo.get_by_path(str(path)).movie_title == ""

    unconfirmed = loads_json(
        tool_clip_enrich(
            cp,
            src=str(path),
            overrides={"title": "Enriched Title"},
            apply=True,
        )
    )
    assert unconfirmed["error"]["code"] == "confirmation_required"
    assert cp.clip_repo.get_by_path(str(path)).revision == record.revision

    applied = loads_json(
        tool_clip_enrich(
            cp,
            src=str(path),
            overrides={"title": "Enriched Title"},
            apply=True,
            confirm=True,
        )
    )
    assert applied["applied"] is True
    assert applied["applied_count"] == 1
    assert applied["results"][0]["status"] == "applied"
    updated = cp.clip_repo.get_by_path(str(path))
    assert updated.movie_title == "Enriched Title"
    assert updated.revision == record.revision + 1
    operations = [event.operation for event in cp.activity_repo.since(0)]
    assert "clip.edit" in operations
    assert "clip.enrich" in operations


def test_tool_clip_enrich_batch_reports_each_item(cp, tmp_path, monkeypatch):
    first = tmp_path / "first.mp4"
    second = tmp_path / "second.mp4"
    first.write_bytes(b"video")
    second.write_bytes(b"video")
    cp.clip_repo.upsert(ClipRecordModel(path=str(first), movie_title=""))
    cp.clip_repo.upsert(ClipRecordModel(path=str(second), movie_title=""))
    monkeypatch.setattr(cp.inspector, "get_media_info", lambda _path: {})

    payload = loads_json(
        tool_clip_enrich(
            cp,
            targets=[
                {"src": str(first), "overrides": {"title": "First"}},
                {"src": str(second), "overrides": {"title": "Second"}},
            ],
            apply=True,
            confirm=True,
        )
    )

    assert payload["count"] == 2
    assert payload["applied_count"] == 2
    assert [result["status"] for result in payload["results"]] == ["applied", "applied"]
    assert cp.clip_repo.get_by_path(str(first)).movie_title == "First"
    assert cp.clip_repo.get_by_path(str(second)).movie_title == "Second"


def test_tool_clip_get_errors_are_clean_and_echo_the_target(cp):
    payload = loads_json(tool_clip_get(cp))
    assert payload["error"]["code"] == "usage"
    assert payload["data_dir"] == str(cp.data_dir.root)

    payload = loads_json(tool_clip_get(cp, clip_id="cr_1111111111"))
    assert payload["error"]["code"] == "not_found"
    assert payload["instance_id"] is None


def test_new_tool_errors_echo_effective_data_dir(cp):
    """…and every ERROR payload from the new tools carries it too."""
    payload = loads_json(tool_clip_edit(cp, src="/nope.mp4", expected_revision=1, title="X", confirm=False))
    assert payload["error"]["code"] == "confirmation_required"
    assert payload["data_dir"] == str(cp.data_dir.root)
    payload = loads_json(tool_gui_snapshot(cp, instance_id="424242-1700000000"))
    assert "error" in payload
    assert payload["data_dir"] == str(cp.data_dir.root)
    payload = loads_json(tool_working_set_list(cp, instance_id="424242-1700000000"))
    assert "error" in payload
    assert payload["data_dir"] == str(cp.data_dir.root)
    payload = loads_json(tool_working_set_update(cp, updates=[], instance_id="424242-1700000000"))
    assert "error" in payload
    assert payload["data_dir"] == str(cp.data_dir.root)


def test_tool_errors_echo_effective_data_dir(cp):
    payload = loads_json(tool_undo(cp, batch_id=1, confirm=False))
    assert payload["error"]["code"] == "confirmation_required"
    assert payload["data_dir"] == str(cp.data_dir.root)


def test_generic_errors_echo_effective_data_dir(cp, monkeypatch):
    import clip_mcp.server as server

    def boom(_cp):
        raise RuntimeError("boom")

    monkeypatch.setattr(server, "op_templates", boom)
    payload = loads_json(tool_templates(cp))
    assert payload["error"]["code"] == "operational"
    assert "boom" in payload["error"]["message"]
    assert payload["data_dir"] == str(cp.data_dir.root)


@pytest.fixture
def live_instance(tmp_path, monkeypatch):
    """Register THIS process as a live GUI instance on a second data dir.

    The registry is isolated per test (XDG home under tmp). Returns
    ``(instance_id, data_dir)``.
    """
    from instance_registry import register_instance, unregister_instance

    home = tmp_path / "xdg"
    home.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    monkeypatch.setenv("APPDATA", str(home))
    other = tmp_path / "other"
    other.mkdir()
    iid = register_instance(data_dir=other, argv_label="gui")
    yield iid, other
    unregister_instance(iid)


def test_tool_results_echo_null_instance_id_when_untargeted(clips, cp):
    """Issue #2 Tier 2: every payload also stamps the effective instance_id.

    Untargeted calls stamp an explicit null — the MCP server process is not
    itself a registered instance, so there is no honest id to claim.
    """
    plan = loads_json(tool_plan(cp, [str(clips)]))
    assert "instance_id" in plan and plan["instance_id"] is None
    assert loads_json(tool_history(cp))["instance_id"] is None
    assert loads_json(tool_instances_list(cp))["instance_id"] is None
    assert loads_json(tool_clips_list(cp))["instance_id"] is None
    assert loads_json(tool_settings_read(cp))["instance_id"] is None


def test_tool_errors_echo_null_instance_id_when_untargeted(cp):
    payload = loads_json(tool_undo(cp, batch_id=1, confirm=False))
    assert payload["error"]["code"] == "confirmation_required"
    assert payload["instance_id"] is None
    # A stale/unknown target was requested but nothing was ever targeted:
    # the stamp stays null and the error itself names the requested id.
    payload = loads_json(tool_gui_snapshot(cp, instance_id="424242-1700000000"))
    assert "error" in payload
    assert payload["instance_id"] is None


def test_targeted_results_echo_the_instance_id(cp, live_instance):
    iid, other = live_instance
    payload = loads_json(tool_history(cp, instance_id=iid))
    assert payload["instance_id"] == iid
    # The two halves of the echo agree about the target.
    assert payload["data_dir"] == str(other)


def test_targeted_errors_echo_the_instance_id(cp, live_instance):
    iid, _other = live_instance
    payload = loads_json(
        tool_clip_edit(cp, src="/nope.mp4", expected_revision=1, title="X", confirm=False, instance_id=iid)
    )
    assert payload["error"]["code"] == "confirmation_required"
    assert payload["instance_id"] == iid


def test_target_stamp_survives_an_entry_without_instance_id(cp, live_instance):
    """A registry entry whose JSON lacks the instance_id field must not
    break the envelope: the registry reader does not require the field
    (legacy / hand-edited files), and indexing it in the stamp raised
    KeyError — destroying even error replies. The stamp falls back to
    the id the entry was looked up by, the same fallback list_instances
    uses."""
    from instance_registry import instances_dir

    iid, other = live_instance
    entry_path = instances_dir() / f"{iid}.json"
    payload = json.loads(entry_path.read_text(encoding="utf-8"))
    del payload["instance_id"]
    entry_path.write_text(json.dumps(payload), encoding="utf-8")

    result = loads_json(tool_history(cp, instance_id=iid))
    assert result["instance_id"] == iid
    assert result["data_dir"] == str(other)


def test_tool_execute_refuses_without_confirm(clips, cp):
    plan = loads_json(tool_plan(cp, [str(clips)]))
    out = tool_execute(cp, plan_id=plan["plan_id"], confirm=False)
    error = loads_json(out)["error"]
    assert error["code"] == "confirmation_required"
    assert "confirm=true" in error["message"]
    assert "confirmed=True" not in error["message"]
    assert os.path.exists(str(clips / "Show.S01E01.1080p.mp4"))


def test_tool_execute_confirm_renames(clips, cp):
    plan = loads_json(tool_plan(cp, [str(clips)], movie="Test Movie", year="2022"))
    out = tool_execute(cp, plan_id=plan["plan_id"], confirm=True)
    payload = loads_json(out)
    assert payload["renamed"] == 1
    assert payload["batch_id"] == 1
    assert payload["data_dir"] == str(cp.data_dir.root)
    assert not os.path.exists(str(clips / "Show.S01E01.1080p.mp4"))


def test_tool_execute_read_only(cp, clips, tmp_path):
    from control_plane import build_control_plane as bcp

    ro_data = tmp_path / "ro"
    ro_data.mkdir()
    ro = bcp(data_dir=str(ro_data), read_only=True, actor=ACTOR_MCP)
    try:
        plan = loads_json(tool_plan(ro, [str(clips)]))
        out = tool_execute(ro, plan_id=plan["plan_id"], confirm=True)
        assert loads_json(out)["error"]["code"] == "read_only"
    finally:
        ro.db.close()


def test_tool_undo_flow(clips, cp):
    src = str(clips / "Show.S01E01.1080p.mp4")
    plan = loads_json(tool_plan(cp, [str(clips)], movie="Test Movie", year="2022"))
    executed = loads_json(tool_execute(cp, plan_id=plan["plan_id"], confirm=True))
    out = tool_undo(cp, batch_id=executed["batch_id"], confirm=False)
    assert loads_json(out)["error"]["code"] == "confirmation_required"
    out = tool_undo(cp, batch_id=executed["batch_id"], confirm=True)
    assert loads_json(out)["success_count"] == 1
    assert os.path.exists(src)


def test_tool_codebook_add_confirm_and_validation(cp):
    out = tool_codebook_add(cp, name="MCP Person", code="HN998")
    assert loads_json(out)["error"]["code"] == "confirmation_required"
    out = tool_codebook_add(cp, name="MCP Person", code="nope", confirm=True)
    assert loads_json(out)["error"]["code"] == "usage"
    out = tool_codebook_add(cp, name="MCP Person", code="HN998", confirm=True)
    assert loads_json(out)["added"]["code"] == "HN998"
    # New entries start at revision 1.
    assert loads_json(out)["added"]["revision"] == 1
    out = tool_codebook_lookup(cp, "MCP Person")
    entries = loads_json(out)["entries"]
    assert any(e["code"] == "HN998" for e in entries)
    # Phase 5: every codebook_lookup entry carries the staleness token.
    assert all(isinstance(e["revision"], int) and e["revision"] >= 1 for e in entries)


def test_read_tools(clips, cp, monkeypatch):
    import tmdb as tmdb_module

    # The "no token" premise must be enforced, not assumed: a developer machine
    # with a real token in the OS keyring would otherwise reach the live network.
    monkeypatch.setattr(tmdb_module, "_get_token", lambda: None)
    assert "files" in loads_json(tool_probe(cp, [str(clips)]))
    assert "resolved" in loads_json(tool_resolve_actress(cp, ["Pooja Hegde"]))
    assert "batches" in loads_json(tool_history(cp))
    assert "presets" in loads_json(tool_templates(cp))
    assert "entries" in loads_json(tool_codebook_lookup(cp, "Pooja"))
    # Phase 5 read tools: tmdb.cache, templates.detail, settings.read, plans.saved.
    tmdb = loads_json(tool_tmdb_cache(cp))
    assert set(tmdb) >= {"people", "movies", "returned"}
    assert all("revision" not in p for p in tmdb["people"])  # cache-only: no revision
    detail = loads_json(tool_templates_detail(cp))
    assert detail["active"]
    assert all({"name", "pattern", "source", "revision"} <= set(p) for p in detail["presets"])
    assert len(detail["revision"]) == 64  # whole-set SHA-256
    settings = loads_json(tool_settings_read(cp))
    assert "settings" in settings and len(settings["revision"]) == 64
    plans = loads_json(tool_plans_saved(cp))
    assert plans["count"] == 0 and plans["plans"] == []
    # enrich_movie with no token and empty cache: JSON error, never a traceback.
    out = loads_json(tool_enrich_movie(cp, "Some Nonexistent Film XYZ"))
    assert "error" in out


def test_server_metadata(cp):
    server = create_server(cp)
    assert server.version == __version__
    assert server.description
    assert "Plan first" in server.instructions
    assert "confirm=true" in server.instructions


def test_client_configs_and_shared_skill_are_present():
    root = Path(__file__).resolve().parents[1]
    opencode = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
    server = opencode["mcp"]["servers"]["clip-renamer"]
    assert server["type"] == "local"
    assert server["command"][-2:] == ["-m", "clip_mcp"]

    if not (root / ".agents").is_dir():
        pytest.skip(".agents/ directory not included in source archive")

    antigravity = json.loads((root / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    assert antigravity["mcpServers"]["clip-renamer"]["command"] == "uv"

    skill = (root / ".agents" / "skills" / "clip-renamer-mcp" / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: clip-renamer-mcp\n")
    assert "description:" in skill.split("---", 2)[1]


def test_execute_reports_progress_via_context(clips, cp):
    """The registered async execute wrapper streams per-file progress."""
    server = create_server(cp)
    # Find the registered execute tool and call it with a fake Context.
    tools = server._tool_manager._tools
    assert "execute" in tools

    plan = loads_json(tool_plan(cp, [str(clips)], movie="Test Movie", year="2022"))

    reported = []

    class FakeCtx:
        async def report_progress(self, progress, total=None, message=None):
            reported.append((progress, total, message))

    tool = tools["execute"]
    result = asyncio.run(tool.fn(plan_id=plan["plan_id"], confirm=True, ctx=FakeCtx()))
    payload = loads_json(result)
    assert payload["renamed"] == 1
    assert reported, "expected per-file progress events"
    assert reported[0][0] == 1.0 and reported[0][1] == 1.0


# CONTRACT TESTS (F-114): the assertions below pin the EXACT 26-tool list and
# the EXACT parameter set of clip.publish / execute / gui.screenshot (and the
# confirm+instance_id shape of the Phase 6 edit tools). This is deliberate:
# adding even one optional parameter fails the suite on purpose, because wire
# evolution is a product decision with external clients (opencode.json,
# .agents/mcp_config.json, docs/mcp-usage-guide.md). To evolve the wire,
# update the assertions in lockstep in the same diff — never "fix" them to
# make a refactor green.
def test_stdio_wire_lists_all_tools(tmp_path):
    """Full stdio handshake: initialize -> tools/list over the real wire."""
    data = tmp_path / "mcpdata"
    data.mkdir()
    proc = subprocess.Popen(
        [sys.executable, "-m", "clip_mcp", "--data-dir", str(data)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    try:
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
        proc.stdin.write(json.dumps(init) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n")
        proc.stdin.flush()

        names = None
        schemas = {}
        for _ in range(50):
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("id") == 2:
                names = [t["name"] for t in msg["result"]["tools"]]
                schemas = {t["name"]: t["inputSchema"]["properties"] for t in msg["result"]["tools"]}
                break
        assert names is not None, "no tools/list response on the wire"
        assert sorted(names) == sorted(
            [
                "plan",
                "execute",
                "undo",
                "probe",
                "resolve_actress",
                "enrich_movie",
                "history",
                "templates",
                "codebook_lookup",
                "codebook_add",
                "instances.list",
                "gui.snapshot",
                "gui.screenshot",
                "tmdb.cache",
                "templates.detail",
                "settings.read",
                "plans.saved",
                "clips.list",
                "clip.get",
                "clip.edit",
                "clip.enrich",
                "clip.publish",
                "clip.backfill",
                "codebook.edit",
                "template.edit",
                "template.delete",
                "template.add",
                "working_set.list",
                "working_set.update",
                "redo",
            ]
        )
        # The injected Context must not leak into the tool schema.
        assert "ctx" not in schemas["execute"]
        assert "generate_nfo" in schemas["plan"]
        # instance_id is the Phase-1 per-call instance targeting knob.
        assert "instance_id" in schemas["history"]
        # The bound ControlPlane must not leak into ANY tool's wire schema
        # (regression: functools.update_wrapper once set __wrapped__, making
        # the SDK build schemas from the unbound function with `cp` required).
        for tool_name, props in schemas.items():
            assert "cp" not in props, f"internal cp leaked into {tool_name}"
        assert set(schemas["execute"]) == {"plan_id", "plan_file", "confirm", "force", "instance_id"}
        # The Phase 5 read tools carry the same optional instance_id knob.
        for tool_name in ("tmdb.cache", "templates.detail", "settings.read", "plans.saved"):
            assert "instance_id" in schemas[tool_name], tool_name
        # The Phase 6 edit tools: confirm-gated, instance-targetable.
        for tool_name in (
            "clip.edit",
            "clip.publish",
            "clip.backfill",
            "codebook.edit",
            "template.edit",
            "template.delete",
            "template.add",
            "redo",
        ):
            assert schemas[tool_name]["confirm"], tool_name
            assert "instance_id" in schemas[tool_name], tool_name
        assert "library_path" in schemas["clip.publish"]
        assert set(schemas["clip.publish"]) == {
            "clip_id",
            "path",
            "all_clips",
            "library_path",
            "confirm",
            "instance_id",
        }
        assert set(schemas["clip.backfill"]) == {
            "apply",
            "rename",
            "publish",
            "library_path",
            "confirm",
            "instance_id",
        }
        assert "instance_id" in schemas["clips.list"]
        assert set(schemas["clip.get"]) == {"clip_id", "path", "instance_id"}
        # The revision token is a first-class wire parameter on the edits.
        assert "expected_revision" in schemas["clip.edit"]
        assert "expected_revision" in schemas["codebook.edit"]
        assert "expected_revision" in schemas["template.edit"]
        # gui.snapshot takes the same optional instance_id targeting knob.
        assert "instance_id" in schemas["gui.snapshot"]
        # gui.screenshot (Tier 2) takes ONLY that knob — no other inputs.
        assert set(schemas["gui.screenshot"]) == {"instance_id"}
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_mcp_execute_projects_clip_identity_and_rekeys_the_record(clips, cp):
    """The MCP rename path leaves one Clip Record at the final path."""
    import clip_identity

    plan = loads_json(tool_plan(cp, [str(clips)], movie="Test Movie", year="2022"))
    clip_id = plan["items"][0]["clip_id"]
    assert clip_identity.is_valid_clip_id(clip_id)

    result = loads_json(tool_execute(cp, plan_id=plan["plan_id"], confirm=True))
    operation = result["operations"][0]
    assert operation["clip_id"] == clip_id
    dst = operation["dst"]

    src = str(clips / "Show.S01E01.1080p.mp4")
    assert cp.clip_repo.get_by_path(src) is None
    record = cp.clip_repo.get_by_path(dst)
    assert record is not None and record.clip_id == clip_id
    assert cp.clip_repo.count() == 1

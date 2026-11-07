"""clip_mcp.server — MCP tools as thin wrappers over control_plane.

Each ``tool_*`` function is a plain function taking the ControlPlane as its
first argument and returning a JSON string, so tests can call them directly
without a live server. :func:`create_server` binds them to a ControlPlane and
registers them on an MCPServer (stdio transport).

``execute`` is registered as an async wrapper so it can report per-file
progress through the MCP ``Context``; the underlying logic is the same
:func:`tool_execute` core the tests exercise.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import Context, MCPServer

import instance_registry

logger = logging.getLogger(__name__)
from control_plane import (
    ACTOR_MCP,
    ControlPlane,
    ControlPlaneError,
    build_control_plane,
    load_plan,
    op_clip_backfill,
    op_clip_edit,
    op_clip_enrich,
    op_clip_get,
    op_clip_publish,
    op_clips_list,
    op_codebook_add,
    op_codebook_edit,
    op_codebook_lookup,
    op_enrich_movie,
    op_execute,
    op_gui_screenshot,
    op_gui_snapshot,
    op_working_set_list,
    op_working_set_update,
    op_history,
    op_instances_list,
    op_plan,
    op_plans_saved,
    op_probe,
    op_redo_data_edit,
    op_resolve_actress,
    op_settings_read,
    op_template_add,
    op_template_delete,
    op_template_edit,
    op_templates,
    op_templates_detail,
    op_tmdb_cache,
    op_undo,
    targeted_plane,
)
from dispatcher import RequestContext, dispatch
from version import __version__

import registry
from registry import TARGETING_TAIL as _TARGETING_TAIL, build_mcp_tools, require_valid_registry


def _target(cp: ControlPlane, instance_id: Optional[str] = None) -> Dict[str, Any]:
    """The effective target, stamped into every MCP payload.

    Two fields, one purpose: make a wrong-target call visible before its
    effects are trusted.

    ``data_dir`` — the directory the call actually ran against: the targeted
    instance's when ``instance_id`` is given, otherwise the server process's
    own startup directory. A tool call that omits explicit targeting silently
    works the startup directory; echoing it surfaces that. An unknown or
    stale instance makes the op raise before it reaches any target, so the
    stamp falls back to the server's own directory.

    ``instance_id`` — the id of the live GUI instance the call targeted,
    resolved through the same registry lookup the op itself performs, or
    ``None`` when the call was not instance-targeted. The MCP server process
    is not itself a registered GUI instance, so there is no honest id to
    stamp for an untargeted call; ``None`` says exactly that. (Issue #2
    Tier 2 — the second half of the target-echo item; ``data_dir`` shipped
    in Tier 1.)
    """
    root: Any = cp.data_dir.root
    effective_id: Optional[str] = None
    requested = instance_id or cp.instance_id
    if requested:
        try:
            entry = instance_registry.get_instance(requested)
        except Exception:
            entry = None
        if entry is not None:
            root = entry["data_dir"]
            # A hand-edited or legacy entry may lack the redundant
            # instance_id field (the registry reader does not require it);
            # the entry's identity is then the id it was looked up by —
            # the same fallback list_instances uses (payload field, else
            # the registry filename). Indexing the key directly would
            # raise KeyError and destroy even the error envelope.
            effective_id = entry.get("instance_id") or requested
    return {"data_dir": str(root), "instance_id": effective_id}


def _ok(cp: ControlPlane, result: Dict[str, Any], target: Dict[str, Any]) -> str:
    return json.dumps({**result, **target}, ensure_ascii=False)


def _err(cp: ControlPlane, exc: Exception, target: Dict[str, Any]) -> str:
    if isinstance(exc, ControlPlaneError):
        payload = {"error": exc.to_dict()}
    else:
        payload = {"error": {"code": "operational", "message": f"Unexpected failure: {exc}"}}
    return json.dumps({**payload, **target}, ensure_ascii=False)


def _call(cp: ControlPlane, fn, *args, **kwargs) -> str:
    instance_id = kwargs.get("instance_id")
    # One registry read per tool call (F-007): _target resolves the stamp
    # here; the op's own targeted_plane does the second (and only other)
    # read. Success and error envelopes share the pre-resolved target.
    target = _target(cp, instance_id)
    # The registry-generated tools thread their entry id as _op_id so
    # the dispatcher can authorize a patched test double as the op it
    # stands in for; pop it before the op ever sees it.
    op_id_hint = kwargs.pop("_op_id", None)
    try:
        if fn is _execute_core:
            # Special, not a registered op: _execute_core dispatches its
            # inner op_execute itself (below) with an MCP context, so
            # the funnel still covers the actual op call.
            return _ok(cp, fn(cp, *args, **kwargs), target)
        ctx = RequestContext(
            actor=ACTOR_MCP,
            surface="mcp",
            confirmed=bool(kwargs.get("confirmed", False)),
            read_only=cp.read_only,
            instance_id=instance_id,
            op_id="",
        )
        return _ok(cp, dispatch(cp, fn, ctx=ctx, _op_id=op_id_hint, *args, **kwargs), target)
    except Exception as exc:
        return _err(cp, exc, target)


# Anchor for the registry op resolver: generated tools look their op up in
# this module's globals at call time, so a patched clip_mcp.server.op_*
# attribute (as tests do with op_templates) is honoured. The tuple below
# keeps every imported op name referenced in this module.
_ALL_OPS = (
    op_plan,
    op_execute,
    op_undo,
    op_redo_data_edit,
    op_probe,
    op_resolve_actress,
    op_enrich_movie,
    op_history,
    op_instances_list,
    op_gui_snapshot,
    op_gui_screenshot,
    op_working_set_list,
    op_working_set_update,
    op_templates,
    op_codebook_lookup,
    op_codebook_add,
    op_codebook_edit,
    op_tmdb_cache,
    op_templates_detail,
    op_settings_read,
    op_plans_saved,
    op_clips_list,
    op_clip_get,
    op_clip_edit,
    op_clip_enrich,
    op_clip_publish,
    op_clip_backfill,
    op_template_add,
    op_template_edit,
    op_template_delete,
)


def _resolve_op(name):
    """Resolve an op_* name through module globals (patch wins)."""
    return globals()[name]


# ---------------------------------------------------------------------------
# Tool implementations — generated from registry entries (registry.py).
#
# Each tool_* name below is a generated function carrying the hand-written
# signature (names, order, annotations, defaults), so the MCP SDK builds
# identical input schemas and the module-level tool_* names tests import
# keep working. ``execute`` stays hand-written (async progress wrapper in
# create_server plus the sync tool_execute core below).
# ---------------------------------------------------------------------------

_TOOL_FNS = build_mcp_tools(registry.ENTRIES, call_fn=_call, resolve_op=_resolve_op)
globals().update({fn.__name__: fn for _name, fn, _desc in _TOOL_FNS})


def _execute_core(
    cp: ControlPlane,
    plan_id: Optional[str],
    plan_file: Optional[str],
    confirm: bool,
    instance_id: Optional[str] = None,
    on_progress=None,
    force: bool = False,
) -> Dict[str, Any]:
    # Resolve once: the plan loads from the target instance's plan store, and
    # execute records against the target instance's feed.
    with targeted_plane(cp, instance_id) as plane:
        plan = load_plan(plane, plan_id=plan_id, plan_file=plan_file)
        ctx = RequestContext(
            actor=ACTOR_MCP,
            surface="mcp",
            confirmed=confirm,
            read_only=plane.read_only,
            instance_id=instance_id,
            op_id="",
        )
        return dispatch(plane, op_execute, ctx=ctx, plan=plan, confirmed=confirm, on_progress=on_progress, force=force)


def tool_execute(
    cp: ControlPlane,
    plan_id: Optional[str] = None,
    plan_file: Optional[str] = None,
    confirm: bool = False,
    force: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Execute a plan verbatim (from plan_id or plan_file). Requires confirm=true.

    ``force=true`` permits overwriting a destination that carries a different
    Clip ID; without it the item is skipped and the refusal reported.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, _execute_core, plan_id, plan_file, confirm, instance_id=instance_id, force=force)


_TOOL_SPECS = [(name, fn, description) for name, fn, description in _TOOL_FNS]


_SERVER_INSTRUCTIONS = (
    "Clip Renamer MCP server. Plan first, show the plan to the human, and call execute only "
    "after explicit approval of that exact plan. Mutations - execute, undo, redo, codebook_add, "
    "clip.enrich apply, clip.publish, clip.backfill apply, and the revision-checked "
    "clip/codebook/template edits - require confirm=true. This server works on folders on "
    "disk, not the GUI's open project. "
    "See docs/mcp-usage-guide.md for the full workflow."
)


def create_server(cp: ControlPlane) -> MCPServer:
    """Create the MCP server with every tool bound to one ControlPlane."""
    # Registry self-test before serving: a broken registry refuses to serve.
    require_valid_registry()
    server = MCPServer(
        "clip-renamer",
        description="Headless Clip Renamer control plane: plan, execute, and undo media renames.",
        instructions=_SERVER_INSTRUCTIONS,
        version=__version__,
    )

    for tool_name, fn, description in _TOOL_SPECS:
        bound = functools.partial(fn, cp)
        # Do NOT use functools.update_wrapper here: it sets __wrapped__, which
        # makes the MCP SDK build the tool's input schema from the *unbound*
        # function — leaking the internal `cp` parameter as required over the
        # wire (every call then fails with "Field required: cp"). Copy the
        # introspection bits manually instead; __wrapped__ must stay absent.
        bound.__name__ = fn.__name__
        bound.__doc__ = fn.__doc__
        server.tool(name=tool_name, description=description)(bound)

    # execute is registered async so per-file progress truly streams: the
    # blocking core runs in an executor thread while progress reports are
    # scheduled back onto the event loop thread-safely. Same _execute_core
    # the sync tool uses — no logic fork.
    async def execute(
        plan_id: Optional[str] = None,
        plan_file: Optional[str] = None,
        confirm: bool = False,
        force: bool = False,
        instance_id: Optional[str] = None,
        ctx: Optional[Context] = None,
    ) -> str:
        loop = asyncio.get_running_loop()

        def _on_progress(current: int, total: int, filename: str) -> None:
            if ctx is not None:
                # Runs on the executor thread: schedule thread-safely so each
                # file's progress reaches the client as it happens.
                asyncio.run_coroutine_threadsafe(ctx.report_progress(float(current), float(total), filename), loop)

        return await loop.run_in_executor(
            None,
            functools.partial(
                _call,
                cp,
                _execute_core,
                plan_id,
                plan_file,
                confirm,
                instance_id=instance_id,
                on_progress=_on_progress if ctx is not None else None,
                force=force,
            ),
        )

    server.tool(
        name="execute",
        description="Execute a plan verbatim (from plan_id or plan_file). Requires confirm=true. "
        "force=true permits overwriting a destination that carries a different Clip ID. "
        "Reports per-file progress." + _TARGETING_TAIL,
    )(execute)

    return server


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Clip Renamer MCP server (stdio transport).")
    parser.add_argument("--data-dir", default=None, help="Data Directory (default: the app's real one).")
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Disable all state-changing operations (execute/undo/codebook_add and the Phase 6 edit tools) entirely.",
    )
    args = parser.parse_args(argv)

    try:
        cp = build_control_plane(data_dir=args.data_dir, read_only=args.read_only, actor=ACTOR_MCP)
    except ControlPlaneError as exc:
        logger.error("MCP server startup failed: %s", exc)
        return 1
    server = create_server(cp)
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

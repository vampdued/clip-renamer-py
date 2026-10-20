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
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import Context, MCPServer

from control_plane import (
    ACTOR_MCP,
    ControlPlane,
    ControlPlaneError,
    build_control_plane,
    load_plan,
    op_codebook_add,
    op_codebook_lookup,
    op_enrich_movie,
    op_execute,
    op_history,
    op_plan,
    op_probe,
    op_resolve_actress,
    op_templates,
    op_undo,
)
from version import __version__


def _target(cp: ControlPlane) -> Dict[str, str]:
    """The effective Data Directory, stamped into every MCP payload.

    A tool call that omits explicit targeting silently works the server's
    startup Data Directory; echoing it makes a wrong-target call visible
    before its effects are trusted.
    """
    return {"data_dir": str(cp.data_dir.root)}


def _ok(cp: ControlPlane, result: Dict[str, Any]) -> str:
    return json.dumps({**result, **_target(cp)}, ensure_ascii=False)


def _err(cp: ControlPlane, exc: Exception) -> str:
    if isinstance(exc, ControlPlaneError):
        payload = {"error": exc.to_dict()}
    else:
        payload = {"error": {"code": "operational", "message": f"Unexpected failure: {exc}"}}
    return json.dumps({**payload, **_target(cp)}, ensure_ascii=False)


def _call(cp: ControlPlane, fn, *args, **kwargs) -> str:
    try:
        return _ok(cp, fn(cp, *args, **kwargs))
    except Exception as exc:
        return _err(cp, exc)


# ---------------------------------------------------------------------------
# Tool implementations (plain functions; cp is always the first argument)
# ---------------------------------------------------------------------------


def tool_plan(
    cp: ControlPlane,
    files: List[str],
    template: Optional[str] = None,
    template_pattern: Optional[str] = None,
    collision: str = "skip",
    probe: bool = False,
    heroines: Optional[List[str]] = None,
    scene: Optional[str] = None,
    source: Optional[str] = None,
    movie: Optional[str] = None,
    year: Optional[str] = None,
    recursive: bool = False,
    generate_nfo: bool = False,
) -> str:
    """Dry-run: build a Rename Plan as JSON. Saves the plan; never changes media files."""
    return _call(
        cp,
        op_plan,
        files,
        template=template,
        template_pattern=template_pattern,
        collision=collision,
        generate_nfo=generate_nfo,
        probe=probe,
        heroines=heroines,
        scene=scene,
        source=source,
        movie=movie,
        year=year,
        recursive=recursive,
    )


def _execute_core(
    cp: ControlPlane,
    plan_id: Optional[str],
    plan_file: Optional[str],
    confirm: bool,
    on_progress=None,
) -> Dict[str, Any]:
    plan = load_plan(cp, plan_id=plan_id, plan_file=plan_file)
    return op_execute(cp, plan, confirmed=confirm, on_progress=on_progress)


def tool_execute(
    cp: ControlPlane,
    plan_id: Optional[str] = None,
    plan_file: Optional[str] = None,
    confirm: bool = False,
) -> str:
    """Execute a plan verbatim (from plan_id or plan_file). Requires confirm=true."""
    return _call(cp, _execute_core, plan_id, plan_file, confirm, None)


def tool_undo(cp: ControlPlane, batch_id: int, confirm: bool = False) -> str:
    """Roll back a rename batch by stable id. Requires confirm=true."""
    return _call(cp, op_undo, batch_id, confirmed=confirm)


def tool_probe(cp: ControlPlane, files: List[str], recursive: bool = False) -> str:
    """Inspect media files: resolution, duration, HDR class."""
    return _call(cp, op_probe, files, recursive=recursive)


def tool_resolve_actress(cp: ControlPlane, names: List[str]) -> str:
    """Resolve performer names to Actress Codes."""
    return _call(cp, op_resolve_actress, names)


def tool_enrich_movie(cp: ControlPlane, query: str, year: Optional[str] = None, limit: int = 5) -> str:
    """TMDB movie lookup, cache-first then network."""
    return _call(cp, op_enrich_movie, query, year=year, limit=limit)


def tool_history(cp: ControlPlane, limit: int = 50) -> str:
    """List recorded rename batches, most recent first."""
    return _call(cp, op_history, limit)


def tool_templates(cp: ControlPlane) -> str:
    """List naming template presets (factory + custom) and the active one."""
    return _call(cp, op_templates)


def tool_codebook_lookup(cp: ControlPlane, query: str, limit: int = 20) -> str:
    """Look up Actress Codebook entries by name prefix."""
    return _call(cp, op_codebook_lookup, query, limit=limit)


def tool_codebook_add(
    cp: ControlPlane,
    name: str,
    code: str,
    aliases: Optional[List[str]] = None,
    tmdb_id: Optional[int] = None,
    confirm: bool = False,
) -> str:
    """Add an Actress Codebook entry. Requires confirm=true."""
    return _call(
        cp,
        op_codebook_add,
        name=name,
        code=code,
        aliases=aliases or [],
        tmdb_id=tmdb_id,
        confirmed=confirm,
    )


_TOOL_SPECS = [
    (
        "plan",
        tool_plan,
        "Dry-run: build a Rename Plan as JSON. Saves the plan; never changes media files.",
    ),
    ("probe", tool_probe, "Inspect media files: resolution, duration, HDR class."),
    ("resolve_actress", tool_resolve_actress, "Resolve performer names to Actress Codes."),
    ("enrich_movie", tool_enrich_movie, "TMDB movie lookup, cache-first then network."),
    ("history", tool_history, "List recorded rename batches, most recent first."),
    ("templates", tool_templates, "List naming template presets."),
    ("codebook_lookup", tool_codebook_lookup, "Look up Actress Codebook entries by name prefix."),
    ("codebook_add", tool_codebook_add, "Add an Actress Codebook entry. Requires confirm=true."),
    ("undo", tool_undo, "Roll back a rename batch by stable id. Requires confirm=true."),
]


_SERVER_INSTRUCTIONS = (
    "Clip Renamer MCP server. Plan first, show the plan to the human, and call execute only "
    "after explicit approval of that exact plan. execute, undo, and codebook_add require "
    "confirm=true. This server works on folders on disk, not the GUI's open project. "
    "See docs/mcp-usage-guide.md for the full workflow."
)


def create_server(cp: ControlPlane) -> MCPServer:
    """Create the MCP server with every tool bound to one ControlPlane."""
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
                _on_progress if ctx is not None else None,
            ),
        )

    server.tool(
        name="execute",
        description="Execute a plan verbatim (from plan_id or plan_file). Requires confirm=true. "
        "Reports per-file progress.",
    )(execute)

    return server


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Clip Renamer MCP server (stdio transport).")
    parser.add_argument("--data-dir", default=None, help="Data Directory (default: the app's real one).")
    parser.add_argument("--read-only", action="store_true", help="Disable execute/undo/codebook_add entirely.")
    args = parser.parse_args(argv)

    cp = build_control_plane(data_dir=args.data_dir, read_only=args.read_only, actor=ACTOR_MCP)
    server = create_server(cp)
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

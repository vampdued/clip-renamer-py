"""Thin MCP stdio server auto-bound from ClipRenamerCore @command metadata (0 exec(), 0 instance_id)."""

from __future__ import annotations

import argparse
import inspect
import json
from collections.abc import Sequence
from typing import Any

from clip_renamer.adapters.tmdb_http import HttpTmdbTransport
from clip_renamer.adapters.updater_http import HttpUpdateTransport
from clip_renamer.core.errors import ClipRenamerError
from clip_renamer.core.facade import ClipRenamerCore, CommandSpec
from clip_renamer.storage.data_dir import resolve_data_directory


def build_tool_catalog() -> list[dict[str, Any]]:
    """Pure schema catalog usable for inspection and tests even without the optional `mcp` package."""
    catalog: list[dict[str, Any]] = []
    for spec in ClipRenamerCore.command_specs():
        method = getattr(ClipRenamerCore, spec.method_name)
        sig = inspect.signature(method)
        params = [p for p in sig.parameters if p not in ("self", "actor")]
        if spec.confirm:
            params.append("confirm")
        catalog.append(
            {
                "name": spec.name.replace(".", "_"),
                "command": spec.name,
                "description": spec.description,
                "mutates": spec.mutates,
                "confirm": spec.confirm,
                "parameters": params,
            }
        )
    return catalog


def _wrap_command(core: ClipRenamerCore, spec: CommandSpec) -> Any:
    """Create a typed callable for FastMCP preserving the method's parameter signature without exec()."""
    bound = getattr(core, spec.method_name)
    sig = inspect.signature(bound)
    new_params = [p for name, p in sig.parameters.items() if name != "actor"]
    if spec.confirm:
        new_params.append(inspect.Parameter("confirm", inspect.Parameter.KEYWORD_ONLY, default=False, annotation=bool))

    def _tool(*args: Any, **kwargs: Any) -> str:
        confirm = bool(kwargs.pop("confirm", False))
        if "actor" in sig.parameters:
            kwargs["actor"] = "mcp"
        try:
            res = core.invoke_command(spec.name, confirm=confirm, **kwargs)
            return json.dumps({"ok": True, "data_dir": str(core.data_dir.root), "result": res})
        except ClipRenamerError as exc:
            return json.dumps({"ok": False, "data_dir": str(core.data_dir.root), "error": exc.to_dict()})

    _tool.__name__ = spec.name.replace(".", "_")
    _tool.__doc__ = spec.description
    _tool.__signature__ = sig.replace(parameters=new_params, return_annotation=str)  # type: ignore[attr-defined]
    return _tool


def create_mcp_server(data_dir: str | None = None) -> tuple[Any, ClipRenamerCore]:
    """Build and register all ClipRenamerCore @command tools on MCPServer."""
    from mcp.server.mcpserver import MCPServer

    resolved = resolve_data_directory(data_dir)
    core = ClipRenamerCore(
        data_dir=resolved,
        tmdb_transport=HttpTmdbTransport(),
        update_transport=HttpUpdateTransport(),
    )
    mcp = MCPServer("clip-renamer")

    for spec in ClipRenamerCore.command_specs():
        tool_fn = _wrap_command(core, spec)
        mcp.tool(name=spec.name.replace(".", "_"), description=spec.description)(tool_fn)
    return mcp, core


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="clip-renamer-mcp")
    parser.add_argument("--data-dir", default=None, help="Override Data Directory path")
    ns = parser.parse_args(list(argv) if argv is not None else None)
    mcp, core = create_mcp_server(ns.data_dir)
    try:
        mcp.run(transport="stdio")
    finally:
        core.close()


if __name__ == "__main__":
    main()

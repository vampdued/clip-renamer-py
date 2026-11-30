"""Single auto-bound CLI adapter driven directly by ClipRenamerCore @command metadata (0 registry.py, 0 if/elif)."""

from __future__ import annotations

import argparse
import inspect
import json
import sys
from collections.abc import Sequence
from typing import Any, get_args, get_origin, get_type_hints

from clip_renamer.adapters.mcp_setup import run_mcp_setup
from clip_renamer.adapters.tmdb_http import HttpTmdbTransport
from clip_renamer.adapters.updater_http import HttpUpdateTransport
from clip_renamer.core.errors import ClipRenamerError
from clip_renamer.core.facade import ClipRenamerCore, CommandSpec
from clip_renamer.storage.data_dir import resolve_data_directory


def _unwrap_optional(annotation: Any) -> Any:
    origin = get_origin(annotation)
    if origin is None:
        return annotation
    args = [a for a in get_args(annotation) if a is not type(None)]
    if len(args) == 1 and type(None) in get_args(annotation):
        return args[0]
    return annotation


def _is_sequence_type(annotation: Any) -> bool:
    unwrapped = _unwrap_optional(annotation)
    origin = get_origin(unwrapped)
    return origin in (list, tuple, Sequence)


def _add_param_argument(parser: argparse.ArgumentParser, name: str, param: inspect.Parameter, annotation: Any) -> None:
    flag = f"--{name.replace('_', '-')}"
    unwrapped = _unwrap_optional(annotation)
    required = param.default is inspect.Parameter.empty
    default = None if required else param.default

    if unwrapped is bool:
        if param.default is None:
            parser.add_argument(flag, dest=name, action=argparse.BooleanOptionalAction, default=None)
        elif param.default is True:
            parser.add_argument(flag, dest=name, action=argparse.BooleanOptionalAction, default=True)
        else:
            parser.add_argument(flag, dest=name, action="store_true", default=False)
        return

    if _is_sequence_type(annotation):
        parser.add_argument(flag, dest=name, nargs="+", required=required, default=default)
        return

    arg_type: Any = str
    if unwrapped is int:
        arg_type = int
    elif unwrapped is float:
        arg_type = float

    parser.add_argument(flag, dest=name, type=arg_type, required=required, default=default)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clip-renamer", description="Clip Renamer v2.0 CLI")
    parser.add_argument("--data-dir", default=None, help="Override Data Directory path")
    sub = parser.add_subparsers(dest="command", required=True)

    for spec in ClipRenamerCore.command_specs():
        cmd_name = spec.name.replace(".", "-")
        sp = sub.add_parser(cmd_name, help=spec.description)
        sp.set_defaults(_spec=spec)
        method = getattr(ClipRenamerCore, spec.method_name)
        sig = inspect.signature(method)
        hints = get_type_hints(method)
        for pname, param in sig.parameters.items():
            if pname in ("self", "actor"):
                continue
            _add_param_argument(sp, pname, param, hints.get(pname, str))
        if spec.confirm:
            sp.add_argument("--yes", action="store_true", default=False, help="Confirm mutating action")

    setup_p = sub.add_parser(
        "mcp-setup", help="Configure local MCP clients (Claude Desktop, Cursor, OpenCode, VS Code)"
    )
    setup_p.add_argument("--client", choices=["all", "claude", "cursor", "opencode", "vscode"], default="all")
    setup_p.add_argument("--print-only", action="store_true", default=False)
    setup_p.add_argument("--verify", action="store_true", default=False)
    setup_p.set_defaults(_is_mcp_setup=True)
    return parser


def run_cli(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        ns = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    data_dir = resolve_data_directory(ns.data_dir)

    if getattr(ns, "_is_mcp_setup", False):
        result = run_mcp_setup(
            client=ns.client,
            data_dir=data_dir.root,
            print_only=ns.print_only,
            verify=ns.verify,
        )
        print(json.dumps(result, indent=2))
        return 0 if result.get("ok", True) else 1

    spec: CommandSpec = ns._spec
    core = ClipRenamerCore(
        data_dir=data_dir,
        tmdb_transport=HttpTmdbTransport(),
        update_transport=HttpUpdateTransport(),
    )
    try:
        method = getattr(ClipRenamerCore, spec.method_name)
        sig = inspect.signature(method)
        kwargs: dict[str, Any] = {}
        for pname in sig.parameters:
            if pname == "self":
                continue
            if pname == "actor":
                kwargs["actor"] = "cli"
                continue
            if hasattr(ns, pname):
                kwargs[pname] = getattr(ns, pname)
        confirm = bool(getattr(ns, "yes", False))
        payload = core.invoke_command(spec.name, confirm=confirm, **kwargs)
        print(json.dumps({"ok": True, "data_dir": str(data_dir.root), "result": payload}, indent=2))
        return 0
    except ClipRenamerError as exc:
        print(
            json.dumps({"ok": False, "data_dir": str(data_dir.root), "error": exc.to_dict()}, indent=2),
            file=sys.stderr,
        )
        return exc.exit_code
    finally:
        core.close()


def main() -> None:
    raise SystemExit(run_cli())


if __name__ == "__main__":
    main()

"""cli.__main__ — argparse frontend over control_plane.

Contract: JSON on stdout, JSON errors on stderr.
Exit codes: 0 ok, 2 usage/safety refusal, 1 operational failure.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

from control_plane import (
    ACTOR_CLI,
    ControlPlane,
    ControlPlaneError,
    build_control_plane,
    load_plan,
    op_clip_edit,
    op_clip_enrich,
    op_clip_get,
    op_clip_publish,
    op_clip_backfill,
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
from registry import RegistryError, build_cli_parsers, require_valid_registry

#: Error codes that mean "you asked wrong / you may not", not "something broke".
REFUSAL_CODES = {
    "usage",
    "confirmation_required",
    "read_only",
    "not_found",
    "invalid_plan",
    "ambiguous",
    "revision_mismatch",
    "already_undone",
}


def _parse_sets(pairs: List[str], *, list_fields: frozenset = frozenset()) -> Dict[str, Any]:
    """Parse repeatable ``--set FIELD=value`` args; ``list_fields`` split on commas."""
    fields: Dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ControlPlaneError(f"Bad --set {pair!r}: expected FIELD=value.", code="usage")
        key, value = pair.split("=", 1)
        key = key.strip()
        if not key:
            raise ControlPlaneError(f"Bad --set {pair!r}: empty field name.", code="usage")
        if key in list_fields:
            value = [v.strip() for v in value.split(",") if v.strip()]
        fields[key] = value
    return fields


def _load_enrich_targets(path: Optional[str]) -> Optional[List[Any]]:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except OSError as exc:
        raise ControlPlaneError(f"clip.enrich: could not read targets file {path!r}: {exc}", code="usage") from None
    except ValueError as exc:
        raise ControlPlaneError(f"clip.enrich: targets file is not valid JSON: {exc}", code="usage") from None
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return payload
    raise ControlPlaneError("clip.enrich: targets file must contain an object or a list of objects.", code="usage")


def _run_clip_enrich(cp: ControlPlane, args: argparse.Namespace) -> Dict[str, Any]:
    targets = _load_enrich_targets(getattr(args, "targets_file", None))
    overrides = _parse_sets(getattr(args, "overrides", []), list_fields=frozenset({"cast"}))
    return op_clip_enrich(
        cp,
        targets=targets,
        src=getattr(args, "src", None),
        record_id=getattr(args, "record_id", None),
        clip_id=getattr(args, "clip_id", None),
        tmdb_id=getattr(args, "tmdb_id", None),
        query=getattr(args, "query", None),
        year=getattr(args, "year", None),
        media_type=getattr(args, "media_type", None),
        overrides=overrides or None,
        apply=getattr(args, "apply", False),
        confirmed=args.yes,
    )


def emit(result: Dict[str, Any], pretty: bool) -> None:
    print(json.dumps(result, indent=2 if pretty else None, ensure_ascii=False))


def emit_error(exc: ControlPlaneError, pretty: bool) -> int:
    payload = {"error": exc.to_dict()}
    print(json.dumps(payload, indent=2 if pretty else None, ensure_ascii=False), file=sys.stderr)
    return 2 if exc.code in REFUSAL_CODES else 1


def emit_progress(current: int, total: int, filename: str) -> None:
    print(
        json.dumps({"progress": {"current": current, "total": total, "file": filename}}, ensure_ascii=False),
        file=sys.stderr,
        flush=True,
    )


def _add_mcp_setup_parser(sub, globals_p) -> None:
    """The mcp-setup helper verb: not an op, not a registry entry.

    Injected by build_parser at the sentinel position in the registry's
    CLI_ORDER (between working-set-update and templates, as today).
    """
    ms = sub.add_parser(
        "mcp-setup",
        help="Auto-configure AI developer clients (Claude Desktop, Cursor, OpenCode, Antigravity, VS Code).",
        parents=[globals_p],
    )
    ms.add_argument(
        "--client",
        choices=["claude", "cursor", "opencode", "antigravity", "vscode"],
        default=None,
        help="Target specific AI client (default: all installed).",
    )
    ms.add_argument("--dry-run", action="store_true", help="Print computed changes without writing.")
    ms.add_argument("--verify", action="store_true", help="Run live stdio connection verification probe.")
    ms.add_argument("--print-only", action="store_true", help="Print server JSON configuration snippet.")


def build_parser() -> argparse.ArgumentParser:
    # Global flags live on a parent parser so they work both before and
    # after the subcommand: `cli --yes execute ...` and `cli execute ... --yes`.
    # SUPPRESS defaults: without it, the subparser's default would overwrite a
    # value parsed before the subcommand (argparse reapplies subparser defaults).
    _SUPPRESS = argparse.SUPPRESS
    globals_p = argparse.ArgumentParser(add_help=False)
    globals_p.add_argument("--data-dir", default=_SUPPRESS, help="Data Directory (default: the app's real one).")
    globals_p.add_argument(
        "--read-only",
        action="store_true",
        default=_SUPPRESS,
        help="Disable all state-changing operations, even with --yes.",
    )
    globals_p.add_argument("--pretty", action="store_true", default=_SUPPRESS, help="Pretty-print JSON output.")
    globals_p.add_argument(
        "--yes",
        action="store_true",
        default=_SUPPRESS,
        help="Confirm state-changing operations (execute, undo, redo, codebook add/edit, clip edit/enrich/publish, backfill --apply, template add/edit/delete).",
    )
    globals_p.add_argument(
        "--instance-id",
        default=_SUPPRESS,
        help="Target a live GUI instance's data dir for this invocation "
        "(from 'list-instances'; default: this process's data dir).",
    )

    p = argparse.ArgumentParser(
        prog="clip-renamer-cli",
        parents=[globals_p],
        description="Headless control plane for Clip Renamer: plan, execute, undo, redo, "
        "probe, resolve, enrich, and inspect — all as JSON. Shares the GUI's "
        "Data Directory by default.",
        epilog="Safety: 'plan' never changes media files. 'execute', 'undo', 'redo', "
        "'codebook add/edit', 'clip edit/enrich/publish', 'backfill --apply' and 'template add/edit/delete' "
        "require --yes (and are disabled entirely by --read-only). 'backfill' without --apply and "
        "'clip enrich' without --apply are dry runs.",
    )

    sub = p.add_subparsers(dest="command", required=True, metavar="<command>")
    # Subcommands are generated from the registry (registry.py); only the
    # root parser, the global flags, and the non-op mcp-setup helper live here.
    build_cli_parsers(sub, globals_p, mcp_setup_builder=_add_mcp_setup_parser)
    return p


def run_command(cp: ControlPlane, args: argparse.Namespace) -> Dict[str, Any]:
    """Dispatch one command; returns the JSON-serializable result."""
    if args.command == "plan":
        heroines = [h.strip() for h in args.heroines.split(",") if h.strip()] if args.heroines else None
        return op_plan(
            cp,
            files=args.files,
            template=args.template,
            template_pattern=args.template_pattern,
            collision=args.collision,
            generate_nfo=args.nfo,
            probe=args.probe,
            heroines=heroines,
            scene=args.scene,
            source=args.source,
            movie=args.movie,
            year=args.year,
            recursive=args.recursive,
        )
    if args.command == "execute":
        plan = load_plan(cp, plan_id=args.plan_id, plan_file=args.plan_file)
        on_progress = emit_progress if getattr(args, "progress", False) else None
        return op_execute(
            cp,
            plan,
            confirmed=args.yes,
            on_progress=on_progress,
            force=getattr(args, "force", False),
        )
    if args.command == "undo":
        return op_undo(cp, batch_id=args.batch_id, confirmed=args.yes, kind=args.kind)
    if args.command == "redo":
        return op_redo_data_edit(cp, edit_id=args.edit_id, confirmed=args.yes)
    if args.command == "probe":
        return op_probe(cp, files=args.files, recursive=args.recursive)
    if args.command == "resolve-actress":
        return op_resolve_actress(cp, names=args.names)
    if args.command == "enrich-movie":
        return op_enrich_movie(cp, query=args.query, year=args.year, limit=args.limit)
    if args.command == "history":
        return op_history(cp, limit=args.limit)
    if args.command == "list-instances":
        return op_instances_list(cp)
    if args.command == "gui-snapshot":
        return op_gui_snapshot(cp, instance_id=getattr(args, "instance_id", None))
    if args.command == "gui-screenshot":
        return op_gui_screenshot(cp, instance_id=getattr(args, "instance_id", None))
    if args.command == "working-set-list":
        return op_working_set_list(cp, paths=args.paths or None, instance_id=getattr(args, "instance_id", None))
    if args.command == "working-set-update":
        raw = args.json.strip()
        if os.path.exists(raw):
            raw = Path(raw).read_text(encoding="utf-8")
        updates = json.loads(raw)
        return op_working_set_update(
            cp,
            updates=updates if isinstance(updates, list) else [updates],
            preserve_focused=not getattr(args, "no_preserve_focused", False),
            confirmed=args.yes,
            instance_id=getattr(args, "instance_id", None),
        )
    if args.command == "mcp-setup":
        from cli.mcp_setup import run_mcp_setup

        return run_mcp_setup(
            client=getattr(args, "client", None),
            dry_run=getattr(args, "dry_run", False),
            verify=getattr(args, "verify", False),
            print_only=getattr(args, "print_only", False),
        )
    if args.command == "templates":
        return op_templates(cp)
    if args.command == "tmdb-cache":
        return op_tmdb_cache(cp, query=args.query, limit=args.limit)
    if args.command == "templates-detail":
        return op_templates_detail(cp)
    if args.command == "settings-read":
        return op_settings_read(cp)
    if args.command == "plans-saved":
        return op_plans_saved(cp)
    if args.command == "codebook":
        if args.codebook_command == "lookup":
            return op_codebook_lookup(cp, query=args.query, limit=args.limit)
        if args.codebook_command == "edit":
            sets = _parse_sets(args.sets, list_fields=frozenset({"aliases"}))
            return op_codebook_edit(
                cp,
                entry_id=args.id,
                name=args.name,
                expected_revision=args.expected_revision,
                fields=sets,
                confirmed=args.yes,
            )
        aliases = [a.strip() for a in args.aliases.split(",") if a.strip()] if args.aliases else []
        return op_codebook_add(
            cp, name=args.name, code=args.code, aliases=aliases, tmdb_id=args.tmdb_id, confirmed=args.yes
        )
    if args.command == "clips-list":
        return op_clips_list(cp, path_filter=args.path_filter, limit=args.limit, offset=args.offset)
    if args.command == "clip-enrich":
        return _run_clip_enrich(cp, args)
    if args.command == "clip":
        if args.clip_command == "list":
            return op_clips_list(cp, path_filter=args.path_filter, limit=args.limit, offset=args.offset)
        if args.clip_command == "get":
            return op_clip_get(cp, clip_id=args.clip_id, path=args.path)
        if args.clip_command == "enrich":
            return _run_clip_enrich(cp, args)
        if args.clip_command == "publish":
            return op_clip_publish(
                cp,
                clip_id=args.clip_id,
                path=args.path,
                all_clips=getattr(args, "all_clips", False),
                library_path=args.library,
                confirmed=args.yes,
            )
        if args.clip_command == "backfill":
            return op_clip_backfill(
                cp,
                apply=args.apply,
                rename=args.rename,
                publish=args.publish,
                library_path=args.library,
                confirmed=args.yes,
            )
        sets = _parse_sets(args.sets, list_fields=frozenset({"cast"}))
        return op_clip_edit(
            cp,
            src=args.src,
            record_id=args.record_id,
            expected_revision=args.expected_revision,
            fields=sets,
            confirmed=args.yes,
        )
    if args.command == "template":
        if args.template_command == "add":
            return op_template_add(cp, name=args.name, pattern=args.pattern, confirmed=args.yes)
        if args.template_command == "delete":
            return op_template_delete(cp, name=args.name, expected_revision=args.expected_revision, confirmed=args.yes)
        return op_template_edit(
            cp, name=args.name, pattern=args.pattern, expected_revision=args.expected_revision, confirmed=args.yes
        )
    raise ControlPlaneError(f"Unknown command '{args.command}'.", code="usage")


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = build_parser()
    # Registry self-test before any command is served: a broken registry
    # is a stderr diagnostic + exit 2, never a silently partial shell.
    try:
        require_valid_registry()
    except RegistryError as exc:
        print(
            json.dumps({"error": {"code": "usage", "message": f"registry self-test failed: {exc}"}}),
            file=sys.stderr,
        )
        return 2
    args = parser.parse_args(argv)
    # Global flags use SUPPRESS defaults (see build_parser), so read defensively.
    data_dir = getattr(args, "data_dir", None)
    read_only = getattr(args, "read_only", False)
    pretty = getattr(args, "pretty", False)
    yes = getattr(args, "yes", False)
    # Stash resolved globals back for run_command.
    args.yes = yes
    instance_id = getattr(args, "instance_id", None)
    if args.command == "mcp-setup":
        from cli.mcp_setup import run_mcp_setup

        try:
            result = run_mcp_setup(
                client=getattr(args, "client", None),
                dry_run=getattr(args, "dry_run", False),
                verify=getattr(args, "verify", False),
                print_only=getattr(args, "print_only", False),
            )
            emit(result, pretty=pretty)
            return 0
        except Exception as exc:
            return emit_error(ControlPlaneError(f"mcp-setup failed: {exc}"), pretty=pretty)

    try:
        cp = build_control_plane(data_dir=data_dir, read_only=read_only, actor=ACTOR_CLI)
        # Resolve once per invocation: every command runs against the target
        # instance's data dir, and any re-rooted plane is closed afterwards.
        # gui-snapshot / gui-screenshot are exempt: the ops resolve the
        # instance themselves through the registry and perform zero data-dir
        # access, so wrapping them in targeted_plane would open (and
        # first-run-seed) the target GUI's live SQLite file — lock contention
        # plus a write on a read-only path.
        if args.command in ("gui-snapshot", "gui-screenshot", "mcp-setup"):
            result = run_command(cp, args)
        else:
            with targeted_plane(cp, instance_id) as plane:
                result = run_command(plane, args)
    except ControlPlaneError as exc:
        return emit_error(exc, pretty=pretty)
    except Exception as exc:  # never leak a traceback to an AI consumer; JSON instead
        return emit_error(ControlPlaneError(f"Unexpected failure: {exc}"), pretty=pretty)
    emit(result, pretty=pretty)
    return 0


if __name__ == "__main__":
    sys.exit(main())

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
from dispatcher import RequestContext, dispatch

#: Error codes that mean "you asked wrong / you may not", not "something broke".
#: ``authorization_denied`` and ``not_available`` are new funnel codes
#: (draft §B.4); ``not_undone`` deliberately stays out — its CLI exit 1
#: is the flagged follow-up, not a change smuggled in with Phase 3.
REFUSAL_CODES = {
    "usage",
    "confirmation_required",
    "read_only",
    "not_found",
    "invalid_plan",
    "ambiguous",
    "revision_mismatch",
    "already_undone",
    "authorization_denied",
    "not_available",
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


def _run_clip_enrich(cp: ControlPlane, args: argparse.Namespace, ctx: RequestContext) -> Dict[str, Any]:
    targets = _load_enrich_targets(getattr(args, "targets_file", None))
    overrides = _parse_sets(getattr(args, "overrides", []), list_fields=frozenset({"cast"}))
    return dispatch(
        cp,
        op_clip_enrich,
        ctx=ctx,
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


def emit_error(exc: ControlPlaneError, pretty: bool, *, data_dir: Optional[str] = None) -> int:
    payload: Dict[str, Any] = {"error": exc.to_dict()}
    if data_dir:
        payload["data_dir"] = data_dir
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


class _JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises ControlPlaneError(code='usage') instead of plain-text stderr."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise ControlPlaneError(message, code="usage")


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

    p = _JsonArgumentParser(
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
    """Dispatch one command; returns the JSON-serializable result.

    Every op call routes through the Phase 3 dispatcher with one CLI
    context for the invocation (actor from the plane, --yes as the
    attestation, --instance-id as the target). The dispatcher resolves
    each op_id from the function; ``confirmed`` still flows to the op
    itself as its own defense-in-depth gate.
    """
    ctx = RequestContext(
        actor=cp.actor,
        surface="cli",
        confirmed=args.yes,
        read_only=cp.read_only,
        instance_id=getattr(args, "instance_id", None),
        op_id="",
    )
    if args.command == "plan":
        cast = [h.strip() for h in args.cast.split(",") if h.strip()] if args.cast else None
        return dispatch(
            cp,
            op_plan,
            ctx=ctx,
            files=args.files,
            template=args.template,
            template_pattern=args.template_pattern,
            collision=args.collision,
            generate_nfo=args.nfo,
            probe=args.probe,
            cast=cast,
            scene=args.scene,
            source=args.source,
            movie=args.movie,
            year=args.year,
            recursive=args.recursive,
        )
    if args.command == "execute":
        plan = load_plan(cp, plan_id=args.plan_id, plan_file=args.plan_file)
        on_progress = emit_progress if getattr(args, "progress", False) else None
        return dispatch(
            cp,
            op_execute,
            ctx=ctx,
            plan=plan,
            confirmed=args.yes,
            on_progress=on_progress,
            force=getattr(args, "force", False),
        )
    if args.command == "undo":
        return dispatch(cp, op_undo, ctx=ctx, batch_id=args.batch_id, confirmed=args.yes, kind=args.kind)
    if args.command == "redo":
        return dispatch(cp, op_redo_data_edit, ctx=ctx, edit_id=args.edit_id, confirmed=args.yes)
    if args.command == "probe":
        return dispatch(cp, op_probe, ctx=ctx, files=args.files, recursive=args.recursive)
    if args.command == "resolve-actress":
        return dispatch(cp, op_resolve_actress, ctx=ctx, names=args.names)
    if args.command == "enrich-movie":
        return dispatch(cp, op_enrich_movie, ctx=ctx, query=args.query, year=args.year, limit=args.limit)
    if args.command == "history":
        return dispatch(cp, op_history, ctx=ctx, limit=args.limit)
    if args.command == "list-instances":
        return dispatch(cp, op_instances_list, ctx=ctx)
    if args.command == "gui-snapshot":
        return dispatch(cp, op_gui_snapshot, ctx=ctx, instance_id=getattr(args, "instance_id", None))
    if args.command == "gui-screenshot":
        return dispatch(cp, op_gui_screenshot, ctx=ctx, instance_id=getattr(args, "instance_id", None))
    if args.command == "working-set-list":
        return dispatch(
            cp, op_working_set_list, ctx=ctx, paths=args.paths or None, instance_id=getattr(args, "instance_id", None)
        )
    if args.command == "working-set-update":
        raw = args.json.strip()
        try:
            if os.path.exists(raw):
                raw = Path(raw).read_text(encoding="utf-8")
            updates = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise ControlPlaneError(f"working-set-update: invalid JSON payload: {exc}", code="usage") from None
        return dispatch(
            cp,
            op_working_set_update,
            ctx=ctx,
            updates=updates if isinstance(updates, list) else [updates],
            preserve_focused=not getattr(args, "no_preserve_focused", False),
            confirmed=args.yes,
            instance_id=getattr(args, "instance_id", None),
        )
    if args.command == "templates":
        return dispatch(cp, op_templates, ctx=ctx)
    if args.command == "tmdb-cache":
        return dispatch(cp, op_tmdb_cache, ctx=ctx, query=args.query, limit=args.limit)
    if args.command == "templates-detail":
        return dispatch(cp, op_templates_detail, ctx=ctx)
    if args.command == "settings-read":
        return dispatch(cp, op_settings_read, ctx=ctx)
    if args.command == "plans-saved":
        return dispatch(cp, op_plans_saved, ctx=ctx)
    if args.command == "codebook":
        if args.codebook_command == "lookup":
            return dispatch(cp, op_codebook_lookup, ctx=ctx, query=args.query, limit=args.limit)
        if args.codebook_command == "edit":
            sets = _parse_sets(args.sets, list_fields=frozenset({"aliases"}))
            return dispatch(
                cp,
                op_codebook_edit,
                ctx=ctx,
                entry_id=args.id,
                name=args.name,
                expected_revision=args.expected_revision,
                fields=sets,
                confirmed=args.yes,
            )
        aliases = [a.strip() for a in args.aliases.split(",") if a.strip()] if args.aliases else []
        return dispatch(
            cp,
            op_codebook_add,
            ctx=ctx,
            name=args.name,
            code=args.code,
            aliases=aliases,
            tmdb_id=args.tmdb_id,
            confirmed=args.yes,
        )
    if args.command == "clips-list":
        return dispatch(cp, op_clips_list, ctx=ctx, path_filter=args.path_filter, limit=args.limit, offset=args.offset)
    if args.command == "clip-enrich":
        return _run_clip_enrich(cp, args, ctx)
    if args.command == "clip":
        if args.clip_command == "list":
            return dispatch(
                cp, op_clips_list, ctx=ctx, path_filter=args.path_filter, limit=args.limit, offset=args.offset
            )
        if args.clip_command == "get":
            return dispatch(cp, op_clip_get, ctx=ctx, clip_id=args.clip_id, path=args.path)
        if args.clip_command == "enrich":
            return _run_clip_enrich(cp, args, ctx)
        if args.clip_command == "publish":
            return dispatch(
                cp,
                op_clip_publish,
                ctx=ctx,
                clip_id=args.clip_id,
                path=args.path,
                all_clips=getattr(args, "all_clips", False),
                library_path=args.library,
                confirmed=args.yes,
            )
        if args.clip_command == "backfill":
            return dispatch(
                cp,
                op_clip_backfill,
                ctx=ctx,
                apply=args.apply,
                rename=args.rename,
                publish=args.publish,
                library_path=args.library,
                confirmed=args.yes,
            )
        sets = _parse_sets(args.sets, list_fields=frozenset({"cast"}))
        return dispatch(
            cp,
            op_clip_edit,
            ctx=ctx,
            src=args.src,
            record_id=args.record_id,
            expected_revision=args.expected_revision,
            fields=sets,
            confirmed=args.yes,
        )
    if args.command == "template":
        if args.template_command == "add":
            return dispatch(cp, op_template_add, ctx=ctx, name=args.name, pattern=args.pattern, confirmed=args.yes)
        if args.template_command == "delete":
            return dispatch(
                cp,
                op_template_delete,
                ctx=ctx,
                name=args.name,
                expected_revision=args.expected_revision,
                confirmed=args.yes,
            )
        return dispatch(
            cp,
            op_template_edit,
            ctx=ctx,
            name=args.name,
            pattern=args.pattern,
            expected_revision=args.expected_revision,
            confirmed=args.yes,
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
    try:
        args = parser.parse_args(argv)
    except ControlPlaneError as exc:
        return emit_error(exc, pretty="--pretty" in (argv if argv is not None else sys.argv[1:]))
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
                read_only=read_only,
                data_dir=data_dir,
            )
            emit(result, pretty=pretty)
            return 0
        except Exception as exc:
            return emit_error(ControlPlaneError(f"mcp-setup failed: {exc}"), pretty=pretty)

    effective_dir: Optional[str] = data_dir
    try:
        cp = build_control_plane(data_dir=data_dir, read_only=read_only, actor=ACTOR_CLI)
        effective_dir = str(cp.data_dir.root)
        # Resolve once per invocation: every command runs against the target
        # instance's data dir, and any re-rooted plane is closed afterwards.
        # gui-snapshot / gui-screenshot are exempt: the ops resolve the
        # instance themselves through the registry and perform zero data-dir
        # access, so wrapping them in targeted_plane would open (and
        # first-run-seed) the target GUI's live SQLite file — lock contention
        # plus a write on a read-only path.
        if args.command in ("gui-snapshot", "gui-screenshot"):
            result = run_command(cp, args)
        else:
            with targeted_plane(cp, instance_id) as plane:
                effective_dir = str(plane.data_dir.root)
                result = run_command(plane, args)
    except ControlPlaneError as exc:
        return emit_error(exc, pretty=pretty, data_dir=effective_dir)
    except Exception as exc:  # never leak a traceback to an AI consumer; JSON instead
        return emit_error(ControlPlaneError(f"Unexpected failure: {exc}"), pretty=pretty, data_dir=effective_dir)
    emit(result, pretty=pretty)
    return 0


if __name__ == "__main__":
    sys.exit(main())

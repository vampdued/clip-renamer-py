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
    COLLISION_CHOICES,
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


def _add_clip_enrich_args(parser: argparse.ArgumentParser) -> None:
    """The batch-first addressing and proposal knobs shared by both aliases."""
    identity = parser.add_mutually_exclusive_group(required=False)
    identity.add_argument("--src", default=None, help="Clip path (the record's identity).")
    identity.add_argument("--record-id", type=int, default=None, help="Stable record id from 'clips-list'.")
    identity.add_argument("--clip-id", default=None, help="Immutable Clip ID (cr_ plus ten Crockford Base32 chars).")
    identity.add_argument(
        "--targets-file",
        default=None,
        help="JSON file with one target object or a list of them. Each object may carry "
        "src/record_id/clip_id, query/tmdb_id/year/media_type, and overrides.",
    )
    parser.add_argument("--query", default=None, help="Movie/TV title to search for (overrides the record title).")
    parser.add_argument("--tmdb-id", type=int, default=None, help="Explicit TMDB movie/tv id (cache/credits path).")
    parser.add_argument("--year", default=None, help="Release year hint.")
    parser.add_argument("--media-type", choices=("movie", "tv"), default=None, help="Restrict the TMDB search.")
    parser.add_argument(
        "--override",
        dest="overrides",
        action="append",
        default=[],
        metavar="FIELD=value",
        help="Explicit override: title=..., year=..., cast=a,b, source=..., scene=..., "
        "resolution=..., media_format=..., duration=..., content_type=..., tmdb_movie_id=.... Repeatable.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the accepted proposals (requires --yes). Omitted: read-only proposals.",
    )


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

    pl = sub.add_parser(
        "plan",
        help="Dry-run: build a Rename Plan as JSON (never changes media files; saves the plan).",
        parents=[globals_p],
    )
    pl.add_argument("files", nargs="+", help="Video files and/or directories.")
    pl.add_argument("--template", default=None, help="Naming preset name (default: the active preset).")
    pl.add_argument("--template-pattern", default=None, help="Ad-hoc template pattern (overrides --template).")
    pl.add_argument(
        "--collision", default="skip", choices=COLLISION_CHOICES, help="Collision strategy (default: skip)."
    )
    pl.add_argument("--nfo", action="store_true", help="Plan Kodi .nfo generation on execute.")
    pl.add_argument("--probe", action="store_true", help="Fill media info via ffprobe before planning.")
    pl.add_argument("--heroines", default=None, help="Comma-separated performer names, applied to all files.")
    pl.add_argument("--scene", default=None, help="Scene tag, applied to all files.")
    pl.add_argument(
        "--source",
        default=None,
        help="Source tag applied to all files — an alias-normalised vocabulary (e.g. WEB-DL, JHS, BDREMUX); "
        "the GUI offers the same list in its picker. Free text is accepted.",
    )
    pl.add_argument("--movie", default=None, help="Movie title override (e.g. from a TMDB pick).")
    pl.add_argument("--year", default=None, help="Release year override.")
    pl.add_argument("--recursive", action="store_true", help="Recurse into directories.")

    ex = sub.add_parser("execute", help="Execute a plan verbatim. Requires --yes.", parents=[globals_p])
    mex = ex.add_mutually_exclusive_group(required=True)
    mex.add_argument("--plan-id", default=None, help="Plan id from a previous 'plan' call.")
    mex.add_argument("--plan-file", default=None, help="Path to a plan JSON file.")
    ex.add_argument("--progress", action="store_true", help="Emit per-file progress as JSON lines on stderr.")
    ex.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting a destination that carries a different Clip ID (never merges identities).",
    )

    un = sub.add_parser("undo", help="Roll back a batch or data edit by id. Requires --yes.", parents=[globals_p])
    un.add_argument("--batch-id", type=int, required=True, help="Stable id: a rename batch id or a data-edit id.")
    un.add_argument(
        "--kind",
        choices=("batch", "data_edit"),
        default=None,
        help="Disambiguate the id: 'batch' for rename batches, 'data_edit' for data-edit ids "
        "(from the edit tools' data_edit_id). Omit to auto-route; an id present in both "
        "tables refuses as ambiguous until you pass --kind.",
    )

    rd = sub.add_parser(
        "redo", help="Re-apply one undone clip edit by data-edit id. Requires --yes.", parents=[globals_p]
    )
    rd.add_argument(
        "--edit-id",
        type=int,
        required=True,
        help="Stable data-edit id (from the edit tools' data_edit_id) of an undone clip.edit. "
        "Only clip.edit rows have a redo path; out-of-order redo refuses rather than "
        "clobbering a newer change.",
    )

    pr = sub.add_parser("probe", help="Inspect media files (resolution, duration, HDR class).", parents=[globals_p])
    pr.add_argument("files", nargs="+", help="Video files and/or directories.")
    pr.add_argument("--recursive", action="store_true", help="Recurse into directories.")

    ra = sub.add_parser("resolve-actress", help="Resolve performer names to Actress Codes.", parents=[globals_p])
    ra.add_argument("names", nargs="+", help="Performer names to resolve.")

    em = sub.add_parser("enrich-movie", help="TMDB movie lookup (cache-first, then network).", parents=[globals_p])
    em.add_argument("--query", required=True, help="Movie title to search for.")
    em.add_argument("--year", default=None, help="Release year hint.")
    em.add_argument("--limit", type=int, default=5, help="Max network results (default: 5).")

    hi = sub.add_parser("history", help="List recorded rename batches (most recent first).", parents=[globals_p])
    hi.add_argument("--limit", type=int, default=50, help="Max batches (default: 50).")

    sub.add_parser(
        "list-instances",
        help="List live GUI instances from the shared registry.",
        parents=[globals_p],
    )

    sub.add_parser(
        "gui-snapshot",
        help="Read-only live GUI state: selection, open dialogs, staged edits, probe queue.",
        parents=[globals_p],
    )

    sub.add_parser(
        "gui-screenshot",
        help="PNG capture of the live GUI's own main window (base64 JSON payload).",
        parents=[globals_p],
    )

    wsl = sub.add_parser(
        "working-set-list",
        help="Read the live table working set from an active GUI window.",
        parents=[globals_p],
    )
    wsl.add_argument("paths", nargs="*", default=None, help="Optional paths to filter.")

    wsu = sub.add_parser(
        "working-set-update",
        help="Apply in-memory metadata updates to the active GUI window with session undo.",
        parents=[globals_p],
    )
    wsu.add_argument("--json", required=True, help="JSON list of update dicts or file path.")
    wsu.add_argument("--no-preserve-focused", action="store_true", help="Force update even if clip is focused in GUI.")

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

    sub.add_parser("templates", help="List naming template presets.", parents=[globals_p])

    tc = sub.add_parser(
        "tmdb-cache",
        help="Cached TMDB actress/movie entries — what the resolver would hit.",
        parents=[globals_p],
    )
    tc.add_argument("--query", default=None, help="Filter people by name/alias prefix, movies by title substring.")
    tc.add_argument("--limit", type=int, default=100, help="Max entries per section (default: 100).")

    sub.add_parser(
        "templates-detail",
        help="Full naming-preset definitions with per-preset and whole-set revisions.",
        parents=[globals_p],
    )

    sub.add_parser(
        "settings-read",
        help="Current settings, read-only, with a SHA-256 revision.",
        parents=[globals_p],
    )

    sub.add_parser(
        "plans-saved",
        help="Saved plan files in the data dir, each with a SHA-256 revision.",
        parents=[globals_p],
    )

    cb = sub.add_parser("codebook", help="Actress Codebook lookup and management.", parents=[globals_p])
    cbsub = cb.add_subparsers(dest="codebook_command", required=True, metavar="<lookup|add|edit>")
    lk = cbsub.add_parser("lookup", help="Look up codebook entries by name prefix.", parents=[globals_p])
    lk.add_argument("--query", required=True, help="Name or prefix to look up.")
    lk.add_argument("--limit", type=int, default=20, help="Max entries (default: 20).")
    ad = cbsub.add_parser("add", help="Add a codebook entry. Requires --yes.", parents=[globals_p])
    ad.add_argument("--name", required=True, help="Canonical performer name.")
    ad.add_argument("--code", required=True, help="Actress code (e.g. HN42 or TMDB53975).")
    ad.add_argument("--aliases", default=None, help="Comma-separated aliases.")
    ad.add_argument("--tmdb-id", type=int, default=None, help="TMDB person id.")
    ce = cbsub.add_parser("edit", help="Edit a codebook entry, revision-checked. Requires --yes.", parents=[globals_p])
    cem = ce.add_mutually_exclusive_group(required=True)
    cem.add_argument("--id", type=int, default=None, help="Entry id from 'codebook lookup'.")
    cem.add_argument("--name", default=None, help="Canonical name (or alias) of the entry.")
    ce.add_argument(
        "--set",
        dest="sets",
        action="append",
        default=[],
        metavar="FIELD=value",
        help="Field edit: name=..., code=..., aliases=a,b. Repeatable.",
    )
    ce.add_argument("--expected-revision", type=int, required=True, help="Integer revision from 'codebook lookup'.")

    cl = sub.add_parser(
        "clips-list",
        help="List Clip Records with Clip IDs and revisions (alias of 'clip list').",
        parents=[globals_p],
    )
    cl.add_argument("--path-filter", default=None, help="Substring filter on the clip path.")
    cl.add_argument("--limit", type=int, default=100, help="Max records (default: 100).")
    cl.add_argument("--offset", type=int, default=0, help="Records to skip (default: 0).")

    cp_ = sub.add_parser(
        "clip", help="Clip Record queries, revision-checked edits, and library publishing.", parents=[globals_p]
    )
    cpsub = cp_.add_subparsers(dest="clip_command", required=True, metavar="<list|get|edit|enrich|publish|backfill>")

    cll = cpsub.add_parser(
        "list",
        help="List Clip Records with Clip IDs, paths, titles, years, stats, and revisions. Read-only.",
        parents=[globals_p],
    )
    cll.add_argument("--path-filter", default=None, help="Substring filter on the clip path.")
    cll.add_argument("--limit", type=int, default=100, help="Max records (default: 100).")
    cll.add_argument("--offset", type=int, default=0, help="Records to skip (default: 0).")

    clg = cpsub.add_parser(
        "get",
        help="Get one Clip Record by immutable Clip ID or current path. Read-only.",
        parents=[globals_p],
    )
    clgm = clg.add_mutually_exclusive_group(required=True)
    clgm.add_argument("--clip-id", default=None, help="Immutable Clip ID (cr_ plus ten Crockford Base32 chars).")
    clgm.add_argument("--path", default=None, help="Current clip path.")

    cpe = cpsub.add_parser("edit", help="Edit a clip record, revision-checked. Requires --yes.", parents=[globals_p])
    cpem = cpe.add_mutually_exclusive_group(required=True)
    cpem.add_argument("--src", default=None, help="Clip path (the record's identity).")
    cpem.add_argument("--record-id", type=int, default=None, help="Stable record id from 'clips-list'.")
    cpe.add_argument(
        "--set",
        dest="sets",
        action="append",
        default=[],
        metavar="FIELD=value",
        help=(
            "Field edit: title=..., year=..., cast=a,b, manual_name=..., "
            "source=..., scene=..., resolution=..., media_format=..., duration=... Repeatable."
        ),
    )
    cpe.add_argument("--expected-revision", type=int, required=True, help="Integer revision from 'clips-list'.")

    cle = cpsub.add_parser(
        "enrich",
        help="Record-only metadata enrichment from TMDB + probe. Proposes by default; "
        "--apply writes with --yes and exact revision checks.",
        parents=[globals_p],
    )
    _add_clip_enrich_args(cle)

    clp = cpsub.add_parser(
        "publish",
        help="Publish one or all Clip Records to the V.FaP library catalogue "
        "(idempotent, best-effort). Requires --yes.",
        parents=[globals_p],
    )
    clpm = clp.add_mutually_exclusive_group(required=False)
    clpm.add_argument("--clip-id", default=None, help="Immutable Clip ID (cr_ plus ten Crockford Base32 chars).")
    clpm.add_argument("--path", default=None, help="Current clip path.")
    clpm.add_argument(
        "--all",
        dest="all_clips",
        action="store_true",
        help="Publish every Clip Record. Cannot be combined with --clip-id/--path.",
    )
    clp.add_argument(
        "--library",
        default=None,
        help="Path to V.FaP's catalogue.sqlite. Omitted: the publish is a no-op.",
    )
    clb = cpsub.add_parser(
        "backfill",
        help="Backfill Clip IDs for existing Clip Records. Dry-run by default; --apply mints, "
        "optionally renames files to carry the ID and publishes to the library. Requires --yes to apply.",
        parents=[globals_p],
    )
    clb.add_argument("--apply", action="store_true", help="Apply the backfill (default is a dry-run).")
    clb.add_argument("--rename", action="store_true", help="Rename files so the filename carries the Clip ID.")
    clb.add_argument("--publish", action="store_true", help="Publish each record to the library catalogue.")
    clb.add_argument(
        "--library",
        default=None,
        help="Path to V.FaP's catalogue.sqlite (needed with --publish).",
    )

    ce_top = sub.add_parser(
        "clip-enrich",
        help="Alias of 'clip enrich': record-only metadata proposals, optionally applied with --yes.",
        parents=[globals_p],
    )
    _add_clip_enrich_args(ce_top)

    tp = sub.add_parser(
        "template", help="Custom template preset add/edit/delete (revision-checked).", parents=[globals_p]
    )
    tpsub = tp.add_subparsers(dest="template_command", required=True, metavar="<add|edit|delete>")
    tpa = tpsub.add_parser("add", help="Add a custom template preset. Requires --yes.", parents=[globals_p])
    tpa.add_argument("--name", required=True, help="Preset name (must not already exist).")
    tpa.add_argument("--pattern", required=True, help="Naming pattern.")
    tpe = tpsub.add_parser(
        "edit", help="Edit a custom preset's pattern, revision-checked. Requires --yes.", parents=[globals_p]
    )
    tpe.add_argument("--name", required=True, help="Preset name.")
    tpe.add_argument("--pattern", required=True, help="New naming pattern.")
    tpe.add_argument("--expected-revision", required=True, help="64-char SHA-256 revision from 'templates-detail'.")
    tpd = tpsub.add_parser(
        "delete", help="Delete a custom template preset, revision-checked. Requires --yes.", parents=[globals_p]
    )
    tpd.add_argument("--name", required=True, help="Preset name.")
    tpd.add_argument("--expected-revision", required=True, help="64-char SHA-256 revision from 'templates-detail'.")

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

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

import instance_registry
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
from version import __version__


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
    try:
        return _ok(cp, fn(cp, *args, **kwargs), target)
    except Exception as exc:
        return _err(cp, exc, target)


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
    instance_id: Optional[str] = None,
) -> str:
    """Dry-run: build a Rename Plan as JSON. Saves the plan; never changes media files.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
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
        instance_id=instance_id,
    )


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
        return op_execute(plane, plan, confirmed=confirm, on_progress=on_progress, force=force)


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


def tool_undo(
    cp: ControlPlane,
    batch_id: int,
    confirm: bool = False,
    instance_id: Optional[str] = None,
    kind: Optional[str] = None,
) -> str:
    """Roll back a rename batch OR a captured data edit by stable id. Requires confirm=true.

    ``kind`` disambiguates the two id spaces: ``"batch"`` addresses rename
    batches, ``"data_edit"`` addresses data-edit ids (from the edit tools'
    ``data_edit_id``). Omit it and the id routes automatically — unless it
    exists in both tables, in which case the call refuses as ``ambiguous``
    and you must pass ``kind``.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_undo, batch_id, confirmed=confirm, instance_id=instance_id, kind=kind)


def tool_redo(
    cp: ControlPlane,
    edit_id: int,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Re-apply one undone captured clip edit by stable data-edit id. Requires confirm=true.

    The redo companion to ``undo`` for data edits: only ``clip.edit`` rows
    have a redo path, and only while undone. If the record changed after
    the undo, redo refuses as ``revision_mismatch`` rather than clobbering
    the newer change; a row that was never undone refuses as ``not_undone``.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_redo_data_edit, edit_id, confirmed=confirm, instance_id=instance_id)


def tool_probe(
    cp: ControlPlane,
    files: List[str],
    recursive: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Inspect media files: resolution, duration, HDR class.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_probe, files, recursive=recursive, instance_id=instance_id)


def tool_resolve_actress(
    cp: ControlPlane,
    names: List[str],
    instance_id: Optional[str] = None,
) -> str:
    """Resolve performer names to Actress Codes.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_resolve_actress, names, instance_id=instance_id)


def tool_enrich_movie(
    cp: ControlPlane,
    query: str,
    year: Optional[str] = None,
    limit: int = 5,
    instance_id: Optional[str] = None,
) -> str:
    """TMDB movie lookup, cache-first then network.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_enrich_movie, query, year=year, limit=limit, instance_id=instance_id)


def tool_history(
    cp: ControlPlane,
    limit: int = 50,
    instance_id: Optional[str] = None,
) -> str:
    """List recorded rename batches, most recent first.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_history, limit, instance_id=instance_id)


def tool_instances_list(cp: ControlPlane) -> str:
    """List live GUI instances (instance_id, pid, data dir, liveness)."""
    return _call(cp, op_instances_list)


def tool_gui_snapshot(
    cp: ControlPlane,
    instance_id: Optional[str] = None,
) -> str:
    """Read-only live in-memory GUI state: selection, open dialogs, staged edits, probe queue.

    Observation only — never drives the UI and never writes anything. Unreachable
    GUIs surface as a clean not_found error. ``instance_id`` targets another live
    instance's GUI (default: the live GUI on this process's data dir).
    """
    return _call(cp, op_gui_snapshot, instance_id=instance_id)


def tool_gui_screenshot(
    cp: ControlPlane,
    instance_id: Optional[str] = None,
) -> str:
    """PNG capture of the live GUI's own main window, base64 in the payload.

    Visual QA only — observation, never interaction. The capture covers the
    application window only, never the desktop or other windows. Decode
    ``data`` (base64 PNG, ``width`` x ``height``) to view it. Unreachable
    GUIs surface as a clean not_found error. ``instance_id`` targets another
    live instance's GUI (default: the live GUI on this process's data dir).
    """
    return _call(cp, op_gui_screenshot, instance_id=instance_id)


def tool_working_set_list(
    cp: ControlPlane,
    paths: Optional[List[str]] = None,
    instance_id: Optional[str] = None,
) -> str:
    """Read the live table working set from an active GUI window.

    Returns loaded clips, current metadata, proposed filenames, dirty state,
    and project path. ``instance_id`` targets a specific instance.
    """
    return _call(cp, op_working_set_list, paths=paths, instance_id=instance_id)


def tool_working_set_update(
    cp: ControlPlane,
    updates: List[Dict[str, Any]],
    preserve_focused: bool = True,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Apply in-memory metadata updates to the active GUI window with session undo.

    Updates table rows in-memory, regenerates live filename previews, marks the
    project dirty, and pushes an atomic command onto the GUI session undo stack (Ctrl+Z).

    Requires confirm=true: agent-driven working-set updates used to bypass
    GUI-side confirms, so they are confirm-gated like any other destructive op.
    """
    return _call(
        cp,
        op_working_set_update,
        updates=updates,
        preserve_focused=preserve_focused,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_templates(
    cp: ControlPlane,
    instance_id: Optional[str] = None,
) -> str:
    """List naming template presets (factory + custom) and the active one.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_templates, instance_id=instance_id)


def tool_codebook_lookup(
    cp: ControlPlane,
    query: str,
    limit: int = 20,
    instance_id: Optional[str] = None,
) -> str:
    """Look up Actress Codebook entries by name prefix.

    Each entry carries its integer ``revision`` — the staleness token for
    Phase 6's revision-checked ``codebook.edit``.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_codebook_lookup, query, limit=limit, instance_id=instance_id)


def tool_tmdb_cache(
    cp: ControlPlane,
    query: Optional[str] = None,
    limit: int = 100,
    instance_id: Optional[str] = None,
) -> str:
    """Cached TMDB actress/movie entries — what the resolver would hit. Read-only.

    The TMDB cache is not agent-editable, so entries carry no revision token.
    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_tmdb_cache, query=query, limit=limit, instance_id=instance_id)


def tool_templates_detail(
    cp: ControlPlane,
    instance_id: Optional[str] = None,
) -> str:
    """Full naming-preset definitions: name, pattern, factory/custom, revision. Read-only.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_templates_detail, instance_id=instance_id)


def tool_settings_read(
    cp: ControlPlane,
    instance_id: Optional[str] = None,
) -> str:
    """Current settings — READ ONLY (no settings.edit will ever exist).

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_settings_read, instance_id=instance_id)


def tool_plans_saved(
    cp: ControlPlane,
    instance_id: Optional[str] = None,
) -> str:
    """Saved plan files in the data dir's plan store, each with a SHA-256 revision. Read-only.

    Contents are never parsed or validated here — that is plan-load's job.
    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(cp, op_plans_saved, instance_id=instance_id)


def tool_clips_list(
    cp: ControlPlane,
    path_filter: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    instance_id: Optional[str] = None,
) -> str:
    """Clip Records with Clip IDs, stats, and integer revisions — the token-acquisition path for clip.edit.

    Filterable by path substring, pageable (limit/offset). Read-only: never
    requires confirmation. ``instance_id`` targets another live instance's
    data dir (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_clips_list,
        path_filter=path_filter,
        limit=limit,
        offset=offset,
        instance_id=instance_id,
    )


def tool_clip_get(
    cp: ControlPlane,
    clip_id: Optional[str] = None,
    path: Optional[str] = None,
    instance_id: Optional[str] = None,
) -> str:
    """Get one Clip Record by Clip ID XOR path. Read-only, no filename parsing for an ID.

    ``clip_id`` is the immutable ``cr_`` id from clips.list; ``path`` is the
    record's current path. Exactly one must be supplied. ``instance_id`` targets
    another live instance's data dir (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_clip_get,
        clip_id=clip_id,
        path=path,
        instance_id=instance_id,
    )


def tool_clip_edit(
    cp: ControlPlane,
    src: Optional[str] = None,
    record_id: Optional[int] = None,
    expected_revision: Optional[int] = None,
    title: Optional[str] = None,
    year: Optional[str] = None,
    cast: Optional[List[str]] = None,
    manual_name: Optional[str] = None,
    source: Optional[str] = None,
    scene: Optional[str] = None,
    resolution: Optional[str] = None,
    media_format: Optional[str] = None,
    duration: Optional[str] = None,
    tmdb_movie_id: Optional[int] = None,
    media_type: Optional[str] = None,
    content_type: Optional[str] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Edit a clip record's fields (title/year/cast/manual name plus metadata), revision-checked.

    Address by ``src`` path XOR ``record_id`` (from clips.list).
    ``expected_revision`` is the integer token from clips.list - a mismatch
    refuses with the current values echoed (no last-writer-wins). Omitted
    fields are left unchanged; ``cast`` is a list of performer names/codes
    resolved through the shared rulebook. ``source``/``scene``/``resolution``/
    ``media_format``/``duration`` and the TMDB/content provenance fields
    (``tmdb_movie_id``/``media_type``/``content_type``) fill the matching Clip
    Record metadata. Requires confirm=true. ``instance_id`` targets another
    live instance's data dir (default: this process's startup data dir).
    """
    fields: Dict[str, Any] = {}
    if title is not None:
        fields["title"] = title
    if year is not None:
        fields["year"] = year
    if cast is not None:
        fields["cast"] = cast
    if manual_name is not None:
        fields["manual_name"] = manual_name
    if source is not None:
        fields["source"] = source
    if scene is not None:
        fields["scene"] = scene
    if resolution is not None:
        fields["resolution"] = resolution
    if media_format is not None:
        fields["media_format"] = media_format
    if duration is not None:
        fields["duration"] = duration
    if tmdb_movie_id is not None:
        fields["tmdb_movie_id"] = tmdb_movie_id
    if media_type is not None:
        fields["media_type"] = media_type
    if content_type is not None:
        fields["content_type"] = content_type
    return _call(
        cp,
        op_clip_edit,
        src=src,
        record_id=record_id,
        expected_revision=expected_revision,
        fields=fields,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_clip_enrich(
    cp: ControlPlane,
    targets: Optional[List[Dict[str, Any]]] = None,
    src: Optional[str] = None,
    record_id: Optional[int] = None,
    clip_id: Optional[str] = None,
    tmdb_id: Optional[int] = None,
    query: Optional[str] = None,
    year: Optional[str] = None,
    media_type: Optional[str] = None,
    overrides: Optional[Dict[str, Any]] = None,
    apply: bool = False,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Record-only metadata enrichment for one clip or a batch.

    Read-only by default: returns proposals with current/proposed values,
    transient provenance, TMDB candidates, and warnings. Nothing is written
    unless ``apply=true`` and ``confirm=true``; applying is revision-checked
    per clip, so a stale or ambiguous proposal writes nothing. Address one
    target (``src`` XOR ``record_id`` XOR ``clip_id``) or pass a ``targets``
    list; each target may carry query/tmdb_id/year/media_type and an
    ``overrides`` object. It never renames or moves a media file, and there is
    deliberately no refresh operation. ``instance_id`` targets another live
    instance's data dir (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_clip_enrich,
        targets=targets,
        src=src,
        record_id=record_id,
        clip_id=clip_id,
        tmdb_id=tmdb_id,
        query=query,
        year=year,
        media_type=media_type,
        overrides=overrides,
        apply=apply,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_clip_publish(
    cp: ControlPlane,
    clip_id: Optional[str] = None,
    path: Optional[str] = None,
    all_clips: bool = False,
    library_path: Optional[str] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Publish one Clip Record, or every Clip Record, to the V.FaP catalogue.

    Address one record by ``clip_id`` XOR ``path`` (from clips.list), or set
    ``all_clips=true`` to publish every record. ``library_path`` is V.FaP's
    ``catalogue.sqlite``; omitted, the publish is a no-op. A legacy library
    scene (same path, no Clip ID) adopts the ID; a path carrying a different
    ID is skipped and reported. Failures are returned, never raised, so a
    publish can never fail a rename. ``all_clips`` returns a summary plus a
    per-record ``results`` list. Requires confirm=true. ``instance_id`` targets
    another live instance's data dir (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_clip_publish,
        clip_id=clip_id,
        path=path,
        all_clips=all_clips,
        library_path=library_path,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_clip_backfill(
    cp: ControlPlane,
    apply: bool = False,
    rename: bool = False,
    publish: bool = False,
    library_path: Optional[str] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Backfill missing Clip IDs; dry-run by default, apply requires confirm=true.

    The dry-run reports ``to_mint``, ``to_rename`` (with preview filenames), and
    ``to_publish`` without changing anything. With ``apply=true`` and
    ``confirm=true`` it mints IDs only where missing (never re-mints), optionally
    renames files so the filename carries the ID, and optionally publishes each
    record to ``library_path``. Rename and publish are idempotent; publishing is
    best-effort per record. ``instance_id`` targets another live instance's data
    dir (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_clip_backfill,
        apply=apply,
        rename=rename,
        publish=publish,
        library_path=library_path,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_codebook_edit(
    cp: ControlPlane,
    entry_id: Optional[int] = None,
    name: Optional[str] = None,
    expected_revision: Optional[int] = None,
    new_name: Optional[str] = None,
    code: Optional[str] = None,
    aliases: Optional[List[str]] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Edit an existing codebook entry (name/aliases/code), revision-checked.

    Address by ``entry_id`` XOR ``name`` (from codebook_lookup).
    ``expected_revision`` is the integer token from codebook_lookup — a
    mismatch refuses with the current values echoed. Emptying ``new_name`` /
    ``code`` is rejected (that is a delete, and deletes are blocked in v1).
    Requires confirm=true. ``instance_id`` targets another live instance's
    data dir (default: this process's startup data dir).
    """
    fields: Dict[str, Any] = {}
    if new_name is not None:
        fields["name"] = new_name
    if code is not None:
        fields["code"] = code
    if aliases is not None:
        fields["aliases"] = aliases
    return _call(
        cp,
        op_codebook_edit,
        entry_id=entry_id,
        name=name,
        expected_revision=expected_revision,
        fields=fields,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_template_edit(
    cp: ControlPlane,
    name: str,
    expected_revision: Optional[str] = None,
    pattern: Optional[str] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Edit a custom template preset's pattern, SHA-256 revision-checked.

    ``expected_revision`` is the per-preset SHA-256 from templates.detail — a
    mismatch refuses with the current definition echoed. Factory presets are
    immutable; an empty pattern is rejected (delete-shaped). Requires
    confirm=true. ``instance_id`` targets another live instance's data dir
    (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_template_edit,
        name=name,
        expected_revision=expected_revision,
        pattern=pattern,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_template_add(
    cp: ControlPlane,
    name: str,
    pattern: Optional[str] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Add a custom template preset. Refuses when the name already exists (no
    silent overwrite). Requires confirm=true. ``instance_id`` targets another
    live instance's data dir (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_template_add,
        name=name,
        pattern=pattern,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_template_delete(
    cp: ControlPlane,
    name: str,
    expected_revision: Optional[str] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Delete a custom template preset, SHA-256 revision-checked.

    ``expected_revision`` is the per-preset SHA-256 from templates.detail — a
    mismatch refuses with the current definition echoed. Factory presets are
    immutable. Requires confirm=true. ``instance_id`` targets another live instance's data dir
    (default: this process's startup data dir).
    """
    return _call(
        cp,
        op_template_delete,
        name=name,
        expected_revision=expected_revision,
        confirmed=confirm,
        instance_id=instance_id,
    )


def tool_codebook_add(
    cp: ControlPlane,
    name: str,
    code: str,
    aliases: Optional[List[str]] = None,
    tmdb_id: Optional[int] = None,
    confirm: bool = False,
    instance_id: Optional[str] = None,
) -> str:
    """Add an Actress Codebook entry. Requires confirm=true.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    return _call(
        cp,
        op_codebook_add,
        name=name,
        code=code,
        aliases=aliases or [],
        tmdb_id=tmdb_id,
        confirmed=confirm,
        instance_id=instance_id,
    )


#: Optional instance_id tail shared by every tool description that supports
#: per-call instance targeting (all except instances.list).
_TARGETING_TAIL = " Optional instance_id targets a live GUI instance's data dir (default: startup dir)."

_TOOL_SPECS = [
    (
        "plan",
        tool_plan,
        "Dry-run: build a Rename Plan as JSON. Saves the plan; never changes media files." + _TARGETING_TAIL,
    ),
    ("probe", tool_probe, "Inspect media files: resolution, duration, HDR class." + _TARGETING_TAIL),
    ("resolve_actress", tool_resolve_actress, "Resolve performer names to Actress Codes." + _TARGETING_TAIL),
    ("enrich_movie", tool_enrich_movie, "TMDB movie lookup, cache-first then network." + _TARGETING_TAIL),
    ("history", tool_history, "List recorded rename batches, most recent first." + _TARGETING_TAIL),
    ("instances.list", tool_instances_list, "List live GUI instances (pid, data dir, liveness)."),
    (
        "gui.snapshot",
        tool_gui_snapshot,
        "Read-only live GUI state: selection, open dialogs, staged edits, probe queue. "
        "Observation only, never drives the UI." + _TARGETING_TAIL,
    ),
    (
        "gui.screenshot",
        tool_gui_screenshot,
        "PNG capture of the live GUI's own main window (base64 payload) for visual QA. "
        "Application window only — never the desktop. Observation only." + _TARGETING_TAIL,
    ),
    (
        "working_set.list",
        tool_working_set_list,
        "Read the live table working set from an active GUI window." + _TARGETING_TAIL,
    ),
    (
        "working_set.update",
        tool_working_set_update,
        "Apply in-memory metadata updates to the active GUI window with session undo (Ctrl+Z). Requires confirm=true."
        + _TARGETING_TAIL,
    ),
    ("templates", tool_templates, "List naming template presets." + _TARGETING_TAIL),
    (
        "tmdb.cache",
        tool_tmdb_cache,
        "Cached TMDB actress/movie entries — what the resolver would hit. Read-only, no revisions "
        "(cache-only, not agent-editable)." + _TARGETING_TAIL,
    ),
    (
        "templates.detail",
        tool_templates_detail,
        "Full naming-preset definitions with per-preset and whole-set SHA-256 revisions." + _TARGETING_TAIL,
    ),
    (
        "settings.read",
        tool_settings_read,
        "Current settings, read-only (no settings.edit will ever exist), with a SHA-256 revision." + _TARGETING_TAIL,
    ),
    (
        "plans.saved",
        tool_plans_saved,
        "Saved plan files in the data dir, each with a SHA-256 revision. Contents never parsed." + _TARGETING_TAIL,
    ),
    ("codebook_lookup", tool_codebook_lookup, "Look up Actress Codebook entries by name prefix." + _TARGETING_TAIL),
    ("codebook_add", tool_codebook_add, "Add an Actress Codebook entry. Requires confirm=true." + _TARGETING_TAIL),
    (
        "clips.list",
        tool_clips_list,
        "Clip Records with Clip IDs, stats, and integer revisions — the token-acquisition path for clip.edit. "
        "Read-only, filterable, pageable." + _TARGETING_TAIL,
    ),
    (
        "clip.get",
        tool_clip_get,
        "Get one Clip Record by immutable Clip ID XOR current path. Read-only, no filename parsing for an ID."
        + _TARGETING_TAIL,
    ),
    (
        "clip.edit",
        tool_clip_edit,
        "Edit a clip record (title/year/cast/manual_name/source/scene/resolution/media_format/duration/"
        "tmdb_movie_id/media_type/content_type), revision-checked. Requires confirm=true." + _TARGETING_TAIL,
    ),
    (
        "clip.enrich",
        tool_clip_enrich,
        "Record-only metadata enrichment from TMDB + probe: read-only proposals by default; "
        "apply=true requires confirm=true and is revision-checked per clip. "
        "No refresh tool, no media renames." + _TARGETING_TAIL,
    ),
    (
        "clip.publish",
        tool_clip_publish,
        "Publish one or all Clip Records to the V.FaP library catalogue (idempotent, best-effort). "
        "Requires confirm=true." + _TARGETING_TAIL,
    ),
    (
        "clip.backfill",
        tool_clip_backfill,
        "Backfill missing Clip IDs; dry-run by default, apply requires confirm=true. "
        "Optionally renames files and publishes to the library." + _TARGETING_TAIL,
    ),
    (
        "codebook.edit",
        tool_codebook_edit,
        "Edit a codebook entry (name/aliases/code), revision-checked. Requires confirm=true." + _TARGETING_TAIL,
    ),
    (
        "template.edit",
        tool_template_edit,
        "Edit a custom template preset's pattern, SHA-256 revision-checked. Requires confirm=true." + _TARGETING_TAIL,
    ),
    (
        "template.add",
        tool_template_add,
        "Add a custom template preset (refuses duplicates). Requires confirm=true." + _TARGETING_TAIL,
    ),
    (
        "template.delete",
        tool_template_delete,
        "Delete a custom template preset, SHA-256 revision-checked. Factory presets are immutable. Requires confirm=true."
        + _TARGETING_TAIL,
    ),
    (
        "undo",
        tool_undo,
        "Roll back a rename batch or a captured data edit by stable id. Requires confirm=true. "
        "Optional kind='batch'|'data_edit' disambiguates the two id spaces." + _TARGETING_TAIL,
    ),
    (
        "redo",
        tool_redo,
        "Re-apply one undone captured clip edit by stable data-edit id. Requires confirm=true. "
        "Only clip.edit rows have a redo path; out-of-order redo refuses as revision_mismatch." + _TARGETING_TAIL,
    ),
]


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

    cp = build_control_plane(data_dir=args.data_dir, read_only=args.read_only, actor=ACTOR_MCP)
    server = create_server(cp)
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

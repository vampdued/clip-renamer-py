"""registry — the Phase 2 op registry (contracts draft §A).

One authored entry per control-plane op (32 ops, draft §0.1 mapping
table). The mapping is table-driven, not a string transform: today's
inconsistencies are preserved verbatim (``instances.list`` vs
``list-instances``, ``codebook_lookup``/``codebook_add`` underscores vs
``codebook.edit`` dots, ``templates`` vs ``templates.detail`` vs singular
``template.*``, ``working_set.list`` vs ``working-set-list``, the
``clips-list`` / ``clip list`` alias pair, the shared ``undo`` verb/tool
covering two ops via ``kind``).

What the registry generates (Phase 2 only — no dispatcher, no allowlist,
no hook code lives here or anywhere in this change):

* CLI subcommands (argparse) via :func:`build_cli_parsers`, from each
  entry's ``cli_args``. ``run_command`` dispatch in ``cli/__main__.py``
  is unchanged: generation covers the shell surface (parsers, help
  text), not the dispatch branches.
* MCP tool specs and the module-level ``tool_*`` functions via
  :func:`build_mcp_tools`, from each entry's ``mcp_params``. The
  generated functions keep the hand-written signatures (names, order,
  annotations, defaults) so the MCP SDK builds identical input schemas,
  and keep the ``tool_*`` names the tests import. ``execute`` stays
  hand-written (async progress wrapper) and is *not* generated; its
  entry exists so the op set stays auditable.

Per-surface visibility masks (§A.5):

* ``codebook_delete``: present in the registry, generates nothing on
  either headless surface (GUI-only today). Minting a headless delete
  is a new surface needing its own approval — deliberately not done.
* ``undo_data_edit``: ``alias_of="undo"``; reachable on both surfaces
  through ``undo`` + ``kind="data_edit"``, never as its own verb/tool.

``confirmed`` is injected, never schema (§A.4): entries carry
``confirm_required`` as metadata, the CLI exposes it as the global
``--yes`` flag, MCP as ``confirm``; generated parameter schemas contain
only data parameters plus the per-call ``instance_id`` targeting knob
and the ``confirm`` attestation knob.

Fault isolation (§A.9): a bad entry (unresolvable op, duplicate name,
bad arg spec) disables *that entry on that surface* with a logged
warning; construction of the rest of the surface continues. The
registry self-test (:func:`validate_registry`) is separate: it is the
fail-closed gate the surfaces run before serving (MCP refuses to
serve, CLI prints a stderr diagnostic) — see :func:`require_valid_registry`.

The CLI's ``targeted_plane`` skip (§A.8) survives as a named rule:
entries with ``targeted_plane_skip=True`` are ``gui_snapshot`` and
``gui_screenshot``. ``mcp-setup`` is not an op and not an entry; it is
a CLI helper whose parser is injected by ``cli/__main__.py`` at the
sentinel position in :data:`CLI_ORDER` (between ``working_set_update``
and ``templates``, as today) via the ``mcp_setup_builder`` callback.
"""

from __future__ import annotations

import argparse
import copy
import inspect
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import control_plane
from control_plane import (
    op_clip_backfill,
    op_clip_edit,
    op_clip_enrich,
    op_clip_get,
    op_clip_publish,
    op_clips_list,
    op_codebook_add,
    op_codebook_delete,
    op_codebook_edit,
    op_codebook_lookup,
    op_enrich_movie,
    op_execute,
    op_gui_screenshot,
    op_gui_snapshot,
    op_history,
    op_instances_list,
    op_plan,
    op_plans_saved,
    op_probe,
    op_redo_data_edit,
    op_redo_data_edit_group,
    op_resolve_actress,
    op_settings_read,
    op_template_add,
    op_template_delete,
    op_template_edit,
    op_templates,
    op_templates_detail,
    op_tmdb_cache,
    op_undo,
    op_undo_data_edit,
    op_undo_data_edit_group,
    op_working_set_list,
    op_working_set_update,
)

logger = logging.getLogger(__name__)

#: Shared by every MCP tool description that supports per-call instance
#: targeting (all except ``instances.list``). Single source; ``clip_mcp``
#: re-exports it so the server and the registry cannot drift.
TARGETING_TAIL = " Optional instance_id targets a live GUI instance's data dir (default: startup dir)."

#: Sentinel for a required MCP parameter (no default in the signature).
REQUIRED = object()


class RegistryError(Exception):
    """Raised by :func:`require_valid_registry` when the self-test fails."""


@dataclass
class CliArg:
    """One ``add_argument`` call, transcribed verbatim from ``cli/__main__.py``.

    ``mutex`` names a mutually-exclusive group within the parser (the
    group's ``required`` flag lives on the entry's ``cli_mutex`` map);
    ``None`` means a plain argument.
    """

    args: Tuple[str, ...]
    kwargs: Dict[str, Any] = field(default_factory=dict)
    mutex: Optional[str] = None


def A(*args: str, mutex: Optional[str] = None, **kwargs: Any) -> CliArg:
    """Shorthand for :class:`CliArg` (keeps the entry table readable)."""
    return CliArg(args=args, kwargs=kwargs, mutex=mutex)


@dataclass
class CliSpelling:
    """One CLI spelling of an op: a path of parser names plus its help.

    A single-token path is a root verb (``("plan",)``); a two-token path
    is a nested verb under a group parser (``("clip", "list")``). An
    entry may carry several spellings (``clips_list``: root
    ``clips-list`` + nested ``clip list``); they share ``cli_args`` but
    each keeps its own help string, as today.
    """

    path: Tuple[str, ...]
    help: str


@dataclass
class McpParam:
    """One MCP tool parameter: name, annotation text, default.

    ``default`` is ``REQUIRED`` for a parameter with no default. The
    annotation is text so generated functions carry exactly the
    hand-written signature (the module uses ``from __future__ import
    annotations``, so the originals are strings too).
    """

    name: str
    annotation: str
    default: Any = REQUIRED


def P(name: str, annotation: str, default: Any = REQUIRED) -> McpParam:
    """Shorthand for :class:`McpParam`."""
    return McpParam(name=name, annotation=annotation, default=default)


# The per-call instance-targeting knob, identical on every tool that has it.
INSTANCE_ID = P("instance_id", "Optional[str]", None)
# The confirm attestation knob (call parameter, never a data field — §A.4).
CONFIRM = P("confirm", "bool", False)


@dataclass
class Entry:
    """One authored registry entry (draft §A.1)."""

    id: str
    op_name: str  # e.g. "op_clip_edit"
    op: Optional[Callable[..., Any]]
    cli_spellings: Tuple[CliSpelling, ...] = ()
    cli_args: Tuple[CliArg, ...] = ()
    cli_mutex: Dict[str, bool] = field(default_factory=dict)
    cli_visible: bool = True
    cli_generated: bool = True
    mcp_name: Optional[str] = None
    # Module-level tool function name; defaults to "tool_" + id, except
    # redo_data_edit whose tool is the plain "tool_redo".
    mcp_fn_name: Optional[str] = None
    mcp_description_base: str = ""
    mcp_targeting_tail: bool = True
    mcp_params: Tuple[McpParam, ...] = ()
    mcp_doc: str = ""
    mcp_kind: str = "direct"  # "direct" | "fields" | "special"
    # For "fields" entries: tool-param -> op fields-dict key (identity
    # unless listed); address params pass through unchanged.
    mcp_field_map: Dict[str, str] = field(default_factory=dict)
    mcp_visible: bool = True
    mcp_generated: bool = True
    confirm_required: bool = False
    read_only: bool = True
    stability: str = "stable"
    targeted_plane_skip: bool = False
    alias_of: Optional[str] = None

    @property
    def mcp_description(self) -> str:
        """Full spec description: base text plus the targeting tail."""
        if self.mcp_name is None:
            return ""
        return self.mcp_description_base + (TARGETING_TAIL if self.mcp_targeting_tail else "")


# Group parsers: (help, subparsers metavar, subcommand dest).
GROUP_DEFS: Dict[str, Tuple[str, str, str]] = {
    "codebook": ("Actress Codebook lookup and management.", "<lookup|add|edit>", "codebook_command"),
    "clip": (
        "Clip Record queries, revision-checked edits, and library publishing.",
        "<list|get|edit|enrich|publish|backfill>",
        "clip_command",
    ),
    "template": ("Custom template preset add/edit/delete (revision-checked).", "<add|edit|delete>", "template_command"),
}

# CLI emission order, including the non-op "mcp-setup" sentinel whose
# parser cli/__main__.py injects via the mcp_setup_builder callback.
# This order is the root --help listing order, byte-identical to today.
CLI_ORDER: Tuple[str, ...] = (
    "plan",
    "execute",
    "undo",
    "redo_data_edit",
    "probe",
    "resolve_actress",
    "enrich_movie",
    "history",
    "instances_list",
    "gui_snapshot",
    "gui_screenshot",
    "working_set_list",
    "working_set_update",
    "mcp-setup",
    "templates",
    "tmdb_cache",
    "templates_detail",
    "settings_read",
    "plans_saved",
    "codebook_lookup",
    "codebook_add",
    "codebook_edit",
    "clips_list",
    "clip_get",
    "clip_edit",
    "clip_enrich",
    "clip_publish",
    "clip_backfill",
    "template_add",
    "template_edit",
    "template_delete",
)

# MCP spec order: today's _TOOL_SPECS order (execute is appended last,
# hand-written, by clip_mcp/server.py — it is not in this list).
MCP_ORDER: Tuple[str, ...] = (
    "plan",
    "probe",
    "resolve_actress",
    "enrich_movie",
    "history",
    "instances_list",
    "gui_snapshot",
    "gui_screenshot",
    "working_set_list",
    "working_set_update",
    "templates",
    "tmdb_cache",
    "templates_detail",
    "settings_read",
    "plans_saved",
    "codebook_lookup",
    "codebook_add",
    "clips_list",
    "clip_get",
    "clip_edit",
    "clip_enrich",
    "clip_publish",
    "clip_backfill",
    "codebook_edit",
    "template_edit",
    "template_add",
    "template_delete",
    "undo",
    "redo_data_edit",
)

# Shared CLI argument specs (the clip-enrich addressing/proposal knobs
# are shared by both of its spellings, as _add_clip_enrich_args was).
ENRICH_CLI_ARGS: Tuple[CliArg, ...] = (
    A("--src", default=None, help="Clip path (the record's identity).", mutex="identity"),
    A("--record-id", type=int, default=None, help="Stable record id from 'clips-list'.", mutex="identity"),
    A("--clip-id", default=None, help="Immutable Clip ID (cr_ plus ten Crockford Base32 chars).", mutex="identity"),
    A(
        "--targets-file",
        default=None,
        help="JSON file with one target object or a list of them. Each object may carry "
        "src/record_id/clip_id, query/tmdb_id/year/media_type, and overrides.",
        mutex="identity",
    ),
    A("--query", default=None, help="Movie/TV title to search for (overrides the record title)."),
    A("--tmdb-id", type=int, default=None, help="Explicit TMDB movie/tv id (cache/credits path)."),
    A("--year", default=None, help="Release year hint."),
    A("--media-type", choices=("movie", "tv"), default=None, help="Restrict the TMDB search."),
    A(
        "--override",
        dest="overrides",
        action="append",
        default=[],
        metavar="FIELD=value",
        help="Explicit override: title=..., year=..., cast=a,b, source=..., scene=..., "
        "resolution=..., media_format=..., duration=..., content_type=..., tmdb_movie_id=.... Repeatable.",
    ),
    A(
        "--apply",
        action="store_true",
        help="Write the accepted proposals (requires --yes). Omitted: read-only proposals.",
    ),
)

CLIP_FIELDS: Tuple[str, ...] = (
    "title",
    "year",
    "cast",
    "manual_name",
    "source",
    "scene",
    "resolution",
    "media_format",
    "duration",
    "tmdb_movie_id",
    "media_type",
    "content_type",
)

# ---------------------------------------------------------------------------
# Entries, in the draft §0.1 mapping-table order.
# cli_args / help strings / MCP descriptions / docstrings are transcribed
# verbatim from cli/__main__.py and clip_mcp/server.py (pre-switch tree);
# the diff gate (tests/test_registry_diff_gate.py) pins them.
# ---------------------------------------------------------------------------

ENTRIES: Tuple[Entry, ...] = (
    Entry(
        id="instances_list",
        op_name="op_instances_list",
        op=op_instances_list,
        cli_spellings=(CliSpelling(("list-instances",), "List live GUI instances from the shared registry."),),
        mcp_name="instances.list",
        mcp_description_base="List live GUI instances (pid, data dir, liveness).",
        mcp_targeting_tail=False,
        mcp_doc="List live GUI instances (instance_id, pid, data dir, liveness).",
        read_only=True,
    ),
    Entry(
        id="gui_snapshot",
        op_name="op_gui_snapshot",
        op=op_gui_snapshot,
        cli_spellings=(
            CliSpelling(
                ("gui-snapshot",), "Read-only live GUI state: selection, open dialogs, staged edits, probe queue."
            ),
        ),
        mcp_name="gui.snapshot",
        mcp_description_base="Read-only live GUI state: selection, open dialogs, staged edits, probe queue. "
        "Observation only, never drives the UI.",
        mcp_params=(INSTANCE_ID,),
        mcp_doc=(
            "Read-only live in-memory GUI state: selection, open dialogs, staged edits, probe queue.\n\n"
            "    Observation only — never drives the UI and never writes anything. Unreachable\n"
            "    GUIs surface as a clean not_found error. ``instance_id`` targets another live\n"
            "    instance's GUI (default: the live GUI on this process's data dir).\n    "
        ),
        read_only=True,
        targeted_plane_skip=True,
    ),
    Entry(
        id="gui_screenshot",
        op_name="op_gui_screenshot",
        op=op_gui_screenshot,
        cli_spellings=(
            CliSpelling(("gui-screenshot",), "PNG capture of the live GUI's own main window (base64 JSON payload)."),
        ),
        mcp_name="gui.screenshot",
        mcp_description_base="PNG capture of the live GUI's own main window (base64 payload) for visual QA. "
        "Application window only — never the desktop. Observation only.",
        mcp_params=(INSTANCE_ID,),
        mcp_doc=(
            "PNG capture of the live GUI's own main window, base64 in the payload.\n\n"
            "    Visual QA only — observation, never interaction. The capture covers the\n"
            "    application window only, never the desktop or other windows. Decode\n"
            "    ``data`` (base64 PNG, ``width`` x ``height``) to view it. Unreachable\n"
            "    GUIs surface as a clean not_found error. ``instance_id`` targets another\n"
            "    live instance's GUI (default: the live GUI on this process's data dir).\n    "
        ),
        read_only=True,
        targeted_plane_skip=True,
    ),
    Entry(
        id="working_set_list",
        op_name="op_working_set_list",
        op=op_working_set_list,
        cli_spellings=(
            CliSpelling(("working-set-list",), "Read the live table working set from an active GUI window."),
        ),
        cli_args=(A("paths", nargs="*", default=None, help="Optional paths to filter."),),
        mcp_name="working_set.list",
        mcp_description_base="Read the live table working set from an active GUI window.",
        mcp_params=(P("paths", "Optional[List[str]]", None), INSTANCE_ID),
        mcp_doc=(
            "Read the live table working set from an active GUI window.\n\n"
            "    Returns loaded clips, current metadata, proposed filenames, dirty state,\n"
            "    and project path. ``instance_id`` targets a specific instance.\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="working_set_update",
        op_name="op_working_set_update",
        op=op_working_set_update,
        cli_spellings=(
            CliSpelling(
                ("working-set-update",), "Apply in-memory metadata updates to the active GUI window with session undo."
            ),
        ),
        cli_args=(
            A("--json", required=True, help="JSON list of update dicts or file path."),
            A("--no-preserve-focused", action="store_true", help="Force update even if clip is focused in GUI."),
        ),
        mcp_name="working_set.update",
        mcp_description_base="Apply in-memory metadata updates to the active GUI window with session undo (Ctrl+Z). "
        "Requires confirm=true.",
        mcp_params=(
            P("updates", "List[Dict[str, Any]]"),
            P("preserve_focused", "bool", True),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Apply in-memory metadata updates to the active GUI window with session undo.\n\n"
            "    Updates table rows in-memory, regenerates live filename previews, marks the\n"
            "    project dirty, and pushes an atomic command onto the GUI session undo stack (Ctrl+Z).\n\n"
            "    Requires confirm=true: agent-driven working-set updates used to bypass\n"
            "    GUI-side confirms, so they are confirm-gated like any other destructive op.\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="templates",
        op_name="op_templates",
        op=op_templates,
        cli_spellings=(CliSpelling(("templates",), "List naming template presets."),),
        mcp_name="templates",
        mcp_description_base="List naming template presets.",
        mcp_params=(INSTANCE_ID,),
        mcp_doc=(
            "List naming template presets (factory + custom) and the active one.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="plan",
        op_name="op_plan",
        op=op_plan,
        cli_spellings=(
            CliSpelling(("plan",), "Dry-run: build a Rename Plan as JSON (never changes media files; saves the plan)."),
        ),
        cli_args=(
            A("files", nargs="+", help="Video files and/or directories."),
            A("--template", default=None, help="Naming preset name (default: the active preset)."),
            A("--template-pattern", default=None, help="Ad-hoc template pattern (overrides --template)."),
            A(
                "--collision",
                default="skip",
                choices=control_plane.COLLISION_CHOICES,
                help="Collision strategy (default: skip).",
            ),
            A("--nfo", action="store_true", help="Plan Kodi .nfo generation on execute."),
            A("--probe", action="store_true", help="Fill media info via ffprobe before planning."),
            A("--heroines", default=None, help="Comma-separated performer names, applied to all files."),
            A("--scene", default=None, help="Scene tag, applied to all files."),
            A(
                "--source",
                default=None,
                help="Source tag applied to all files — an alias-normalised vocabulary (e.g. WEB-DL, JHS, BDREMUX); "
                "the GUI offers the same list in its picker. Free text is accepted.",
            ),
            A("--movie", default=None, help="Movie title override (e.g. from a TMDB pick)."),
            A("--year", default=None, help="Release year override."),
            A("--recursive", action="store_true", help="Recurse into directories."),
        ),
        mcp_name="plan",
        mcp_description_base="Dry-run: build a Rename Plan as JSON. Saves the plan; never changes media files.",
        mcp_params=(
            P("files", "List[str]"),
            P("template", "Optional[str]", None),
            P("template_pattern", "Optional[str]", None),
            P("collision", "str", "skip"),
            P("probe", "bool", False),
            P("heroines", "Optional[List[str]]", None),
            P("scene", "Optional[str]", None),
            P("source", "Optional[str]", None),
            P("movie", "Optional[str]", None),
            P("year", "Optional[str]", None),
            P("recursive", "bool", False),
            P("generate_nfo", "bool", False),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Dry-run: build a Rename Plan as JSON. Saves the plan; never changes media files.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="execute",
        op_name="op_execute",
        op=op_execute,
        cli_spellings=(CliSpelling(("execute",), "Execute a plan verbatim. Requires --yes."),),
        cli_args=(
            A("--plan-id", default=None, help="Plan id from a previous 'plan' call.", mutex="plan_source"),
            A("--plan-file", default=None, help="Path to a plan JSON file.", mutex="plan_source"),
            A("--progress", action="store_true", help="Emit per-file progress as JSON lines on stderr."),
            A(
                "--force",
                action="store_true",
                help="Allow overwriting a destination that carries a different Clip ID (never merges identities).",
            ),
        ),
        cli_mutex={"plan_source": True},
        # No generated MCP tool: the async progress wrapper in
        # clip_mcp/server.py stays hand-written (§A.8 special case).
        mcp_name="execute",
        mcp_generated=False,
        mcp_doc="",
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="undo",
        op_name="op_undo",
        op=op_undo,
        cli_spellings=(CliSpelling(("undo",), "Roll back a batch or data edit by id. Requires --yes."),),
        cli_args=(
            A("--batch-id", type=int, required=True, help="Stable id: a rename batch id or a data-edit id."),
            A(
                "--kind",
                choices=("batch", "data_edit"),
                default=None,
                help="Disambiguate the id: 'batch' for rename batches, 'data_edit' for data-edit ids "
                "(from the edit tools' data_edit_id). Omit to auto-route; an id present in both "
                "tables refuses as ambiguous until you pass --kind.",
            ),
        ),
        mcp_name="undo",
        mcp_description_base="Roll back a rename batch or a captured data edit by stable id. Requires confirm=true. "
        "Optional kind='batch'|'data_edit' disambiguates the two id spaces.",
        mcp_params=(
            P("batch_id", "int"),
            CONFIRM,
            INSTANCE_ID,
            P("kind", "Optional[str]", None),
        ),
        mcp_doc=(
            "Roll back a rename batch OR a captured data edit by stable id. Requires confirm=true.\n\n"
            "    ``kind`` disambiguates the two id spaces: ``\"batch\"`` addresses rename\n"
            "    batches, ``\"data_edit\"`` addresses data-edit ids (from the edit tools'\n"
            "    ``data_edit_id``). Omit it and the id routes automatically — unless it\n"
            "    exists in both tables, in which case the call refuses as ``ambiguous``\n"
            "    and you must pass ``kind``.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="undo_data_edit",
        op_name="op_undo_data_edit",
        op=op_undo_data_edit,
        # No dedicated shell on either surface: reachable via undo + kind.
        cli_visible=False,
        cli_generated=False,
        mcp_visible=False,
        mcp_generated=False,
        alias_of="undo",
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="redo_data_edit",
        op_name="op_redo_data_edit",
        op=op_redo_data_edit,
        cli_spellings=(CliSpelling(("redo",), "Re-apply one undone clip edit by data-edit id. Requires --yes."),),
        cli_args=(
            A(
                "--edit-id",
                type=int,
                required=True,
                help="Stable data-edit id (from the edit tools' data_edit_id) of an undone clip.edit. "
                "Only clip.edit rows have a redo path; out-of-order redo refuses rather than "
                "clobbering a newer change.",
            ),
        ),
        mcp_name="redo",
        mcp_fn_name="tool_redo",
        mcp_description_base="Re-apply one undone captured clip edit by stable data-edit id. Requires confirm=true. "
        "Only clip.edit rows have a redo path; out-of-order redo refuses as revision_mismatch.",
        mcp_params=(
            P("edit_id", "int"),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Re-apply one undone captured clip edit by stable data-edit id. Requires confirm=true.\n\n"
            "    The redo companion to ``undo`` for data edits: only ``clip.edit`` rows\n"
            "    have a redo path, and only while undone. If the record changed after\n"
            "    the undo, redo refuses as ``revision_mismatch`` rather than clobbering\n"
            "    the newer change; a row that was never undone refuses as ``not_undone``.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="undo_data_edit_group",
        op_name="op_undo_data_edit_group",
        op=op_undo_data_edit_group,
        # No dedicated shell on either surface: GUI-only (History dialog
        # group undo). Masked like codebook_delete so the dispatcher still
        # resolves the op and the entry inventory stays complete.
        cli_visible=False,
        cli_generated=False,
        mcp_visible=False,
        mcp_generated=False,
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="redo_data_edit_group",
        op_name="op_redo_data_edit_group",
        op=op_redo_data_edit_group,
        # No dedicated shell on either surface: the symmetric group
        # companion, with no GUI caller yet (dialog group redo is future
        # work). Registered, not generated, for the same reasons as above.
        cli_visible=False,
        cli_generated=False,
        mcp_visible=False,
        mcp_generated=False,
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="probe",
        op_name="op_probe",
        op=op_probe,
        cli_spellings=(CliSpelling(("probe",), "Inspect media files (resolution, duration, HDR class)."),),
        cli_args=(
            A("files", nargs="+", help="Video files and/or directories."),
            A("--recursive", action="store_true", help="Recurse into directories."),
        ),
        mcp_name="probe",
        mcp_description_base="Inspect media files: resolution, duration, HDR class.",
        mcp_params=(
            P("files", "List[str]"),
            P("recursive", "bool", False),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Inspect media files: resolution, duration, HDR class.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="resolve_actress",
        op_name="op_resolve_actress",
        op=op_resolve_actress,
        cli_spellings=(CliSpelling(("resolve-actress",), "Resolve performer names to Actress Codes."),),
        cli_args=(A("names", nargs="+", help="Performer names to resolve."),),
        mcp_name="resolve_actress",
        mcp_description_base="Resolve performer names to Actress Codes.",
        mcp_params=(
            P("names", "List[str]"),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Resolve performer names to Actress Codes.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="enrich_movie",
        op_name="op_enrich_movie",
        op=op_enrich_movie,
        cli_spellings=(CliSpelling(("enrich-movie",), "TMDB movie lookup (cache-first, then network)."),),
        cli_args=(
            A("--query", required=True, help="Movie title to search for."),
            A("--year", default=None, help="Release year hint."),
            A("--limit", type=int, default=5, help="Max network results (default: 5)."),
        ),
        mcp_name="enrich_movie",
        mcp_description_base="TMDB movie lookup, cache-first then network.",
        mcp_params=(
            P("query", "str"),
            P("year", "Optional[str]", None),
            P("limit", "int", 5),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "TMDB movie lookup, cache-first then network.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="history",
        op_name="op_history",
        op=op_history,
        cli_spellings=(CliSpelling(("history",), "List recorded rename batches (most recent first)."),),
        cli_args=(A("--limit", type=int, default=50, help="Max batches (default: 50)."),),
        mcp_name="history",
        mcp_description_base="List recorded rename batches, most recent first.",
        mcp_params=(
            P("limit", "int", 50),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "List recorded rename batches, most recent first.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="codebook_lookup",
        op_name="op_codebook_lookup",
        op=op_codebook_lookup,
        cli_spellings=(CliSpelling(("codebook", "lookup"), "Look up codebook entries by name prefix."),),
        cli_args=(
            A("--query", required=True, help="Name or prefix to look up."),
            A("--limit", type=int, default=20, help="Max entries (default: 20)."),
        ),
        mcp_name="codebook_lookup",
        mcp_description_base="Look up Actress Codebook entries by name prefix.",
        mcp_params=(
            P("query", "str"),
            P("limit", "int", 20),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Look up Actress Codebook entries by name prefix.\n\n"
            "    Each entry carries its integer ``revision`` — the staleness token for\n"
            "    Phase 6's revision-checked ``codebook.edit``.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="codebook_add",
        op_name="op_codebook_add",
        op=op_codebook_add,
        cli_spellings=(CliSpelling(("codebook", "add"), "Add a codebook entry. Requires --yes."),),
        cli_args=(
            A("--name", required=True, help="Canonical performer name."),
            A("--code", required=True, help="Actress code (e.g. HN42 or TMDB53975)."),
            A("--aliases", default=None, help="Comma-separated aliases."),
            A("--tmdb-id", type=int, default=None, help="TMDB person id."),
        ),
        mcp_name="codebook_add",
        mcp_description_base="Add an Actress Codebook entry. Requires confirm=true.",
        mcp_params=(
            P("name", "str"),
            P("code", "str"),
            P("aliases", "Optional[List[str]]", None),
            P("tmdb_id", "Optional[int]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Add an Actress Codebook entry. Requires confirm=true.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="codebook_edit",
        op_name="op_codebook_edit",
        op=op_codebook_edit,
        cli_spellings=(CliSpelling(("codebook", "edit"), "Edit a codebook entry, revision-checked. Requires --yes."),),
        cli_args=(
            A("--id", type=int, default=None, help="Entry id from 'codebook lookup'.", mutex="address"),
            A("--name", default=None, help="Canonical name (or alias) of the entry.", mutex="address"),
            A(
                "--set",
                dest="sets",
                action="append",
                default=[],
                metavar="FIELD=value",
                help="Field edit: name=..., code=..., aliases=a,b. Repeatable.",
            ),
            A("--expected-revision", type=int, required=True, help="Integer revision from 'codebook lookup'."),
        ),
        cli_mutex={"address": True},
        mcp_name="codebook.edit",
        mcp_description_base="Edit a codebook entry (name/aliases/code), revision-checked. Requires confirm=true.",
        mcp_kind="fields",
        mcp_field_map={"new_name": "name", "code": "code", "aliases": "aliases"},
        mcp_params=(
            P("entry_id", "Optional[int]", None),
            P("name", "Optional[str]", None),
            P("expected_revision", "Optional[int]", None),
            P("new_name", "Optional[str]", None),
            P("code", "Optional[str]", None),
            P("aliases", "Optional[List[str]]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Edit an existing codebook entry (name/aliases/code), revision-checked.\n\n"
            "    Address by ``entry_id`` XOR ``name`` (from codebook_lookup).\n"
            "    ``expected_revision`` is the integer token from codebook_lookup — a\n"
            "    mismatch refuses with the current values echoed. Emptying ``new_name`` /\n"
            "    ``code`` is rejected (that is a delete, and deletes are blocked in v1).\n"
            "    Requires confirm=true. ``instance_id`` targets another live instance's\n"
            "    data dir (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="codebook_delete",
        op_name="op_codebook_delete",
        op=op_codebook_delete,
        # GUI-only: masked on both headless surfaces (§A.5). The entry
        # exists so the op reference stays auditable; it generates nothing.
        cli_visible=False,
        cli_generated=False,
        mcp_visible=False,
        mcp_generated=False,
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="tmdb_cache",
        op_name="op_tmdb_cache",
        op=op_tmdb_cache,
        cli_spellings=(
            CliSpelling(("tmdb-cache",), "Cached TMDB actress/movie entries — what the resolver would hit."),
        ),
        cli_args=(
            A("--query", default=None, help="Filter people by name/alias prefix, movies by title substring."),
            A("--limit", type=int, default=100, help="Max entries per section (default: 100)."),
        ),
        mcp_name="tmdb.cache",
        mcp_description_base="Cached TMDB actress/movie entries — what the resolver would hit. Read-only, no revisions "
        "(cache-only, not agent-editable).",
        mcp_params=(
            P("query", "Optional[str]", None),
            P("limit", "int", 100),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Cached TMDB actress/movie entries — what the resolver would hit. Read-only.\n\n"
            "    The TMDB cache is not agent-editable, so entries carry no revision token.\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="templates_detail",
        op_name="op_templates_detail",
        op=op_templates_detail,
        cli_spellings=(
            CliSpelling(
                ("templates-detail",),
                "Full naming-preset definitions with per-preset and whole-set revisions.",
            ),
        ),
        mcp_name="templates.detail",
        mcp_description_base="Full naming-preset definitions with per-preset and whole-set SHA-256 revisions.",
        mcp_params=(INSTANCE_ID,),
        mcp_doc=(
            "Full naming-preset definitions: name, pattern, factory/custom, revision. Read-only.\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="settings_read",
        op_name="op_settings_read",
        op=op_settings_read,
        cli_spellings=(CliSpelling(("settings-read",), "Current settings, read-only, with a SHA-256 revision."),),
        mcp_name="settings.read",
        mcp_description_base="Current settings, read-only (no settings.edit will ever exist), with a SHA-256 revision.",
        mcp_params=(INSTANCE_ID,),
        mcp_doc=(
            "Current settings — READ ONLY (no settings.edit will ever exist).\n\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="plans_saved",
        op_name="op_plans_saved",
        op=op_plans_saved,
        cli_spellings=(
            CliSpelling(("plans-saved",), "Saved plan files in the data dir, each with a SHA-256 revision."),
        ),
        mcp_name="plans.saved",
        mcp_description_base="Saved plan files in the data dir, each with a SHA-256 revision. Contents never parsed.",
        mcp_params=(INSTANCE_ID,),
        mcp_doc=(
            "Saved plan files in the data dir's plan store, each with a SHA-256 revision. Read-only.\n\n"
            "    Contents are never parsed or validated here — that is plan-load's job.\n"
            "    ``instance_id`` targets another live instance's data dir (default: this\n"
            "    process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="clips_list",
        op_name="op_clips_list",
        op=op_clips_list,
        cli_spellings=(
            CliSpelling(("clips-list",), "List Clip Records with Clip IDs and revisions (alias of 'clip list')."),
            CliSpelling(
                ("clip", "list"),
                "List Clip Records with Clip IDs, paths, titles, years, stats, and revisions. Read-only.",
            ),
        ),
        cli_args=(
            A("--path-filter", default=None, help="Substring filter on the clip path."),
            A("--limit", type=int, default=100, help="Max records (default: 100)."),
            A("--offset", type=int, default=0, help="Records to skip (default: 0)."),
        ),
        mcp_name="clips.list",
        mcp_description_base="Clip Records with Clip IDs, stats, and integer revisions — the token-acquisition path for clip.edit. "
        "Read-only, filterable, pageable.",
        mcp_params=(
            P("path_filter", "Optional[str]", None),
            P("limit", "int", 100),
            P("offset", "int", 0),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Clip Records with Clip IDs, stats, and integer revisions — the token-acquisition path for clip.edit.\n\n"
            "    Filterable by path substring, pageable (limit/offset). Read-only: never\n"
            "    requires confirmation. ``instance_id`` targets another live instance's\n"
            "    data dir (default: this process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="clip_get",
        op_name="op_clip_get",
        op=op_clip_get,
        cli_spellings=(
            CliSpelling(("clip", "get"), "Get one Clip Record by immutable Clip ID or current path. Read-only."),
        ),
        cli_args=(
            A(
                "--clip-id",
                default=None,
                help="Immutable Clip ID (cr_ plus ten Crockford Base32 chars).",
                mutex="address",
            ),
            A("--path", default=None, help="Current clip path.", mutex="address"),
        ),
        cli_mutex={"address": True},
        mcp_name="clip.get",
        mcp_description_base="Get one Clip Record by immutable Clip ID XOR current path. Read-only, no filename parsing for an ID.",
        mcp_params=(
            P("clip_id", "Optional[str]", None),
            P("path", "Optional[str]", None),
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Get one Clip Record by Clip ID XOR path. Read-only, no filename parsing for an ID.\n\n"
            "    ``clip_id`` is the immutable ``cr_`` id from clips.list; ``path`` is the\n"
            "    record's current path. Exactly one must be supplied. ``instance_id`` targets\n"
            "    another live instance's data dir (default: this process's startup data dir).\n    "
        ),
        read_only=True,
    ),
    Entry(
        id="clip_edit",
        op_name="op_clip_edit",
        op=op_clip_edit,
        cli_spellings=(CliSpelling(("clip", "edit"), "Edit a clip record, revision-checked. Requires --yes."),),
        cli_args=(
            A("--src", default=None, help="Clip path (the record's identity).", mutex="address"),
            A("--record-id", type=int, default=None, help="Stable record id from 'clips-list'.", mutex="address"),
            A(
                "--set",
                dest="sets",
                action="append",
                default=[],
                metavar="FIELD=value",
                help="Field edit: title=..., year=..., cast=a,b, manual_name=..., "
                "source=..., scene=..., resolution=..., media_format=..., duration=... Repeatable.",
            ),
            A("--expected-revision", type=int, required=True, help="Integer revision from 'clips-list'."),
        ),
        cli_mutex={"address": True},
        mcp_name="clip.edit",
        mcp_description_base="Edit a clip record (title/year/cast/manual_name/source/scene/resolution/media_format/duration/"
        "tmdb_movie_id/media_type/content_type), revision-checked. Requires confirm=true.",
        mcp_kind="fields",
        mcp_field_map={name: name for name in CLIP_FIELDS},
        mcp_params=(
            P("src", "Optional[str]", None),
            P("record_id", "Optional[int]", None),
            P("expected_revision", "Optional[int]", None),
            P("title", "Optional[str]", None),
            P("year", "Optional[str]", None),
            P("cast", "Optional[List[str]]", None),
            P("manual_name", "Optional[str]", None),
            P("source", "Optional[str]", None),
            P("scene", "Optional[str]", None),
            P("resolution", "Optional[str]", None),
            P("media_format", "Optional[str]", None),
            P("duration", "Optional[str]", None),
            P("tmdb_movie_id", "Optional[int]", None),
            P("media_type", "Optional[str]", None),
            P("content_type", "Optional[str]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Edit a clip record's fields (title/year/cast/manual name plus metadata), revision-checked.\n\n"
            "    Address by ``src`` path XOR ``record_id`` (from clips.list).\n"
            "    ``expected_revision`` is the integer token from clips.list - a mismatch\n"
            "    refuses with the current values echoed (no last-writer-wins). Omitted\n"
            "    fields are left unchanged; ``cast`` is a list of performer names/codes\n"
            "    resolved through the shared rulebook. ``source``/``scene``/``resolution``/\n"
            "    ``media_format``/``duration`` and the TMDB/content provenance fields\n"
            "    (``tmdb_movie_id``/``media_type``/``content_type``) fill the matching Clip\n"
            "    Record metadata. Requires confirm=true. ``instance_id`` targets another\n"
            "    live instance's data dir (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="clip_enrich",
        op_name="op_clip_enrich",
        op=op_clip_enrich,
        cli_spellings=(
            CliSpelling(
                ("clip", "enrich"),
                "Record-only metadata enrichment from TMDB + probe. Proposes by default; "
                "--apply writes with --yes and exact revision checks.",
            ),
            CliSpelling(
                ("clip-enrich",),
                "Alias of 'clip enrich': record-only metadata proposals, optionally applied with --yes.",
            ),
        ),
        cli_args=ENRICH_CLI_ARGS,
        cli_mutex={"identity": False},
        mcp_name="clip.enrich",
        mcp_description_base="Record-only metadata enrichment from TMDB + probe: read-only proposals by default; "
        "apply=true requires confirm=true and is revision-checked per clip. "
        "No refresh tool, no media renames.",
        mcp_params=(
            P("targets", "Optional[List[Dict[str, Any]]]", None),
            P("src", "Optional[str]", None),
            P("record_id", "Optional[int]", None),
            P("clip_id", "Optional[str]", None),
            P("tmdb_id", "Optional[int]", None),
            P("query", "Optional[str]", None),
            P("year", "Optional[str]", None),
            P("media_type", "Optional[str]", None),
            P("overrides", "Optional[Dict[str, Any]]", None),
            P("apply", "bool", False),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Record-only metadata enrichment for one clip or a batch.\n\n"
            "    Read-only by default: returns proposals with current/proposed values,\n"
            "    transient provenance, TMDB candidates, and warnings. Nothing is written\n"
            "    unless ``apply=true`` and ``confirm=true``; applying is revision-checked\n"
            "    per clip, so a stale or ambiguous proposal writes nothing. Address one\n"
            "    target (``src`` XOR ``record_id`` XOR ``clip_id``) or pass a ``targets``\n"
            "    list; each target may carry query/tmdb_id/year/media_type and an\n"
            "    ``overrides`` object. It never renames or moves a media file, and there is\n"
            "    deliberately no refresh operation. ``instance_id`` targets another live\n"
            "    instance's data dir (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="clip_publish",
        op_name="op_clip_publish",
        op=op_clip_publish,
        cli_spellings=(
            CliSpelling(
                ("clip", "publish"),
                "Publish one or all Clip Records to the V.FaP library catalogue "
                "(idempotent, best-effort). Requires --yes.",
            ),
        ),
        cli_args=(
            A(
                "--clip-id",
                default=None,
                help="Immutable Clip ID (cr_ plus ten Crockford Base32 chars).",
                mutex="address",
            ),
            A("--path", default=None, help="Current clip path.", mutex="address"),
            A(
                "--all",
                dest="all_clips",
                action="store_true",
                help="Publish every Clip Record. Cannot be combined with --clip-id/--path.",
                mutex="address",
            ),
            A(
                "--library",
                default=None,
                help="Path to V.FaP's catalogue.sqlite. Omitted: the publish is a no-op.",
            ),
        ),
        cli_mutex={"address": False},
        mcp_name="clip.publish",
        mcp_description_base="Publish one or all Clip Records to the V.FaP library catalogue (idempotent, best-effort). "
        "Requires confirm=true.",
        mcp_params=(
            P("clip_id", "Optional[str]", None),
            P("path", "Optional[str]", None),
            P("all_clips", "bool", False),
            P("library_path", "Optional[str]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Publish one Clip Record, or every Clip Record, to the V.FaP catalogue.\n\n"
            "    Address one record by ``clip_id`` XOR ``path`` (from clips.list), or set\n"
            "    ``all_clips=true`` to publish every record. ``library_path`` is V.FaP's\n"
            "    ``catalogue.sqlite``; omitted, the publish is a no-op. A legacy library\n"
            "    scene (same path, no Clip ID) adopts the ID; a path carrying a different\n"
            "    ID is skipped and reported. Failures are returned, never raised, so a\n"
            "    publish can never fail a rename. ``all_clips`` returns a summary plus a\n"
            "    per-record ``results`` list. Requires confirm=true. ``instance_id`` targets\n"
            "    another live instance's data dir (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="clip_backfill",
        op_name="op_clip_backfill",
        op=op_clip_backfill,
        cli_spellings=(
            CliSpelling(
                ("clip", "backfill"),
                "Backfill Clip IDs for existing Clip Records. Dry-run by default; --apply mints, "
                "optionally renames files to carry the ID and publishes to the library. Requires --yes to apply.",
            ),
        ),
        cli_args=(
            A("--apply", action="store_true", help="Apply the backfill (default is a dry-run)."),
            A("--rename", action="store_true", help="Rename files so the filename carries the Clip ID."),
            A("--publish", action="store_true", help="Publish each record to the library catalogue."),
            A(
                "--library",
                default=None,
                help="Path to V.FaP's catalogue.sqlite (needed with --publish).",
            ),
        ),
        mcp_name="clip.backfill",
        mcp_description_base="Backfill missing Clip IDs; dry-run by default, apply requires confirm=true. "
        "Optionally renames files and publishes to the library.",
        mcp_params=(
            P("apply", "bool", False),
            P("rename", "bool", False),
            P("publish", "bool", False),
            P("library_path", "Optional[str]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Backfill missing Clip IDs; dry-run by default, apply requires confirm=true.\n\n"
            "    The dry-run reports ``to_mint``, ``to_rename`` (with preview filenames), and\n"
            "    ``to_publish`` without changing anything. With ``apply=true`` and\n"
            "    ``confirm=true`` it mints IDs only where missing (never re-mints), optionally\n"
            "    renames files so the filename carries the ID, and optionally publishes each\n"
            "    record to ``library_path``. Rename and publish are idempotent; publishing is\n"
            "    best-effort per record. ``instance_id`` targets another live instance's data\n"
            "    dir (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="template_add",
        op_name="op_template_add",
        op=op_template_add,
        cli_spellings=(CliSpelling(("template", "add"), "Add a custom template preset. Requires --yes."),),
        cli_args=(
            A("--name", required=True, help="Preset name (must not already exist)."),
            A("--pattern", required=True, help="Naming pattern."),
        ),
        mcp_name="template.add",
        mcp_description_base="Add a custom template preset (refuses duplicates). Requires confirm=true.",
        mcp_params=(
            P("name", "str"),
            P("pattern", "Optional[str]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Add a custom template preset. Refuses when the name already exists (no\n"
            "    silent overwrite). Requires confirm=true. ``instance_id`` targets another\n"
            "    live instance's data dir (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="template_edit",
        op_name="op_template_edit",
        op=op_template_edit,
        cli_spellings=(
            CliSpelling(("template", "edit"), "Edit a custom preset's pattern, revision-checked. Requires --yes."),
        ),
        cli_args=(
            A("--name", required=True, help="Preset name."),
            A("--pattern", required=True, help="New naming pattern."),
            A("--expected-revision", required=True, help="64-char SHA-256 revision from 'templates-detail'."),
        ),
        mcp_name="template.edit",
        mcp_description_base="Edit a custom template preset's pattern, SHA-256 revision-checked. Requires confirm=true.",
        mcp_params=(
            P("name", "str"),
            P("expected_revision", "Optional[str]", None),
            P("pattern", "Optional[str]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Edit a custom template preset's pattern, SHA-256 revision-checked.\n\n"
            "    ``expected_revision`` is the per-preset SHA-256 from templates.detail — a\n"
            "    mismatch refuses with the current definition echoed. Factory presets are\n"
            "    immutable; an empty pattern is rejected (delete-shaped). Requires\n"
            "    confirm=true. ``instance_id`` targets another live instance's data dir\n"
            "    (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
    Entry(
        id="template_delete",
        op_name="op_template_delete",
        op=op_template_delete,
        cli_spellings=(
            CliSpelling(("template", "delete"), "Delete a custom template preset, revision-checked. Requires --yes."),
        ),
        cli_args=(
            A("--name", required=True, help="Preset name."),
            A("--expected-revision", required=True, help="64-char SHA-256 revision from 'templates-detail'."),
        ),
        mcp_name="template.delete",
        mcp_description_base="Delete a custom template preset, SHA-256 revision-checked. Factory presets are immutable. "
        "Requires confirm=true.",
        mcp_params=(
            P("name", "str"),
            P("expected_revision", "Optional[str]", None),
            CONFIRM,
            INSTANCE_ID,
        ),
        mcp_doc=(
            "Delete a custom template preset, SHA-256 revision-checked.\n\n"
            "    ``expected_revision`` is the per-preset SHA-256 from templates.detail — a\n"
            "    mismatch refuses with the current definition echoed. Factory presets are\n"
            "    immutable. Requires confirm=true. ``instance_id`` targets another live instance's data dir\n"
            "    (default: this process's startup data dir).\n    "
        ),
        confirm_required=True,
        read_only=False,
    ),
)

BY_ID: Dict[str, Entry] = {entry.id: entry for entry in ENTRIES}

# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


def build_cli_parsers(subparsers, globals_parent, mcp_setup_builder=None):
    """Add every generated CLI parser to ``subparsers`` (argparse).

    Returns a mapping of spelling path -> parser (group parsers under
    their single-token path), used by the self-test's help inventory.
    A bad entry disables that entry's spellings with a logged warning
    and never aborts construction of the rest (fault isolation, §A.9).
    ``mcp_setup_builder`` (the non-op helper) is invoked at the
    ``"mcp-setup"`` sentinel position in :data:`CLI_ORDER`.
    """
    by_id = {entry.id: entry for entry in ENTRIES}
    parsers: Dict[Tuple[str, ...], argparse.ArgumentParser] = {}
    group_subparsers: Dict[str, Any] = {}
    for step in CLI_ORDER:
        if step == "mcp-setup":
            if mcp_setup_builder is not None:
                mcp_setup_builder(subparsers, globals_parent)
            continue
        entry = by_id[step]
        if not entry.cli_visible or not entry.cli_generated:
            continue
        for spelling in entry.cli_spellings:
            try:
                if len(spelling.path) == 1:
                    parser = subparsers.add_parser(spelling.path[0], help=spelling.help, parents=[globals_parent])
                else:
                    group = spelling.path[0]
                    if group not in group_subparsers:
                        group_help, group_metavar, group_dest = GROUP_DEFS[group]
                        group_parser = subparsers.add_parser(group, help=group_help, parents=[globals_parent])
                        parsers[(group,)] = group_parser
                        group_subparsers[group] = group_parser.add_subparsers(
                            dest=group_dest, required=True, metavar=group_metavar
                        )
                    parser = group_subparsers[group].add_parser(
                        spelling.path[1], help=spelling.help, parents=[globals_parent]
                    )
                parsers[spelling.path] = parser
                mutex_groups: Dict[str, Any] = {}
                for arg in entry.cli_args:
                    kwargs = copy.deepcopy(arg.kwargs)
                    if arg.mutex is not None:
                        if arg.mutex not in mutex_groups:
                            mutex_groups[arg.mutex] = parser.add_mutually_exclusive_group(
                                required=entry.cli_mutex.get(arg.mutex, False)
                            )
                        mutex_groups[arg.mutex].add_argument(*arg.args, **kwargs)
                    else:
                        parser.add_argument(*arg.args, **kwargs)
            except Exception as exc:  # fault isolation: skip this spelling only
                logger.warning("registry: skipping CLI spelling %r of %s: %s", spelling.path, entry.id, exc)
    return parsers


def _invoke_generated(entry, call_fn, resolve_op, cp, params):
    """Adapt generated tool parameters to the op call, through ``call_fn``.

    ``call_fn`` is the server's ``_call`` wrapper (target stamping +
    error envelope); the op reference is resolved at call time through
    ``resolve_op`` so a patched server module global (as tests do) is
    honoured, falling back to the registry's own reference.
    """
    try:
        op = resolve_op(entry.op_name) if resolve_op is not None else entry.op
    except Exception:
        op = entry.op
    if op is None:
        op = entry.op
    if entry.mcp_kind == "fields":
        fields: Dict[str, Any] = {}
        op_kwargs: Dict[str, Any] = {}
        for name, value in params.items():
            if name in entry.mcp_field_map:
                if value is not None:
                    fields[entry.mcp_field_map[name]] = value
            elif name == "confirm":
                op_kwargs["confirmed"] = value
            else:
                op_kwargs[name] = value
        op_kwargs["fields"] = fields
        # Thread the entry id so the dispatcher can authorize a patched
        # test double (whose __name__ is not the op name) as the op it
        # stands in for; _call pops it before the op ever sees it.
        return call_fn(cp, op, **op_kwargs, _op_id=entry.id)
    op_kwargs = {}
    for name, value in params.items():
        if name == "confirm":
            op_kwargs["confirmed"] = value
        elif entry.id == "codebook_add" and name == "aliases" and value is None:
            # The hand-written tool passed ``aliases or []``; the op's
            # own default is () — passing [] preserves the old call.
            op_kwargs["aliases"] = []
        else:
            op_kwargs[name] = value
    return call_fn(cp, op, **op_kwargs, _op_id=entry.id)


def make_mcp_tool(entry, call_fn, resolve_op):
    """Build one module-level ``tool_*`` function from an entry.

    The function is defined by ``exec`` with ``from __future__ import
    annotations`` so its signature renders exactly like the hand-written
    ones (string annotations), and with no ``__wrapped__`` attribute so
    the MCP SDK builds the input schema from the bound (cp-free)
    signature, as the server's binding comment requires.
    """
    if not callable(entry.op):
        raise ValueError(f"registry entry {entry.id!r} has no resolvable op {entry.op_name!r}")
    fn_name = entry.mcp_fn_name or ("tool_" + entry.id)
    parts = []
    for param in entry.mcp_params:
        if param.default is REQUIRED:
            parts.append(f"{param.name}: {param.annotation}")
        else:
            parts.append(f"{param.name}: {param.annotation} = {param.default!r}")
    params_src = ", ".join(parts)
    header = f"def {fn_name}(cp: ControlPlane" + (", " + params_src if params_src else "") + ") -> str:"
    src = (
        "from __future__ import annotations\n"
        + header
        + "\n    _params = dict(locals())\n    _params.pop('cp', None)\n    return _invoke(cp, _params)\n"
    )
    namespace: Dict[str, Any] = {
        "__name__": "registry.generated",
        "ControlPlane": control_plane.ControlPlane,
        "List": List,
        "Dict": Dict,
        "Optional": Optional,
        "Any": Any,
        "_invoke": lambda cp, params: _invoke_generated(entry, call_fn, resolve_op, cp, params),
    }
    exec(src, namespace)  # noqa: S102 — generated from authored entries, not user input
    fn = namespace[fn_name]
    fn.__doc__ = entry.mcp_doc
    return fn


def build_mcp_tools(entries, call_fn, resolve_op):
    """Build the generated MCP tool specs, in today's _TOOL_SPECS order.

    Returns ``[(mcp_name, tool_fn, description), ...]``. A bad entry
    disables that entry on this surface with a logged warning and never
    aborts construction of the rest (fault isolation, §A.9).
    """
    by_id = {entry.id: entry for entry in entries}
    specs = []
    for entry_id in MCP_ORDER:
        entry = by_id.get(entry_id)
        if entry is None or not entry.mcp_visible or not entry.mcp_generated or entry.mcp_name is None:
            continue
        try:
            fn = make_mcp_tool(entry, call_fn, resolve_op)
        except Exception as exc:  # fault isolation: skip this tool only
            logger.warning("registry: skipping MCP tool %r of %s: %s", entry.mcp_name, entry.id, exc)
            continue
        specs.append((entry.mcp_name, fn, entry.mcp_description))
    return specs


# ---------------------------------------------------------------------------
# Self-test (draft §A.9) — runs before any surface serves commands.
# ---------------------------------------------------------------------------


def validate_registry(entries=ENTRIES):
    """Return a list of self-test failures (empty = valid).

    Checks: op references resolve to the current ``op_*`` functions;
    no duplicate ids, CLI spellings, or MCP names; authored MCP
    schemas map onto live op signatures (or a documented surface
    rendering for ``fields`` entries); aliases name an existing entry;
    masked entries still resolve their op; and every CLI help string
    appears in the generated parser's rendered help (the §0 inventory).
    """
    errors: List[str] = []
    seen_ids: Dict[str, int] = {}
    seen_cli: Dict[Tuple[str, ...], str] = {}
    seen_mcp: Dict[str, str] = {}
    by_id = {entry.id: entry for entry in entries}
    for entry in entries:
        if entry.id in seen_ids:
            errors.append(f"duplicate registry id: {entry.id}")
        seen_ids[entry.id] = 1
        live_op = getattr(control_plane, entry.op_name, None)
        if live_op is None:
            errors.append(f"{entry.id}: op {entry.op_name} does not exist in control_plane")
        elif entry.op is not live_op:
            errors.append(f"{entry.id}: op reference is not the current {entry.op_name}")
        if entry.alias_of is not None:
            if entry.alias_of not in by_id:
                errors.append(f"{entry.id}: alias_of names unknown entry {entry.alias_of!r}")
            if entry.cli_generated or entry.mcp_generated:
                errors.append(f"{entry.id}: aliased entry must not generate its own shell")
        if entry.cli_visible and entry.cli_generated:
            for spelling in entry.cli_spellings:
                if spelling.path in seen_cli:
                    errors.append(f"duplicate CLI spelling {spelling.path} ({entry.id} vs {seen_cli[spelling.path]})")
                seen_cli[spelling.path] = entry.id
        if entry.mcp_visible and entry.mcp_generated and entry.mcp_name is not None:
            if entry.mcp_name in seen_mcp:
                errors.append(f"duplicate MCP name {entry.mcp_name} ({entry.id} vs {seen_mcp[entry.mcp_name]})")
            seen_mcp[entry.mcp_name] = entry.id
            if live_op is not None and entry.mcp_kind != "special":
                try:
                    op_params = inspect.signature(live_op).parameters
                except (TypeError, ValueError):
                    op_params = {}
                for param in entry.mcp_params:
                    if param.name == "confirm":
                        if "confirmed" not in op_params:
                            errors.append(f"{entry.id}: MCP param confirm has no op confirmed parameter")
                    elif param.name == "instance_id":
                        if "instance_id" not in op_params:
                            errors.append(f"{entry.id}: MCP param instance_id has no op instance_id parameter")
                    elif entry.mcp_kind == "fields" and param.name in entry.mcp_field_map:
                        if "fields" not in op_params:
                            errors.append(f"{entry.id}: fields entry op has no fields parameter")
                    elif param.name not in op_params:
                        errors.append(f"{entry.id}: MCP param {param.name} maps to no op parameter")
    # Help-text inventory: render the generated parsers and check every
    # authored help string (plus every group help) is present verbatim.
    # Rendered at a very wide width so argparse never wraps a string
    # across lines (a wrapped string would fail a substring check even
    # though the text is intact); the env var is restored afterwards so
    # real --help output keeps the caller's terminal width.
    import os

    _old_columns = os.environ.get("COLUMNS")
    os.environ["COLUMNS"] = "1000"
    try:
        root = argparse.ArgumentParser(prog="clip-renamer-cli")
        globals_parent = argparse.ArgumentParser(add_help=False)
        globals_parent.add_argument("--data-dir", default=argparse.SUPPRESS)
        globals_parent.add_argument("--read-only", action="store_true", default=argparse.SUPPRESS)
        globals_parent.add_argument("--pretty", action="store_true", default=argparse.SUPPRESS)
        globals_parent.add_argument("--yes", action="store_true", default=argparse.SUPPRESS)
        globals_parent.add_argument("--instance-id", default=argparse.SUPPRESS)
        sub = root.add_subparsers(dest="command", required=True, metavar="<command>")
        parsers = build_cli_parsers(sub, globals_parent, mcp_setup_builder=lambda s, g: None)
        root_help = root.format_help()
        for group, (group_help, _metavar, _dest) in GROUP_DEFS.items():
            if group_help not in root_help:
                errors.append(f"group {group}: help string missing from generated root help")
        for entry in entries:
            if not entry.cli_visible or not entry.cli_generated:
                continue
            for spelling in entry.cli_spellings:
                parser = parsers.get(spelling.path)
                if parser is None:
                    errors.append(f"{entry.id}: spelling {spelling.path} generated no parser")
                    continue
                # A subcommand's help string lives in its parent's
                # listing, not in its own --help output.
                if len(spelling.path) == 1:
                    parent_help = root_help
                else:
                    group_parser = parsers.get((spelling.path[0],))
                    parent_help = group_parser.format_help() if group_parser is not None else ""
                if spelling.help not in parent_help:
                    errors.append(f"{entry.id}: help string missing from generated help for {spelling.path}")
    except Exception as exc:  # a generation failure is itself a self-test failure
        errors.append(f"CLI generation failed during self-test: {exc}")
    finally:
        if _old_columns is None:
            os.environ.pop("COLUMNS", None)
        else:
            os.environ["COLUMNS"] = _old_columns
    return errors


def require_valid_registry(entries=ENTRIES):
    """Raise :class:`RegistryError` unless :func:`validate_registry` passes."""
    errors = validate_registry(entries)
    if errors:
        raise RegistryError("; ".join(errors))

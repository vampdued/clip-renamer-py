"""control_plane.py — Headless control plane for Clip Renamer.

The single implementation behind both frontends: the ``cli/`` package and the
``clip_mcp/`` MCP server are thin adapters over the functions here, so the two
frontends can never disagree on behavior.

Everything is built on the existing deep modules — no Qt imports anywhere in
this file (it must import cleanly without a display):

- :class:`rename_engine.RenameEngine` — Rename Plan construction + execution
- :class:`actress_resolver.ActressResolver` — the single name -> code rulebook
- :class:`tmdb.TmdbClient` — the single TMDB seam (used directly; the
  Qt-bound ``ui/controllers/movie_enrichment.py`` coordinator is NOT used here)
- :class:`database.history_repo.HistoryRepository` — the single history store
- :class:`database.activity_repo.ActivityRepository` — the live activity feed
- :class:`media_utils.MediaInspector` — ffprobe/ffmpeg media inspection
- :class:`data_directory.DataDirectory` — the single directory owning artefacts

Safety model (enforced here, so both frontends inherit it):

- Destructive operations (``execute``, ``undo``, ``codebook_add``) require
  explicit confirmation (``confirmed=True``) and raise
  :class:`ConfirmationRequiredError` otherwise.
- ``read_only=True`` on the context makes those operations raise
  :class:`ReadOnlyError` unconditionally — even when confirmed. This is the
  airtight mode for letting an AI explore with zero risk.
- Every mutation records one row in the activity feed (actor ``cli``/``mcp``),
  so a running GUI can surface it live.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Union

import clip_identity
import instance_registry
import library_publisher
from clip_enrichment import (
    ClipEnrichment,
    EnrichmentValidationError,
    validate_content_type,
    validate_media_type,
    validate_tmdb_id,
)
from data_directory import (
    DATABASE_NAME,
    SETTINGS_NAME,
    TMDB_CACHE_NAME,
    TMDB_PHOTOS_DIRNAME,
    DataDirectory,
    resolve_data_dir,
)
from database.activity_repo import ActivityRepository, AffectedEvent
from database.actress_repo import ActressModel, ActressRepository
from database.clip_repo import CastMember, ClipRecordModel, ClipRepository, path_key
from source_tags import normalize_source
from database.connection import AppDatabase, get_database
from database.history_repo import DataEditModel, HistoryRepository
from database.migration import FirstRunSeeder
from database.revisions import StaleRevisionError
from media_utils import MediaInspector
from rename_engine import RenameEngine, RenameOptions, RenamePlan, RenamePlanItem, VideoFile
from settings_store import SettingsStore
from snapshot_transport import (
    DEFAULT_TIMEOUT_MS,
    SCREENSHOT_TIMEOUT_MS,
    SnapshotError,
    fetch_screenshot,
    fetch_snapshot,
    fetch_working_set_list,
    send_working_set_update,
)
from template_engine import FACTORY_PRESETS, TemplatePersistenceError, persist_custom_presets
from tmdb import TmdbClient

logger = logging.getLogger(__name__)

#: File extensions the control plane treats as video, mirroring the GUI.
VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".avi", ".mov", ".webm"})

#: Subdirectory of the Data Directory where ``plan`` stores its JSON output.
PLANS_DIRNAME = "plans"

#: Collision strategies allowed in non-interactive use. "ask" would block, so
#: it is never offered here; the safe default is "skip".
COLLISION_CHOICES = ("skip", "suffix", "overwrite")

#: Plan ids are generated as 12 lowercase hex chars; anything else is rejected
#: (also closes a path-traversal vector in load_plan).
_PLAN_ID_RE = re.compile(r"^[a-f0-9]{12}$")

#: Statuses the planner itself can mark an item with. A restored plan may only
#: carry these — a missing or unknown status is rejected, never defaulted to
#: will-rename (which would let a hand-written plan smuggle in new moves).
_PLAN_STATUSES = frozenset(
    {
        "unchanged",
        "will-rename",
        "exists",
        "missing",
        "will-rename, duplicate-name",
        "exists, duplicate-name",
    }
)

#: Actress code shapes the codebook accepts (matches every seeded code).
_CODE_RE = re.compile(r"^(HN\d+|TMDB\d+)$", re.IGNORECASE)

#: Actors recorded in the activity feed.
ACTOR_CLI = "cli"
ACTOR_MCP = "mcp"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ControlPlaneError(Exception):
    """Base error; carries a machine-readable code for JSON output."""

    code = "operational"

    def __init__(self, message: str, code: Optional[str] = None) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.message = message

    def to_dict(self) -> Dict[str, str]:
        return {"code": self.code, "message": self.message}


class ConfirmationRequiredError(ControlPlaneError):
    code = "confirmation_required"


class ReadOnlyError(ControlPlaneError):
    code = "read_only"


class NotFoundError(ControlPlaneError):
    code = "not_found"


class AlreadyUndoneError(ControlPlaneError):
    """A data edit already undone: the undo is refused, never double-applied."""

    code = "already_undone"


class NotUndoneError(ControlPlaneError):
    """A data edit not undone: the redo is refused, never double-applied."""

    code = "not_undone"


class RevisionMismatchError(ControlPlaneError):
    """The record changed since the agent read it: refuse, echo current values.

    Carries ``current_revision`` and ``current_values`` so the agent can
    re-read and retry — no last-writer-wins, ever. ``current_revision`` is
    None (and ``current_values`` empty) when the target vanished between the
    read and the write.
    """

    code = "revision_mismatch"

    def __init__(
        self,
        message: str,
        *,
        current_revision: Optional[Any] = None,
        current_values: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.current_revision = current_revision
        self.current_values = current_values if current_values is not None else {}

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d["current_revision"] = self.current_revision
        d["current_values"] = self.current_values
        return d


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


@dataclass
class ControlPlane:
    """Wired headless modules plus safety mode.

    Built by ``build_control_plane`` (headless processes that open their own
    handles) or by ``build_control_plane_from_handles`` (in-process use, e.g.
    the GUI). For in-process use the from-handles constructor is the single
    supported path (F-057, pinned by the unified-plane design): the host
    process owns its handles and the plane is built from them exclusively —
    never a second set of handles against the same files.
    """

    data_dir: DataDirectory
    db: Optional[AppDatabase] = None
    actress_repo: Optional[ActressRepository] = None
    clip_repo: Optional[ClipRepository] = None
    history_repo: Optional[HistoryRepository] = None
    activity_repo: Optional[ActivityRepository] = None
    tmdb_client: Optional[TmdbClient] = None
    engine: Optional[RenameEngine] = None
    inspector: Optional[MediaInspector] = None
    settings_path: str = ""
    read_only: bool = False
    actor: str = ACTOR_CLI
    plans_dir: Path = field(default_factory=lambda: Path("."))
    #: The live-GUI instance this plane is rooted at, when resolved via
    #: resolve_instance_plane(). None = the process's own startup data dir.
    instance_id: Optional[str] = None


def _ensure_data_dir_writes(dd: DataDirectory, db: Any) -> None:
    """The write side effects of opening a Data Directory for mutation (F-011).

    Creating the directory, the plans dir, and first-run actress seeding are
    I/O *writes*. They belong to the open-for-write constructor
    (:func:`build_control_plane`) only — observation paths must use
    :func:`build_control_plane_from_handles`, which performs zero filesystem
    writes, so a read can never contend with the GUI's live feed poll or
    seed a database it only meant to observe.
    """
    dd.ensure()
    plans_dir = dd.file(PLANS_DIRNAME)
    plans_dir.mkdir(parents=True, exist_ok=True)
    # First-run actress seeding, exactly as the GUI does on startup.
    # (FirstRunSeeder seeds idempotently; no separate call needed.)
    FirstRunSeeder(db, tmdb_cache_path=str(dd.file(TMDB_CACHE_NAME))).run_auto_migration_if_needed()


def build_control_plane(
    data_dir: Union[str, Path, DataDirectory, None] = None,
    read_only: bool = False,
    actor: str = ACTOR_CLI,
) -> ControlPlane:
    """Wire every headless module against one Data Directory.

    ``data_dir=None`` resolves the app's real Data Directory (same default the
    GUI uses: explicit arg > CLIP_RENAMER_DATA_DIR > portable marker >
    per-user default), so the CLI/MCP and the GUI share one logical store.

    This is the **open-for-write** constructor: it ensures the data dir,
    creates the plans dir, and runs first-run seeding
    (:func:`_ensure_data_dir_writes`). Observation paths that must not write
    use :func:`build_control_plane_from_handles` instead (F-011).

    In-process callers (the GUI) must NOT use this constructor: opening a
    second database connection against the GUI's live files risks lock
    contention with the GUI's feed poll and double first-run seeding. They
    use :func:`build_control_plane_from_handles` exclusively (F-057).
    """
    if isinstance(data_dir, DataDirectory):
        dd = data_dir
    elif data_dir is not None:
        dd = DataDirectory(Path(data_dir))
    else:
        dd = resolve_data_dir(argv=[])

    if dd.mode == "fallback":
        orig = getattr(dd, "original_target", None)
        raise ControlPlaneError(
            f"Portable data directory {orig} is not writable. Fallback to host storage refused in headless mode.",
            code="read_only",
        )

    database_path = str(dd.file(DATABASE_NAME))
    db = get_database(database_path)
    _ensure_data_dir_writes(dd, db)
    actress_repo = ActressRepository(db)
    clip_repo = ClipRepository(db)
    history_repo = HistoryRepository(db, clip_repo=clip_repo)
    activity_repo = ActivityRepository(db)

    tmdb_client = TmdbClient(
        db_path=str(dd.file(TMDB_CACHE_NAME)),
        photo_dir=str(dd.file(TMDB_PHOTOS_DIRNAME)),
        settings_path=str(dd.file(SETTINGS_NAME)),
    )
    engine = RenameEngine(
        tmdb_cache=tmdb_client.cache,
        actress_repo=actress_repo,
        history_repo=history_repo,
        clip_repo=clip_repo,
    )
    plans_dir = dd.file(PLANS_DIRNAME)

    return ControlPlane(
        data_dir=dd,
        db=db,
        actress_repo=actress_repo,
        clip_repo=clip_repo,
        history_repo=history_repo,
        activity_repo=activity_repo,
        tmdb_client=tmdb_client,
        engine=engine,
        inspector=MediaInspector(),
        settings_path=str(dd.file(SETTINGS_NAME)),
        read_only=read_only,
        actor=actor,
        plans_dir=plans_dir,
    )


def build_control_plane_from_handles(
    *,
    data_dir: Union[str, Path, DataDirectory],
    db: AppDatabase,
    actress_repo: Optional[ActressRepository] = None,
    clip_repo: Optional[ClipRepository] = None,
    history_repo: Optional[HistoryRepository] = None,
    activity_repo: Optional[ActivityRepository] = None,
    tmdb_client: Optional[TmdbClient] = None,
    engine: Optional[RenameEngine] = None,
    inspector: Optional[MediaInspector] = None,
    settings_path: Union[str, Path, None] = None,
    read_only: bool = False,
    actor: str = ACTOR_CLI,
    plans_dir: Union[str, Path, None] = None,
    instance_id: Optional[str] = None,
) -> ControlPlane:
    """Assemble a ControlPlane from already-open handles — never reopens.

    The GUI-scoped entry point (F-057): the window owns its database
    connection, repositories, TMDB client and engine for its own lifetime.
    Wrapping those live handles in a plane is cheaper and safer than
    ``build_control_plane`` opening a second set against the same files
    (lock contention with the GUI's own feed poll, double first-run
    seeding). Missing repository/engine handles are derived from ``db``
    in-memory; ``tmdb_client`` falls back to a fresh client only when the
    caller has none.

    Deliberately performs zero filesystem writes: no ``DataDirectory.ensure``,
    no plans-dir mkdir, no ``FirstRunSeeder`` seeding — unlike
    :func:`build_control_plane`, this is safe on read-only observation paths
    (F-011). Callers that need the ensured/seeding behavior use
    ``build_control_plane``.

    Pinned handle-ownership rule (F-057, unified-plane design Phase 1a):
    the host process (the GUI window) owns its database connection,
    repositories, TMDB client, and engine for its own lifetime, and the
    plane is built from those handles exclusively. Construction happens
    after instance registration, so the window's instance id is set before
    the plane is built from handles. The host owns close lifecycle and WAL
    checkpointing; all plane calls touching host state hop to the host
    thread, with worker results delivered by signal.
    """
    if db is None:
        raise ControlPlaneError("build_control_plane_from_handles requires an open db handle.", code="usage")
    dd = data_dir if isinstance(data_dir, DataDirectory) else DataDirectory(Path(data_dir))

    if actress_repo is None:
        actress_repo = ActressRepository(db)
    if clip_repo is None:
        clip_repo = ClipRepository(db)
    if history_repo is None:
        history_repo = HistoryRepository(db, clip_repo=clip_repo)
    if activity_repo is None:
        activity_repo = ActivityRepository(db)
    if tmdb_client is None:
        tmdb_client = TmdbClient(
            db_path=str(dd.file(TMDB_CACHE_NAME)),
            photo_dir=str(dd.file(TMDB_PHOTOS_DIRNAME)),
            settings_path=str(dd.file(SETTINGS_NAME)),
        )
    if engine is None:
        engine = RenameEngine(
            tmdb_cache=tmdb_client.cache,
            actress_repo=actress_repo,
            history_repo=history_repo,
            clip_repo=clip_repo,
        )
    if inspector is None:
        inspector = MediaInspector()

    return ControlPlane(
        data_dir=dd,
        db=db,
        actress_repo=actress_repo,
        clip_repo=clip_repo,
        history_repo=history_repo,
        activity_repo=activity_repo,
        tmdb_client=tmdb_client,
        engine=engine,
        inspector=inspector,
        settings_path=str(settings_path) if settings_path is not None else str(dd.file(SETTINGS_NAME)),
        read_only=read_only,
        actor=actor,
        plans_dir=Path(plans_dir) if plans_dir is not None else dd.file(PLANS_DIRNAME),
        instance_id=instance_id,
    )


def _require_writable(cp: ControlPlane, confirmed: bool, action: str) -> None:
    """Enforce the safety model for destructive operations."""
    if cp.read_only:
        raise ReadOnlyError(f"'{action}' is disabled in read-only mode.")
    if not confirmed:
        raise ConfirmationRequiredError(
            f"'{action}' changes state: pass explicit confirmation (CLI: --yes, MCP: confirm=true)."
        )


def _record_activity(
    cp: ControlPlane,
    operation: str,
    summary: str,
    details: Optional[Dict[str, Any]] = None,
    *,
    affected: Optional[AffectedEvent] = None,
) -> None:
    """Append one row to the live activity feed. Never breaks the operation.

    The row is stamped with the plane's ``instance_id`` — the live-GUI
    instance whose data dir (and feed) the call was resolved against, or None
    for the caller's own startup dir. ``affected`` carries the structured
    rescan targets as an :class:`AffectedEvent` ({"moves": [...]} for
    execute/undo, {"codebook_ids": [...]} for codebook_add) — the typed
    cross-process GUI-refresh contract (F-010); construct it, don't hand-roll
    dict literals.
    """
    try:
        cp.activity_repo.record(
            cp.actor,
            operation,
            summary,
            details or {},
            instance_id=cp.instance_id,
            affected=AffectedEvent(affected or {}),
        )
    except Exception as exc:  # the feed is observability, not the operation
        logger.warning("Could not record activity event: %s", exc)


# ---------------------------------------------------------------------------
# Live-GUI instances
# ---------------------------------------------------------------------------


def resolve_instance_plane(cp: ControlPlane, instance_id: Optional[str]) -> ControlPlane:
    """Re-root a ControlPlane at another live GUI instance's Data Directory.

    ``instance_id=None`` returns ``cp`` unchanged: the default target is the
    caller's own startup data dir. A live instance id returns a plane wired
    against that instance's data dir (inheriting ``read_only`` and ``actor``),
    so mutations land in the *target* instance's feed. Unknown or stale ids
    raise :class:`NotFoundError` — the registry reaps the stale file first.
    """
    if not instance_id:
        return cp
    entry = instance_registry.get_instance(instance_id)
    if entry is None:
        raise NotFoundError(
            f"Unknown or stale instance_id {instance_id!r}: the GUI may have exited. "
            "Run 'instances.list' (CLI: list-instances) for the live set."
        )
    target_root = os.path.abspath(entry["data_dir"])
    if target_root == os.path.abspath(str(cp.data_dir.root)):
        return replace(cp, instance_id=instance_id)
    plane = build_control_plane(data_dir=entry["data_dir"], read_only=cp.read_only, actor=cp.actor)
    plane.instance_id = instance_id
    return plane


@contextlib.contextmanager
def targeted_plane(cp: ControlPlane, instance_id: Optional[str]) -> Iterator[ControlPlane]:
    """Resolve ``instance_id`` to an effective plane, closing re-rooted planes after use.

    Yields ``cp`` unchanged when ``instance_id`` is None (or the target *is*
    this plane's own data dir). When the resolver builds a fresh plane for
    another instance's data dir, that plane's database handles are closed on
    exit, so a long-running MCP server does not leak one connection per
    targeted call.
    """
    plane = resolve_instance_plane(cp, instance_id)
    try:
        yield plane
    finally:
        if plane is not cp and plane.db is not cp.db:
            for handle in (plane.db, plane.tmdb_client):
                try:
                    close = getattr(handle, "close", None)
                    if close is not None:
                        close()
                except Exception as exc:
                    logger.warning("Could not close targeted plane handle: %s", exc)


def op_instances_list(cp: ControlPlane) -> Dict[str, Any]:
    """List live GUI instances from the shared registry. Read-only.

    The registry is global (one per user, under the default root), not per
    data dir, so this sees GUIs on other data dirs too. Stale entries are
    reaped as a side effect of listing.
    """
    return {"instances": instance_registry.list_instances()}


def _resolve_snapshot_entry(cp: ControlPlane, instance_id: Optional[str]) -> Dict[str, Any]:
    """The registry entry holding the target's snapshot endpoint.

    Deliberately resolved via ``instance_registry`` directly — NOT via
    ``targeted_plane``. The snapshot needs no data-dir access at all, and
    building a plane would open the target GUI's live SQLite file (lock
    contention with the GUI's 1s feed poll, plus first-run actress seeding
    would *write* to it) — both violations of the snapshot's read-only
    contract. This is the control-plane half of the F-012 declaration: the
    ops carry ``@no_data_dir_access`` (``needs_data_dir = False``); the CLI
    wrapper must honor the same attribute. Targeting semantics match the
    other ops: an explicit id wins, then the plane's already-resolved
    ``instance_id`` (CLI ``--instance-id``), else the live instance
    registered for this process's data dir.
    """
    effective = instance_id or cp.instance_id
    if effective:
        entry = instance_registry.get_instance(effective)
        if entry is None:
            raise NotFoundError(
                f"Unknown or stale instance_id {effective!r}: the GUI may have exited. "
                "Run 'instances.list' (CLI: list-instances) for the live set."
            )
        return entry
    mine = os.path.abspath(str(cp.data_dir.root))
    matches = [entry for entry in instance_registry.list_instances() if os.path.abspath(entry["data_dir"]) == mine]
    if not matches:
        raise NotFoundError(
            "No live GUI instance is registered for this data dir: the GUI may "
            "not be running, or it predates the Phase 3 snapshot listener. "
            "Run 'instances.list' (CLI: list-instances) for the live set."
        )
    if len(matches) > 1:
        ids = ", ".join(m["instance_id"] for m in matches)
        raise ControlPlaneError(
            f"Multiple live GUI instances share this data dir; pass instance_id explicitly. Live ids: {ids}.",
            code="ambiguous",
        )
    # list_instances() returns the summary shape; re-read the full entry for
    # the snapshot endpoint (already verified live above, so this cannot reap).
    full = instance_registry.get_instance(matches[0]["instance_id"])
    if full is None:  # pragma: no cover — reaped between the two reads
        raise NotFoundError(
            "The GUI instance exited between listing and reading; "
            "run 'instances.list' (CLI: list-instances) for the live set."
        )
    return full


def no_data_dir_access(fn: Callable) -> Callable:
    """Mark an op as needing no data-dir access (F-012).

    The single declaration of the read-only exemption: the op reads live GUI
    memory over the loopback snapshot listener and must never trigger
    data-dir access — no plane construction against the target's SQLite file
    (lock contention with the GUI's 1s feed poll), no first-run seeding.
    The control plane honors it via :func:`_resolve_snapshot_entry`, which
    resolves the registry entry directly instead of ``targeted_plane``.
    The CLI wrapper must check ``getattr(op, "needs_data_dir", True)``
    before wrapping the op in ``targeted_plane`` (cli/__main__.py still
    carries its own special-case; converting it to this declaration is
    follow-up work outside the control plane).
    """
    fn.needs_data_dir = False
    return fn


@no_data_dir_access
def op_gui_snapshot(cp: ControlPlane, instance_id: Optional[str] = None) -> Dict[str, Any]:
    """Read-only live in-memory GUI state: selection, dialogs, staged edits, probe queue.

    Observation only — the loopback listener serves a pre-built dict and this
    op never writes: not the DB (no data-dir access happens at all), not the
    GUI state, not the registry. An unreachable GUI (no listener, timeout,
    bad token) surfaces as a clean ``not_found`` error, never a traceback and
    never a hang past the timeout. ``instance_id`` targets another live
    instance (default: the live GUI on this process's data dir).
    """
    entry = _resolve_snapshot_entry(cp, instance_id)
    port = entry.get("snapshot_port")
    token = entry.get("snapshot_token")
    if not port or not token:
        raise NotFoundError(
            f"Instance {entry.get('instance_id')!r} has no snapshot listener: "
            "its GUI predates the Phase 3 listener or the listener failed to bind."
        )
    try:
        return fetch_snapshot("127.0.0.1", int(port), str(token), timeout_ms=DEFAULT_TIMEOUT_MS)
    except SnapshotError as exc:
        raise NotFoundError(
            f"GUI snapshot unreachable for instance {entry.get('instance_id')!r}: {exc.message}"
        ) from None


@no_data_dir_access
def op_working_set_list(
    cp: ControlPlane,
    paths: Optional[List[str]] = None,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Read the live table working set from an active GUI window.

    Returns the list of loaded clips, their current metadata, proposed filenames,
    and project dirty/path status.
    """
    entry = _resolve_snapshot_entry(cp, instance_id)
    port = entry.get("snapshot_port")
    token = entry.get("snapshot_token")
    if not port or not token:
        raise NotFoundError(
            f"Instance {entry.get('instance_id')!r} has no snapshot listener: "
            "its GUI predates the listener or the listener failed to bind."
        )
    try:
        return fetch_working_set_list("127.0.0.1", int(port), str(token), paths=paths, timeout_ms=DEFAULT_TIMEOUT_MS)
    except SnapshotError as exc:
        raise ControlPlaneError(
            f"GUI working set unreachable for instance {entry.get('instance_id')!r}: {exc.message}",
            code=exc.code,
        ) from None


@no_data_dir_access
def op_working_set_update(
    cp: ControlPlane,
    updates: List[Dict[str, Any]],
    preserve_focused: bool = True,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Apply in-memory metadata updates to the active GUI window with session undo.

    Updates table rows in-memory, regenerates live filename previews, marks the
    project dirty, and pushes an atomic command onto the GUI session undo stack (Ctrl+Z).

    Confirm-gated (Phase 1c, unified-plane Authority table): this is the
    channel through which agents used to bypass GUI-side confirms, so an
    unconfirmed call is refused and a read-only plane blocks it, exactly
    like any other destructive op — even though the write itself lands in
    GUI memory rather than the store, it becomes durable the moment the
    user applies or renames from it.
    """
    _require_writable(cp, confirmed, "working_set.update")
    entry = _resolve_snapshot_entry(cp, instance_id)
    port = entry.get("snapshot_port")
    token = entry.get("snapshot_token")
    if not port or not token:
        raise NotFoundError(
            f"Instance {entry.get('instance_id')!r} has no snapshot listener: "
            "its GUI predates the listener or the listener failed to bind."
        )
    try:
        return send_working_set_update(
            "127.0.0.1", int(port), str(token), updates=updates, preserve_focused=preserve_focused, timeout_ms=2000
        )
    except SnapshotError as exc:
        raise ControlPlaneError(
            f"GUI working set update rejected for instance {entry.get('instance_id')!r}: {exc.message}",
            code=exc.code,
        ) from None


@no_data_dir_access
def op_gui_screenshot(cp: ControlPlane, instance_id: Optional[str] = None) -> Dict[str, Any]:
    """A PNG capture of the live GUI's own main window (base64). Read-only.

    The visual sibling of :func:`op_gui_snapshot` (Issue #2 Tier 2): same
    registry resolution (deliberately NOT ``targeted_plane`` — zero data-dir
    access, so the read-only contract holds), same ``not_found`` discipline.
    The capture is structurally limited to the application window — the GUI
    grabs its own main-window widget and no screen/desktop capture exists in
    the path — so an agent can SEE the window during QA without any
    possibility of observing anything outside it. Returns
    ``{"format": "png", "encoding": "base64", "width": …, "height": …,
    "data": …}``. The timeout is the screenshot budget, not the snapshot's:
    a grab + PNG encode on the GUI thread legitimately takes longer than
    serving a pre-built dict. ``instance_id`` targets another live instance
    (default: the live GUI on this process's data dir).
    """
    entry = _resolve_snapshot_entry(cp, instance_id)
    port = entry.get("snapshot_port")
    token = entry.get("snapshot_token")
    if not port or not token:
        raise NotFoundError(
            f"Instance {entry.get('instance_id')!r} has no snapshot listener: "
            "its GUI predates the Phase 3 listener or the listener failed to bind."
        )
    try:
        return fetch_screenshot("127.0.0.1", int(port), str(token), timeout_ms=SCREENSHOT_TIMEOUT_MS)
    except SnapshotError as exc:
        raise NotFoundError(
            f"GUI screenshot unreachable for instance {entry.get('instance_id')!r}: {exc.message}"
        ) from None


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


def _all_presets(cp: ControlPlane) -> Dict[str, str]:
    presets = dict(FACTORY_PRESETS)
    try:
        cfg = SettingsStore(cp.settings_path).load()
        presets.update(dict(getattr(cfg, "custom_naming_presets", {}) or {}))
    except Exception as exc:  # corrupt settings must not break the control plane
        logger.warning("Could not load custom presets: %s", exc)
    return presets


def _active_preset_name(cp: ControlPlane) -> str:
    try:
        cfg = SettingsStore(cp.settings_path).load()
        name = getattr(cfg, "active_template_preset", "Canonical (Default)")
    except Exception:
        name = "Canonical (Default)"
    return name if name in _all_presets(cp) else "Canonical (Default)"


def op_templates(cp: ControlPlane, instance_id: Optional[str] = None) -> Dict[str, Any]:
    """List naming template presets: factory + custom, and the active one.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    with targeted_plane(cp, instance_id) as plane:
        presets = _all_presets(plane)
        return {
            "active": _active_preset_name(plane),
            "presets": presets,
            "factory": sorted(FACTORY_PRESETS),
            "custom": sorted(set(presets) - set(FACTORY_PRESETS)),
        }


def _resolve_template(cp: ControlPlane, name: Optional[str], pattern: Optional[str]) -> tuple[str, str]:
    """Return (preset_name, pattern); raises NotFoundError for unknown names."""
    presets = _all_presets(cp)
    if pattern:
        return name or "Ad-hoc pattern", pattern
    preset_name = name or _active_preset_name(cp)
    if preset_name not in presets:
        raise NotFoundError(f"Unknown template preset '{preset_name}'. Available: {', '.join(sorted(presets))}.")
    return preset_name, presets[preset_name]


# ---------------------------------------------------------------------------
# Files -> VideoFile
# ---------------------------------------------------------------------------


def _expand_files(paths: Sequence[str], recursive: bool = False) -> List[str]:
    """Expand files/dirs to a sorted list of video file paths."""
    found: List[str] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            it = p.rglob("*") if recursive else p.iterdir()
            for child in it:
                if child.is_file() and child.suffix.lower() in VIDEO_EXTENSIONS:
                    found.append(str(child))
        elif p.is_file():
            if p.suffix.lower() in VIDEO_EXTENSIONS:
                found.append(str(p))
            else:
                raise NotFoundError(f"Not a video file (unsupported extension): {raw}")
        else:
            raise NotFoundError(f"Path does not exist: {raw}")
    return sorted(set(found))


def _make_videos(
    cp: ControlPlane,
    filepaths: Sequence[str],
    probe: bool = False,
    heroines: Optional[Sequence[str]] = None,
    scene: Optional[str] = None,
    source: Optional[str] = None,
    movie: Optional[str] = None,
    year: Optional[str] = None,
) -> List[VideoFile]:
    videos: List[VideoFile] = []
    for fp in filepaths:
        video = VideoFile(fp)
        if probe:
            try:
                result = cp.inspector.probe_media(fp, extract_thumbnail=False)
                video.media_info = dict(result.media_info)
            except Exception as exc:
                logger.warning("Probe failed for %s: %s", fp, exc)
        if movie is not None:
            video.movie_name = movie
        if year is not None:
            video.year = year
        if heroines is not None:
            video.heroines = list(heroines)
        if scene is not None:
            video.scene_tag = scene
        if source is not None:
            video.source = source
        videos.append(video)
    return videos


# ---------------------------------------------------------------------------
# Rename Plan: build, serialize, restore, execute
# ---------------------------------------------------------------------------


def plan_to_dict(
    plan: RenamePlan,
    *,
    plan_id: str,
    template_name: str,
    template_pattern: str,
    options: RenameOptions,
) -> Dict[str, Any]:
    """Serialize a RenamePlan to the stable JSON contract.

    Includes everything ``execute`` needs to run the plan verbatim: src/dst
    per item plus the video metadata used for NFO generation.
    """
    items = []
    for item in plan.items:
        video = item.video
        items.append(
            {
                "src": item.src_path,
                "dst": item.dst_path,
                "status": item.status,
                "original_name": item.original_name,
                "proposed_name": item.proposed_name,
                "clip_id": video.clip_id or clip_identity.extract_clip_id(item.dst_path),
                "movie": video.movie_name,
                "year": video.year,
                "heroines": list(video.heroines),
                "scene_tag": video.scene_tag,
                "source": video.source,
                "resolution": video.media_info.get("resolution", ""),
                "media_format": video.media_info.get("media_format", ""),
                "ext": video.ext,
            }
        )
    return {
        "plan_id": plan_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "template": template_name,
        "template_pattern": template_pattern,
        "collision_strategy": options.collision_strategy,
        "generate_nfo": options.generate_nfo,
        "items": items,
        "counts": {
            "total": plan.total_count,
            "will_rename": len(plan.will_rename_items),
            "unchanged": plan.unchanged_count,
            "exists": plan.exists_count,
            "missing": plan.missing_count,
            "duplicate": plan.duplicate_count,
        },
    }


def _check_plan_item_bounds(src: str, dst: str) -> None:
    """Reject a plan item whose destination escapes the source directory tree.

    Subfolder routing (dst in a subfolder of the source dir) is legitimate;
    ``..`` escapes are not. The planner itself can only produce in-tree
    destinations, so this only bites hand-written plan files.
    """
    try:
        src_dir = os.path.normcase(os.path.normpath(os.path.dirname(os.path.abspath(src))))
        dst_norm = os.path.normcase(os.path.normpath(os.path.abspath(dst)))
        contained = os.path.commonpath([src_dir, dst_norm]) == src_dir
    except ValueError:
        contained = False
    if not contained:
        raise ControlPlaneError(
            f"Plan item destination escapes its source directory: {dst!r} (src: {src!r}).",
            code="invalid_plan",
        )


def plan_from_dict(d: Dict[str, Any]) -> tuple[RenamePlan, RenameOptions]:
    """Restore a RenamePlan from its JSON form — verbatim, never re-derived.

    Untrusted input: every item's status must be one the planner can mark,
    and every destination must stay inside its source directory tree.
    """
    try:
        items_data = d["items"]
    except (KeyError, TypeError) as exc:
        raise ControlPlaneError(f"Invalid plan JSON: missing 'items'. ({exc})", code="invalid_plan")
    items: List[RenamePlanItem] = []
    for entry in items_data:
        try:
            src = entry["src"]
            dst = entry["dst"]
        except KeyError as exc:
            raise ControlPlaneError(f"Invalid plan item: missing {exc}.", code="invalid_plan")
        status = entry.get("status")
        if status not in _PLAN_STATUSES:
            raise ControlPlaneError(
                f"Invalid plan item status {status!r} for {src!r}: refusing to execute.",
                code="invalid_plan",
            )
        if "clip_id" not in entry:
            raise ControlPlaneError(
                f"Plan item for {src!r} has no Clip ID: this plan predates Clip ID support. Re-plan the rename.",
                code="invalid_plan",
            )
        clip_id = clip_identity.normalize_clip_id(entry.get("clip_id"))
        if clip_id is None:
            raise ControlPlaneError(
                f"Invalid Clip ID {entry.get('clip_id')!r} for {src!r}: expected 'cr_' plus ten Crockford Base32 chars.",
                code="invalid_plan",
            )
        destination_id = clip_identity.extract_clip_id(dst)
        if destination_id != clip_id:
            raise ControlPlaneError(
                f"Plan item for {src!r} does not end with its Clip ID {clip_id!r} (destination: {dst!r}). Re-plan.",
                code="invalid_plan",
            )
        _check_plan_item_bounds(src, dst)
        video = VideoFile(src)
        video.clip_id = clip_id
        video.movie_name = entry.get("movie", "")
        video.year = entry.get("year", "")
        video.heroines = list(entry.get("heroines", []))
        video.scene_tag = entry.get("scene_tag", "")
        video.source = entry.get("source", "")
        video.media_info = {
            "resolution": entry.get("resolution", ""),
            "media_format": entry.get("media_format", ""),
        }
        video.ext = entry.get("ext", video.ext)
        items.append(
            RenamePlanItem(
                video=video,
                original_name=entry.get("original_name", os.path.basename(src)),
                proposed_name=entry.get("proposed_name", os.path.basename(dst)),
                src_path=src,
                dst_path=dst,
                status=status,
            )
        )
    options = RenameOptions(
        collision_strategy=d.get("collision_strategy", "skip"),
        generate_nfo=bool(d.get("generate_nfo", False)),
        template_pattern=d.get("template_pattern"),
    )
    return RenamePlan(items=items), options


def save_plan(cp: ControlPlane, plan_dict: Dict[str, Any]) -> str:
    """Persist a plan JSON under the Data Directory; returns its plan_id."""
    plan_id = plan_dict.get("plan_id") or uuid.uuid4().hex[:12]
    plan_dict = dict(plan_dict, plan_id=plan_id)
    path = cp.plans_dir / f"{plan_id}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan_dict, f, indent=2, ensure_ascii=False)
    _prune_plans(cp.plans_dir, keep=PLAN_RETENTION_COUNT, keep_id=plan_id)
    return plan_id


# Phase 1e, item 13 — plan retention, documented default (no value was
# recorded for it, so this is the default he can redirect): CLI plan JSONs
# are scratch, not history — the store keeps the 50 most recently written
# and prunes the rest on every save. Rename batches themselves live in
# history and are never pruned here.
PLAN_RETENTION_COUNT = 50


def _prune_plans(plans_dir: Any, *, keep: int, keep_id: str) -> None:
    """Delete plan JSONs older than the ``keep`` newest, never the just-saved one."""
    try:
        files = [p for p in plans_dir.glob("*.json") if _PLAN_ID_RE.match(p.stem)]
    except OSError:
        return
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in files[keep:]:
        if stale.stem == keep_id:
            continue
        try:
            stale.unlink()
        except OSError as exc:
            logger.warning("Plan retention: could not delete %s: %s", stale, exc)


def load_plan(
    cp: ControlPlane,
    plan_id: Optional[str] = None,
    plan_file: Optional[str] = None,
) -> Dict[str, Any]:
    """Load a plan by id (from the Data Directory store) or by file path."""
    if plan_file:
        path = Path(plan_file)
        if not path.is_file():
            raise NotFoundError(f"Plan file not found: {plan_file}")
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    if plan_id:
        if not _PLAN_ID_RE.match(plan_id):
            raise ControlPlaneError(f"Invalid plan_id {plan_id!r}: expected 12 hex chars.", code="invalid_plan")
        path = cp.plans_dir / f"{plan_id}.json"
        if not path.is_file():
            raise NotFoundError(f"Unknown plan_id '{plan_id}'. Run 'plan' first or pass --plan-file.")
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    raise ControlPlaneError("Provide --plan-id or --plan-file.", code="usage")


def op_plan(
    cp: ControlPlane,
    files: Sequence[str],
    template: Optional[str] = None,
    template_pattern: Optional[str] = None,
    collision: str = "skip",
    generate_nfo: bool = False,
    probe: bool = False,
    heroines: Optional[Sequence[str]] = None,
    scene: Optional[str] = None,
    source: Optional[str] = None,
    movie: Optional[str] = None,
    year: Optional[str] = None,
    recursive: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Dry-run: build a Rename Plan. Never changes media files.

    The plan JSON is saved under the Data Directory so ``execute`` can address it
    by ``plan_id``. ``movie``/``year`` override the parsed title on every video —
    this is how a TMDB pick from ``enrich_movie`` flows directly into the plan.
    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).

    F-017: the plan-dir write is intentional and permitted in read-only mode —
    read-only blocks *media/state* mutations, not the plan scratch space.
    """
    if collision not in COLLISION_CHOICES:
        raise ControlPlaneError(
            f"Invalid collision strategy '{collision}'. Choose from: {', '.join(COLLISION_CHOICES)}.",
            code="usage",
        )
    filepaths = _expand_files(files, recursive=recursive)
    if not filepaths:
        raise NotFoundError("No video files found in the given paths.")
    with targeted_plane(cp, instance_id) as plane:
        template_name, pattern = _resolve_template(plane, template, template_pattern)
        options = RenameOptions(collision_strategy=collision, generate_nfo=generate_nfo, template_pattern=pattern)
        videos = _make_videos(
            plane, filepaths, probe=probe, heroines=heroines, scene=scene, source=source, movie=movie, year=year
        )
        plan = plane.engine.plan_batch(videos, options)
        plan_dict = plan_to_dict(
            plan,
            plan_id=uuid.uuid4().hex[:12],
            template_name=template_name,
            template_pattern=pattern,
            options=options,
        )
        plan_dict["plan_id"] = save_plan(plane, plan_dict)
        return plan_dict


def op_execute(
    cp: ControlPlane,
    plan: Dict[str, Any],
    confirmed: bool = False,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    instance_id: Optional[str] = None,
    force: bool = False,
    on_collision: Optional[Callable[[str, str], str]] = None,
) -> Dict[str, Any]:
    """Execute a Rename Plan verbatim. Destructive: requires confirmed=True.

    ``on_progress`` receives ``(current, total, filename)`` per renamed file;
    the engine already supports it, so this is a pure passthrough. A throwing
    callback is logged and swallowed — it must never abort the batch, since
    the engine fires it outside its per-item error handling. ``instance_id``
    targets another live instance's data dir; the activity event is recorded
    against the *target* instance's feed.

    ``on_collision`` mirrors the engine's callback (Phase 1e, item 11):
    ``(src_path, dst_path) -> 'overwrite'|'skip'|'suffix'|'cancel'``, called
    only when the plan's strategy is ``ask``. A throwing callback is logged
    and treated as ``skip`` for that item — never an abort, never an
    overwrite. An ``overwrite`` answer also flips the different-clip force
    flag for the rest of the batch, matching the GUI prompt's old behavior
    (one confirmed overwrite authorizes later different-clip destinations).
    ``force`` permits overwriting a destination that carries a *different*
    Clip ID. Without it the item is skipped and the refusal is reported, so two
    distinct clips are never silently merged.

    ``ask`` with no callback still coerces to ``skip`` — a non-interactive
    caller cannot answer a prompt — and the effective strategy is reported
    as ``collision_strategy`` in the result, so the coercion is visible
    instead of a silent comment (the old behavior, corrected).

    Publishing to the V.FaP library catalogue is deliberately NOT part of
    execute (F-016: publish-explicit contract). The control plane never
    auto-publishes — a catalogue write is always an explicit ``clip.publish``
    op call, because a rename confirmation must not silently trigger writes
    the agent didn't ask for. (The GUI performs its own explicit publish
    after a successful rename; that is the frontend's choice, not the
    plane's.)
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "execute")
        rename_plan, options = plan_from_dict(plan)
        if options.collision_strategy == "ask" and on_collision is None:
            options.collision_strategy = "skip"
        options.force_overwrite_different_clip = bool(force)

        def _guarded_progress(current: int, total: int, filename: str) -> None:
            try:
                on_progress(current, total, filename)
            except Exception as exc:
                logger.warning("on_progress callback failed (batch continues): %s", exc)

        def _guarded_collision(src_path: str, dst_path: str) -> str:
            try:
                chosen = on_collision(src_path, dst_path)
            except Exception as exc:
                logger.warning("on_collision callback failed (item skipped): %s", exc)
                return "skip"
            if chosen == "overwrite":
                options.force_overwrite_different_clip = True
            return chosen

        # The batch id comes straight from execute_plan (the recorded model's id),
        # so it addresses exactly this batch even if another writer interleaves.
        # None when nothing was renamed or the history write failed.
        result = plane.engine.execute_plan(
            rename_plan,
            options,
            on_collision=_guarded_collision if on_collision is not None else None,
            on_progress=_guarded_progress if on_progress else None,
        )
        batch_id: Optional[int] = result.batch_id
        summary = f"Renamed {result.renamed} file(s)"
        if result.skipped:
            summary += f", skipped {result.skipped}"
        affected: AffectedEvent = AffectedEvent(
            {
                "moves": [
                    {"old": op.get("src", ""), "new": op.get("dst", "")}
                    for op in (result.operations or [])
                    if op.get("status") in ("renamed", "success")
                ]
            }
        )
        _record_activity(
            plane,
            "execute",
            summary,
            {"batch_id": batch_id, "renamed": result.renamed, "skipped": result.skipped},
            affected=affected,
        )
        return {
            "batch_id": batch_id,
            "renamed": result.renamed,
            "skipped": result.skipped,
            "collisions": result.collisions,
            "collision_strategy": options.collision_strategy,
            "safety_adjustments": result.safety_adjustments,
            "path_too_long_skips": result.path_too_long_skips,
            "errors_count": result.errors_count,
            "errors": result.errors,
            "operations": result.operations,
            "cancelled": result.cancelled,
        }


# ---------------------------------------------------------------------------
# Undo (Phase 7: rename batches + data edits behind one id)
# ---------------------------------------------------------------------------

#: Undo kinds: ``"batch"`` addresses ``rename_batches``, ``"data_edit"``
#: addresses ``data_edit_history``. The two tables have independent id
#: sequences, so routing is an explicit kind discriminator, never positional
#: priority — see :func:`op_undo`.
_UNDO_KINDS = ("batch", "data_edit")


def op_undo(
    cp: ControlPlane,
    batch_id: int,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
    kind: Optional[str] = None,
) -> Dict[str, Any]:
    """Roll back by stable id: a rename batch OR a captured data edit (Phase 7).

    ID routing — explicit, never positional. ``kind="batch"`` addresses
    ``rename_batches``; ``kind="data_edit"`` addresses ``data_edit_history``.
    The two tables have INDEPENDENT id sequences, so one integer can
    legitimately exist in both. When ``kind`` is omitted the id is looked up
    in both tables: exactly one hit routes there; hits in both raise an
    ``ambiguous`` error telling the caller to pass ``kind`` (a rename batch
    is never silently mistaken for a data edit or vice versa); no hit is a
    clean ``not_found``. The MCP ``undo`` tool and the CLI ``undo`` verb
    inherit this routing unchanged.

    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed. Destructive:
    requires confirmed=True.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "undo")
        if kind is not None and kind not in _UNDO_KINDS:
            raise ControlPlaneError(
                f"undo: kind must be one of {list(_UNDO_KINDS)}, got {kind!r}.",
                code="usage",
            )
        batch = plane.history_repo.get_batch(batch_id) if kind in (None, "batch") else None
        edit = plane.history_repo.get_data_edit(batch_id) if kind in (None, "data_edit") else None
        if batch is not None and edit is not None:
            # The id spaces overlap by design; positional priority (batches
            # first) would silently misroute a colliding data edit as a batch
            # undo — or hide it entirely. Refuse and let the caller disambiguate.
            raise ControlPlaneError(
                f"undo: id {batch_id} is ambiguous — it addresses both rename batch #{batch_id} "
                f"and data edit #{batch_id}; pass kind='batch' or kind='data_edit' (CLI: --kind).",
                code="ambiguous",
            )
        if edit is not None:
            return _undo_data_edit(plane, edit)
        if batch is not None:
            return _undo_rename_batch(plane, batch_id)
        if kind == "batch":
            raise NotFoundError(f"undo: no rename batch with id {batch_id}. List batches with 'history' first.")
        if kind == "data_edit":
            raise NotFoundError(
                f"undo: no data edit with id {batch_id}. Data-edit ids come from the edit tools' "
                "'data_edit_id' (every clip/codebook/template edit returns one)."
            )
        raise NotFoundError(
            f"undo: unknown id {batch_id} — no rename batch and no data edit with that id. "
            "List batches with 'history'; data-edit ids come from the edit tools' 'data_edit_id'."
        )


def _undo_rename_batch(plane: ControlPlane, batch_id: int) -> Dict[str, Any]:
    """The pre-Phase-7 path: roll back a rename batch's file moves."""
    result = plane.engine.undo_batch(batch_id)
    # Reversed moves: the undo puts dst back to src, so the GUI's
    # Phase 4 rescan can swap the row's path reference before re-probing.
    affected: AffectedEvent = AffectedEvent({"moves": []})
    try:
        batch = plane.history_repo.get_batch(batch_id)
        if batch is not None:
            affected["moves"] = [
                {"old": item.dst_path, "new": item.src_path}
                for item in batch.items
                if item.status in ("renamed", "success")
            ]
    except Exception as exc:  # affected is observability, not the undo
        logger.warning("Could not load undo batch items for activity event: %s", exc)
    _record_activity(
        plane,
        "undo",
        f"Undid batch #{batch_id} ({result.success_count} file(s) restored)",
        {"batch_id": batch_id, "success_count": result.success_count, "issues": result.issues},
        affected=affected,
    )
    return {"batch_id": batch_id, "success_count": result.success_count, "issues": result.issues}


def op_undo_data_edit(
    cp: ControlPlane,
    edit_id: int,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Undo one captured data edit by its stable id. Destructive: confirmed=True.

    The direct entry point for the GUI History dialog: the dialog's rows are
    kind-tagged, so it never needs :func:`op_undo`'s ambiguous-id routing.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "undo")
        edit = plane.history_repo.get_data_edit(edit_id)
        if edit is None:
            raise NotFoundError(
                f"undo: no data edit with id {edit_id}. Data-edit ids come from the edit tools' "
                "'data_edit_id' (every clip/codebook/template edit returns one)."
            )
        return _undo_data_edit(plane, edit)


def op_redo_data_edit(
    cp: ControlPlane,
    edit_id: int,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Re-apply one undone captured data edit by its stable id (undo-migration Step 3).

    The redo companion to :func:`op_undo_data_edit`, kept separate so
    ``op_undo``'s contract stays intact. Only ``clip.edit`` rows have a redo
    path in this thread: the GUI's field-edit commands are the sole redo
    callers, and other operations' forward payloads differ. Redo re-applies
    the stored forward payload through the same revision-checked path the
    forward write used, expecting ``revision_before`` — the token the undo
    restored — so a record changed after the undo refuses rather than
    clobbering the newer change. Destructive: confirmed=True.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "redo")
        edit = plane.history_repo.get_data_edit(edit_id)
        if edit is None:
            raise NotFoundError(
                f"redo: no data edit with id {edit_id}. Data-edit ids come from the edit tools' "
                "'data_edit_id' (every clip/codebook/template edit returns one)."
            )
        if not edit.is_undone:
            raise NotUndoneError(f"redo: data edit #{edit.id} ({edit.operation}) was not undone — nothing to re-apply.")
        if edit.operation != "clip.edit":
            raise ControlPlaneError(
                f"redo: data edit #{edit.id} has operation {edit.operation!r} — only 'clip.edit' "
                "rows have a redo path.",
                code="usage",
            )
        return _redo_clip_edit(plane, edit)


def _redo_out_of_order(plane: ControlPlane, edit: DataEditModel, current: Any) -> RevisionMismatchError:
    """The redo refusal: the record moved off the token the undo restored.

    Unlike undo's stack-order error, no "undo X first" hint is offered: after
    an undo, a newer edit on top cannot be preserved through a redo of the
    older edit, so the only honest action is refusal with the current token
    named. The caller falls back to memory and says so visibly.
    """
    if current is None:
        return RevisionMismatchError(
            f"redo: data edit #{edit.id} ({edit.operation}) cannot be re-applied — its target no longer exists.",
            current_revision=None,
            current_values={},
        )
    current_rev = getattr(current, "revision", None)
    values = current.to_dict() if hasattr(current, "to_dict") else {}
    return RevisionMismatchError(
        f"redo: data edit #{edit.id} ({edit.operation}) cannot be re-applied — its forward "
        f"application expects revision {str(edit.revision_before)!r}, but the record is at "
        f"{current_rev!r}. The record changed after the undo; re-applying now would clobber "
        "the newer change, so redo was refused.",
        current_revision=values.get("revision", current_rev),
        current_values=values,
    )


def _redo_clip_edit(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    """Re-apply one undone clip.edit's forward payload through update_checked."""
    forward = edit.forward or {}
    fields = forward.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ControlPlaneError(
            f"redo: data edit #{edit.id} (clip.edit) has no usable forward payload.",
            code="operational",
        )
    column_updates: Dict[str, Any] = {}
    for fname, value in fields.items():
        column = _CLIP_EDIT_FIELDS.get(fname)
        if column is None:
            raise ControlPlaneError(
                f"redo: data edit #{edit.id} forward references unknown clip.edit field {fname!r}.",
                code="operational",
            )
        if fname == "cast":
            if not isinstance(value, list):
                raise ControlPlaneError(
                    f"redo: data edit #{edit.id} forward field 'cast' is not a list.",
                    code="operational",
                )
            column_updates[column] = json.dumps(value, ensure_ascii=False)
        else:
            column_updates[column] = value
    expected = _undo_int_token(edit.revision_before, edit, "revision_before")
    try:
        updated = plane.clip_repo.update_checked(edit.target, expected, column_updates)
    except StaleRevisionError as exc:
        raise _redo_out_of_order(plane, edit, exc.current) from None
    plane.history_repo.mark_data_edit_redone(edit.id)
    _record_activity(
        plane,
        "redo",
        f"Redid data edit #{edit.id} ({edit.summary})",
        {
            "data_edit_id": edit.id,
            "operation": "clip.edit",
            "target": edit.target,
            "revision": updated.revision,
        },
        affected=AffectedEvent({"paths": [updated.path]}),
    )
    return {
        "data_edit_id": edit.id,
        "kind": "data_edit",
        "operation": "clip.edit",
        "target": edit.target,
        "redone": True,
        "revision": updated.revision,
    }


def op_undo_data_edit_group(
    cp: ControlPlane,
    group_id: str,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Undo every still-applied row sharing one undo group, as one step.

    Grouped History undo (schema v10): bulk edits share one
    ``undo_group_id`` and undo together, newest-first, so one History
    step matches the session's one bulk command. Per-record stack order
    still applies inside the group — a row whose record moved on refuses
    instead of clobbering, and the group reports it rather than stopping:
    partial failure is shaped like bulk edit (failed rows collected, the
    rest still undone, never force-undo). Already-undone rows are skipped
    silently. No extra summary activity row: each per-row handler records
    its own "undo" row, exactly as single undo does. Destructive:
    confirmed=True. Unknown group: NotFoundError.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "undo")
        rows = plane.history_repo.list_data_edits_by_group(group_id)
        if not rows:
            raise NotFoundError(f"undo: no data edits in group {group_id!r}.")
        undone: List[int] = []
        failed: List[Dict[str, Any]] = []
        for edit in rows:  # newest first (repo order): stack discipline
            if edit.is_undone:
                continue
            try:
                _undo_data_edit(plane, edit)
            except AlreadyUndoneError:
                continue  # undone concurrently; already the desired state
            except Exception as exc:
                failed.append({"id": edit.id, "error": str(exc)})
                continue
            undone.append(edit.id)
        return {
            "group_id": group_id,
            "kind": "data_edit_group",
            "undone": undone,
            "undone_count": len(undone),
            "failed": failed,
        }


def op_redo_data_edit_group(
    cp: ControlPlane,
    group_id: str,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Re-apply every undone row sharing one undo group, as one step.

    The symmetric companion to :func:`op_undo_data_edit_group`: without
    it, a group could be undone as one step but only redone row by row,
    leaving the group abstraction half-built. Rows walk oldest-first
    (forward order, the mirror of group undo). Non-``clip.edit`` rows
    have no redo path and land in ``failed`` as usage errors, never
    stopping the rest. Nothing undone at all: NotUndoneError, mirroring
    single redo. Destructive: confirmed=True. Unknown group: NotFoundError.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "redo")
        rows = plane.history_repo.list_data_edits_by_group(group_id)
        if not rows:
            raise NotFoundError(f"redo: no data edits in group {group_id!r}.")
        pending = [e for e in rows if e.is_undone]
        if not pending:
            raise NotUndoneError(f"redo: no undone data edits in group {group_id!r} — nothing to re-apply.")
        redone: List[int] = []
        failed: List[Dict[str, Any]] = []
        for edit in reversed(pending):  # oldest first: forward order
            if edit.operation != "clip.edit":
                failed.append(
                    {
                        "id": edit.id,
                        "error": f"redo: data edit #{edit.id} has operation {edit.operation!r} — "
                        "only 'clip.edit' rows have a redo path.",
                    }
                )
                continue
            try:
                _redo_clip_edit(plane, edit)
            except Exception as exc:
                failed.append({"id": edit.id, "error": str(exc)})
                continue
            redone.append(edit.id)
        return {
            "group_id": group_id,
            "kind": "data_edit_group",
            "redone": redone,
            "redone_count": len(redone),
            "failed": failed,
        }


# ---------------------------------------------------------------------------
# Phase 7: data-edit inverse application
# ---------------------------------------------------------------------------
#
# Undoing edit E (revision_before=B, revision_after=A) applies E's inverse
# with expected_revision=A — and the write lands the record back at B,
# values AND token. That is what makes undo a stack per record: after the
# newer edit is undone, the older edit's expected token matches again.
# - clip.edit / codebook.edit: the undo write goes through the new
#   ``undo_checked`` repo path (explicit restore token, not revision+1).
# - codebook.delete: the undo re-inserts the captured entry snapshot under
#   a new entry id (AUTOINCREMENT ids are never reused), refusing when the
#   name or TMDB id is now occupied.
# - template.edit: the SHA-256 token is content-derived, so restoring the old
#   pattern restores the old token naturally through _checked_template_write.
# - template.add: the current preset SHA is compared against revision_after
#   BEFORE _remove_custom_template (which has no revision check by design).


def _undo_data_edit(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    """Apply one captured data edit's inverse through the revision-checked path."""
    if edit.is_undone:
        raise AlreadyUndoneError(
            f"undo: data edit #{edit.id} ({edit.operation} on {edit.target}) was already undone — no double-apply."
        )
    handler = {
        "clip.edit": _undo_clip_edit,
        "codebook.edit": _undo_codebook_edit,
        "codebook.delete": _undo_codebook_delete,
        "template.edit": _undo_template_edit,
        "template.add": _undo_template_add,
        "template.delete": _undo_template_delete,
    }.get(edit.operation)
    if handler is None:
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} has unknown operation {edit.operation!r} — cannot apply inverse.",
            code="operational",
        )
    return handler(plane, edit)


def _undo_int_token(raw: Any, edit: DataEditModel, which: str) -> int:
    """Parse an int revision token off a data_edit_history row; corrupt rows are a clean error."""
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} has a corrupt {which} token {raw!r} — cannot apply inverse.",
            code="operational",
        ) from None


def _undo_out_of_order(plane: ControlPlane, edit: DataEditModel, current: Any) -> RevisionMismatchError:
    """The stack-order refusal: the edit is not the top of the record's edit stack.

    Expected = the edit's revision_after; found = the record's current
    revision. Names the newer data-edit id the caller must undo first (via
    ``newer_data_edit_for``), or says explicitly that the record changed
    outside the undoable edit stack.
    """
    if current is None:
        return RevisionMismatchError(
            f"undo: data edit #{edit.id} ({edit.operation}) cannot be undone — its target no longer exists.",
            current_revision=None,
            current_values={},
        )
    current_rev = getattr(current, "revision", None)
    newer = plane.history_repo.newer_data_edit_for(edit.target, str(edit.revision_after))
    if newer is not None:
        hint = (
            f" Undo data edit #{newer.id} ({newer.operation}) first — undo is a stack per record, not a time machine."
        )
    else:
        hint = (
            " No newer undoable data edit found: the record changed outside the edit "
            "stack (e.g. a direct GUI edit) — re-read and resolve it by hand."
        )
    values = current.to_dict() if hasattr(current, "to_dict") else {}
    return RevisionMismatchError(
        f"undo: data edit #{edit.id} ({edit.operation}) is not the top of the record's edit stack: "
        f"its inverse expects revision {str(edit.revision_after)!r}, but the record is at {current_rev!r}." + hint,
        current_revision=values.get("revision", current_rev),
        current_values=values,
    )


def _undo_inverse_fields(edit: DataEditModel, field_map: Dict[str, str], what: str) -> Dict[str, Any]:
    """Re-map an inverse's agent-facing field names onto columns (the contract note).

    ``inverse_columns`` was never persisted — capture-failure rollback is its
    only consumer — so the undo reconstructs the column writes here, the
    mirror of how the forward write was built: ``cast``/``aliases`` get
    ``json.dumps``ed, everything else writes direct.
    """
    inverse = edit.inverse or {}
    fields = inverse.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} ({what}) has no usable inverse payload.",
            code="operational",
        )
    column_updates: Dict[str, Any] = {}
    for fname, previous in fields.items():
        column = field_map.get(fname)
        if column is None:
            raise ControlPlaneError(
                f"undo: data edit #{edit.id} inverse references unknown {what} field {fname!r}.",
                code="operational",
            )
        if fname in ("cast", "aliases", "tags"):
            if not isinstance(previous, list):
                raise ControlPlaneError(
                    f"undo: data edit #{edit.id} inverse field {fname!r} is not a list.",
                    code="operational",
                )
            column_updates[column] = json.dumps(previous, ensure_ascii=False)
        elif fname == "is_favorite":
            column_updates[column] = 1 if previous else 0
        else:
            column_updates[column] = previous
    return column_updates


def _undo_clip_edit(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    column_updates = _undo_inverse_fields(edit, _CLIP_EDIT_FIELDS, "clip.edit")
    expected = _undo_int_token(edit.revision_after, edit, "revision_after")
    restore = _undo_int_token(edit.revision_before, edit, "revision_before")
    try:
        # edit.target is the clip's path_key; undo_checked normalises again
        # (path_key is idempotent), same as the forward update_checked path.
        updated = plane.clip_repo.undo_checked(edit.target, expected, column_updates, restore)
    except StaleRevisionError as exc:
        raise _undo_out_of_order(plane, edit, exc.current) from None
    plane.history_repo.mark_data_edit_undone(edit.id)
    _record_activity(
        plane,
        "undo",
        f"Undid data edit #{edit.id} ({edit.summary})",
        {
            "data_edit_id": edit.id,
            "operation": "clip.edit",
            "target": edit.target,
            "revision": updated.revision,
        },
        affected=AffectedEvent({"paths": [updated.path]}),
    )
    return {
        "data_edit_id": edit.id,
        "kind": "data_edit",
        "operation": "clip.edit",
        "target": edit.target,
        "undone": True,
        "revision": updated.revision,
    }


def _undo_codebook_edit(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    column_updates = _undo_inverse_fields(edit, _CODEBOOK_EDIT_FIELDS, "codebook.edit")
    kind, _, raw_id = edit.target.partition(":")
    entry_id: Optional[int] = None
    if kind == "codebook" and raw_id:
        try:
            entry_id = int(raw_id)
        except ValueError:
            entry_id = None
    if entry_id is None:
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} has a corrupt target {edit.target!r} — cannot apply inverse.",
            code="operational",
        )
    expected = _undo_int_token(edit.revision_after, edit, "revision_after")
    restore = _undo_int_token(edit.revision_before, edit, "revision_before")
    try:
        updated = plane.actress_repo.undo_checked(entry_id, expected, column_updates, restore)
    except StaleRevisionError as exc:
        raise _undo_out_of_order(plane, edit, exc.current) from None
    # The resolver derives its index from the repo; invalidate so this
    # process sees the restored entry immediately (mirrors op_codebook_edit).
    try:
        plane.engine.resolver.invalidate()
    except Exception as exc:
        logger.warning("Could not invalidate resolver index: %s", exc)
    plane.history_repo.mark_data_edit_undone(edit.id)
    _record_activity(
        plane,
        "undo",
        f"Undid data edit #{edit.id} ({edit.summary})",
        {
            "data_edit_id": edit.id,
            "operation": "codebook.edit",
            "target": edit.target,
            "revision": updated.revision,
        },
        affected=AffectedEvent({"codebook_ids": [entry_id]}),
    )
    return {
        "data_edit_id": edit.id,
        "kind": "data_edit",
        "operation": "codebook.edit",
        "target": edit.target,
        "undone": True,
        "revision": updated.revision,
    }


def _undo_codebook_delete(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    """Restore a deleted codebook entry from its capture snapshot.

    Unlike edit undo, there is no revision token to spend: the row is gone.
    The stack rule here is identity occupancy — if another entry now holds
    the deleted entry's canonical name or TMDB id, restoring would collide
    on a UNIQUE column, so the undo refuses and names the occupant. On
    success the entry returns under a NEW entry id (AUTOINCREMENT ids are
    never reused); the result reports both ids so the caller can re-target.
    """
    snapshot = (edit.inverse or {}).get("entry")
    if not isinstance(snapshot, dict) or not snapshot.get("canonical_name"):
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} (codebook.delete) has no usable inverse entry snapshot.",
            code="operational",
        )
    repo = plane.actress_repo
    occupant = repo.get_by_name(str(snapshot["canonical_name"]))
    if occupant is not None:
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} (codebook.delete) cannot restore "
            f"{snapshot['canonical_name']!r}: an entry with that name already exists "
            f"(entry_id {occupant.id}).",
            code="operational",
        )
    tmdb_id = snapshot.get("tmdb_id")
    if tmdb_id is not None:
        occupant = repo.get_by_tmdb_id(int(tmdb_id))
        if occupant is not None:
            raise ControlPlaneError(
                f"undo: data edit #{edit.id} (codebook.delete) cannot restore "
                f"{snapshot['canonical_name']!r}: TMDB id {tmdb_id} now belongs to "
                f"{occupant.canonical_name!r} (entry_id {occupant.id}).",
                code="operational",
            )
    restored = repo.upsert(_codebook_model_from_snapshot(snapshot))
    try:
        plane.engine.resolver.invalidate()
    except Exception as exc:
        logger.warning("Could not invalidate resolver index: %s", exc)
    plane.history_repo.mark_data_edit_undone(edit.id)
    _record_activity(
        plane,
        "undo",
        f"Undid data edit #{edit.id} ({edit.summary})",
        {
            "data_edit_id": edit.id,
            "operation": "codebook.delete",
            "target": edit.target,
            "restored_entry_id": restored.id,
        },
        affected=AffectedEvent({"codebook_ids": [restored.id] if restored.id is not None else []}),
    )
    return {
        "data_edit_id": edit.id,
        "kind": "data_edit",
        "operation": "codebook.delete",
        "target": edit.target,
        "undone": True,
        "revision": restored.revision,
        "restored_entry_id": restored.id,
    }


def _undo_template_name(edit: DataEditModel) -> str:
    kind, _, name = edit.target.partition(":")
    if kind != "template" or not name:
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} has a corrupt target {edit.target!r} — cannot apply inverse.",
            code="operational",
        )
    return name


def _undo_template_stack_hint(plane: ControlPlane, edit: DataEditModel) -> str:
    """The 'undo #N first' hint shared by the template out-of-order refusals."""
    newer = plane.history_repo.newer_data_edit_for(edit.target, str(edit.revision_after))
    if newer is not None:
        return (
            f" Undo data edit #{newer.id} ({newer.operation}) first — undo is a stack per record, not a time machine."
        )
    return (
        " No newer undoable data edit found: the preset changed outside the edit "
        "stack (e.g. a direct GUI edit) — re-read and resolve it by hand."
    )


def _undo_template_edit(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    name = _undo_template_name(edit)
    old_pattern = (edit.inverse or {}).get("pattern")
    if not isinstance(old_pattern, str) or not old_pattern.strip():
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} (template.edit) has no usable inverse pattern.",
            code="operational",
        )
    try:
        # The SHA-256 token is content-derived: restoring the old pattern
        # restores the old token naturally, through the same checked choke
        # point as the forward edit (expected = revision_after).
        preset, _, _ = _checked_template_write(
            plane,
            name=name,
            expected_revision=str(edit.revision_after),
            new_pattern=old_pattern,
            must_not_exist=False,
        )
    except RevisionMismatchError as exc:
        hint = _undo_template_stack_hint(plane, edit)
        raise RevisionMismatchError(
            f"undo: data edit #{edit.id} (template.edit) is not the top of the preset's edit stack: "
            f"its inverse expects revision {str(edit.revision_after)!r}, "
            f"but the preset is at {exc.current_revision!r}." + hint,
            current_revision=exc.current_revision,
            current_values=exc.current_values,
        ) from None
    plane.history_repo.mark_data_edit_undone(edit.id)
    _record_activity(
        plane,
        "undo",
        f"Undid data edit #{edit.id} ({edit.summary})",
        {
            "data_edit_id": edit.id,
            "operation": "template.edit",
            "target": edit.target,
            "revision": preset["revision"],
        },
        affected=AffectedEvent({"templates": [name]}),
    )
    return {
        "data_edit_id": edit.id,
        "kind": "data_edit",
        "operation": "template.edit",
        "target": edit.target,
        "undone": True,
        "revision": preset["revision"],
    }


def _undo_template_add(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    inverse = edit.inverse or {}
    raw_name = inverse.get("name")
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() else _undo_template_name(edit)
    presets = _all_presets(plane)
    pattern = presets.get(name)
    if pattern is None or name in FACTORY_PRESETS:
        raise NotFoundError(
            f"undo: data edit #{edit.id} (template.add) — preset {name!r} no longer exists; nothing to remove."
        )
    # _remove_custom_template has no revision check by design, so the undo
    # computes the CURRENT preset SHA itself and compares it against the
    # captured revision_after first: a mismatch means the preset was edited
    # after creation (there is a template.edit row to undo first, per the
    # stack rule) and removing it anyway would silently delete newer content.
    current_sha = _template_revision(name, pattern)
    if not hmac.compare_digest(current_sha, str(edit.revision_after)):
        hint = _undo_template_stack_hint(plane, edit)
        raise RevisionMismatchError(
            f"undo: data edit #{edit.id} (template.add) cannot remove preset {name!r}: "
            "its current content does not match the captured post-add revision." + hint,
            current_revision=current_sha,
            current_values={
                "name": name,
                "pattern": pattern,
                "revision": current_sha,
                "source": "custom",
            },
        )
    _remove_custom_template(plane, name)
    plane.history_repo.mark_data_edit_undone(edit.id)
    _record_activity(
        plane,
        "undo",
        f"Undid data edit #{edit.id} ({edit.summary})",
        {"data_edit_id": edit.id, "operation": "template.add", "target": edit.target},
        affected=AffectedEvent({"templates": [name]}),
    )
    return {
        "data_edit_id": edit.id,
        "kind": "data_edit",
        "operation": "template.add",
        "target": edit.target,
        "undone": True,
    }


def _undo_template_delete(plane: ControlPlane, edit: DataEditModel) -> Dict[str, Any]:
    """Restore a deleted preset from its captured inverse (Phase 1d).

    Refuses when the name is now taken — factory or custom — naming the
    occupant's source, exactly like the codebook-delete undo: undo must
    never silently overwrite a newer preset.
    """
    name = _undo_template_name(edit)
    inverse = edit.inverse or {}
    pattern = inverse.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} (template.delete) has no usable inverse pattern.",
            code="operational",
        )
    presets = _all_presets(plane)
    if name in presets:
        source = "factory" if name in FACTORY_PRESETS else "custom"
        raise ControlPlaneError(
            f"undo: data edit #{edit.id} (template.delete) cannot restore preset {name!r}: "
            f"a {source} preset with that name already exists.",
            code="usage",
        )
    preset, _, _ = _checked_template_write(
        plane,
        name=name,
        expected_revision=None,
        new_pattern=pattern,
        must_not_exist=True,
    )
    plane.history_repo.mark_data_edit_undone(edit.id)
    _record_activity(
        plane,
        "undo",
        f"Undid data edit #{edit.id} ({edit.summary})",
        {"data_edit_id": edit.id, "operation": "template.delete", "target": edit.target},
        affected=AffectedEvent({"templates": [name]}),
    )
    return {
        "data_edit_id": edit.id,
        "kind": "data_edit",
        "operation": "template.delete",
        "target": edit.target,
        "undone": True,
        "revision": preset["revision"],
    }


# ---------------------------------------------------------------------------
# Read operations: probe, resolve, enrich, history, codebook lookup
# ---------------------------------------------------------------------------


def op_probe(
    cp: ControlPlane,
    files: Sequence[str],
    recursive: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Media inspection for files: resolution, duration, HDR class. Read-only.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    filepaths = _expand_files(files, recursive=recursive)
    if not filepaths:
        raise NotFoundError("No video files found in the given paths.")
    with targeted_plane(cp, instance_id) as plane:
        results = []
        for fp in filepaths:
            try:
                probed = plane.inspector.probe_media(fp, extract_thumbnail=False)
                results.append(
                    {
                        "filepath": fp,
                        "media_info": dict(probed.media_info),
                        "warnings": list(probed.warnings),
                        "ffprobe_missing": probed.ffprobe_missing,
                        "ffmpeg_missing": probed.ffmpeg_missing,
                    }
                )
            except Exception as exc:
                results.append({"filepath": fp, "error": str(exc)})
        return {"files": results}


def op_resolve_actress(
    cp: ControlPlane,
    names: Sequence[str],
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve performer names to Actress Codes via the single rulebook.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    with targeted_plane(cp, instance_id) as plane:
        resolver = plane.engine.resolver
        resolved = []
        for name in names:
            try:
                r = resolver.resolve(name)
                resolved.append(
                    {
                        "name": name,
                        "code": r.code,
                        "canonical_name": r.canonical_name,
                        "tmdb_person_id": r.tmdb_person_id,
                    }
                )
            except Exception as exc:
                resolved.append({"name": name, "error": str(exc)})
        return {"resolved": resolved}


def op_enrich_movie(
    cp: ControlPlane,
    query: str,
    year: Optional[str] = None,
    limit: int = 5,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Movie Enrichment via TmdbClient: cache-first, then network search.

    Read-only with respect to the library — it only reads/writes the TMDB
    cache, never user files. Uses the client directly (not the Qt-bound
    MovieEnrichment coordinator). ``instance_id`` targets another live
    instance's data dir (default: this process's startup data dir).
    """
    query = (query or "").strip()
    if not query:
        raise ControlPlaneError("Provide a movie title to search for.", code="usage")
    with targeted_plane(cp, instance_id) as plane:
        client = plane.tmdb_client
        cached = client.find_movie_by_title(query, year)
        if cached:
            return {"source": "cache", "query": query, "movie": cached}
        if not client.has_token():
            raise ControlPlaneError(
                "No TMDB token or Worker URL configured and no cached movie found. "
                "Set the token in the GUI (TMDB token dialog) or via the OS keyring first.",
                code="no_token",
            )
        try:
            results = client.search_media(query)[: max(1, limit)]
        except Exception as exc:
            raise ControlPlaneError(f"TMDB search failed: {exc}")
        if results:
            try:
                client.save_movie(results[0])
            except Exception as exc:
                logger.warning("Could not cache top movie result: %s", exc)
        return {"source": "network", "query": query, "results": results}


def op_history(
    cp: ControlPlane,
    limit: int = 50,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """List recorded rename batches, most recent first. Read-only.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    with targeted_plane(cp, instance_id) as plane:
        batches = plane.history_repo.get_all_batches(limit=max(1, limit), chronological=False)
        return {
            "batches": [
                {
                    "id": b.id,
                    "timestamp": b.timestamp,
                    "total_files": b.total_files,
                    "strategy_used": b.strategy_used,
                    "is_undone": b.is_undone,
                    "undone_at": b.undone_at,
                }
                for b in batches
            ]
        }


def _actress_entry_dict(model: ActressModel) -> Dict[str, Any]:
    """Agent-facing codebook entry: the model dict plus the primary key.

    The ``id`` is added here — not on ``ActressModel.to_dict()`` — because
    the GUI's Actress Manager dirty-checks its working set against the repo
    shape, and an extra key synced into it would permanently trip the
    "staged edits" guard. Agents need the id as the ``entry_id`` addressing
    token for Phase 6's ``codebook.edit`` (alongside the ``revision`` token).
    """
    return {**model.to_dict(), "id": model.id}


def op_codebook_lookup(
    cp: ControlPlane,
    query: str,
    limit: int = 20,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Look up Actress Codebook entries by name prefix. Read-only.

    Each entry carries its integer ``revision`` (the staleness token for
    ``codebook.edit``) and its ``id`` (the ``entry_id`` addressing token).

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    query = (query or "").strip()
    if not query:
        raise ControlPlaneError("Provide a name or prefix to look up.", code="usage")
    with targeted_plane(cp, instance_id) as plane:
        models = plane.actress_repo.search_prefix(query, limit=max(1, limit))
        exact = plane.actress_repo.get_by_name(query)
        seen = set()
        entries = []
        for m in ([exact] if exact else []) + list(models):
            if m is None or m.id in seen:
                continue
            seen.add(m.id)
            entries.append(_actress_entry_dict(m))
        return {"query": query, "entries": entries}


def op_codebook_add(
    cp: ControlPlane,
    name: str,
    code: str,
    aliases: Sequence[str] = (),
    tmdb_id: Optional[int] = None,
    profile_path: Optional[str] = None,
    tags: Sequence[str] = (),
    is_favorite: bool = False,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Add an Actress Codebook entry. Writes state: requires confirmed=True.

    ``tags``/``is_favorite`` join the payload in Phase 1b so the Actress
    Manager dialog's new entries keep the tags and favourite flag staged
    in the dialog; the original add shape (name/code/aliases/tmdb_id) is
    unchanged for existing callers.

    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "codebook add")
        name = (name or "").strip()
        code = (code or "").strip().upper()
        if not name or not code:
            raise ControlPlaneError("Both --name and --code are required.", code="usage")
        if not _CODE_RE.match(code):
            raise ControlPlaneError(
                f"Invalid actress code {code!r}: expected HN<number> or TMDB<number> (e.g. HN42, TMDB53975).",
                code="usage",
            )
        model = plane.actress_repo.upsert(
            ActressModel(
                canonical_name=name,
                code=code,
                aliases=[a.strip() for a in aliases if a.strip()],
                tmdb_id=tmdb_id,
                profile_path=profile_path,
                tags=[a.strip() for a in tags if a.strip()],
                is_favorite=bool(is_favorite),
            )
        )
        # The resolver derives its index from the repo; invalidate so this
        # process sees the new entry immediately.
        try:
            plane.engine.resolver.invalidate()
        except Exception as exc:
            logger.warning("Could not invalidate resolver index: %s", exc)
        _record_activity(
            plane,
            "codebook_add",
            f"Added codebook entry '{name}' ({code})",
            {"name": name, "code": code, "tmdb_id": tmdb_id},
            affected=AffectedEvent({"codebook_ids": [model.id]}) if model.id is not None else AffectedEvent(),
        )
        return {"added": _actress_entry_dict(model)}


# ---------------------------------------------------------------------------
# Phase 5 read tools + revision helpers
# ---------------------------------------------------------------------------


def _json_revision(obj: Any) -> str:
    """SHA-256 hex of the canonical JSON encoding of ``obj``.

    The staleness token for JSON/file-backed editable data (templates,
    settings, saved plans): stable for identical content, different for any
    change — and immune to the sub-second collisions a bare ``updated_at``
    timestamp suffers under rapid tool calls. Agents acquire it here in
    Phase 5 and spend it in Phase 6's revision-checked edits.
    """
    canonical = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def op_tmdb_cache(
    cp: ControlPlane,
    query: Optional[str] = None,
    limit: int = 100,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Cached TMDB actress/movie entries — what the resolver would hit. Read-only.

    People (``tmdb_person``) and movies (``tmdb_movie``) from the TMDB cache
    SQLite file. ``query`` prefix-filters people by name/alias and
    substring-filters movies by title; without it the whole cache is listed
    (capped at ``limit`` per section). The TMDB cache is a read-through cache,
    not agent-editable data, so entries carry NO revision token — document why:
    agents can never write it, so there is no staleness to guard against.
    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    query = (query or "").strip()
    limit = max(1, limit)
    with targeted_plane(cp, instance_id) as plane:
        cache = plane.tmdb_client.cache
        if query:
            people = cache.search_prefix(query, limit=limit)
            movies = cache.search_cached_movies(query, limit=limit)
        else:
            people = cache.all_records()[:limit]
            movies = cache.all_movies()[:limit]
        return {
            "query": query or None,
            "limit": limit,
            "people": people,
            "movies": movies,
            # Counts of RETURNED entries (limit-sliced), not cache totals.
            "returned": {"people": len(people), "movies": len(movies)},
        }


def op_templates_detail(cp: ControlPlane, instance_id: Optional[str] = None) -> Dict[str, Any]:
    """Full naming-preset definitions: name, pattern, factory/custom, revision. Read-only.

    The existing ``templates`` tool lists presets; this one returns each
    preset's full definition plus a revision per preset (SHA-256 of its
    canonical ``{"name", "pattern"}``) and one whole-set revision — the
    staleness token Phase 6's ``template.edit`` will check. Stable for
    identical content: same presets, same hashes.
    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    with targeted_plane(cp, instance_id) as plane:
        presets = _all_presets(plane)
        factory = set(FACTORY_PRESETS)
        entries = []
        for name in sorted(presets):
            pattern = presets[name]
            entries.append(
                {
                    "name": name,
                    "pattern": pattern,
                    "source": "factory" if name in factory else "custom",
                    "revision": _json_revision({"name": name, "pattern": pattern}),
                }
            )
        whole = {name: presets[name] for name in sorted(presets)}
        return {
            "active": _active_preset_name(plane),
            "presets": entries,
            "revision": _json_revision(whole),
        }


def op_settings_read(cp: ControlPlane, instance_id: Optional[str] = None) -> Dict[str, Any]:
    """Current settings — READ ONLY. No ``settings.edit`` will ever exist.

    Goes through the existing :class:`SettingsStore` (no new settings
    machinery); a corrupt file falls back to defaults exactly like the GUI.
    ``revision`` is the SHA-256 of the canonical settings content. Per the
    locked decisions, settings stay GUI-only — this tool exists so agents can
    read what the GUI currently does (active preset, collision strategy…).
    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    with targeted_plane(cp, instance_id) as plane:
        data = SettingsStore(plane.settings_path).load().to_dict()
        return {"settings": data, "revision": _json_revision(data)}


def op_plans_saved(cp: ControlPlane, instance_id: Optional[str] = None) -> Dict[str, Any]:
    """Saved plan files in the data dir's plan store. Read-only.

    Lists each ``*.json`` plan file with its size, mtime, and SHA-256
    ``revision`` (the staleness token for the plan's content). Plan contents
    are NEVER parsed or validated here — that is plan-load's job.
    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    with targeted_plane(cp, instance_id) as plane:
        entries = []
        if plane.plans_dir.is_dir():
            paths = sorted(
                plane.plans_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for path in paths:
                try:
                    raw = path.read_bytes()
                    stat = path.stat()
                except OSError:
                    continue
                entries.append(
                    {
                        "plan_id": path.stem,
                        "filename": path.name,
                        "size_bytes": stat.st_size,
                        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                        "revision": hashlib.sha256(raw).hexdigest(),
                    }
                )
        return {"plans": entries, "count": len(entries)}


# ---------------------------------------------------------------------------
# Phase 6 data edit tools + undo capture
# ---------------------------------------------------------------------------


#: SHA-256 hex staleness tokens (templates): 64 lowercase hex chars.
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def _require_int_revision(value: Any, what: str) -> int:
    """Validate an integer staleness token (clips, codebook). Never coerced:
    a tampered non-integer token is a clean usage error, not a crash."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ControlPlaneError(
            f"{what}: expected_revision must be an integer revision token (from "
            f"clips.list / codebook_lookup), got {value!r}.",
            code="usage",
        )
    return value


def _require_sha_revision(value: Any, what: str) -> str:
    """Validate a SHA-256 staleness token (templates)."""
    if not isinstance(value, str) or not _SHA_RE.match(value):
        raise ControlPlaneError(
            f"{what}: expected_revision must be the 64-char SHA-256 revision from templates.detail, got {value!r}.",
            code="usage",
        )
    return value.lower()


def _revision_mismatch(
    what: str,
    expected: Any,
    *,
    current_revision: Optional[Any],
    current_values: Dict[str, Any],
) -> RevisionMismatchError:
    """Build the agent-facing mismatch error, echoing current values for retry."""
    if current_revision is None:
        return RevisionMismatchError(
            f"{what}: the target no longer exists — it was removed between your read and this edit.",
            current_revision=None,
            current_values={},
        )
    return RevisionMismatchError(
        f"{what}: expected_revision {expected!r} did not match the current revision "
        f"{current_revision!r} — the record changed since you read it. Re-read for the "
        "current values and retry; never blindly overwrite.",
        current_revision=current_revision,
        current_values=current_values,
    )


def _stale_to_mismatch(what: str, expected: Any, exc: StaleRevisionError) -> RevisionMismatchError:
    """Translate the repo layer's StaleRevisionError into the agent-facing error."""
    current = exc.current
    if current is None:
        return _revision_mismatch(what, expected, current_revision=None, current_values={})
    values = current.to_dict() if hasattr(current, "to_dict") else {}
    return _revision_mismatch(what, expected, current_revision=values.get("revision"), current_values=values)


def _capture_data_edit(
    plane: ControlPlane,
    *,
    operation: str,
    target: str,
    revision_type: str,
    revision_before: Optional[str],
    revision_after: str,
    inverse: Dict[str, Any],
    forward: Dict[str, Any],
    summary: str,
    undo_restore: Optional[Callable[[], None]] = None,
    undo_group_id: Optional[str] = None,
) -> DataEditModel:
    """Record the inverse payload for one data edit (Phase 7's undo consumes it).

    Load-bearing, not observability: when the capture write fails, the edit is
    rolled back via ``undo_restore`` (the previous values, re-applied through
    the same revision-checked path) rather than left un-undoable. If the
    rollback itself fails, the error says so explicitly — the edit is applied
    but has no undo record, which must then be resolved by hand.
    """
    model = DataEditModel(
        operation=operation,
        target=target,
        revision_type=revision_type,
        revision_before=revision_before,
        revision_after=revision_after,
        inverse=inverse,
        forward=forward,
        summary=summary,
        actor=plane.actor,
        undo_group_id=undo_group_id,
    )
    try:
        return plane.history_repo.record_data_edit(model)
    except Exception as exc:
        note = f"undo-capture failed ({exc})"
        if undo_restore is not None:
            try:
                undo_restore()
            except Exception as rb_exc:
                raise ControlPlaneError(
                    f"{operation}: {note}; automatic rollback ALSO failed ({rb_exc}) — "
                    "the edit is applied but has no undo record; resolve it by hand.",
                    code="operational",
                ) from None
            raise ControlPlaneError(
                f"{operation}: {note}; the edit was rolled back, so no un-undoable state remains.",
                code="operational",
            ) from None
        raise ControlPlaneError(f"{operation}: {note}.", code="operational") from None


# ---------------------------------------------------------------------------
# clips.list — read-only prerequisite for clip.edit
# ---------------------------------------------------------------------------


def op_clips_list(
    cp: ControlPlane,
    path_filter: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Agent-facing Clip Record read: the token-acquisition path for ``clip.edit``.

    Returns clip records with their immutable ``clip_id``, current path, title,
    year, file ``size_bytes``/``mtime``, their integer ``revision`` — the
    staleness token a ``clip.edit`` call must spend — plus each record's stable
    ``record_id``. Filterable by path substring, pageable via limit/offset.
    Read-only: never requires confirmation and never writes. ``instance_id``
    targets another live instance's data dir (default: this process's startup
    data dir).
    """
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ControlPlaneError(f"clips.list: limit must be an integer, got {limit!r}.", code="usage")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ControlPlaneError(f"clips.list: offset must be a non-negative integer, got {offset!r}.", code="usage")
    limit = max(1, min(limit, 1000))
    needle = (path_filter or "").strip() or None
    with targeted_plane(cp, instance_id) as plane:
        records = plane.clip_repo.list_records(path_substring=needle, limit=limit, offset=offset)
        total = plane.clip_repo.count_records(path_substring=needle)
        return {
            "clips": [r.to_dict() for r in records],
            "count": len(records),
            "total": total,
            "limit": limit,
            "offset": offset,
        }


def _resolve_clip_record(
    plane: ControlPlane,
    *,
    clip_id: Optional[str] = None,
    path: Optional[str] = None,
    operation: str,
) -> ClipRecordModel:
    """Address one Clip Record by immutable Clip ID XOR current path.

    The shared addressing rulebook for ``clip.get`` and ``clip.publish``: an
    ID lookup is a direct unique-key query (no filename is parsed and the path
    does not have to exist); a path lookup keeps the historical path-keyed
    behaviour (normalised, case-folded where the filesystem is). ``operation``
    names the caller for error messages. Raises on ambiguous addressing, a
    malformed ID, or a missing record — never returns None.
    """
    if (clip_id is None) == (path is None):
        raise ControlPlaneError(
            f"{operation}: address the record with exactly one of 'clip_id' or 'path'.",
            code="usage",
        )
    if clip_id is not None:
        normalized = clip_identity.normalize_clip_id(clip_id)
        if normalized is None:
            raise ControlPlaneError(
                f"{operation}: {clip_id!r} is not a Clip ID (expected 'cr_' plus ten Crockford Base32 chars).",
                code="usage",
            )
        record = plane.clip_repo.get_by_clip_id(normalized)
        identity = f"clip_id {normalized}"
    else:
        wanted = str(path).strip()
        if not wanted:
            raise ControlPlaneError(f"{operation}: 'path' must be a non-empty path.", code="usage")
        record = plane.clip_repo.get_by_path(wanted)
        identity = f"path {wanted!r}"
    if record is None:
        raise NotFoundError(f"{operation}: no clip record for {identity}.")
    return record


def op_clip_get(
    cp: ControlPlane,
    *,
    clip_id: Optional[str] = None,
    path: Optional[str] = None,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Read one Clip Record by immutable Clip ID XOR current path.

    A Clip ID lookup is a direct unique-key query — no filename is parsed and
    the path does not have to exist. A path lookup keeps the historical
    path-keyed behaviour (normalised, case-folded where the filesystem is).
    Read-only: works in read-only mode and never requires confirmation.
    ``instance_id`` targets another live instance's data dir exactly like
    ``clips.list``.
    """
    with targeted_plane(cp, instance_id) as plane:
        record = _resolve_clip_record(plane, clip_id=clip_id, path=path, operation="clip.get")
        return {"clip": record.to_dict()}


# ---------------------------------------------------------------------------
# clip.edit
# ---------------------------------------------------------------------------


#: Agent-facing ``clip.edit`` field names -> ``clip_records`` columns.
#:
#: - ``title``       -> ``movie_title``: the clip's title.
#: - ``year``        -> ``year``: release year.
#: - ``cast``        -> ``cast_json``: performer names (or codes); each entry is
#:                      resolved through the ActressResolver — the same rulebook
#:                      as the GUI's recorder — into {code, name,
#:                      tmdb_person_id}. Unresolvable entries keep a visible gap
#:                      (empty code), never silently dropped. Full
#:                      {code, name, tmdb_person_id} dicts pass through
#:                      verbatim (the undo inverse's form).
#: - ``manual_name`` -> ``filename``: the manually-assigned display name for the
#:                      clip. The on-disk path stays the record's identity and
#:                      is never editable here.
#: - ``source``      -> ``source``: the canonical source tag (``WEB-DL``, etc.).
#: - ``scene``       -> ``scene_tag``: the clip's scene/song marker.
#: - ``resolution``  -> ``resolution``: the probed resolution label.
#: - ``media_format`` -> ``media_format``: ``SDR`` / ``HDR10`` / ``DoVi``.
#: - ``duration``    -> ``duration``: the display duration (``04:53``).
#: - ``tmdb_movie_id`` -> ``tmdb_movie_id``: the selected TMDB movie/tv id.
#: - ``media_type``  -> ``media_type``: ``movie`` / ``tv`` / empty.
#: - ``content_type`` -> ``content_type``: ``movie`` / ``tv`` / ``other``.
_CLIP_EDIT_FIELDS = {
    "title": "movie_title",
    "year": "year",
    "cast": "cast_json",
    "manual_name": "filename",
    "source": "source",
    "scene": "scene_tag",
    "resolution": "resolution",
    "media_format": "media_format",
    "duration": "duration",
    "tmdb_movie_id": "tmdb_movie_id",
    "media_type": "media_type",
    "content_type": "content_type",
}


def _resolve_cast_member(plane: ControlPlane, raw: Any) -> CastMember:
    """Resolve one cast entry through the shared rulebook (mirrors ClipRecorder).

    Entries are performer names/codes (strings) — or full
    ``{code, name, tmdb_person_id}`` dicts, which are taken verbatim. The dict
    form is what the undo-capture inverse carries, so Phase 7's undo restores
    the exact previous cast instead of re-resolving names.
    """
    if isinstance(raw, dict):
        return CastMember(
            code=str(raw.get("code") or ""),
            name=str(raw.get("name") or ""),
            tmdb_person_id=raw.get("tmdb_person_id"),
        )
    text = str(raw or "").strip()
    if not text:
        raise ControlPlaneError(
            "clip.edit: cast entries must be non-empty strings (performer names or codes).",
            code="usage",
        )
    hit = plane.engine.resolver.resolve(text)
    if hit.code is not None:
        return CastMember(code=hit.code, name=hit.canonical_name, tmdb_person_id=hit.tmdb_person_id)
    # Visible gap, like the recorder: never silently drop the performer.
    return CastMember(code="", name=text, tmdb_person_id=None)


def op_clip_edit(
    cp: ControlPlane,
    *,
    src: Optional[str] = None,
    record_id: Optional[int] = None,
    expected_revision: Optional[int] = None,
    fields: Optional[Dict[str, Any]] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
    undo_group_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Edit a clip record's fields (title/year/cast/manual name plus metadata), revision-checked.

    Address the record by ``src`` path XOR ``record_id`` (the stable id from
    ``clips.list``). ``expected_revision`` is the integer token from
    ``clips.list``; a mismatch refuses with the current values echoed.
    ``fields`` maps agent-facing names (``title``, ``year``, ``cast``,
    ``manual_name``, ``source``, ``scene``, ``resolution``, ``media_format``,
    ``duration``, ``tmdb_movie_id``, ``media_type``, ``content_type``) to new
    values - ``cast`` is a list of performer names/codes.
    Destructive: requires ``confirmed=True``.

    No-delete enforcement (structural): there is no delete flag, the path
    identity is not editable, and a call that would leave the record with no
    title, year, cast, or manual name at all is rejected as a content wipe.
    Every edit also records a ``data_edit_history`` row (``kind="data_edit"``,
    schema v6) carrying the inverse payload (Phase 7's undo), and an activity
    event with ``affected={"paths": [...]}`` so the GUI's Phase 4 dispatch
    refreshes the clip table — with the stale badge + reload toast when the
    row has staged edits, never stomping the user's in-memory edits.
    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "clip.edit")
        if (src is None) == (record_id is None):
            raise ControlPlaneError(
                "clip.edit: address the record with exactly one of 'src' or 'record_id'.",
                code="usage",
            )
        fields = dict(fields or {})
        unknown = set(fields) - set(_CLIP_EDIT_FIELDS)
        if unknown:
            raise ControlPlaneError(
                f"clip.edit: unknown field(s) {sorted(unknown)}; editable: {sorted(_CLIP_EDIT_FIELDS)}.",
                code="usage",
            )
        if not fields:
            raise ControlPlaneError("clip.edit: no fields supplied — nothing to change.", code="usage")
        rev = _require_int_revision(expected_revision, "clip.edit")

        repo = plane.clip_repo
        if src is not None:
            if not str(src).strip():
                raise ControlPlaneError("clip.edit: 'src' must be a non-empty path.", code="usage")
            current = repo.get_by_path(str(src))
            identity = f"src {str(src)!r}"
        else:
            if isinstance(record_id, bool) or not isinstance(record_id, int):
                raise ControlPlaneError(
                    f"clip.edit: 'record_id' must be an integer (from clips.list), got {record_id!r}.",
                    code="usage",
                )
            current = repo.get_by_record_id(record_id)
            identity = f"record_id {record_id}"
        if current is None:
            raise NotFoundError(f"clip.edit: no clip record for {identity}. List records with 'clips.list' first.")

        # Validate + translate to columns; capture previous values for the inverse.
        column_updates: Dict[str, Any] = {}
        inverse_columns: Dict[str, Any] = {}
        inverse_fields: Dict[str, Any] = {}
        forward_fields: Dict[str, Any] = {}
        for name, value in fields.items():
            column = _CLIP_EDIT_FIELDS[name]
            if name == "cast":
                if not isinstance(value, (list, tuple)):
                    raise ControlPlaneError(
                        f"clip.edit: 'cast' must be a list of performer names/codes, got {value!r}.",
                        code="usage",
                    )
                members = [_resolve_cast_member(plane, entry) for entry in value]
                column_updates[column] = json.dumps([m.to_dict() for m in members], ensure_ascii=False)
                inverse_columns[column] = json.dumps([m.to_dict() for m in current.cast], ensure_ascii=False)
                inverse_fields[name] = [m.to_dict() for m in current.cast]
                forward_fields[name] = [m.to_dict() for m in members]
            elif name == "tmdb_movie_id":
                try:
                    value = validate_tmdb_id(value)
                except EnrichmentValidationError as exc:
                    raise ControlPlaneError(f"clip.edit: {exc}.", code="usage") from None
                column_updates[column] = value
                inverse_columns[column] = getattr(current, column)
                inverse_fields[name] = getattr(current, column)
                forward_fields[name] = value
            elif name in ("media_type", "content_type"):
                if not isinstance(value, str):
                    raise ControlPlaneError(f"clip.edit: {name!r} must be a string, got {value!r}.", code="usage")
                try:
                    value = validate_media_type(value) if name == "media_type" else validate_content_type(value)
                except EnrichmentValidationError as exc:
                    raise ControlPlaneError(f"clip.edit: {exc}.", code="usage") from None
                column_updates[column] = value
                inverse_columns[column] = getattr(current, column)
                inverse_fields[name] = getattr(current, column)
                forward_fields[name] = value
            else:
                if not isinstance(value, str):
                    raise ControlPlaneError(f"clip.edit: {name!r} must be a string, got {value!r}.", code="usage")
                if name == "source":
                    value = normalize_source(value)
                column_updates[column] = value
                inverse_columns[column] = getattr(current, column)
                inverse_fields[name] = getattr(current, column)
                forward_fields[name] = value

        # No-delete: a call that would leave the record with no descriptive
        # content at all is a content wipe — rejected, not executed.
        post = {
            "title": fields.get("title", current.movie_title),
            "year": fields.get("year", current.year),
            "cast": fields.get("cast", [m.to_dict() for m in current.cast]),
            "manual_name": fields.get("manual_name", current.filename),
        }
        if all(v == "" or v == [] or v == () for v in post.values()):
            raise ControlPlaneError(
                "clip.edit: refusing to wipe every editable field — that is a delete, "
                "and deletes are blocked in v1. Edit fields individually instead.",
                code="usage",
            )

        try:
            updated = repo.update_checked(current.path, rev, column_updates)
        except StaleRevisionError as exc:
            raise _stale_to_mismatch("clip.edit", rev, exc) from None

        summary = f"Edited clip '{current.filename or current.path}' ({', '.join(sorted(fields))})"
        edit_row = _capture_data_edit(
            plane,
            operation="clip.edit",
            target=path_key(current.path),
            revision_type="int",
            revision_before=str(current.revision),
            revision_after=str(updated.revision),
            inverse={"fields": inverse_fields},
            forward={"fields": forward_fields},
            summary=summary,
            undo_restore=lambda: repo.update_checked(current.path, updated.revision, inverse_columns),
            undo_group_id=undo_group_id,
        )
        _record_activity(
            plane,
            "clip.edit",
            summary,
            {
                "fields": sorted(fields),
                "revision_before": current.revision,
                "revision_after": updated.revision,
                "data_edit_id": edit_row.id,
            },
            affected=AffectedEvent({"paths": [current.path]}),
        )
        return {
            "edited": updated.to_dict(),
            "changed": sorted(fields),
            "revision": updated.revision,
            "revision_before": current.revision,
            "data_edit_id": edit_row.id,
        }


# ---------------------------------------------------------------------------
# clip.enrich - record-only metadata enrichment (proposal + explicit apply)
# ---------------------------------------------------------------------------


def _enrichment_targets(
    targets: Optional[Sequence[Any]],
    *,
    src: Optional[str],
    record_id: Optional[int],
    clip_id: Optional[str],
    tmdb_id: Optional[int],
    query: Optional[str],
    year: Optional[str],
    media_type: Optional[str],
    overrides: Optional[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Normalise the one-or-many addressing shape accepted by clip.enrich."""
    if targets is None:
        raw_targets: List[Any] = []
    elif isinstance(targets, (str, Mapping)):
        raw_targets = [targets]
    else:
        raw_targets = list(targets)
    if not raw_targets:
        single: Dict[str, Any] = {}
        if src is not None:
            single["src"] = src
        if record_id is not None:
            single["record_id"] = record_id
        if clip_id is not None:
            single["clip_id"] = clip_id
        if not single:
            raise ControlPlaneError(
                "clip.enrich: provide at least one target (src, record_id, clip_id, or targets).",
                code="usage",
            )
        raw_targets = [single]

    defaults: Dict[str, Any] = {}
    for key, value in (
        ("tmdb_id", tmdb_id),
        ("query", query),
        ("year", year),
        ("media_type", media_type),
    ):
        if value is not None and value != "":
            defaults[key] = value

    normalised: List[Dict[str, Any]] = []
    for raw in raw_targets:
        if isinstance(raw, str):
            item: Dict[str, Any] = {"src": raw}
        elif isinstance(raw, Mapping):
            item = dict(raw)
        else:
            raise ControlPlaneError(
                "clip.enrich: each target must be a path or an object with src/record_id/clip_id.",
                code="usage",
            )
        for key, value in defaults.items():
            item.setdefault(key, value)
        merged_overrides: Dict[str, Any] = dict(overrides or {})
        per_target = item.get("overrides")
        if per_target is not None:
            if not isinstance(per_target, Mapping):
                raise ControlPlaneError("clip.enrich: each target's 'overrides' must be an object.", code="usage")
            merged_overrides.update(per_target)
        if merged_overrides:
            item["overrides"] = merged_overrides
        normalised.append(item)
    return normalised


def op_clip_enrich(
    cp: ControlPlane,
    *,
    targets: Optional[Sequence[Any]] = None,
    src: Optional[str] = None,
    record_id: Optional[int] = None,
    clip_id: Optional[str] = None,
    tmdb_id: Optional[int] = None,
    query: Optional[str] = None,
    year: Optional[str] = None,
    media_type: Optional[str] = None,
    overrides: Optional[Mapping[str, Any]] = None,
    apply: bool = False,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Batch-first, record-only enrichment for one or more clips.

    ``apply=False`` (the default) is read-only: it returns proposals with
    current/proposed values, transient provenance, candidates, and warnings.
    ``apply=True`` is a separate, explicit mutation: it requires
    ``confirmed=True``, re-reads every record, and refuses any proposal whose
    exact revision has moved. The batch is best-effort per clip - one stale or
    ambiguous item never blocks the others - and each successful item is
    committed through the existing ``clip.edit`` choke so its data-edit undo
    record and activity event are preserved.

    There is deliberately no refresh operation here: project/recovery
    reconciliation is the GUI's job, and no MCP refresh tool is exposed.
    """
    with targeted_plane(cp, instance_id) as plane:
        if apply:
            _require_writable(plane, confirmed, "clip.enrich")
        raw_targets = _enrichment_targets(
            targets,
            src=src,
            record_id=record_id,
            clip_id=clip_id,
            tmdb_id=tmdb_id,
            query=query,
            year=year,
            media_type=media_type,
            overrides=overrides,
        )
        enrichment = ClipEnrichment(
            plane.clip_repo,
            tmdb_client=plane.tmdb_client,
            probe=plane.inspector.get_media_info,
            actress_resolver=plane.engine.resolver,
        )
        proposals = enrichment.propose(raw_targets)

        if not apply:
            return {
                "applied": False,
                "count": len(proposals),
                "proposals": [proposal.to_dict() for proposal in proposals],
            }

        def commit(record: ClipRecordModel, fields: Dict[str, Any], expected: int) -> Optional[ClipRecordModel]:
            # Nested dispatch (§B.6): inherit the ambient context — the
            # top-level enrich attestation when dispatched, or the
            # context the apply block sets from this op's own invocation
            # when called directly. The op-level ``confirmed`` is taken
            # from that same inherited context, never asserted here: the
            # closure must not grant what the outer call did not.
            from dispatcher import current_context as _cc
            from dispatcher import dispatch as _dispatch

            _outer = _cc()
            _confirmed = _outer.confirmed if _outer is not None else False
            if record.record_id is not None:
                _dispatch(
                    plane,
                    op_clip_edit,
                    record_id=record.record_id,
                    expected_revision=expected,
                    fields=fields,
                    confirmed=_confirmed,
                )
                return plane.clip_repo.get_by_record_id(record.record_id)
            _dispatch(
                plane,
                op_clip_edit,
                src=record.path,
                expected_revision=expected,
                fields=fields,
                confirmed=_confirmed,
            )
            return plane.clip_repo.get_by_path(record.path)

        # When this op runs outside the dispatcher (a direct call), its
        # nested commits still need an ambient context to inherit: set
        # one from this invocation's own attestation for the apply
        # block only. When dispatched, the ambient context already
        # exists and is left untouched (inheritance, not re-gating).
        from dispatcher import ambient_context as _ambient_context
        from dispatcher import current_context as _current_context

        _ambient = _current_context()
        results = None
        if _ambient is None:
            from dispatcher import RequestContext as _RequestContext

            _apply_ctx = _RequestContext(
                actor=plane.actor,
                surface={"cli": "cli", "mcp": "mcp", "user": "gui"}.get(plane.actor, "cli"),
                confirmed=confirmed,
                read_only=plane.read_only,
                instance_id=instance_id,
                op_id="clip_enrich",
            )
            with _ambient_context(_apply_ctx):
                results = enrichment.apply(proposals, commit=commit)
        else:
            results = enrichment.apply(proposals, commit=commit)
        applied = [result for result in results if result.status == "applied"]
        if applied:
            _record_activity(
                plane,
                "clip.enrich",
                f"Enriched {len(applied)} clip(s) ({sum(len(r.changed_fields) for r in applied)} field(s))",
                {
                    "count": len(applied),
                    "fields": sorted({field for result in applied for field in result.changed_fields}),
                },
                affected=AffectedEvent(
                    {
                        "paths": [result.path for result in applied if result.path],
                        "clip_ids": [result.clip_id for result in applied if result.clip_id],
                    }
                ),
            )
        return {
            "applied": True,
            "count": len(proposals),
            "applied_count": len(applied),
            "proposals": [proposal.to_dict() for proposal in proposals],
            "results": [result.to_dict() for result in results],
        }


# ---------------------------------------------------------------------------
# clip.publish
# ---------------------------------------------------------------------------


def _publish_one(record: ClipRecordModel, library: str) -> "library_publisher.PublishResult":
    """Publish one record and turn any exception into an error result."""
    try:
        return library_publisher.publish_clip_record(record, library)
    except Exception as exc:
        return library_publisher.PublishResult(
            clip_id=record.clip_id or "",
            published=False,
            reason="error",
            error=str(exc),
        )


def op_clip_publish(
    cp: ControlPlane,
    *,
    clip_id: Optional[str] = None,
    path: Optional[str] = None,
    all_clips: bool = False,
    library_path: Optional[str] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Publish one Clip Record, or every Clip Record, to the library (best-effort).

    Address one record by immutable ``clip_id`` XOR current ``path``, exactly
    like ``clip.get``; pass ``all_clips=True`` to publish every record. The
    selectors and ``all_clips`` are mutually exclusive. ``library_path`` is the
    V.FaP ``catalogue.sqlite`` file; when it is missing or empty the publish is
    a no-op that reports ``reason="no_library_configured"`` and writes nothing.

    Publishing is idempotent: the same record published twice yields one title
    and one scene. A legacy scene (same path, no Clip ID yet) adopts the ID;
    a path already carrying a *different* Clip ID is skipped and reported,
    never merged. A failed publish is recorded as activity and returned as
    ``reason="error"`` — it never raises, so it can never fail a rename.

    The one-record result keeps its historical shape. ``all_clips`` returns a
    summary plus a ``results`` list in record order, and records one summary
    activity event rather than one event per record.

    Destructive (it writes the library): requires ``confirmed=True`` and is
    blocked in read-only mode, like every other mutation. ``instance_id``
    targets another live instance's data dir exactly like ``clips.list``.
    """
    with targeted_plane(cp, instance_id) as plane:
        # F-006: writability is checked after instance targeting, like every
        # other mutating op — an unconfirmed call with an unknown instance_id
        # raises not_found (not confirmation_required).
        _require_writable(plane, confirmed, "clip.publish")
        library = str(library_path).strip() if library_path else ""

        if all_clips:
            if clip_id is not None or path is not None:
                raise ControlPlaneError(
                    "clip.publish: use 'all_clips' OR one of 'clip_id'/'path', not both.",
                    code="usage",
                )
            records = plane.clip_repo.get_all()
            if not library:
                return {
                    "all_clips": True,
                    "reason": "no_library_configured",
                    "total": len(records),
                    "published": 0,
                    "conflicts": 0,
                    "errors": 0,
                    "results": [],
                }

            results = [_publish_one(record, library) for record in records]
            published_count = sum(1 for result in results if result.published)
            conflict_count = sum(1 for result in results if result.reason == "conflict")
            error_count = sum(1 for result in results if result.reason == "error")
            if records:
                summary = (
                    f"Publish all: {published_count} published, "
                    f"{conflict_count} conflict(s), {error_count} error(s) "
                    f"across {len(records)} clip(s)"
                )
                _record_activity(
                    plane,
                    "clip.publish",
                    summary,
                    {
                        "all_clips": True,
                        "library": library,
                        "total": len(records),
                        "published": published_count,
                        "conflicts": conflict_count,
                        "errors": error_count,
                    },
                    affected=AffectedEvent(
                        {
                            "clip_ids": [record.clip_id for record in records if record.clip_id],
                            "paths": [record.path for record in records if record.path],
                        }
                    ),
                )
            return {
                "all_clips": True,
                "total": len(records),
                "published": published_count,
                "conflicts": conflict_count,
                "errors": error_count,
                "results": [result.to_dict() for result in results],
            }

        record = _resolve_clip_record(plane, clip_id=clip_id, path=path, operation="clip.publish")
        if not library:
            return library_publisher.PublishResult(
                clip_id=record.clip_id or "",
                published=False,
                reason="no_library_configured",
            ).to_dict()

        result = _publish_one(record, library)
        if result.reason == "error":
            _record_activity(
                plane,
                "clip.publish",
                f"Publish failed for {record.clip_id}: {result.error}",
                {"clip_id": record.clip_id, "library": library, "error": result.error},
            )
            return result.to_dict()

        if result.reason == "conflict":
            summary = (
                f"Publish skipped for {result.clip_id}: the library path already "
                f"carries a different Clip ID ({result.conflict_clip_id})"
            )
        elif result.adopted_legacy:
            summary = f"Published {result.clip_id}: adopted the legacy library scene {result.scene_id}"
        else:
            summary = f"Published {result.clip_id} to the library catalogue (scene {result.scene_id})"
        _record_activity(
            plane,
            "clip.publish",
            summary,
            {
                "clip_id": result.clip_id,
                "library": library,
                "title_id": result.title_id,
                "scene_id": result.scene_id,
                "created_title": result.created_title,
                "created_scene": result.created_scene,
                "adopted_legacy": result.adopted_legacy,
                "conflict_clip_id": result.conflict_clip_id,
            },
        )
        return result.to_dict()


def op_clip_backfill(
    cp: ControlPlane,
    *,
    apply: bool = False,
    rename: bool = False,
    publish: bool = False,
    library_path: Optional[str] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Backfill Clip IDs for existing Clip Records. Dry-run by default.

    The dry-run reports what would change without changing anything. With
    ``apply=True`` (requires ``confirmed=True``): mints IDs only where missing
    — an existing ID is never re-minted — optionally renames files so the
    filename carries the ID, and optionally publishes each record to the
    library catalogue. The rename goes through the rename engine, so history
    and undo keep working; publishing is best-effort per record and never
    fails the backfill. Rename and publish are idempotent: a second apply run
    changes nothing.

    ``instance_id`` targets another live instance's data dir exactly like
    ``clips.list``.
    """
    with targeted_plane(cp, instance_id) as plane:
        if apply:
            _require_writable(plane, confirmed, "clip backfill")
        records = plane.clip_repo.get_all()
        missing = [r for r in records if not clip_identity.normalize_clip_id(r.clip_id)]

        if not apply:
            to_mint = [{"path": r.path} for r in missing]
            to_rename: List[Dict[str, Any]] = []
            to_publish: List[Dict[str, Any]] = []
            if rename:
                for r in records:
                    cid = clip_identity.normalize_clip_id(r.clip_id)
                    if not r.path or not os.path.exists(r.path):
                        continue
                    if cid and clip_identity.extract_clip_id(os.path.basename(r.path)) == cid:
                        continue
                    # A record without an ID gets a preview ID so the dry-run can
                    # show the shape of the proposed filename. The apply mints a
                    # different ID; this one is never persisted.
                    preview_id = cid or clip_identity.mint_clip_id()
                    new_name = os.path.basename(clip_identity.insert_clip_id(r.path, preview_id))
                    entry: Dict[str, Any] = {"old": r.path, "new": new_name}
                    if cid is None:
                        entry["preview_clip_id"] = preview_id
                    to_rename.append(entry)
            if publish and (library_path or "").strip():
                to_publish = [{"path": r.path, "clip_id": clip_identity.normalize_clip_id(r.clip_id)} for r in records]
            return {
                "dry_run": True,
                "scanned": len(records),
                "to_mint": to_mint,
                "to_rename": to_rename,
                "to_publish": to_publish,
            }

        minted: List[Dict[str, Any]] = []
        for record in missing:
            fresh = plane.clip_repo.upsert(record)
            minted.append({"path": fresh.path, "clip_id": fresh.clip_id})

        renamed: List[Dict[str, Any]] = []
        batch_id: Optional[int] = None
        if rename:
            current = plane.clip_repo.get_all()
            items: List[Dict[str, Any]] = []
            for record in current:
                cid = clip_identity.normalize_clip_id(record.clip_id)
                if not cid or not record.path or not os.path.exists(record.path):
                    continue
                base = os.path.basename(record.path)
                if clip_identity.extract_clip_id(base) == cid:
                    continue
                new_base = os.path.basename(clip_identity.insert_clip_id(record.path, cid))
                dst = os.path.join(os.path.dirname(record.path), new_base)
                if dst == record.path:
                    continue
                items.append(
                    {
                        "src": record.path,
                        "dst": dst,
                        "status": "will-rename",
                        "clip_id": cid,
                        "original_name": base,
                        "proposed_name": new_base,
                    }
                )
            if items:
                rename_plan, options = plan_from_dict({"items": items, "collision_strategy": "skip"})
                batch_result = plane.engine.execute_plan(rename_plan, options)
                batch_id = batch_result.batch_id
                renamed = [
                    {"old": op.get("src", ""), "new": op.get("dst", "")}
                    for op in (batch_result.operations or [])
                    if op.get("status") in ("renamed", "success")
                ]

        published: List[Dict[str, Any]] = []
        publish_errors = 0
        library = (library_path or "").strip()
        if publish and library:
            for record in plane.clip_repo.get_all():
                try:
                    result = library_publisher.publish_clip_record(record, library)
                except Exception as exc:
                    publish_errors += 1
                    published.append(
                        {
                            "clip_id": clip_identity.normalize_clip_id(record.clip_id),
                            "published": False,
                            "reason": "error",
                            "error": str(exc),
                        }
                    )
                    continue
                published.append(result.to_dict())

        published_ok = sum(1 for entry in published if entry.get("published"))
        summary = (
            f"Backfill: minted {len(minted)} Clip ID(s), renamed {len(renamed)} file(s), "
            f"published {published_ok} of {len(published)} record(s) ({publish_errors} error(s))"
        )
        affected_paths = sorted({entry["path"] for entry in minted} | {entry["new"] for entry in renamed})
        _record_activity(
            plane,
            "clip.backfill",
            summary,
            {
                "minted": len(minted),
                "renamed": len(renamed),
                "published": len(published),
                "publish_errors": publish_errors,
                "batch_id": batch_id,
            },
            affected=AffectedEvent({"moves": renamed, "paths": affected_paths}),
        )
        return {
            "dry_run": False,
            "scanned": len(records),
            "minted": minted,
            "renamed": renamed,
            "batch_id": batch_id,
            "published": published,
            "publish_errors": publish_errors,
        }


# ---------------------------------------------------------------------------
# codebook.edit
# ---------------------------------------------------------------------------


#: Agent-facing ``codebook.edit`` field names -> ``actresses`` columns.
#: The GUI-carried fields (tmdb_id, profile_path, tags, is_favorite) join
#: the original name/code/aliases in Phase 1b, so direct picks and the
#: Actress Manager dialog can migrate to this op without losing fields
#: they already persist. The enrichment-owned columns (biography,
#: birthday, place_of_birth, local_photo, popularity, known_for) join in
#: the bulk-enrichment migration: Phase 1b kept them out because no plane
#: caller needed them, not because they are unsafe — they are plain scalar
#: columns with no uniqueness or identity semantics, and the allowlist
#: still enumerates exactly what is writable, with per-field type
#: validation below and ``update_checked`` enforcing the same list at the
#: repo layer. Keeping them out would force a second, unchecked writer
#: to exist, defeating the migration's purpose.
_CODEBOOK_EDIT_FIELDS = {
    "name": "canonical_name",
    "code": "code",
    "aliases": "aliases_json",
    "tmdb_id": "tmdb_id",
    "profile_path": "profile_path",
    "tags": "tags_json",
    "is_favorite": "is_favorite",
    "biography": "biography",
    "birthday": "birthday",
    "place_of_birth": "place_of_birth",
    "local_photo": "local_photo",
    "popularity": "popularity",
    "known_for": "known_for",
}


def op_codebook_edit(
    cp: ControlPlane,
    *,
    entry_id: Optional[int] = None,
    name: Optional[str] = None,
    expected_revision: Optional[int] = None,
    fields: Optional[Dict[str, Any]] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Edit an existing codebook entry (name/code/aliases/tmdb_id/profile_path/tags/is_favorite/biography/birthday/place_of_birth/local_photo/popularity/known_for),
    revision-checked.

    Address the entry by ``entry_id`` XOR ``name`` (canonical name or alias,
    as in ``codebook_lookup``). ``expected_revision`` is the integer token from
    ``codebook_lookup``; a mismatch refuses with the current values echoed.
    Destructive: requires ``confirmed=True``.

    No-delete enforcement (structural): emptying the required ``name``/``code``
    fields is rejected — a codebook entry without a name or code is not an
    edit, it is a removal; removals go through ``op_codebook_delete`` instead.
    The checked write goes through
    :meth:`ActressRepository.update_checked`; the resolver index is
    invalidated afterwards, like ``op_codebook_add``. Emits
    ``affected={"codebook_ids": [...]}`` for the Phase 4 dispatch, and a
    ``data_edit_history`` row (``kind="data_edit"``, schema v6) — inverse:
    the previous entry values — for Phase 7's undo.
    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "codebook.edit")
        if (entry_id is None) == (name is None):
            raise ControlPlaneError(
                "codebook.edit: address the entry with exactly one of 'entry_id' or 'name'.",
                code="usage",
            )
        fields = dict(fields or {})
        unknown = set(fields) - set(_CODEBOOK_EDIT_FIELDS)
        if unknown:
            raise ControlPlaneError(
                f"codebook.edit: unknown field(s) {sorted(unknown)}; editable: {sorted(_CODEBOOK_EDIT_FIELDS)}.",
                code="usage",
            )
        if not fields:
            raise ControlPlaneError("codebook.edit: no fields supplied — nothing to change.", code="usage")
        rev = _require_int_revision(expected_revision, "codebook.edit")

        repo = plane.actress_repo
        if entry_id is not None:
            if isinstance(entry_id, bool) or not isinstance(entry_id, int):
                raise ControlPlaneError(
                    f"codebook.edit: 'entry_id' must be an integer (from codebook_lookup), got {entry_id!r}.",
                    code="usage",
                )
            current = repo.get_by_id(entry_id)
            identity = f"entry_id {entry_id}"
        else:
            if not str(name).strip():
                raise ControlPlaneError("codebook.edit: 'name' must be a non-empty string.", code="usage")
            current = repo.get_by_name(str(name).strip())
            identity = f"name {str(name).strip()!r}"
        if current is None:
            raise NotFoundError(
                f"codebook.edit: no codebook entry for {identity}. Look it up with 'codebook_lookup' first."
            )

        column_updates: Dict[str, Any] = {}
        inverse_columns: Dict[str, Any] = {}
        inverse_fields: Dict[str, Any] = {}
        forward_fields: Dict[str, Any] = {}
        for fname, value in fields.items():
            column = _CODEBOOK_EDIT_FIELDS[fname]
            if fname == "aliases":
                if not isinstance(value, (list, tuple)) or any(not isinstance(a, str) or not a.strip() for a in value):
                    raise ControlPlaneError(
                        "codebook.edit: 'aliases' must be a list of non-empty strings.",
                        code="usage",
                    )
                cleaned = [a.strip() for a in value]
                column_updates[column] = json.dumps(cleaned, ensure_ascii=False)
                inverse_columns[column] = json.dumps(current.aliases, ensure_ascii=False)
                inverse_fields[fname] = list(current.aliases)
                forward_fields[fname] = cleaned
            elif fname == "tmdb_id":
                # TMDB identity is UNIQUE: re-homing to another entry's id is
                # a merge, not an edit — refuse, like the rename clash check.
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ControlPlaneError(
                        "codebook.edit: 'tmdb_id' must be an integer TMDB person id.",
                        code="usage",
                    )
                holder = repo.get_by_tmdb_id(value)
                if holder is not None and holder.id != current.id:
                    raise ControlPlaneError(
                        f"codebook.edit: TMDB id {value} already belongs to entry "
                        f"{holder.canonical_name!r} (entry_id {holder.id}); refusing to merge.",
                        code="usage",
                    )
                column_updates[column] = value
                inverse_columns[column] = current.tmdb_id
                inverse_fields[fname] = current.tmdb_id
                forward_fields[fname] = value
            elif fname == "profile_path":
                if not isinstance(value, str):
                    raise ControlPlaneError(
                        "codebook.edit: 'profile_path' must be a string TMDB portrait path.",
                        code="usage",
                    )
                column_updates[column] = value
                inverse_columns[column] = current.profile_path
                inverse_fields[fname] = current.profile_path
                forward_fields[fname] = value
            elif fname == "tags":
                if not isinstance(value, (list, tuple)) or any(not isinstance(a, str) or not a.strip() for a in value):
                    raise ControlPlaneError(
                        "codebook.edit: 'tags' must be a list of non-empty strings.",
                        code="usage",
                    )
                cleaned = [a.strip() for a in value]
                column_updates[column] = json.dumps(cleaned, ensure_ascii=False)
                inverse_columns[column] = json.dumps(current.tags, ensure_ascii=False)
                inverse_fields[fname] = list(current.tags)
                forward_fields[fname] = cleaned
            elif fname == "is_favorite":
                if not isinstance(value, bool):
                    raise ControlPlaneError(
                        "codebook.edit: 'is_favorite' must be a boolean.",
                        code="usage",
                    )
                column_updates[column] = 1 if value else 0
                inverse_columns[column] = 1 if current.is_favorite else 0
                inverse_fields[fname] = bool(current.is_favorite)
                forward_fields[fname] = value
            elif fname in ("biography", "birthday", "place_of_birth", "local_photo", "known_for"):
                # Enrichment-owned plain-text columns: same validation shape
                # as profile_path. Agent field name == model attribute name.
                if not isinstance(value, str):
                    raise ControlPlaneError(
                        f"codebook.edit: {fname!r} must be a string.",
                        code="usage",
                    )
                column_updates[column] = value
                inverse_columns[column] = getattr(current, fname)
                inverse_fields[fname] = getattr(current, fname)
                forward_fields[fname] = value
            elif fname == "popularity":
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ControlPlaneError(
                        "codebook.edit: 'popularity' must be a number.",
                        code="usage",
                    )
                column_updates[column] = value
                inverse_columns[column] = current.popularity
                inverse_fields[fname] = current.popularity
                forward_fields[fname] = value
            elif fname == "name":
                # No-delete: an entry with an empty name is a removal.
                if not isinstance(value, str) or not value.strip():
                    raise ControlPlaneError(
                        "codebook.edit: refusing to empty the entry's name — that is a delete, "
                        "and deletes are blocked in v1.",
                        code="usage",
                    )
                new_name = value.strip()
                if new_name.lower() != current.canonical_name.lower():
                    clash = repo.get_by_name(new_name)
                    if clash is not None and clash.id != current.id:
                        raise ControlPlaneError(
                            f"codebook.edit: an entry named {new_name!r} already exists "
                            f"(entry_id {clash.id}); rename rejected.",
                            code="usage",
                        )
                column_updates[column] = new_name
                inverse_columns[column] = current.canonical_name
                inverse_fields[fname] = current.canonical_name
                forward_fields[fname] = new_name
            else:  # code
                # No-delete: an entry with an empty code is a removal.
                if not isinstance(value, str) or not value.strip():
                    raise ControlPlaneError(
                        "codebook.edit: refusing to empty the entry's code — that is a delete, "
                        "and deletes are blocked in v1.",
                        code="usage",
                    )
                code = value.strip().upper()
                if not _CODE_RE.match(code):
                    raise ControlPlaneError(
                        f"Invalid actress code {code!r}: expected HN<number> or TMDB<number> (e.g. HN42, TMDB53975).",
                        code="usage",
                    )
                column_updates[column] = code
                inverse_columns[column] = current.code
                inverse_fields[fname] = current.code
                forward_fields[fname] = code

        try:
            updated = repo.update_checked(current.id, rev, column_updates)
        except StaleRevisionError as exc:
            raise _stale_to_mismatch("codebook.edit", rev, exc) from None
        except sqlite3.IntegrityError as exc:  # backstop behind the rename pre-check
            raise ControlPlaneError(f"codebook.edit: rename rejected ({exc}).", code="usage") from None

        # The resolver derives its index from the repo; invalidate so this
        # process (and its next calls) see the edit immediately.
        try:
            plane.engine.resolver.invalidate()
        except Exception as exc:
            logger.warning("Could not invalidate resolver index: %s", exc)

        summary = f"Edited codebook entry '{current.canonical_name}' ({', '.join(sorted(fields))})"
        edit_row = _capture_data_edit(
            plane,
            operation="codebook.edit",
            target=f"codebook:{current.id}",
            revision_type="int",
            revision_before=str(current.revision),
            revision_after=str(updated.revision),
            inverse={"fields": inverse_fields},
            forward={"fields": forward_fields},
            summary=summary,
            undo_restore=lambda: repo.update_checked(current.id, updated.revision, inverse_columns),
        )
        _record_activity(
            plane,
            "codebook.edit",
            summary,
            {
                "entry_id": current.id,
                "fields": sorted(fields),
                "revision_before": current.revision,
                "revision_after": updated.revision,
                "data_edit_id": edit_row.id,
            },
            affected=AffectedEvent({"codebook_ids": [current.id]}),
        )
        return {
            "edited": _actress_entry_dict(updated),
            "changed": sorted(fields),
            "revision": updated.revision,
            "revision_before": current.revision,
            "data_edit_id": edit_row.id,
        }


# ---------------------------------------------------------------------------
# codebook.delete (Phase 1b, unified-plane design)
# ---------------------------------------------------------------------------


def _codebook_model_from_snapshot(snapshot: Dict[str, Any]) -> ActressModel:
    """Rebuild an ActressModel from a delete-capture snapshot (new id).

    The snapshot is ``_actress_entry_dict`` output: model fields plus the
    old ``id``. The id and revision are dropped — AUTOINCREMENT ids are
    never reused, and a restored entry starts at revision 1 — so undo of a
    delete restores the entry's identity (name, code, TMDB id) under a new
    entry id, which the undo result reports explicitly.
    """
    fields = {
        k: v for k, v in snapshot.items() if k not in ("id", "revision") and k in ActressModel.__dataclass_fields__
    }
    return ActressModel(**fields)


def op_codebook_delete(
    cp: ControlPlane,
    *,
    entry_id: Optional[int] = None,
    name: Optional[str] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Delete a codebook entry. Destructive: requires ``confirmed=True``.

    Address the entry by ``entry_id`` XOR ``name`` (canonical name or alias,
    as in ``codebook_lookup``). This is the plane delete the unified-plane
    design's codebook step requires: the Actress Manager dialog's save path
    routes its snapshot deletes here instead of calling the repository
    directly, so deletes emit activity rows (other GUIs rescan them) and a
    data-edit row whose inverse is the full entry snapshot (History undo
    restores the entry). The resolver index is invalidated afterwards, like
    ``op_codebook_add``/``op_codebook_edit``.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "codebook.delete")
        if (entry_id is None) == (name is None):
            raise ControlPlaneError(
                "codebook.delete: address the entry with exactly one of 'entry_id' or 'name'.",
                code="usage",
            )
        repo = plane.actress_repo
        if entry_id is not None:
            if isinstance(entry_id, bool) or not isinstance(entry_id, int):
                raise ControlPlaneError(
                    f"codebook.delete: 'entry_id' must be an integer (from codebook_lookup), got {entry_id!r}.",
                    code="usage",
                )
            current = repo.get_by_id(entry_id)
            identity = f"entry_id {entry_id}"
        else:
            if not str(name).strip():
                raise ControlPlaneError("codebook.delete: 'name' must be a non-empty string.", code="usage")
            current = repo.get_by_name(str(name).strip())
            identity = f"name {str(name).strip()!r}"
        if current is None:
            raise NotFoundError(f"codebook.delete: no codebook entry for {identity}.")
        snapshot = _actress_entry_dict(current)
        deleted = repo.delete(current.id)
        if not deleted:
            raise NotFoundError(f"codebook.delete: entry for {identity} vanished before the delete landed.")
        try:
            plane.engine.resolver.invalidate()
        except Exception as exc:
            logger.warning("Could not invalidate resolver index: %s", exc)
        summary = f"Deleted codebook entry '{current.canonical_name}' ({current.code})"
        edit_row = _capture_data_edit(
            plane,
            operation="codebook.delete",
            target=f"codebook:{current.id}",
            revision_type="int",
            revision_before=str(current.revision),
            revision_after="deleted",
            inverse={"entry": snapshot},
            forward={},
            summary=summary,
            undo_restore=lambda: repo.upsert(_codebook_model_from_snapshot(snapshot)),
        )
        _record_activity(
            plane,
            "codebook.delete",
            summary,
            {
                "entry_id": current.id,
                "revision_before": current.revision,
                "data_edit_id": edit_row.id,
            },
            affected=AffectedEvent({"codebook_ids": [current.id]}),
        )
        return {
            "deleted": snapshot,
            "entry_id": current.id,
            "data_edit_id": edit_row.id,
        }


# ---------------------------------------------------------------------------
# template.edit / template.add
# ---------------------------------------------------------------------------


def _template_revision(name: str, pattern: str) -> str:
    """The staleness token for one preset: SHA-256 of its canonical content."""
    return _json_revision({"name": name, "pattern": pattern})


def _checked_template_write(
    plane: ControlPlane,
    *,
    name: str,
    expected_revision: Optional[str],
    new_pattern: Any,
    must_not_exist: bool,
) -> tuple:
    """Single choke point for ALL agent template writes (add + edit).

    Templates live in the settings JSON (``custom_naming_presets``), so the
    compare-and-write cannot be one SQL statement like the DB-backed edits —
    but every agent write funnels through this function: load, check the
    SHA-256 revision (constant-time compare), then persist through
    :func:`template_engine.persist_custom_presets` — the single writer for
    template presets (F-009), which owns the guarded atomic save. The GUI's
    template dialog is the other writer and must migrate to the same choke.

    Residual race (documented, not hidden): two writers between the load and
    the atomic save can interleave; the SHA check catches every change the
    caller *observed* via ``templates.detail``, which is the staleness
    contract's promise.

    Returns ``(preset_dict, revision_before_or_None, old_pattern_or_None)``.
    """
    clean_name = (name or "").strip()
    if not clean_name:
        raise ControlPlaneError("template: preset name must be a non-empty string.", code="usage")
    store = SettingsStore(plane.settings_path)
    cfg = store.load()
    presets = dict(cfg.custom_naming_presets or {})
    revision_before: Optional[str] = None

    if must_not_exist:
        # template.add: no silent overwrite — factory or custom, a taken name
        # is a taken name.
        if clean_name in FACTORY_PRESETS or clean_name in presets:
            raise ControlPlaneError(
                f"template.add: a preset named {clean_name!r} already exists — "
                "refusing to overwrite. Edit it with template.edit instead.",
                code="usage",
            )
    else:
        if clean_name in FACTORY_PRESETS:
            raise ControlPlaneError(
                f"template.edit: {clean_name!r} is a factory preset and is immutable.",
                code="usage",
            )
        if clean_name not in presets:
            raise NotFoundError(
                f"template.edit: unknown custom preset {clean_name!r}. Create it with template.add first."
            )
        current_pattern = presets[clean_name]
        revision_before = _template_revision(clean_name, current_pattern)
        if not hmac.compare_digest(revision_before, expected_revision or ""):
            raise RevisionMismatchError(
                f"template.edit: expected_revision {expected_revision!r} did not match the "
                f"current revision {revision_before!r} — the preset changed since you read it. "
                "Re-read templates.detail and retry; never blindly overwrite.",
                current_revision=revision_before,
                current_values={
                    "name": clean_name,
                    "pattern": current_pattern,
                    "revision": revision_before,
                    "source": "custom",
                },
            )

    if not isinstance(new_pattern, str) or not new_pattern.strip():
        # No-delete: a preset with an empty pattern is a deleted preset.
        raise ControlPlaneError(
            "template: refusing to store an empty pattern — that is a delete, and deletes are blocked in v1.",
            code="usage",
        )
    old_pattern = presets.get(clean_name)
    presets[clean_name] = new_pattern
    # Single writer (F-009): the persistence choke owns the guarded save;
    # the SHA staleness check above is this path's layer on top of it.
    try:
        persist_custom_presets(plane.settings_path, presets)
    except TemplatePersistenceError as exc:
        raise ControlPlaneError(str(exc), code="operational")
    revision_after = _template_revision(clean_name, new_pattern)
    preset = {
        "name": clean_name,
        "pattern": new_pattern,
        "revision": revision_after,
        "source": "custom",
    }
    return preset, revision_before, old_pattern


def _remove_custom_template(plane: ControlPlane, name: str) -> None:
    """Remove one custom preset. NOT a public tool — the only sanctioned preset
    removal: the capture-failure rollback for ``template.add``, and Phase 7's
    undo of a ``template.add`` (restoring the pre-add state). Factory presets
    are never touched. Persists through the single template writer (F-009).
    """
    store = SettingsStore(plane.settings_path)
    cfg = store.load()
    presets = dict(cfg.custom_naming_presets or {})
    presets.pop(name, None)
    try:
        persist_custom_presets(plane.settings_path, presets)
    except TemplatePersistenceError as exc:
        raise ControlPlaneError(f"template: could not remove preset {name!r} ({exc}).", code="operational")


def op_template_edit(
    cp: ControlPlane,
    *,
    name: str,
    expected_revision: Optional[str] = None,
    pattern: Optional[str] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Edit a custom template preset's pattern, SHA-256 revision-checked.

    ``expected_revision`` is the per-preset SHA-256 from ``templates.detail``;
    a mismatch refuses with the current definition echoed. Factory presets are
    immutable; unknown names are a clean not_found; an empty pattern is
    rejected as delete-shaped. Destructive: requires ``confirmed=True``.
    Emits ``affected={"templates": [name]}`` for the Phase 4 dispatch, and a
    ``data_edit_history`` row (``kind="data_edit"``, schema v6) — inverse:
    the previous pattern — for Phase 7's undo.
    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "template.edit")
        sha = _require_sha_revision(expected_revision, "template.edit")
        preset, revision_before, old_pattern = _checked_template_write(
            plane, name=name, expected_revision=sha, new_pattern=pattern, must_not_exist=False
        )
        summary = f"Edited template preset {preset['name']!r}"
        edit_row = _capture_data_edit(
            plane,
            operation="template.edit",
            target=f"template:{preset['name']}",
            revision_type="sha256",
            revision_before=revision_before,
            revision_after=preset["revision"],
            inverse={"pattern": old_pattern},
            forward={"pattern": pattern},
            summary=summary,
            undo_restore=lambda: _checked_template_write(
                plane,
                name=preset["name"],
                expected_revision=preset["revision"],
                new_pattern=old_pattern,
                must_not_exist=False,
            ),
        )
        _record_activity(
            plane,
            "template.edit",
            summary,
            {
                "name": preset["name"],
                "revision_before": revision_before,
                "revision_after": preset["revision"],
                "data_edit_id": edit_row.id,
            },
            affected=AffectedEvent({"templates": [preset["name"]]}),
        )
        return {
            "edited": preset,
            "revision": preset["revision"],
            "revision_before": revision_before,
            "data_edit_id": edit_row.id,
        }


def op_template_add(
    cp: ControlPlane,
    *,
    name: str,
    pattern: Optional[str] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Add a custom template preset. No revision needed — creation, not an edit.

    Fails cleanly when the name already exists (factory or custom): no silent
    overwrite, ever. Destructive: requires ``confirmed=True``. Emits
    ``affected={"templates": [name]}`` for the Phase 4 dispatch, and a
    ``data_edit_history`` row (``kind="data_edit"``, schema v6) — inverse: the
    preset name (Phase 7's undo removes exactly the preset this call created)
    — for Phase 7's undo.
    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "template.add")
        preset, _, _ = _checked_template_write(
            plane, name=name, expected_revision=None, new_pattern=pattern, must_not_exist=True
        )
        summary = f"Added template preset {preset['name']!r}"
        edit_row = _capture_data_edit(
            plane,
            operation="template.add",
            target=f"template:{preset['name']}",
            revision_type="sha256",
            revision_before=None,
            revision_after=preset["revision"],
            inverse={"name": preset["name"]},
            forward={"name": preset["name"], "pattern": pattern},
            summary=summary,
            undo_restore=lambda: _remove_custom_template(plane, preset["name"]),
        )
        _record_activity(
            plane,
            "template.add",
            summary,
            {"name": preset["name"], "revision": preset["revision"], "data_edit_id": edit_row.id},
            affected=AffectedEvent({"templates": [preset["name"]]}),
        )
        return {"added": preset, "revision": preset["revision"], "data_edit_id": edit_row.id}


def op_template_delete(
    cp: ControlPlane,
    *,
    name: str,
    expected_revision: Optional[str] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Delete a custom template preset, SHA-256 revision-checked (Phase 1d).

    The delete the GUI's template dialog needs to route its whole-dict
    save through the plane: without it, a dialog delete would still go
    through the settings writer directly. Factory presets are immutable;
    unknown names are a clean not_found; a revision mismatch refuses with
    the current definition echoed. Destructive: requires ``confirmed=True``.
    Emits ``affected={\"templates\": [name]}`` and a ``data_edit_history``
    row whose inverse carries the full preset, so History undo restores it
    — refusing when the name is now taken, like the codebook-delete undo.
    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "template.delete")
        sha = _require_sha_revision(expected_revision, "template.delete")
        clean_name = (name or "").strip()
        if not clean_name:
            raise ControlPlaneError("template: preset name must be a non-empty string.", code="usage")
        if clean_name in FACTORY_PRESETS:
            raise ControlPlaneError(
                f"template.delete: {clean_name!r} is a factory preset and is immutable.",
                code="usage",
            )
        cfg = SettingsStore(plane.settings_path).load()
        presets = dict(getattr(cfg, "custom_naming_presets", {}) or {})
        if clean_name not in presets:
            raise NotFoundError(f"template.delete: unknown custom preset {clean_name!r}. Nothing to delete.")
        old_pattern = presets[clean_name]
        revision_before = _template_revision(clean_name, old_pattern)
        if not hmac.compare_digest(revision_before, sha):
            raise RevisionMismatchError(
                f"template.delete: expected_revision {sha!r} did not match the "
                f"current revision {revision_before!r} — the preset changed since you read it. "
                "Re-read templates.detail and retry; never blindly overwrite.",
                current_revision=revision_before,
                current_values={
                    "name": clean_name,
                    "pattern": old_pattern,
                    "revision": revision_before,
                    "source": "custom",
                },
            )
        _remove_custom_template(plane, clean_name)
        summary = f"Deleted template preset {clean_name!r}"
        edit_row = _capture_data_edit(
            plane,
            operation="template.delete",
            target=f"template:{clean_name}",
            revision_type="sha256",
            revision_before=revision_before,
            revision_after="deleted",
            inverse={"name": clean_name, "pattern": old_pattern},
            forward={},
            summary=summary,
            undo_restore=lambda: _checked_template_write(
                plane,
                name=clean_name,
                expected_revision=None,
                new_pattern=old_pattern,
                must_not_exist=True,
            ),
        )
        _record_activity(
            plane,
            "template.delete",
            summary,
            {"name": clean_name, "revision_before": revision_before, "data_edit_id": edit_row.id},
            affected=AffectedEvent({"templates": [clean_name]}),
        )
        return {"deleted": clean_name, "revision_before": revision_before, "data_edit_id": edit_row.id}

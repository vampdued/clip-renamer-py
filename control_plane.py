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
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Union

import instance_registry
from data_directory import (
    DATABASE_NAME,
    SETTINGS_NAME,
    TMDB_CACHE_NAME,
    TMDB_PHOTOS_DIRNAME,
    DataDirectory,
    resolve_data_dir,
)
from database.activity_repo import ActivityRepository
from database.actress_repo import ActressModel, ActressRepository
from database.connection import get_database
from database.history_repo import HistoryRepository
from database.migration import LegacyDataMigrator
from media_utils import MediaInspector
from rename_engine import RenameEngine, RenameOptions, RenamePlan, RenamePlanItem, VideoFile
from settings_store import SettingsStore
from snapshot_transport import DEFAULT_TIMEOUT_MS, SnapshotError, fetch_snapshot
from template_engine import FACTORY_PRESETS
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


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


@dataclass
class ControlPlane:
    """Wired headless modules plus safety mode. Built by build_control_plane()."""

    data_dir: DataDirectory
    db: Any = None
    actress_repo: Any = None
    history_repo: Any = None
    activity_repo: Any = None
    tmdb_client: Any = None
    engine: Any = None
    inspector: Any = None
    settings_path: str = ""
    read_only: bool = False
    actor: str = ACTOR_CLI
    plans_dir: Path = field(default_factory=lambda: Path("."))
    #: The live-GUI instance this plane is rooted at, when resolved via
    #: resolve_instance_plane(). None = the process's own startup data dir.
    instance_id: Optional[str] = None


def build_control_plane(
    data_dir: Union[str, Path, DataDirectory, None] = None,
    read_only: bool = False,
    actor: str = ACTOR_CLI,
) -> ControlPlane:
    """Wire every headless module against one Data Directory.

    ``data_dir=None`` resolves the app's real Data Directory (same default the
    GUI uses: explicit arg > CLIP_RENAMER_DATA_DIR > portable marker >
    per-user default), so the CLI/MCP and the GUI share one logical store.
    """
    if isinstance(data_dir, DataDirectory):
        dd = data_dir
    elif data_dir is not None:
        dd = DataDirectory(Path(data_dir))
    else:
        dd = resolve_data_dir(argv=[])
    dd.ensure()

    database_path = str(dd.file(DATABASE_NAME))
    db = get_database(database_path)
    actress_repo = ActressRepository(db)
    history_repo = HistoryRepository(db)
    activity_repo = ActivityRepository(db)

    # First-run actress seeding, exactly as the GUI does on startup.
    # (LegacyDataMigrator seeds idempotently; no separate call needed.)
    LegacyDataMigrator(db, tmdb_cache_path=str(dd.file(TMDB_CACHE_NAME))).run_auto_migration_if_needed()

    tmdb_client = TmdbClient(
        db_path=str(dd.file(TMDB_CACHE_NAME)),
        photo_dir=str(dd.file(TMDB_PHOTOS_DIRNAME)),
        settings_path=str(dd.file(SETTINGS_NAME)),
    )
    engine = RenameEngine(
        tmdb_cache=tmdb_client.cache,
        actress_repo=actress_repo,
        history_repo=history_repo,
    )
    plans_dir = dd.file(PLANS_DIRNAME)
    plans_dir.mkdir(parents=True, exist_ok=True)

    return ControlPlane(
        data_dir=dd,
        db=db,
        actress_repo=actress_repo,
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
    affected: Optional[Dict[str, Any]] = None,
) -> None:
    """Append one row to the live activity feed. Never breaks the operation.

    The row is stamped with the plane's ``instance_id`` — the live-GUI
    instance whose data dir (and feed) the call was resolved against, or None
    for the caller's own startup dir. ``affected`` carries the structured
    rescan targets ({"moves": [...]} for execute/undo, {"codebook_ids": [...]}
    for codebook_add).
    """
    try:
        cp.activity_repo.record(
            cp.actor,
            operation,
            summary,
            details or {},
            instance_id=cp.instance_id,
            affected=affected or {},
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
    contract. Targeting semantics match the other ops: an explicit id wins,
    then the plane's already-resolved ``instance_id`` (CLI ``--instance-id``),
    else the live instance registered for this process's data dir.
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
        _check_plan_item_bounds(src, dst)
        video = VideoFile(src)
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
    return plan_id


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
) -> Dict[str, Any]:
    """Execute a Rename Plan verbatim. Destructive: requires confirmed=True.

    ``on_progress`` receives ``(current, total, filename)`` per renamed file;
    the engine already supports it, so this is a pure passthrough. A throwing
    callback is logged and swallowed — it must never abort the batch, since
    the engine fires it outside its per-item error handling. ``instance_id``
    targets another live instance's data dir; the activity event is recorded
    against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "execute")
        rename_plan, options = plan_from_dict(plan)
        # "ask" can never be honored non-interactively; fail loudly instead of hanging.
        if options.collision_strategy == "ask":
            options.collision_strategy = "skip"

        def _guarded_progress(current: int, total: int, filename: str) -> None:
            try:
                on_progress(current, total, filename)
            except Exception as exc:
                logger.warning("on_progress callback failed (batch continues): %s", exc)

        # The batch id comes straight from execute_plan (the recorded model's id),
        # so it addresses exactly this batch even if another writer interleaves.
        # None when nothing was renamed or the history write failed.
        result = plane.engine.execute_plan(rename_plan, options, on_progress=_guarded_progress if on_progress else None)
        batch_id: Optional[int] = result.batch_id
        summary = f"Renamed {result.renamed} file(s)"
        if result.skipped:
            summary += f", skipped {result.skipped}"
        affected = {
            "moves": [
                {"old": op.get("src", ""), "new": op.get("dst", "")}
                for op in (result.operations or [])
                if op.get("status") in ("renamed", "success")
            ]
        }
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
            "safety_adjustments": result.safety_adjustments,
            "path_too_long_skips": result.path_too_long_skips,
            "errors_count": result.errors_count,
            "errors": result.errors,
            "operations": result.operations,
            "cancelled": result.cancelled,
        }


def op_undo(
    cp: ControlPlane,
    batch_id: int,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Roll back a batch by stable id. Destructive: requires confirmed=True.

    ``instance_id`` targets another live instance's data dir; the activity
    event is recorded against the *target* instance's feed.
    """
    with targeted_plane(cp, instance_id) as plane:
        _require_writable(plane, confirmed, "undo")
        result = plane.engine.undo_batch(batch_id)
        # Reversed moves: the undo puts dst back to src, so the GUI's
        # Phase 4 rescan can swap the row's path reference before re-probing.
        affected: Dict[str, Any] = {"moves": []}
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
                        "errors": list(probed.errors),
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


def op_codebook_lookup(
    cp: ControlPlane,
    query: str,
    limit: int = 20,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Look up Actress Codebook entries by name prefix. Read-only.

    ``instance_id`` targets another live instance's data dir (default: this
    process's startup data dir).
    """
    query = (query or "").strip()
    if not query:
        raise ControlPlaneError("Provide a name or prefix to look up.", code="usage")
    with targeted_plane(cp, instance_id) as plane:
        models = plane.actress_repo.search_prefix(query, limit=max(1, limit))
        exact = plane.actress_repo.find_by_name(query)
        seen = set()
        entries = []
        for m in ([exact] if exact else []) + list(models):
            if m is None or m.id in seen:
                continue
            seen.add(m.id)
            entries.append(m.to_dict())
        return {"query": query, "entries": entries}


def op_codebook_add(
    cp: ControlPlane,
    name: str,
    code: str,
    aliases: Sequence[str] = (),
    tmdb_id: Optional[int] = None,
    confirmed: bool = False,
    instance_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Add an Actress Codebook entry. Writes state: requires confirmed=True.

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
            affected={"codebook_ids": [model.id]} if model.id is not None else {},
        )
        return {"added": model.to_dict()}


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

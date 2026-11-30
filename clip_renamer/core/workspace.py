"""Centralized WorkspaceStore — Single Source of Truth for active clips, previews, and CommandJournal."""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

from clip_renamer.core.catalog import ActressCatalog
from clip_renamer.core.errors import ConflictError, NotFoundError, ValidationError
from clip_renamer.core.media import MediaProbeResult
from clip_renamer.core.renamer import RenameExecutor, RenamePlanner
from clip_renamer.domain.clip import (
    Clip,
    ClipEdit,
    DomainValidationError,
    JournalEntry,
    PreviewEntry,
    RenameBatchResult,
    RenameOptions,
    RenamePlan,
    UndoResult,
    Workspace,
    normalize_path_key,
)
from clip_renamer.domain.identity import extract_clip_id, is_valid_clip_id, mint_clip_id, strip_clip_id
from clip_renamer.domain.template import TemplateEngine
from clip_renamer.storage.db import AppDatabase, utc_now_iso
from clip_renamer.storage.repositories import ClipRepository, JournalRepository, WorkspaceRepository

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".m2ts", ".wmv", ".flv"}
)

_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_RES_PARSE_RE = re.compile(r"\b(4320p|2160p|1440p|1080p|720p|480p|4K|8K)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class StoreChangeEvent:
    """Emitted to UI / observers whenever WorkspaceStore mutates or reloads external commits."""

    kind: str  # 'reset' | 'clips_updated' | 'recipe_changed' | 'external_sync'
    clip_ids: tuple[str, ...] = ()
    workspace_id: int | None = None


StoreListener = Callable[[StoreChangeEvent], None]


def parse_initial_metadata(filepath: str) -> tuple[str, int | None, str]:
    """Best-effort initial movie title, year, and resolution parse from a raw filename."""
    base = strip_clip_id(os.path.splitext(os.path.basename(filepath))[0])
    year_match = _YEAR_RE.search(base)
    year = int(year_match.group(1)) if year_match else None
    res_match = _RES_PARSE_RE.search(base)
    res = res_match.group(1) if res_match else ""
    title_raw = base[: year_match.start()] if year_match else base
    title = re.sub(r"[._]+", " ", title_raw).strip(" -_")
    return title, year, res


class WorkspaceStore:
    """Deep in-process store owning active workspace state, pure derived previews, and SQLite sync."""

    def __init__(
        self,
        db: AppDatabase,
        clip_repo: ClipRepository,
        workspace_repo: WorkspaceRepository,
        journal_repo: JournalRepository,
        catalog: ActressCatalog,
        planner: RenamePlanner,
        executor: RenameExecutor,
    ) -> None:
        self.db = db
        self.clip_repo = clip_repo
        self.workspace_repo = workspace_repo
        self.journal_repo = journal_repo
        self.catalog = catalog
        self.planner = planner
        self.executor = executor

        self._listeners: list[StoreListener] = []
        self._workspace: Workspace = self.workspace_repo.ensure_default()
        self._clip_ids: list[str] = []
        self._clips: dict[str, Clip] = {}
        self._by_path: dict[str, str] = {}
        self._previews: dict[str, PreviewEntry] = {}
        self._last_data_version: int = self.db.data_version()
        self._reload_from_db(emit_kind=None)

    def subscribe(self, listener: StoreListener) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsubscribe

    def _emit(self, kind: str, clip_ids: Sequence[str] = ()) -> None:
        evt = StoreChangeEvent(kind=kind, clip_ids=tuple(clip_ids), workspace_id=self._workspace.id)
        for listener in list(self._listeners):
            listener(evt)

    @property
    def workspace(self) -> Workspace:
        return self._workspace

    @property
    def clip_ids(self) -> tuple[str, ...]:
        return tuple(self._clip_ids)

    def ordered_clips(self) -> list[Clip]:
        return [self._clips[cid] for cid in self._clip_ids if cid in self._clips]

    def get_clip(self, clip_id: str) -> Clip | None:
        return self._clips.get(clip_id)

    def get_preview(self, clip_id: str) -> PreviewEntry | None:
        return self._previews.get(clip_id)

    def _recompute_previews(self, target_ids: Sequence[str] | None = None) -> None:
        """Purely recompute derived previews without ever minting random IDs or touching disk."""
        resolver = self.catalog.snapshot()
        recipe = self._workspace.recipe
        ids_to_update = list(target_ids) if target_ids is not None else self._clip_ids

        # Recompute collision counts across all staged clips in O(N)
        dst_counts: dict[str, int] = {}
        rendered: dict[str, tuple[str, str, str]] = {}
        for cid in self._clip_ids:
            clip = self._clips.get(cid)
            if clip is None:
                continue
            codes = resolver.codes_for(clip.cast)
            proposed = TemplateEngine.render(
                clip,
                recipe.template_pattern,
                cast_codes=codes,
                include_media_format=recipe.include_media_format,
            )
            dst = os.path.join(clip.directory, proposed) if clip.directory else proposed
            dst_key = normalize_path_key(dst)
            if not clip.missing:
                dst_counts[dst_key] = dst_counts.get(dst_key, 0) + 1
            rendered[cid] = (proposed, dst, dst_key)

        for cid in ids_to_update:
            clip = self._clips.get(cid)
            if clip is None or cid not in rendered:
                self._previews.pop(cid, None)
                continue
            proposed, dst, dst_key = rendered[cid]
            if clip.missing:
                status = "missing"
            elif TemplateEngine.exceeds_path_budget(clip.directory, proposed):
                status = "path-too-long"
            elif dst_counts.get(dst_key, 0) > 1:
                status = "duplicate-name"
            elif dst_key == clip.path_key and os.path.basename(dst) == clip.filename:
                status = "unchanged"
            else:
                status = "will-rename"
            self._previews[cid] = PreviewEntry(
                clip_id=cid,
                proposed_name=proposed,
                dst_path=dst,
                status=status,  # type: ignore[arg-type]
            )

    def _reload_from_db(self, *, emit_kind: str | None = "reset") -> None:
        ws = self.workspace_repo.get(self._workspace.id) or self.workspace_repo.ensure_default()
        self._workspace = ws
        self._clip_ids = self.workspace_repo.get_clip_ids(ws.id)
        self._clips = self.clip_repo.get_many(self._clip_ids)
        self._clip_ids = [cid for cid in self._clip_ids if cid in self._clips]
        self._by_path = {clip.path_key: cid for cid, clip in self._clips.items()}
        self._previews.clear()
        self._recompute_previews()
        self._last_data_version = self.db.data_version()
        if emit_kind:
            self._emit(emit_kind, self._clip_ids)

    def sync_external_changes(self) -> bool:
        """O(1) PRAGMA data_version check: reload only when another process (CLI/MCP) committed."""
        current_ver = self.db.data_version()
        if current_ver == self._last_data_version:
            return False
        self._reload_from_db(emit_kind="external_sync")
        return True

    def list_workspaces(self) -> list[Workspace]:
        return self.workspace_repo.list_all()

    def create_workspace(self, name: str, *, activate: bool = True) -> Workspace:
        clean_name = name.strip() or "Untitled"
        try:
            ws = self.workspace_repo.create(clean_name, recipe=self._workspace.recipe, activate=activate)
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"Workspace '{clean_name}' already exists.") from exc
        if activate:
            self._workspace = ws
            self._reload_from_db(emit_kind="reset")
        return ws

    def switch_workspace(self, workspace_id: int) -> Workspace:
        try:
            ws = self.workspace_repo.set_active(workspace_id)
        except KeyError as exc:
            raise NotFoundError(f"Workspace {workspace_id} not found") from exc
        self._workspace = ws
        self._reload_from_db(emit_kind="reset")
        return ws

    def update_recipe(self, recipe: RenameOptions) -> Workspace:
        self._workspace = self.workspace_repo.update_recipe(self._workspace.id, recipe)
        self._recompute_previews()
        self._last_data_version = self.db.data_version()
        self._emit("recipe_changed", self._clip_ids)
        return self._workspace

    def stage_files(self, paths: Sequence[str], *, actor: str = "gui") -> list[Clip]:
        """Stage file paths (or folders) into the active workspace, reusing existing Clip IDs or minting once."""
        expanded: list[str] = []
        for raw in paths:
            p = os.path.abspath(raw)
            if os.path.isdir(p):
                for entry in sorted(os.listdir(p)):
                    full = os.path.join(p, entry)
                    if os.path.isfile(full) and os.path.splitext(entry)[1].lower() in VIDEO_EXTENSIONS:
                        expanded.append(full)
            elif os.path.isfile(p) or p:
                expanded.append(p)
        if not expanded:
            return []

        existing_by_path = self.clip_repo.get_many_by_paths(expanded)
        embedded_ids = [cid for p in expanded if (cid := extract_clip_id(os.path.basename(p))) is not None]
        existing_by_id = self.clip_repo.get_many(embedded_ids)

        now = utc_now_iso()
        before_ids = list(self._clip_ids)
        to_upsert: list[Clip] = []
        staged_clips: list[Clip] = []
        new_ids: list[str] = []

        for path in expanded:
            pkey = normalize_path_key(path)
            if pkey in self._by_path:
                staged_clips.append(self._clips[self._by_path[pkey]])
                continue

            fname = os.path.basename(path)
            embedded = extract_clip_id(fname)
            existing = existing_by_path.get(pkey) or (existing_by_id.get(embedded) if embedded else None)

            if existing is not None:
                clip = existing if existing.path_key == pkey else existing.retarget(path, missing=False, updated_at=now)
                if clip != existing:
                    to_upsert.append(clip)
            else:
                clip_id = embedded if (embedded and is_valid_clip_id(embedded)) else mint_clip_id()
                title, year, res = parse_initial_metadata(path)
                try:
                    st = os.stat(path)
                    size_bytes: int | None = st.st_size
                    mtime: float | None = st.st_mtime
                    missing = False
                except OSError:
                    size_bytes = None
                    mtime = None
                    missing = True
                clip = Clip(
                    clip_id=clip_id,
                    current_path=path,
                    original_path=path,
                    original_basename=os.path.splitext(fname)[0],
                    filename=fname,
                    movie_title=title,
                    year=year,
                    resolution=res,
                    size_bytes=size_bytes,
                    mtime=mtime,
                    missing=missing,
                    revision=1,
                    updated_at=now,
                    last_seen_at=now,
                )
                to_upsert.append(clip)

            self._clips[clip.clip_id] = clip
            self._by_path[clip.path_key] = clip.clip_id
            if clip.clip_id not in self._clip_ids:
                self._clip_ids.append(clip.clip_id)
                new_ids.append(clip.clip_id)
            staged_clips.append(clip)

        if to_upsert:
            self.clip_repo.upsert_many(to_upsert)
        if new_ids:
            self.workspace_repo.set_clip_ids(self._workspace.id, self._clip_ids)
            self.journal_repo.append(
                workspace_id=self._workspace.id,
                kind="workspace_clips",
                actor=actor,
                summary=f"Added {len(new_ids)} {'clip' if len(new_ids) == 1 else 'clips'} to workspace",
                payload={"before": before_ids, "after": list(self._clip_ids)},
            )
            self._recompute_previews()
            self._last_data_version = self.db.data_version()
            self._emit("reset", new_ids)
        return staged_clips

    def stage_clip_ids(self, clip_ids: Sequence[str], *, actor: str = "gui") -> list[Clip]:
        """Stage existing Clip Records from the library into the active workspace."""
        found = self.clip_repo.get_many(clip_ids)
        before_ids = list(self._clip_ids)
        added: list[Clip] = []
        for cid in clip_ids:
            clip = found.get(cid)
            if clip is None:
                continue
            self._clips[cid] = clip
            self._by_path[clip.path_key] = cid
            if cid not in self._clip_ids:
                self._clip_ids.append(cid)
                added.append(clip)
        if added:
            self.workspace_repo.set_clip_ids(self._workspace.id, self._clip_ids)
            self.journal_repo.append(
                workspace_id=self._workspace.id,
                kind="workspace_clips",
                actor=actor,
                summary=f"Added {len(added)} {'clip' if len(added) == 1 else 'clips'} from library",
                payload={"before": before_ids, "after": list(self._clip_ids)},
            )
            self._recompute_previews()
            self._last_data_version = self.db.data_version()
            self._emit("reset", [c.clip_id for c in added])
        return added

    def remove_clips(self, clip_ids: Sequence[str], *, actor: str = "gui") -> int:
        """Remove clips from the active workspace (preserving their Clip Records in SQLite)."""
        drop_set = set(clip_ids)
        before_ids = list(self._clip_ids)
        after_ids = [cid for cid in self._clip_ids if cid not in drop_set]
        removed = len(before_ids) - len(after_ids)
        if removed == 0:
            return 0
        self._clip_ids = after_ids
        for cid in drop_set:
            old = self._clips.pop(cid, None)
            if old:
                self._by_path.pop(old.path_key, None)
            self._previews.pop(cid, None)
        self.workspace_repo.set_clip_ids(self._workspace.id, self._clip_ids)
        self.journal_repo.append(
            workspace_id=self._workspace.id,
            kind="workspace_clips",
            actor=actor,
            summary=f"Removed {removed} {'clip' if removed == 1 else 'clips'} from workspace",
            payload={"before": before_ids, "after": after_ids},
        )
        self._recompute_previews()
        self._last_data_version = self.db.data_version()
        self._emit("reset", list(drop_set))
        return removed

    def edit_clips(
        self,
        edits_by_id: dict[str, ClipEdit],
        *,
        actor: str = "gui",
        summary: str | None = None,
        record_journal: bool = True,
    ) -> list[Clip]:
        """Atomically validate, persist, and journal one or more clip edits."""
        if not edits_by_id:
            return []
        missing_from_mem = [cid for cid in edits_by_id if cid not in self._clips]
        extra_clips = self.clip_repo.get_many(missing_from_mem) if missing_from_mem else {}
        now = utc_now_iso()
        updated: list[Clip] = []
        journal_changes: list[dict[str, Any]] = []

        for cid, edit in edits_by_id.items():
            if edit.is_empty():
                continue
            current = self._clips.get(cid) or extra_clips.get(cid)
            if current is None:
                raise NotFoundError(f"Clip {cid} not found")
            try:
                nxt = current.with_edit(edit, bump_revision=True, updated_at=now)
            except DomainValidationError as exc:
                raise ValidationError(str(exc), details={"clip_id": cid, "field": exc.field_name}) from exc
            if nxt.to_dict() == current.to_dict():
                continue
            patch_dict = edit.to_patch_dict()
            before_patch = {k: getattr(current, k) for k in patch_dict}
            if "cast" in before_patch:
                before_patch["cast"] = list(before_patch["cast"])
            journal_changes.append({"clip_id": cid, "before": before_patch, "after": patch_dict})
            updated.append(nxt)

        if not updated:
            return []

        self.clip_repo.upsert_many(updated)
        if record_journal:
            self.journal_repo.append(
                workspace_id=self._workspace.id,
                kind="clip_edit",
                actor=actor,
                summary=summary or f"Edited {len(updated)} {'clip' if len(updated) == 1 else 'clips'}",
                payload={"changes": journal_changes},
            )
        changed_ids: list[str] = []
        for clip in updated:
            if clip.clip_id in self._clips:
                self._clips[clip.clip_id] = clip
                changed_ids.append(clip.clip_id)
        if changed_ids:
            self._recompute_previews()
            self._emit("clips_updated", changed_ids)
        self._last_data_version = self.db.data_version()
        return updated

    def apply_probe_results(self, results: Sequence[MediaProbeResult]) -> int:
        """Persist non-undoable technical probe results (resolution, duration, HDR) in one batch."""
        now = utc_now_iso()
        updated: list[Clip] = []
        for res in results:
            if res.error:
                continue
            cid = self._by_path.get(normalize_path_key(res.filepath))
            if not cid or cid not in self._clips:
                continue
            clip = self._clips[cid]
            edit = ClipEdit(
                resolution=res.resolution or clip.resolution,
                media_format=res.media_format or clip.media_format,
                duration_sec=res.duration_sec if res.duration_sec is not None else clip.duration_sec,
                missing=False,
            )
            nxt = clip.with_edit(edit, bump_revision=True, updated_at=now)
            updated.append(nxt)
            self._clips[cid] = nxt
        if updated:
            self.clip_repo.upsert_many(updated)
            self._recompute_previews()
            self._last_data_version = self.db.data_version()
            self._emit("clips_updated", [c.clip_id for c in updated])
        return len(updated)

    def relink_clip(self, clip_id: str, new_path: str) -> Clip:
        """Relink a single missing clip to a replacement file on disk (load-time resolution, not undoable)."""
        clip = self._clips.get(clip_id) or self.clip_repo.get(clip_id)
        if clip is None:
            raise NotFoundError(f"Clip {clip_id} not found")
        if not os.path.isfile(new_path):
            raise ValidationError(f"Replacement file does not exist: {new_path}")
        old_key = clip.path_key
        now = utc_now_iso()
        new_base = os.path.splitext(os.path.basename(new_path))[0]
        relinked = Clip(
            clip_id=clip.clip_id,
            current_path=new_path,
            original_path=clip.original_path,
            original_basename=new_base,
            filename=os.path.basename(new_path),
            movie_title=clip.movie_title,
            year=clip.year,
            tmdb_movie_id=clip.tmdb_movie_id,
            media_type=clip.media_type,
            resolution=clip.resolution,
            media_format=clip.media_format,
            duration_sec=clip.duration_sec,
            platform=clip.platform,
            standard=clip.standard,
            scene_tag=clip.scene_tag,
            cast=clip.cast,
            size_bytes=os.path.getsize(new_path),
            mtime=os.path.getmtime(new_path),
            missing=False,
            revision=clip.revision + 1,
            updated_at=now,
            last_seen_at=now,
        )
        self.clip_repo.upsert_many([relinked])
        if clip_id in self._clips:
            self._by_path.pop(old_key, None)
            self._clips[clip_id] = relinked
            self._by_path[relinked.path_key] = clip_id
            self._recompute_previews()
            self._emit("clips_updated", [clip_id])
        self._last_data_version = self.db.data_version()
        return relinked

    def plan_rename(self, *, check_disk: bool = True) -> RenamePlan:
        return self.planner.plan_batch(
            self.ordered_clips(),
            self._workspace.recipe,
            workspace_id=self._workspace.id,
            check_disk=check_disk,
        )

    def execute_rename(
        self,
        plan: RenamePlan | None = None,
        *,
        actor: str = "gui",
        on_collision: Callable[[Any], str] | None = None,
        force_overwrite_different_clip: bool = False,
    ) -> RenameBatchResult:
        active_plan = plan or self.plan_rename(check_disk=True)
        res = self.executor.execute_plan(
            active_plan,
            actor=actor,
            on_collision=on_collision,
            force_overwrite_different_clip=force_overwrite_different_clip,
        )
        if res.renamed > 0:
            self._reload_from_db(emit_kind="clips_updated")
        return res

    def undo(self, journal_id: int | None = None) -> UndoResult:
        """Undo either a specific journal entry or the latest undoable entry for the active workspace."""
        entry = (
            self.journal_repo.get(journal_id)
            if journal_id is not None
            else self.journal_repo.latest_undoable(self._workspace.id)
        )
        if entry is None:
            raise NotFoundError("Nothing to undo")

        if entry.kind == "rename_batch":
            res = self.executor.undo_rename_batch(entry.id)
            self._reload_from_db(emit_kind="clips_updated")
            return res

        if entry.kind == "clip_edit":
            raw_changes: Any = entry.payload.get("changes")
            changes = (
                [cast(dict[str, Any], ch) for ch in cast(list[Any], raw_changes) if isinstance(ch, dict)]
                if isinstance(raw_changes, list)
                else []
            )
            edits = {
                str(ch["clip_id"]): ClipEdit.from_patch_dict(cast(dict[str, Any], ch["before"]))
                for ch in changes
                if isinstance(ch.get("before"), dict)
            }
            self.edit_clips(edits, record_journal=False)
            self.journal_repo.set_state(entry.id, "undone")
            self._last_data_version = self.db.data_version()
            return UndoResult(journal_id=entry.id, reverted=len(edits), skipped=0)

        if entry.kind == "workspace_clips":
            raw_before: Any = entry.payload.get("before")
            before_ids = [str(cid) for cid in cast(list[Any], raw_before)] if isinstance(raw_before, list) else []
            self.workspace_repo.set_clip_ids(self._workspace.id, before_ids)
            self.journal_repo.set_state(entry.id, "undone")
            self._reload_from_db(emit_kind="reset")
            return UndoResult(journal_id=entry.id, reverted=1, skipped=0)

        raise ValidationError(f"Unsupported journal kind: {entry.kind}")

    def redo(self, journal_id: int | None = None) -> UndoResult:
        """Redo either a specific journal entry or the latest undone entry for the active workspace."""
        entry = (
            self.journal_repo.get(journal_id)
            if journal_id is not None
            else self.journal_repo.latest_redoable(self._workspace.id)
        )
        if entry is None:
            raise NotFoundError("Nothing to redo")

        if entry.kind == "rename_batch":
            res = self.executor.reapply_rename_batch(entry.id)
            self._reload_from_db(emit_kind="clips_updated")
            return res

        if entry.kind == "clip_edit":
            raw_changes_r: Any = entry.payload.get("changes")
            changes_r = (
                [cast(dict[str, Any], ch) for ch in cast(list[Any], raw_changes_r) if isinstance(ch, dict)]
                if isinstance(raw_changes_r, list)
                else []
            )
            edits = {
                str(ch["clip_id"]): ClipEdit.from_patch_dict(cast(dict[str, Any], ch["after"]))
                for ch in changes_r
                if isinstance(ch.get("after"), dict)
            }
            self.edit_clips(edits, record_journal=False)
            self.journal_repo.set_state(entry.id, "applied")
            self._last_data_version = self.db.data_version()
            return UndoResult(journal_id=entry.id, reverted=len(edits), skipped=0)

        if entry.kind == "workspace_clips":
            raw_after: Any = entry.payload.get("after")
            after_ids = [str(cid) for cid in cast(list[Any], raw_after)] if isinstance(raw_after, list) else []
            self.workspace_repo.set_clip_ids(self._workspace.id, after_ids)
            self.journal_repo.set_state(entry.id, "applied")
            self._reload_from_db(emit_kind="reset")
            return UndoResult(journal_id=entry.id, reverted=1, skipped=0)

        raise ValidationError(f"Unsupported journal kind: {entry.kind}")

    def recent_journal(self, *, limit: int = 100) -> list[JournalEntry]:
        return self.journal_repo.list_recent(workspace_id=self._workspace.id, limit=limit)

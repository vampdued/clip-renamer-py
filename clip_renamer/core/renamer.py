"""Deep RenamePlanner & RenameExecutor with bulk prefetch, normcase collisions, NFO, and CommandJournal undo."""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Callable, Sequence
from xml.sax.saxutils import escape

from clip_renamer.core.catalog import ActressCatalog
from clip_renamer.domain.clip import (
    Clip,
    PlanItemStatus,
    RenameBatchResult,
    RenameOptions,
    RenamePlan,
    RenamePlanItem,
    UndoResult,
    normalize_path_key,
)
from clip_renamer.domain.identity import add_collision_suffix, extract_clip_id, is_valid_clip_id, mint_clip_id
from clip_renamer.domain.template import TemplateEngine
from clip_renamer.storage.db import utc_now_iso
from clip_renamer.storage.repositories import ClipRepository, JournalRepository


def write_kodi_nfo(video_path: str, clip: Clip) -> str:
    """Write a minimal Kodi-compatible .nfo sidecar beside the renamed clip."""
    nfo_path = os.path.splitext(video_path)[0] + ".nfo"
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        "<movie>",
        f"  <title>{escape(clip.movie_title or clip.original_basename)}</title>",
    ]
    if clip.year is not None:
        lines.append(f"  <year>{clip.year}</year>")
    if clip.tmdb_movie_id is not None:
        lines.append(f'  <uniqueid type="tmdb" default="true">{clip.tmdb_movie_id}</uniqueid>')
    lines.append(f'  <uniqueid type="clip_renamer">{escape(clip.clip_id)}</uniqueid>')
    if clip.scene_tag:
        lines.append(f"  <tagline>{escape(clip.scene_tag)}</tagline>")
    for code in clip.cast:
        lines.append(f"  <actor><name>{escape(code)}</name></actor>")
    lines.append("</movie>")
    with open(nfo_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return nfo_path


class RenamePlanner:
    """Pure bulk-prefetched rename planner scaling cleanly to 10,000+ clips."""

    def __init__(self, catalog: ActressCatalog) -> None:
        self.catalog = catalog

    def plan_batch(
        self,
        clips: Sequence[Clip],
        options: RenameOptions,
        *,
        workspace_id: int | None = None,
        check_disk: bool = True,
    ) -> RenamePlan:
        """Compute a complete RenamePlan in O(N) with 1 SQLite query for the actress codebook."""
        resolver = self.catalog.snapshot()
        seen_dst_keys: dict[str, int] = {}
        draft_items: list[tuple[Clip, str, str, str, PlanItemStatus, str]] = []

        for clip in clips:
            src = clip.current_path
            src_dir = clip.directory
            codes = resolver.codes_for(clip.cast)
            proposed = TemplateEngine.render(
                clip,
                options.template_pattern,
                cast_codes=codes,
                include_media_format=options.include_media_format,
            )
            dst = os.path.join(src_dir, proposed) if src_dir else proposed
            dst_key = normalize_path_key(dst)
            src_key = normalize_path_key(src)

            if clip.missing or (check_disk and not os.path.exists(src)):
                status: PlanItemStatus = "missing"
                reason = "Source file missing on disk"
            elif TemplateEngine.exceeds_path_budget(src_dir, proposed):
                status = "path-too-long"
                reason = "Filename is too long for Windows (255-character limit). Shorten the title or scene tag."
            elif dst_key == src_key and os.path.basename(dst) == os.path.basename(src):
                status = "unchanged"
                reason = ""
            elif check_disk and os.path.exists(dst) and dst_key != src_key:
                status = "exists"
                reason = "Destination already exists on disk"
            else:
                status = "will-rename"
                reason = ""

            if status not in ("missing", "path-too-long"):
                seen_dst_keys[dst_key] = seen_dst_keys.get(dst_key, 0) + 1
            draft_items.append((clip, proposed, dst, dst_key, status, reason))

        final_items: list[RenamePlanItem] = []
        for clip, proposed, dst, dst_key, status, reason in draft_items:
            if status in ("will-rename", "unchanged") and seen_dst_keys.get(dst_key, 0) > 1:
                status = "duplicate-name"
                reason = "Multiple clips resolve to the same destination filename."
            final_items.append(
                RenamePlanItem(
                    clip_id=clip.clip_id,
                    src_path=clip.current_path,
                    dst_path=dst,
                    proposed_name=proposed,
                    status=status,
                    reason=reason,
                )
            )
        return RenamePlan(workspace_id=workspace_id, options=options, items=tuple(final_items))


class RenameExecutor:
    """Executes a RenamePlan on disk, rekeys Clip records in place, and logs one CommandJournal entry."""

    def __init__(self, clip_repo: ClipRepository, journal_repo: JournalRepository) -> None:
        self.clip_repo = clip_repo
        self.journal_repo = journal_repo

    def _resolve_collision_dst(self, dst_path: str) -> str:
        directory, name = os.path.split(dst_path)
        for idx in range(1, 10_000):
            candidate = os.path.join(directory, add_collision_suffix(name, idx))
            if not os.path.exists(candidate):
                return candidate
        raise OSError(f"Unable to find free collision suffix for {dst_path}")

    def execute_plan(
        self,
        plan: RenamePlan,
        *,
        actor: str = "gui",
        on_collision: Callable[[RenamePlanItem], str] | None = None,
        force_overwrite_different_clip: bool = False,
    ) -> RenameBatchResult:
        """Execute pending items in plan, keeping Clip IDs immutable and committing DB updates in bulk."""
        pending = plan.pending_items
        if not pending:
            return RenameBatchResult(journal_id=None, renamed=0, skipped=len(plan.items))

        clips_by_id = self.clip_repo.get_many([item.clip_id for item in pending])
        now = utc_now_iso()
        updated_clips: list[Clip] = []
        journal_items: list[tuple[str, str, str, str | None, str]] = []
        moves: list[tuple[str, str, str]] = []
        errors: list[str] = []
        skipped = len(plan.items) - len(pending)

        for item in pending:
            clip = clips_by_id.get(item.clip_id)
            if clip is None:
                errors.append(f"Clip {item.clip_id} not found in database")
                skipped += 1
                continue
            if not os.path.exists(item.src_path):
                errors.append(f"Source missing: {item.src_path}")
                skipped += 1
                continue

            # Ensure clip has a minted Clip ID
            clip_id = clip.clip_id if is_valid_clip_id(clip.clip_id) else mint_clip_id()
            final_dst = item.dst_path
            src_key = normalize_path_key(item.src_path)
            dst_key = normalize_path_key(final_dst)

            if os.path.exists(final_dst) and dst_key != src_key:
                existing_id = extract_clip_id(os.path.basename(final_dst))
                decision = plan.options.collision_strategy
                if decision == "ask":
                    decision = on_collision(item) if on_collision else "skip"  # type: ignore[assignment]
                if decision == "skip":
                    skipped += 1
                    continue
                if decision == "suffix":
                    final_dst = self._resolve_collision_dst(final_dst)
                elif decision == "overwrite":
                    if existing_id and existing_id != clip_id and not force_overwrite_different_clip:
                        errors.append(
                            f"Skipped: destination belongs to a different clip ({existing_id}). Choose Suffix or rename that clip first."
                        )
                        skipped += 1
                        continue
                else:
                    skipped += 1
                    continue

            try:
                os.makedirs(os.path.dirname(final_dst) or ".", exist_ok=True)
                shutil.move(item.src_path, final_dst)
            except OSError as exc:
                errors.append(f"Rename failed ({item.src_path} -> {final_dst}): {exc}")
                skipped += 1
                continue

            retargeted = clip.retarget(final_dst, missing=False, bump_revision=True, updated_at=now)
            nfo_path: str | None = None
            if plan.options.generate_nfo:
                try:
                    nfo_path = write_kodi_nfo(final_dst, retargeted)
                except OSError as exc:
                    errors.append(f"NFO write failed for {final_dst}: {exc}")

            updated_clips.append(retargeted)
            journal_items.append((clip_id, item.src_path, final_dst, nfo_path, "renamed"))
            moves.append((clip_id, item.src_path, final_dst))

        journal_id: int | None = None
        if updated_clips:
            self.clip_repo.upsert_many(updated_clips)
            entry = self.journal_repo.append(
                workspace_id=plan.workspace_id,
                kind="rename_batch",
                actor=actor,
                summary=f"Renamed {len(updated_clips)} {'clip' if len(updated_clips) == 1 else 'clips'}",
                payload={"strategy": plan.options.collision_strategy, "count": len(updated_clips)},
                rename_items=journal_items,
            )
            journal_id = entry.id

        return RenameBatchResult(
            journal_id=journal_id,
            renamed=len(updated_clips),
            skipped=skipped,
            errors=tuple(errors),
            moves=tuple(moves),
        )

    def undo_rename_batch(self, journal_id: int) -> UndoResult:
        """Revert applied items of a rename_batch journal entry in reverse order."""
        entry = self.journal_repo.get(journal_id)
        if entry is None or entry.kind != "rename_batch":
            return UndoResult(journal_id=journal_id, reverted=0, skipped=0, errors=("Rename batch not found",))

        applied_items = [it for it in reversed(entry.rename_items) if it.undo_state == "applied"]
        clips_by_id = self.clip_repo.get_many([it.clip_id for it in applied_items])
        now = utc_now_iso()
        reverted_ids: list[int] = []
        updated_clips: list[Clip] = []
        errors: list[str] = []
        skipped = 0

        for it in applied_items:
            if not os.path.exists(it.dst_path):
                errors.append(f"Renamed file missing: {it.dst_path}")
                skipped += 1
                continue
            if os.path.exists(it.src_path) and normalize_path_key(it.src_path) != normalize_path_key(it.dst_path):
                errors.append(f"Original path occupied: {it.src_path}")
                skipped += 1
                continue
            try:
                os.makedirs(os.path.dirname(it.src_path) or ".", exist_ok=True)
                shutil.move(it.dst_path, it.src_path)
                if it.nfo_path and os.path.exists(it.nfo_path):
                    os.unlink(it.nfo_path)
            except OSError as exc:
                errors.append(f"Undo move failed ({it.dst_path} -> {it.src_path}): {exc}")
                skipped += 1
                continue

            reverted_ids.append(it.id)
            clip = clips_by_id.get(it.clip_id)
            if clip is not None:
                updated_clips.append(clip.retarget(it.src_path, missing=False, bump_revision=True, updated_at=now))

        if updated_clips:
            self.clip_repo.upsert_many(updated_clips)
        if reverted_ids:
            self.journal_repo.mark_rename_items_state(journal_id, reverted_ids, "undone")

        return UndoResult(journal_id=journal_id, reverted=len(reverted_ids), skipped=skipped, errors=tuple(errors))

    def reapply_rename_batch(self, journal_id: int) -> UndoResult:
        """Re-apply undone items of a rename_batch journal entry in original order."""
        entry = self.journal_repo.get(journal_id)
        if entry is None or entry.kind != "rename_batch":
            return UndoResult(journal_id=journal_id, reverted=0, skipped=0, errors=("Rename batch not found",))

        undone_items = [it for it in entry.rename_items if it.undo_state == "undone"]
        clips_by_id = self.clip_repo.get_many([it.clip_id for it in undone_items])
        now = utc_now_iso()
        reapplied_ids: list[int] = []
        updated_clips: list[Clip] = []
        errors: list[str] = []
        skipped = 0

        for it in undone_items:
            if not os.path.exists(it.src_path):
                errors.append(f"Source file missing for re-apply: {it.src_path}")
                skipped += 1
                continue
            if os.path.exists(it.dst_path) and normalize_path_key(it.src_path) != normalize_path_key(it.dst_path):
                errors.append(f"Destination path occupied: {it.dst_path}")
                skipped += 1
                continue
            try:
                os.makedirs(os.path.dirname(it.dst_path) or ".", exist_ok=True)
                shutil.move(it.src_path, it.dst_path)
            except OSError as exc:
                errors.append(f"Re-apply move failed ({it.src_path} -> {it.dst_path}): {exc}")
                skipped += 1
                continue

            reapplied_ids.append(it.id)
            clip = clips_by_id.get(it.clip_id)
            if clip is not None:
                updated = clip.retarget(it.dst_path, missing=False, bump_revision=True, updated_at=now)
                updated_clips.append(updated)
                if it.nfo_path:
                    with contextlib.suppress(OSError):
                        write_kodi_nfo(it.dst_path, updated)

        if updated_clips:
            self.clip_repo.upsert_many(updated_clips)
        if reapplied_ids:
            self.journal_repo.mark_rename_items_state(journal_id, reapplied_ids, "applied")

        return UndoResult(journal_id=journal_id, reverted=len(reapplied_ids), skipped=skipped, errors=tuple(errors))

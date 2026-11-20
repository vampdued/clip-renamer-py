"""database/history_repo.py — Domain repository for Rename Batches and Item histories.

Also owns the Phase 6 data-edit undo capture: every agent data edit
(``clip.edit`` / ``codebook.edit`` / ``template.edit`` / ``template.add``)
records one :class:`DataEditModel` row here carrying the inverse payload.
Phase 7 wired ``op_undo`` to consume these rows. See ``schema.py`` v6
for the row-shape contract.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .connection import AppDatabase
from .clip_repo import ClipRecordModel, ClipRepository

import clip_identity

logger = logging.getLogger(__name__)


@dataclass
class RenameItemModel:
    """Domain model representing a single renamed file entry."""

    src_path: str
    dst_path: str
    status: str
    id: Optional[int] = None
    batch_id: Optional[int] = None
    nfo_path: Optional[str] = None
    file_size: Optional[int] = None
    duration: Optional[str] = None
    resolution: Optional[str] = None
    media_format: Optional[str] = None
    #: The clip's immutable Clip ID, so history remains joinable to identity
    #: after later renames. NULL for items recorded before the identity
    #: migration or for plans without an ID.
    clip_id: Optional[str] = None
    # Per-item undo state: 'applied' while the file sits at dst_path,
    # 'undone' once it has been moved back to src_path. A batch is sealed
    # (is_undone) only when every successful item is undone.
    undo_state: str = "applied"

    def to_legacy_dict(self) -> Dict[str, Any]:
        """Convert item to legacy dict structure used by history dialogs."""
        data: Dict[str, Any] = {
            "src": self.src_path,
            "dst": self.dst_path,
            "original_name": os.path.basename(self.src_path),
            "new_name": os.path.basename(self.dst_path) if self.dst_path else "",
            "clip_id": self.clip_id,
            "undo_state": self.undo_state,
        }
        if self.status not in ("success", "renamed"):
            data["error"] = self.status
        return data


@dataclass
class RenameBatchModel:
    """Domain model representing a batch rename session."""

    timestamp: str
    total_files: int
    batch_uuid: str = ""
    id: Optional[int] = None
    strategy_used: str = "ask"
    is_undone: bool = False
    undone_at: Optional[str] = None
    items: List[RenameItemModel] = field(default_factory=list)

    def to_legacy_dict(self) -> Dict[str, Any]:
        """Convert batch to legacy dict structure used by UI and history dialog."""
        renamed_items = [i for i in self.items if i.status in ("success", "renamed")]
        undone_items = [i for i in renamed_items if i.undo_state == "undone"]
        return {
            "id": self.id,
            "batch_uuid": self.batch_uuid,
            "timestamp": self.timestamp,
            "renames": [item.to_legacy_dict() for item in self.items],
            "total_files": self.total_files,
            "strategy_used": self.strategy_used,
            "is_undone": self.is_undone,
            "undone_at": self.undone_at,
            # Rollup counts so dialogs can offer per-direction actions
            # (undo the applied remainder, re-apply the undone part).
            "applied_items": len(renamed_items) - len(undone_items),
            "undone_items": len(undone_items),
            "safety_adjustments": 0,
            "path_too_long_skips": 0,
        }


@dataclass
class DataEditModel:
    """One captured agent data edit: the inverse payload Phase 7's undo applies.

    ``id`` is the stable undo id Phase 7 addresses. ``revision_before`` /
    ``revision_after`` are TEXT (ints for clips/codebook, SHA-256 hex for
    templates — see ``revision_type``). ``inverse_json`` holds the previous
    values; applying them restores the pre-edit state. ``forward_json``
    holds the values the edit applied, for audit display.
    """

    operation: str = ""  # 'clip.edit' | 'codebook.edit' | 'template.edit' | 'template.add'
    target: str = ""  # clip path_key | 'codebook:<id>' | 'template:<name>'
    revision_type: str = "int"  # 'int' | 'sha256'
    revision_after: str = ""
    actor: str = ""
    summary: str = ""
    id: Optional[int] = None
    batch_uuid: str = ""
    kind: str = "data_edit"
    created_at: str = ""
    revision_before: Optional[str] = None
    inverse: Dict[str, Any] = field(default_factory=dict)
    forward: Dict[str, Any] = field(default_factory=dict)
    is_undone: bool = False
    undone_at: Optional[str] = None
    #: Grouped-History-undo key (schema v10): rows from one bulk edit share
    #: one id and undo/redo as one History step. NULL = pre-group row, which
    #: behaves as a singleton group of one — no backfill needed.
    undo_group_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "batch_uuid": self.batch_uuid,
            "kind": self.kind,
            "created_at": self.created_at,
            "actor": self.actor,
            "operation": self.operation,
            "target": self.target,
            "revision_type": self.revision_type,
            "revision_before": self.revision_before,
            "revision_after": self.revision_after,
            "inverse": dict(self.inverse),
            "forward": dict(self.forward),
            "summary": self.summary,
            "is_undone": self.is_undone,
            "undone_at": self.undone_at,
            "undo_group_id": self.undo_group_id,
        }


class HistoryRepository:
    """Data Access Layer for batch rename history and undo tracking."""

    def __init__(self, db: AppDatabase, clip_repo: ClipRepository) -> None:
        self.db = db
        #: Clip identity source for undo/re-apply rekeying. Required (F-106):
        #: the optional wiring silently switched _clip_conflict's truth source
        #: between DB arbitration and filename parsing. Callers that only need
        #: batch bookkeeping still pass a ClipRepository — it is inert until
        #: a rekey/undo touches clip identity.
        self.clip_repo = clip_repo

    # ------------------------------------------------------------------
    # Clip identity across undo / re-apply
    # ------------------------------------------------------------------

    @staticmethod
    def _item_clip_id(item: RenameItemModel, path_hint: str = "") -> Optional[str]:
        """The identity to carry, from the batch item or the filename token."""
        clip_id = clip_identity.normalize_clip_id(item.clip_id)
        if clip_id is not None:
            return clip_id
        return clip_identity.extract_clip_id(path_hint)

    def _clip_conflict(self, path: str, clip_id: Optional[str]) -> Optional[str]:
        """The different Clip ID occupying ``path``, if any.

        Undo/re-apply must never silently merge two clips: if the path is owned
        by a different identity, the move is refused and reported.
        """
        if not path or not clip_id:
            return None
        if self.clip_repo is not None:
            # A lookup failure must refuse the move, not silently fall back to
            # filename parsing: identity arbitration needs the database.
            occupant = self.clip_repo.get_by_path(path)
            if occupant is not None and occupant.clip_id:
                return occupant.clip_id if occupant.clip_id != clip_id else None
        named = clip_identity.extract_clip_id(path)
        if named is not None and named != clip_id:
            return named
        return None

    def _rekey_clip(
        self,
        old_path: str,
        new_path: str,
        clip_id: Optional[str],
        *,
        original_path: str = "",
    ) -> None:
        """Move the Clip Record with the file, preserving identity and metadata.

        When the batch predates identity (or the record was pruned), a minimal
        record is created rather than leaving the moved file unidentified.
        """
        if self.clip_repo is None:
            return

        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        try:
            moved = self.clip_repo.rekey(
                old_path,
                new_path,
                filename=os.path.basename(new_path),
                renamed_at=now,
                clip_id=clip_id,
            )
            if moved is not None:
                return
            if not clip_id:
                return
            self.clip_repo.upsert(
                ClipRecordModel(
                    path=new_path,
                    clip_id=clip_id,
                    # Undo passes the batch's original path: the record is being
                    # re-created, and the renamed path is not provenance.
                    original_path=original_path or new_path,
                    filename=os.path.basename(new_path),
                    renamed_at=now,
                    last_seen_at=now,
                    updated_at=now,
                )
            )
        except Exception as exc:
            raise RuntimeError(str(exc)) from exc

    def count(self) -> int:
        """Returns total count of rename batches in the database."""
        row = self.db.fetchone("SELECT COUNT(*) FROM rename_batches")
        return int(row[0]) if row else 0

    def record_batch(self, batch: RenameBatchModel) -> RenameBatchModel:
        """Persists a batch and all associated item operations atomically."""
        if not batch.batch_uuid:
            batch.batch_uuid = str(uuid.uuid4())
        if not batch.timestamp:
            batch.timestamp = time.strftime("%Y-%m-%dT%H:%M:%S")

        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO rename_batches (
                    batch_uuid, timestamp, total_files, strategy_used, is_undone, undone_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    batch.batch_uuid,
                    batch.timestamp,
                    batch.total_files,
                    batch.strategy_used,
                    1 if batch.is_undone else 0,
                    batch.undone_at,
                ),
            )
            batch.id = cur.lastrowid

            for item in batch.items:
                item.batch_id = batch.id
                cur.execute(
                    """
                    INSERT INTO rename_items (
                        batch_id, src_path, dst_path, nfo_path, status,
                        file_size, duration, resolution, media_format, clip_id, undo_state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch.id,
                        item.src_path,
                        item.dst_path,
                        item.nfo_path,
                        item.status,
                        item.file_size,
                        item.duration,
                        item.resolution,
                        item.media_format,
                        item.clip_id,
                        item.undo_state,
                    ),
                )
                item.id = cur.lastrowid

        return batch

    def get_batch(self, batch_id: int) -> Optional[RenameBatchModel]:
        """Fetch a single batch with its items by primary key."""
        batch_row = self.db.fetchone("SELECT * FROM rename_batches WHERE id = ?", (batch_id,))
        if not batch_row:
            return None

        item_rows = self.db.fetchall("SELECT * FROM rename_items WHERE batch_id = ? ORDER BY id ASC", (batch_id,))
        items = [
            RenameItemModel(
                id=r["id"],
                batch_id=r["batch_id"],
                src_path=r["src_path"],
                dst_path=r["dst_path"],
                nfo_path=r["nfo_path"],
                status=r["status"],
                file_size=r["file_size"],
                duration=r["duration"],
                resolution=r["resolution"],
                media_format=r["media_format"],
                clip_id=r["clip_id"],
                undo_state=r["undo_state"],
            )
            for r in item_rows
        ]

        return RenameBatchModel(
            id=batch_row["id"],
            batch_uuid=batch_row["batch_uuid"],
            timestamp=batch_row["timestamp"],
            total_files=batch_row["total_files"],
            strategy_used=batch_row["strategy_used"],
            is_undone=bool(batch_row["is_undone"]),
            undone_at=batch_row["undone_at"],
            items=items,
        )

    def get_all_batches(self, limit: int = 100, chronological: bool = True) -> List[RenameBatchModel]:
        """
        Fetch batches. If chronological is True, order by id ASC (legacy list ordering).
        If False, order by id DESC (most recent first).
        """
        order = "ASC" if chronological else "DESC"
        batch_rows = self.db.fetchall(f"SELECT * FROM rename_batches ORDER BY id {order} LIMIT ?", (limit,))
        if not batch_rows:
            return []

        batches = []
        for b in batch_rows:
            batch_id = b["id"]
            item_rows = self.db.fetchall("SELECT * FROM rename_items WHERE batch_id = ? ORDER BY id ASC", (batch_id,))
            items = [
                RenameItemModel(
                    id=r["id"],
                    batch_id=r["batch_id"],
                    src_path=r["src_path"],
                    dst_path=r["dst_path"],
                    nfo_path=r["nfo_path"],
                    status=r["status"],
                    file_size=r["file_size"],
                    duration=r["duration"],
                    resolution=r["resolution"],
                    media_format=r["media_format"],
                    clip_id=r["clip_id"],
                    undo_state=r["undo_state"],
                )
                for r in item_rows
            ]
            batches.append(
                RenameBatchModel(
                    id=b["id"],
                    batch_uuid=b["batch_uuid"],
                    timestamp=b["timestamp"],
                    total_files=b["total_files"],
                    strategy_used=b["strategy_used"],
                    is_undone=bool(b["is_undone"]),
                    undone_at=b["undone_at"],
                    items=items,
                )
            )
        return batches

    def renamed_items_since(self, timestamp: str) -> List[Tuple[str, str]]:
        """(src, dst) pairs of successful renames from batches at/after ``timestamp``.

        Batch timestamps have second precision, so a batch recorded in the same
        second is included; that over-approximation is harmless because callers
        only follow paths that are actually missing. Undone items contribute
        nothing: their files were moved back to their original names.
        """
        rows = self.db.fetchall(
            """
            SELECT i.src_path, i.dst_path
            FROM rename_items i
            JOIN rename_batches b ON b.id = i.batch_id
            WHERE b.timestamp >= ?
              AND i.undo_state = 'applied'
              AND i.status IN ('success', 'renamed')
              AND i.dst_path IS NOT NULL
              AND i.dst_path != ''
            ORDER BY b.id ASC, i.id ASC
            """,
            (timestamp,),
        )
        return [(r["src_path"], r["dst_path"]) for r in rows]

    def mark_undone(self, batch_id: int) -> bool:
        """Marks every still-applied item of a batch undone and rolls the batch up.

        Whole-batch convenience over :meth:`mark_items_undone`; returns False
        when there is nothing left to mark.
        """
        rows = self.db.fetchall(
            "SELECT id FROM rename_items WHERE batch_id = ? AND undo_state != 'undone'",
            (batch_id,),
        )
        if not rows:
            return False
        self.mark_items_undone([int(r["id"]) for r in rows])
        return True

    def mark_items_undone(self, item_ids: Sequence[int]) -> None:
        """Marks specific items undone and re-rolls their batches' sealed state."""
        ids = [int(i) for i in item_ids]
        if not ids:
            return
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        placeholders = ",".join("?" * len(ids))
        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute(f"UPDATE rename_items SET undo_state = 'undone' WHERE id IN ({placeholders})", ids)
            cur.execute(
                f"SELECT DISTINCT batch_id FROM rename_items WHERE id IN ({placeholders})",
                ids,
            )
            for row in cur.fetchall():
                self._roll_up_batch_state(cur, int(row[0]), sealed_at=now)

    def mark_items_applied(self, item_ids: Sequence[int]) -> None:
        """Marks specific items applied again (re-apply of a batch) and re-rolls."""
        ids = [int(i) for i in item_ids]
        if not ids:
            return
        placeholders = ",".join("?" * len(ids))
        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute(f"UPDATE rename_items SET undo_state = 'applied' WHERE id IN ({placeholders})", ids)
            cur.execute(
                f"SELECT DISTINCT batch_id FROM rename_items WHERE id IN ({placeholders})",
                ids,
            )
            for row in cur.fetchall():
                self._roll_up_batch_state(cur, int(row[0]), sealed_at=None)

    def _roll_up_batch_state(self, cur, batch_id: int, sealed_at: Optional[str]) -> None:
        """Recomputes a batch's `is_undone` from its items (partial-aware).

        The batch is sealed only when it has successful items and every one of
        them is undone; a partially undone batch stays open so the remaining
        items can still be undone once their files are available again.
        """
        cur.execute(
            "SELECT COUNT(*), SUM(CASE WHEN undo_state = 'undone' THEN 1 ELSE 0 END) "
            "FROM rename_items WHERE batch_id = ? AND status IN ('success', 'renamed')",
            (batch_id,),
        )
        row = cur.fetchone()
        total = int(row[0] or 0)
        undone = int(row[1] or 0)
        if total > 0 and undone >= total:
            cur.execute(
                "UPDATE rename_batches SET is_undone = 1, undone_at = COALESCE(undone_at, ?) WHERE id = ?",
                (sealed_at or time.strftime("%Y-%m-%dT%H:%M:%S"), batch_id),
            )
        else:
            cur.execute(
                "UPDATE rename_batches SET is_undone = 0, undone_at = NULL WHERE id = ?",
                (batch_id,),
            )

    def delete_batch(self, batch_id: int) -> bool:
        """Permanently removes a batch record and all its associated items."""
        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM rename_batches WHERE id = ?", (batch_id,))
            return cur.rowcount > 0

    def clear_all(self) -> None:
        """Clears all rename history records."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM rename_items")
            conn.execute("DELETE FROM rename_batches")

    def as_legacy_history(self) -> List[Dict[str, Any]]:
        """
        Legacy adapter: returns list of dicts matching rename_history.json format,
        in chronological order (id ASC) so entry[-1] is the most recent.
        """
        batches = self.get_all_batches(limit=1000, chronological=True)
        return [b.to_legacy_dict() for b in batches]

    def undo_batch(self, batch_id: int) -> Tuple[int, List[str]]:
        """Rolls back a batch by batch_id: reverts filenames and NFOs item by item.

        Per-item undo state means a partial rollback (some files missing) no
        longer seals the batch: the remaining items stay addressable and can be
        undone once their files are available again.
        """
        batch = self.get_batch(batch_id)
        if not batch:
            return 0, [f"Batch ID {batch_id} not found."]

        # Success vocabulary: the engine records 'renamed'; test fixtures use
        # 'success'. Anything else is not undone.
        candidates = [
            item for item in batch.items if item.status in ("success", "renamed") and item.src_path and item.dst_path
        ]
        if not candidates:
            return 0, [f"Batch ID {batch_id} has no successful renames to undo."]
        if all(item.undo_state == "undone" for item in candidates):
            return 0, [f"Batch ID {batch_id} has already been undone."]

        success_count = 0
        issues: List[str] = []
        reverted_ids: List[int] = []

        # Iterate in reverse order of rename operations.
        for item in reversed(candidates):
            if item.undo_state == "undone":
                continue
            src = item.src_path
            dst = item.dst_path
            clip_id = self._item_clip_id(item, dst)

            try:
                conflict = self._clip_conflict(src, clip_id) or self._clip_conflict(dst, clip_id)
                if conflict is not None:
                    issues.append(f"Refusing to undo {os.path.basename(dst)}: a path belongs to clip {conflict}.")
                    continue
                if os.path.exists(dst):
                    if not os.path.exists(src):
                        shutil.move(dst, src)
                        if item.id is not None:
                            reverted_ids.append(item.id)
                        success_count += 1
                        # Rollback associated NFO if present — the recorded path
                        # first, the derived one as a fallback.
                        dst_nfo = item.nfo_path or (os.path.splitext(dst)[0] + ".nfo")
                        src_nfo = os.path.splitext(src)[0] + ".nfo"
                        if os.path.exists(dst_nfo) and not os.path.exists(src_nfo):
                            shutil.move(dst_nfo, src_nfo)

                        # Identity follows the file back. The row keeps its Clip
                        # ID, cast, TMDB identity, original path, and stats.
                        try:
                            self._rekey_clip(dst, src, clip_id, original_path=src)
                        except Exception as exc:
                            issues.append(f"Moved {os.path.basename(dst)} but could not rekey its Clip Record: {exc}")

                        # Clean up created subfolder if it is now empty
                        dst_dir = os.path.dirname(dst)
                        src_dir = os.path.dirname(src)
                        if dst_dir != src_dir and os.path.exists(dst_dir):
                            try:
                                if not os.listdir(dst_dir):
                                    os.rmdir(dst_dir)
                            except Exception:
                                pass
                    else:
                        issues.append(f"Original exists: {os.path.basename(src)}")
                else:
                    issues.append(f"Renamed file missing: {os.path.basename(dst)}")
            except Exception as e:
                issues.append(f"Failed to restore {os.path.basename(dst)}: {e}")

        if reverted_ids:
            self.mark_items_undone(reverted_ids)

        return success_count, issues

    def reapply_batch(self, batch_id: int) -> Tuple[int, List[str]]:
        """Re-applies a batch's undone items: files and NFOs move back to their renamed paths.

        The redo counterpart of :meth:`undo_batch`. Only items currently marked
        undone move, in the original (forward) order, so it composes with a
        partial undo. A missing original or an occupied destination is reported
        as an issue and leaves that item undone for a later attempt.
        """
        batch = self.get_batch(batch_id)
        if not batch:
            return 0, [f"Batch ID {batch_id} not found."]

        candidates = [
            item
            for item in batch.items
            if item.status in ("success", "renamed") and item.src_path and item.dst_path and item.undo_state == "undone"
        ]
        if not candidates:
            return 0, [f"Batch ID {batch_id} has nothing to re-apply."]

        success_count = 0
        issues: List[str] = []
        applied_ids: List[int] = []

        for item in candidates:
            src = item.src_path
            dst = item.dst_path
            clip_id = self._item_clip_id(item, src)

            try:
                conflict = self._clip_conflict(dst, clip_id) or self._clip_conflict(src, clip_id)
                if conflict is not None:
                    issues.append(f"Refusing to re-apply {os.path.basename(src)}: a path belongs to clip {conflict}.")
                    continue
                if os.path.exists(dst):
                    issues.append(f"Renamed file already exists: {os.path.basename(dst)}")
                    continue
                if not os.path.exists(src):
                    issues.append(f"Original missing: {os.path.basename(src)}")
                    continue

                dst_dir = os.path.dirname(dst)
                if dst_dir and not os.path.isdir(dst_dir):
                    os.makedirs(dst_dir, exist_ok=True)
                shutil.move(src, dst)
                if item.id is not None:
                    applied_ids.append(item.id)
                success_count += 1

                src_nfo = os.path.splitext(src)[0] + ".nfo"
                dst_nfo = item.nfo_path or (os.path.splitext(dst)[0] + ".nfo")
                if os.path.exists(src_nfo) and not os.path.exists(dst_nfo):
                    shutil.move(src_nfo, dst_nfo)

                # Identity follows the file forward again.
                try:
                    self._rekey_clip(src, dst, clip_id, original_path=src)
                except Exception as exc:
                    issues.append(f"Moved {os.path.basename(src)} but could not rekey its Clip Record: {exc}")
            except Exception as e:
                issues.append(f"Failed to re-apply {os.path.basename(src)}: {e}")

        if applied_ids:
            self.mark_items_applied(applied_ids)

        return success_count, issues

    # ------------------------------------------------------------------
    # Data-edit undo capture (Phase 6 capture side; Phase 7 consumes)
    # ------------------------------------------------------------------

    def record_data_edit(self, edit: DataEditModel) -> DataEditModel:
        """Persist one captured data edit; returns it with its stable id.

        Raises on failure — the caller (the control-plane op) treats this as
        load-bearing, not observability: an edit whose capture row cannot be
        written is rolled back rather than left un-undoable.
        """
        if not edit.batch_uuid:
            edit.batch_uuid = str(uuid.uuid4())
        if not edit.created_at:
            edit.created_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO data_edit_history (
                    batch_uuid, kind, created_at, actor, operation, target,
                    revision_type, revision_before, revision_after,
                    inverse_json, forward_json, summary, is_undone, undone_at,
                    undo_group_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    edit.batch_uuid,
                    edit.kind,
                    edit.created_at,
                    edit.actor,
                    edit.operation,
                    edit.target,
                    edit.revision_type,
                    edit.revision_before,
                    edit.revision_after,
                    json.dumps(edit.inverse if isinstance(edit.inverse, dict) else {}, ensure_ascii=False),
                    json.dumps(edit.forward if isinstance(edit.forward, dict) else {}, ensure_ascii=False),
                    edit.summary,
                    1 if edit.is_undone else 0,
                    edit.undone_at,
                    edit.undo_group_id,
                ),
            )
            edit.id = cur.lastrowid
        return edit

    def _data_edit_row_to_model(self, row: Any) -> DataEditModel:
        try:
            parsed_i = json.loads(row["inverse_json"] or "{}")
            inverse = parsed_i if isinstance(parsed_i, dict) else {}
        except (TypeError, ValueError):
            inverse = {}
        try:
            parsed_f = json.loads(row["forward_json"] or "{}")
            forward = parsed_f if isinstance(parsed_f, dict) else {}
        except (TypeError, ValueError):
            forward = {}
        return DataEditModel(
            id=row["id"],
            batch_uuid=row["batch_uuid"],
            kind=row["kind"],
            created_at=row["created_at"],
            actor=row["actor"],
            operation=row["operation"],
            target=row["target"],
            revision_type=row["revision_type"],
            revision_before=row["revision_before"],
            revision_after=row["revision_after"],
            inverse=inverse if isinstance(inverse, dict) else {},
            forward=forward if isinstance(forward, dict) else {},
            summary=row["summary"],
            is_undone=bool(row["is_undone"]),
            undone_at=row["undone_at"],
            undo_group_id=row["undo_group_id"] if "undo_group_id" in row.keys() else None,
        )

    def list_data_edits_by_group(self, group_id: str) -> List[DataEditModel]:
        """All rows sharing one undo group, newest first (for group undo/redo).

        Group undo walks newest-first (stack discipline); group redo
        reverses this list. Empty for unknown groups — callers decide
        whether that is an error or a no-op.
        """
        rows = self.db.fetchall(
            "SELECT * FROM data_edit_history WHERE undo_group_id = ? ORDER BY id DESC",
            (group_id,),
        )
        return [self._data_edit_row_to_model(r) for r in rows]

    def get_data_edit(self, edit_id: int) -> Optional[DataEditModel]:
        """Fetch one captured data edit by its stable undo id."""
        row = self.db.fetchone("SELECT * FROM data_edit_history WHERE id = ?", (edit_id,))
        return self._data_edit_row_to_model(row) if row else None

    def list_data_edits(self, limit: int = 100) -> List[DataEditModel]:
        """Captured data edits, most recent first (for the History dialog, Phase 7)."""
        rows = self.db.fetchall("SELECT * FROM data_edit_history ORDER BY id DESC LIMIT ?", (max(1, limit),))
        return [self._data_edit_row_to_model(r) for r in rows]

    def mark_data_edit_undone(self, edit_id: int) -> bool:
        """Flag a captured data edit as undone (Phase 7's undo calls this)."""
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE data_edit_history SET is_undone = 1, undone_at = ? WHERE id = ?",
                (now, edit_id),
            )
            return cur.rowcount > 0

    def mark_data_edit_redone(self, edit_id: int) -> bool:
        """Clear a captured data edit's undone flag (Phase 1 redo calls this)."""
        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE data_edit_history SET is_undone = 0, undone_at = NULL WHERE id = ?",
                (edit_id,),
            )
            return cur.rowcount > 0

    def newer_data_edit_for(self, target: str, revision_after: str) -> Optional[DataEditModel]:
        """The newest non-undone data edit that moved ``target`` OFF ``revision_after``.

        Phase 7's out-of-order error names this id: it is the edit that must
        be undone first (its ``revision_before`` is the failed edit's
        ``revision_after`` — undo is a stack per record). None when the
        record changed outside the undoable edit stack (e.g. a direct GUI
        edit), in which case the caller says so explicitly.
        """
        row = self.db.fetchone(
            "SELECT * FROM data_edit_history"
            " WHERE target = ? AND revision_before = ? AND is_undone = 0"
            " ORDER BY id DESC LIMIT 1",
            (target, revision_after),
        )
        return self._data_edit_row_to_model(row) if row else None

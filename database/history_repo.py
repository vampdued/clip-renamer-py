"""database/history_repo.py — Domain repository for Rename Batches and Item histories."""

from __future__ import annotations

import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .connection import AppDatabase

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

    def to_legacy_dict(self) -> Dict[str, Any]:
        """Convert item to legacy dict structure used by history dialogs."""
        data: Dict[str, Any] = {
            "src": self.src_path,
            "dst": self.dst_path,
            "original_name": os.path.basename(self.src_path),
            "new_name": os.path.basename(self.dst_path) if self.dst_path else "",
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
        return {
            "id": self.id,
            "batch_uuid": self.batch_uuid,
            "timestamp": self.timestamp,
            "renames": [item.to_legacy_dict() for item in self.items],
            "total_files": self.total_files,
            "strategy_used": self.strategy_used,
            "is_undone": self.is_undone,
            "undone_at": self.undone_at,
            "safety_adjustments": 0,
            "path_too_long_skips": 0,
        }


class HistoryRepository:
    """Data Access Layer for batch rename history and undo tracking."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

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
                        file_size, duration, resolution, media_format
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        only follow paths that are actually missing. Undone batches contribute
        nothing: their renames were reverted.
        """
        rows = self.db.fetchall(
            """
            SELECT i.src_path, i.dst_path
            FROM rename_items i
            JOIN rename_batches b ON b.id = i.batch_id
            WHERE b.timestamp >= ?
              AND b.is_undone = 0
              AND i.status IN ('success', 'renamed')
              AND i.dst_path IS NOT NULL
              AND i.dst_path != ''
            ORDER BY b.id ASC, i.id ASC
            """,
            (timestamp,),
        )
        return [(r["src_path"], r["dst_path"]) for r in rows]

    def mark_undone(self, batch_id: int) -> bool:
        """Flags a batch as undone."""
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self.db.transaction() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE rename_batches SET is_undone = 1, undone_at = ? WHERE id = ?", (now, batch_id))
            return cur.rowcount > 0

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
        """
        Rolls back files in a batch by batch_id, reverting filenames and NFOs,
        and marks the batch as undone.
        """
        batch = self.get_batch(batch_id)
        if not batch:
            return 0, [f"Batch ID {batch_id} not found."]
        if batch.is_undone:
            return 0, [f"Batch ID {batch_id} has already been undone."]

        success_count = 0
        issues: List[str] = []

        # Iterate in reverse order of rename operations.
        # Success vocabulary: the engine records 'renamed'; test fixtures
        # use 'success'. Anything else is not undone.
        for item in reversed(batch.items):
            src = item.src_path
            dst = item.dst_path
            if not dst or not src or item.status not in ("success", "renamed"):
                continue

            try:
                if os.path.exists(dst):
                    if not os.path.exists(src):
                        shutil.move(dst, src)
                        success_count += 1
                        # Rollback associated NFO if present
                        dst_nfo = os.path.splitext(dst)[0] + ".nfo"
                        src_nfo = os.path.splitext(src)[0] + ".nfo"
                        if os.path.exists(dst_nfo) and not os.path.exists(src_nfo):
                            shutil.move(dst_nfo, src_nfo)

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

        if success_count > 0:
            self.mark_undone(batch_id)

        return success_count, issues

"""database/migration.py — Legacy data migrator and first-run seeder for clip_renamer.db.

Actress data is seeded from the curated in-repo fixture (``database.seed``)
when the actress table is empty; the legacy ``rename_history.json`` import
is preserved. There is no flat-file actress source anymore.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from dataclasses import dataclass

from .actress_repo import ActressRepository
from .connection import AppDatabase
from .history_repo import HistoryRepository, RenameBatchModel, RenameItemModel
from .seed import ensure_seed_actresses

logger = logging.getLogger(__name__)


@dataclass
class MigrationSummary:
    """Summary of imported legacy records."""

    actresses_imported: int = 0
    batches_imported: int = 0
    items_imported: int = 0
    history_backup_created: bool = False


class LegacyDataMigrator:
    """Migrates the legacy rename-history JSON into the unified AppDatabase.

    Actress data no longer has a flat-file source: first-run seeding comes
    from the curated ``database.seed`` fixture, gated on an empty table.
    """

    def __init__(
        self,
        db: AppDatabase,
        history_json_path: str = "rename_history.json",
        tmdb_cache_path: str = "tmdb_cache.db",
    ) -> None:
        self.db = db
        self.history_json_path = os.path.abspath(history_json_path)
        self.tmdb_cache_path = os.path.abspath(tmdb_cache_path)

        self.actress_repo = ActressRepository(db)
        self.history_repo = HistoryRepository(db)

    def run_auto_migration_if_needed(self) -> MigrationSummary:
        """
        Seeds actress data on a fresh database and migrates the legacy
        rename-history JSON if the history table is unpopulated.
        Safely creates a .bak backup of the legacy history file.
        """
        summary = MigrationSummary()

        # 1. Seed Actresses on a fresh database (no-op when rows exist).
        summary.actresses_imported = ensure_seed_actresses(self.db)

        # 2. Migrate Rename History
        if self.history_repo.count() == 0 and os.path.exists(self.history_json_path):
            batches, items = self._migrate_history()
            summary.batches_imported = batches
            summary.items_imported = items
            bak_path = self.history_json_path + ".bak"
            if not os.path.exists(bak_path):
                try:
                    shutil.copy2(self.history_json_path, bak_path)
                    summary.history_backup_created = True
                    logger.info("Created backup of rename_history.json -> %s", bak_path)
                except Exception as e:
                    logger.warning("Could not create backup of %s: %s", self.history_json_path, e)

        return summary

    def _migrate_history(self) -> tuple[int, int]:
        """Imports rename_history.json into rename_batches and rename_items tables."""
        try:
            with open(self.history_json_path, "r", encoding="utf-8") as f:
                history_data = json.load(f)
        except Exception as e:
            logger.error("Failed to read %s for migration: %s", self.history_json_path, e)
            return 0, 0

        if not isinstance(history_data, list):
            return 0, 0

        batch_count = 0
        item_count = 0

        with self.db.transaction():
            for entry in history_data:
                if not isinstance(entry, dict):
                    continue

                timestamp = entry.get("timestamp", time.strftime("%Y-%m-%dT%H:%M:%S"))
                renames = entry.get("renames", [])
                items: list[RenameItemModel] = []

                for op in renames:
                    if not isinstance(op, dict):
                        continue
                    src = op.get("src", "")
                    dst = op.get("dst", "")
                    error = op.get("error")
                    status = "success" if (dst and not error) else (error or "skipped")

                    items.append(
                        RenameItemModel(
                            src_path=src,
                            dst_path=dst,
                            status=status,
                        )
                    )

                batch = RenameBatchModel(
                    timestamp=timestamp,
                    total_files=len(items),
                    strategy_used="ask",
                    items=items,
                )
                self.history_repo.record_batch(batch)
                batch_count += 1
                item_count += len(items)

        logger.info("Migrated %d batches and %d items into %s", batch_count, item_count, self.db.db_path)
        return batch_count, item_count

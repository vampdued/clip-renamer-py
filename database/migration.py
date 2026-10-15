"""database/migration.py — Legacy data migrator importing JSON and sqlite caches into clip_renamer.db."""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from .actress_repo import ActressModel, ActressRepository
from .connection import AppDatabase
from .history_repo import HistoryRepository, RenameBatchModel, RenameItemModel

logger = logging.getLogger(__name__)


@dataclass
class MigrationSummary:
    """Summary of imported legacy records."""

    actresses_imported: int = 0
    batches_imported: int = 0
    items_imported: int = 0
    heroine_backup_created: bool = False
    history_backup_created: bool = False


class LegacyDataMigrator:
    """Migrates legacy flat-file and split cache data into the unified AppDatabase."""

    def __init__(
        self,
        db: AppDatabase,
        heroine_json_path: str = "heroine_codes.json",
        history_json_path: str = "rename_history.json",
        tmdb_cache_path: str = "tmdb_cache.db",
    ) -> None:
        self.db = db
        self.heroine_json_path = os.path.abspath(heroine_json_path)
        self.history_json_path = os.path.abspath(history_json_path)
        self.tmdb_cache_path = os.path.abspath(tmdb_cache_path)

        self.actress_repo = ActressRepository(db)
        self.history_repo = HistoryRepository(db)

    def run_auto_migration_if_needed(self) -> MigrationSummary:
        """
        Executes legacy migration if database tables are currently unpopulated.
        Safely creates .bak backups of existing legacy files.
        """
        summary = MigrationSummary()

        # 1. Migrate Actresses / Heroines
        if self.actress_repo.count() == 0 and os.path.exists(self.heroine_json_path):
            summary.actresses_imported = self._migrate_actresses()
            bak_path = self.heroine_json_path + ".bak"
            if not os.path.exists(bak_path):
                try:
                    shutil.copy2(self.heroine_json_path, bak_path)
                    summary.heroine_backup_created = True
                    logger.info("Created backup of heroine_codes.json -> %s", bak_path)
                except Exception as e:
                    logger.warning("Could not create backup of %s: %s", self.heroine_json_path, e)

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

    def _migrate_actresses(self) -> int:
        """Imports heroine_codes.json into actresses table, enriched by tmdb_cache.db."""
        try:
            with open(self.heroine_json_path, "r", encoding="utf-8") as f:
                heroine_data: Dict[str, Any] = json.load(f)
        except Exception as e:
            logger.error("Failed to read %s for migration: %s", self.heroine_json_path, e)
            return 0

        # Optional TMDB cache enrichment
        tmdb_cache_map: Dict[int, Dict[str, Any]] = {}
        if os.path.exists(self.tmdb_cache_path):
            try:
                cache_conn = sqlite3.connect(self.tmdb_cache_path)
                cache_conn.row_factory = sqlite3.Row
                cur = cache_conn.execute("SELECT * FROM tmdb_person")
                for row in cur.fetchall():
                    tmdb_cache_map[row["tmdb_id"]] = dict(row)
                cache_conn.close()
            except Exception as e:
                logger.debug("TMDB cache read skipped or failed: %s", e)

        count = 0
        now = time.strftime("%Y-%m-%dT%H:%M:%S")

        with self.db.transaction():
            for name, details in heroine_data.items():
                if not isinstance(details, dict):
                    continue

                code = details.get("code", "")
                aliases = details.get("aliases", [])
                tmdb_id = details.get("tmdb_id")
                profile_path = details.get("profile_path")
                local_photo = details.get("local_photo")
                known_for = details.get("known_for")
                is_fav = bool(details.get("is_favorite", False))
                tags = details.get("tags", [])

                biography: Optional[str] = None
                birthday: Optional[str] = None
                place_of_birth: Optional[str] = None
                popularity: Optional[float] = None

                # Enrich from tmdb_cache.db if available
                if tmdb_id and tmdb_id in tmdb_cache_map:
                    cached = tmdb_cache_map[tmdb_id]
                    biography = cached.get("biography")
                    birthday = cached.get("birthday")
                    place_of_birth = cached.get("place_of_birth")
                    popularity = cached.get("popularity")
                    if not profile_path:
                        profile_path = cached.get("profile_path")
                    if not local_photo:
                        local_photo = cached.get("local_photo")
                    if not known_for:
                        known_for = cached.get("known_for")

                model = ActressModel(
                    canonical_name=name,
                    code=code,
                    tmdb_id=tmdb_id,
                    aliases=aliases,
                    known_for=known_for,
                    biography=biography,
                    birthday=birthday,
                    place_of_birth=place_of_birth,
                    profile_path=profile_path,
                    local_photo=local_photo,
                    popularity=popularity,
                    is_favorite=is_fav,
                    tags=tags,
                    created_at=now,
                    updated_at=now,
                )
                self.actress_repo.upsert(model)
                count += 1

        logger.info("Migrated %d actresses into %s", count, self.db.db_path)
        return count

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

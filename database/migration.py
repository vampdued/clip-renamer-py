"""database/migration.py — Legacy data migrator and first-run seeder for clip_renamer.db.

Actress data is seeded from the curated in-repo fixture (``database.seed``)
when the actress table is empty. There is no flat-file actress source and no
legacy history import anymore.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from .actress_repo import ActressRepository
from .connection import AppDatabase
from .seed import ensure_seed_actresses

logger = logging.getLogger(__name__)


@dataclass
class MigrationSummary:
    """Summary of first-run seeding."""

    actresses_imported: int = 0


class LegacyDataMigrator:
    """First-run seeder for the unified AppDatabase.

    Actress data comes from the curated ``database.seed`` fixture, gated on an
    empty table. The class name is historical; no flat-file migration remains.
    """

    def __init__(
        self,
        db: AppDatabase,
        tmdb_cache_path: str = "tmdb_cache.db",
    ) -> None:
        self.db = db
        self.tmdb_cache_path = os.path.abspath(tmdb_cache_path)

        self.actress_repo = ActressRepository(db)

    def run_auto_migration_if_needed(self) -> MigrationSummary:
        """
        Seeds actress data on a fresh database. No-op when rows exist.
        """
        summary = MigrationSummary()

        # Seed Actresses on a fresh database (no-op when rows exist).
        summary.actresses_imported = ensure_seed_actresses(self.db)

        return summary

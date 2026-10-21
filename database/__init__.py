"""database package — SQLite-backed data access layer for Clip Renamer."""

from __future__ import annotations

from .connection import AppDatabase, get_database, reset_database_instance
from .schema import MigrationEngine
from .actress_repo import ActressModel, ActressRepository
from .history_repo import DataEditModel, HistoryRepository, RenameBatchModel, RenameItemModel
from .clip_repo import CastMember, ClipRecordModel, ClipRecorder, ClipRepository, path_key
from .migration import LegacyDataMigrator, MigrationSummary
from .revisions import StaleRevisionError
from .seed import SEED_ACTRESSES, SEED_ENTRY_COUNT, ensure_seed_actresses
from .activity_repo import ActivityEvent, ActivityRepository

__all__ = [
    "AppDatabase",
    "get_database",
    "reset_database_instance",
    "MigrationEngine",
    "ActressModel",
    "ActressRepository",
    "DataEditModel",
    "RenameBatchModel",
    "RenameItemModel",
    "HistoryRepository",
    "StaleRevisionError",
    "CastMember",
    "ClipRecordModel",
    "ClipRecorder",
    "ClipRepository",
    "path_key",
    "LegacyDataMigrator",
    "MigrationSummary",
    "SEED_ACTRESSES",
    "SEED_ENTRY_COUNT",
    "ensure_seed_actresses",
    "ActivityEvent",
    "ActivityRepository",
]

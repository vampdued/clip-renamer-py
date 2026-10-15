"""database package — SQLite-backed data access layer for Clip Renamer."""

from __future__ import annotations

from .connection import AppDatabase, get_database, reset_database_instance
from .schema import MigrationEngine
from .actress_repo import ActressModel, ActressRepository
from .history_repo import HistoryRepository, RenameBatchModel, RenameItemModel
from .migration import LegacyDataMigrator, MigrationSummary

__all__ = [
    "AppDatabase",
    "get_database",
    "reset_database_instance",
    "MigrationEngine",
    "ActressModel",
    "ActressRepository",
    "RenameBatchModel",
    "RenameItemModel",
    "HistoryRepository",
    "LegacyDataMigrator",
    "MigrationSummary",
]

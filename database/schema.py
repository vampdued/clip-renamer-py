"""database/schema.py — DDL schemas, indexes, and versioned migration engine."""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Callable, List, Tuple

logger = logging.getLogger(__name__)

# Initial Schema (Version 1)
SCHEMA_V1 = """
-- 1. Migrations Ledger
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

-- 2. Actresses (Codebook & Identities)
CREATE TABLE IF NOT EXISTS actresses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name TEXT NOT NULL COLLATE NOCASE,
    code TEXT NOT NULL COLLATE NOCASE,
    tmdb_id INTEGER UNIQUE,
    imdb_id TEXT,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    known_for TEXT,
    biography TEXT,
    birthday TEXT,
    place_of_birth TEXT,
    profile_path TEXT,
    local_photo TEXT,
    popularity REAL,
    is_favorite INTEGER NOT NULL DEFAULT 0,
    tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_actresses_name ON actresses(canonical_name);
CREATE INDEX IF NOT EXISTS idx_actresses_code ON actresses(code);
CREATE INDEX IF NOT EXISTS idx_actresses_tmdb ON actresses(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_actresses_fav ON actresses(is_favorite);

-- 3. Rename Batches (Undo Sessions)
CREATE TABLE IF NOT EXISTS rename_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_uuid TEXT NOT NULL UNIQUE,
    timestamp TEXT NOT NULL,
    total_files INTEGER NOT NULL,
    strategy_used TEXT NOT NULL DEFAULT 'ask',
    is_undone INTEGER NOT NULL DEFAULT 0,
    undone_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_batches_uuid ON rename_batches(batch_uuid);
CREATE INDEX IF NOT EXISTS idx_batches_time ON rename_batches(timestamp);

-- 4. Rename Items (Individual File Moves)
CREATE TABLE IF NOT EXISTS rename_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES rename_batches(id) ON DELETE CASCADE,
    src_path TEXT NOT NULL,
    dst_path TEXT NOT NULL,
    nfo_path TEXT,
    status TEXT NOT NULL,
    file_size INTEGER,
    duration TEXT,
    resolution TEXT,
    media_format TEXT
);

CREATE INDEX IF NOT EXISTS idx_items_batch ON rename_items(batch_id);
CREATE INDEX IF NOT EXISTS idx_items_dst ON rename_items(dst_path);
"""


def _migration_v1(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V1)


# Schema v2 — Clip Records: the durable, current-state projection of each clip,
# as opposed to the batch/item tables, which record the rename *events*.
SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS clip_records (
    path_key       TEXT PRIMARY KEY,
    path           TEXT NOT NULL,
    original_path  TEXT NOT NULL DEFAULT '',
    filename       TEXT NOT NULL DEFAULT '',
    movie_title    TEXT NOT NULL DEFAULT '',
    year           TEXT NOT NULL DEFAULT '',
    tmdb_movie_id  INTEGER,
    media_type     TEXT NOT NULL DEFAULT '',
    resolution     TEXT NOT NULL DEFAULT '',
    media_format   TEXT NOT NULL DEFAULT '',
    duration       TEXT NOT NULL DEFAULT '',
    source         TEXT NOT NULL DEFAULT '',
    scene_tag      TEXT NOT NULL DEFAULT '',
    cast_json      TEXT NOT NULL DEFAULT '[]',
    renamed_at     TEXT,
    last_seen_at   TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_clip_records_movie ON clip_records(tmdb_movie_id);
CREATE INDEX IF NOT EXISTS idx_clip_records_updated ON clip_records(updated_at);
"""


def _migration_v2(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V2)


# Schema v3 — Activity Events: a feed of mutations made through the headless
# control plane (CLI / MCP), so a running GUI can surface them live.
# The GUI only reads this table; writers are the control-plane operations.
SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS activity_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    operation TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_activity_events_id ON activity_events(id);
"""


def _migration_v3(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V3)


# Schema v4 — Per-item undo state: a batch may be undone one item at a time.
# `rename_items.undo_state` ('applied' | 'undone') records each file move
# independently; `rename_batches.is_undone` becomes a rollup that seals a batch
# only once every successful item is undone. A partial undo (some files
# missing) therefore no longer hides the remaining items from later attempts.
def _migration_v4(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE rename_items ADD COLUMN undo_state TEXT NOT NULL DEFAULT 'applied'")
    # Batches sealed by the old whole-batch undo keep their state: everything
    # they renamed was reverted, so every item counts as undone.
    conn.execute(
        "UPDATE rename_items SET undo_state = 'undone' WHERE batch_id IN "
        "(SELECT id FROM rename_batches WHERE is_undone = 1)"
    )


MIGRATIONS: List[Tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "initial_schema", _migration_v1),
    (2, "clip_records", _migration_v2),
    (3, "activity_events", _migration_v3),
    (4, "rename_item_undo_state", _migration_v4),
]


class MigrationEngine:
    """Manages transactional database schema upgrades."""

    @staticmethod
    def get_current_version(conn: sqlite3.Connection) -> int:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'")
        if not cur.fetchone():
            return 0
        cur.execute("SELECT MAX(version) FROM schema_migrations")
        row = cur.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    @classmethod
    def apply_all(cls, conn: sqlite3.Connection) -> int:
        """Apply all pending migrations in sequential transactions."""
        current_ver = cls.get_current_version(conn)
        applied_count = 0

        for ver, name, fn in MIGRATIONS:
            if ver > current_ver:
                logger.info(f"Applying database migration v{ver} ({name})...")
                with conn:
                    fn(conn)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                        (ver, name, time.strftime("%Y-%m-%dT%H:%M:%S")),
                    )
                applied_count += 1
                current_ver = ver

        return applied_count

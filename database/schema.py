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


# Schema v4 — Activity Events, Phase 2 (unified activity feed): structured
# attribution for Phase 4's affected-paths-only rescan.
#   instance_id: the live-GUI instance that performed the action; NULL for
#     CLI/MCP rows (unless the call targeted a GUI instance's data dir).
#   affected_json: structured rescan targets — {"paths": [...]},
#     {"codebook_ids": [...]}, {"templates": [...]}, or for execute/undo
#     {"moves": [{"old": "...", "new": "..."}]}.
SCHEMA_V4 = """
ALTER TABLE activity_events ADD COLUMN instance_id TEXT;
ALTER TABLE activity_events ADD COLUMN affected_json TEXT NOT NULL DEFAULT '{}';
"""


def _migration_v4(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V4)


# Schema v5 — Revision columns (Phase 5 staleness tokens for Phase 6 edits).
# Every editable table carries an explicit integer ``revision``:
#   - DB tables (actresses, clip_records): ``revision INTEGER NOT NULL DEFAULT 1``,
#     starting at 1 on creation, incremented on every update path by the repo
#     layer (see ``ActressRepository.upsert`` / ``ClipRepository.upsert``).
#   - JSON/file-backed editable data (templates, settings, saved plans):
#     revision = SHA-256 hex of the canonical content — never a bare
#     ``updated_at`` timestamp, which sub-second tool calls can collide on.
# Existing rows get revision 1 via the NOT NULL DEFAULT (SQLite backfills the
# default into pre-existing rows when adding such a column).
# The TMDB cache is NOT agent-editable (cache-only), so it carries no revision.
SCHEMA_V5 = """
ALTER TABLE actresses ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE clip_records ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
"""


def _migration_v5(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V5)


# Schema v6 — Data-edit undo capture (Phase 6 capture side; Phase 7's
# op_undo consumes these rows).
#
# Every agent data edit (clip.edit / codebook.edit / template.edit /
# template.add) records one row here carrying the INVERSE payload — the
# previous values, so applying the inverse restores the pre-edit state.
# This is load-bearing for undo (unlike the activity feed, which is
# observability): an edit whose capture row fails to write is rolled back
# rather than left un-undoable.
#
# Row shape (the contract Phase 7 builds on):
#   id               — the stable undo id Phase 7's undo addresses
#                      (the "batch_id" of the plan's row-shape sketch).
#   kind             — always 'data_edit' (the table holds only data edits;
#                      rename batches keep living in rename_batches).
#   operation        — 'clip.edit' | 'codebook.edit' | 'template.edit' |
#                      'template.add'.
#   target           — stable target identity: the clip's path_key,
#                      'codebook:<entry id>', or 'template:<preset name>'.
#   revision_type    — 'int' (clips, codebook) | 'sha256' (templates).
#   revision_before  — the revision token BEFORE the edit; NULL for
#                      template.add (nothing preceded it).
#   revision_after   — the revision token immediately AFTER the edit.
#                      Phase 7's out-of-order guard: undoing this row applies
#                      the inverse with expected_revision = revision_after;
#                      a mismatch means a later edit landed first and must be
#                      undone first — undo is a stack per record.
#   inverse_json     — previous values; applying them restores prior state.
#   forward_json     — the values the edit applied (audit display).
#   is_undone / undone_at — mirror rename_batches' undo-state columns so the
#                      GUI History dialog can render both uniformly.
#
# Revisions are TEXT because templates use SHA-256 hex while DB rows use
# integers; revision_type says how to interpret them.
SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS data_edit_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_uuid TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'data_edit',
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    operation TEXT NOT NULL,
    target TEXT NOT NULL,
    revision_type TEXT NOT NULL,
    revision_before TEXT,
    revision_after TEXT NOT NULL,
    inverse_json TEXT NOT NULL DEFAULT '{}',
    forward_json TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '',
    is_undone INTEGER NOT NULL DEFAULT 0,
    undone_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_data_edit_history_target ON data_edit_history(target);
CREATE INDEX IF NOT EXISTS idx_data_edit_history_time ON data_edit_history(created_at);
"""


def _migration_v6(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V6)


# Schema v7 — Per-item undo state: a batch may be undone one item at a time.
# `rename_items.undo_state` ('applied' | 'undone') records each file move
# independently; `rename_batches.is_undone` becomes a rollup that seals a batch
# only once every successful item is undone. A partial undo (some files
# missing) therefore no longer hides the remaining items from later attempts.
#
# Numbered 7 deliberately: this ledger is shared by feature branches whose
# numbering diverged, and live databases already carry versions 4-6
# ('proposals', 'revision_columns', 'data_edit_undo_capture') under other
# names. The engine additionally tracks migrations by name, so the number is
# only an ordering hint — but it must still be free to insert.
def _migration_v7(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(rename_items)")}
    if "undo_state" not in columns:
        conn.execute("ALTER TABLE rename_items ADD COLUMN undo_state TEXT NOT NULL DEFAULT 'applied'")
    # Batches sealed by the old whole-batch undo keep their state: everything
    # they renamed was reverted, so every item counts as undone. Idempotent, so
    # a database that somehow gained the column without this ledger row is safe.
    conn.execute(
        "UPDATE rename_items SET undo_state = 'undone' WHERE batch_id IN "
        "(SELECT id FROM rename_batches WHERE is_undone = 1)"
    )


# Schema v8 — Clip identity: the durable, opaque Clip ID (``cr_`` + ten
# lowercase Crockford Base32 chars) plus the file stats needed to reconcile a
# moved or replaced file. Additive and idempotent on an operational database:
#   - ``clip_records.clip_id``: the immutable alternate key. The path key stays
#     the primary key for backwards compatibility; a rename rekeys the same row.
#   - ``clip_records.size_bytes`` / ``mtime`` (Unix seconds): the copy-detection
#     heuristic; no content hashing.
#   - ``rename_items.clip_id``: keeps rename history joinable to identity after
#     later renames.
# A PARTIAL unique index enforces one row per non-null ID while leaving every
# pre-migration row (NULL) untouched.
SCHEMA_V8 = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_clip_records_clip_id
    ON clip_records(clip_id) WHERE clip_id IS NOT NULL;
"""


def _migration_v8(conn: sqlite3.Connection) -> None:
    def columns(table: str) -> set:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}

    clip_columns = columns("clip_records")
    if "clip_id" not in clip_columns:
        conn.execute("ALTER TABLE clip_records ADD COLUMN clip_id TEXT")
    if "size_bytes" not in clip_columns:
        conn.execute("ALTER TABLE clip_records ADD COLUMN size_bytes INTEGER")
    if "mtime" not in clip_columns:
        conn.execute("ALTER TABLE clip_records ADD COLUMN mtime INTEGER")

    item_columns = columns("rename_items")
    if "clip_id" not in item_columns:
        conn.execute("ALTER TABLE rename_items ADD COLUMN clip_id TEXT")

    conn.executescript(SCHEMA_V8)


# Schema v9 - Enrichment content type. The Clip Record is canonical for the
# clip's durable metadata; ``content_type`` is the minimal movie/tv/other
# discriminator the enrichment flow sets from a TMDB match or an explicit
# override. Existing rows keep the empty default and the repository derives a
# value on read, so the migration is additive and never guesses destructively.
SCHEMA_V9 = """
ALTER TABLE clip_records ADD COLUMN content_type TEXT NOT NULL DEFAULT '';
"""


def _migration_v9(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(clip_records)")}
    if "content_type" not in columns:
        conn.executescript(SCHEMA_V9)


# Schema v10 — Grouped History undo: one bulk edit is one History step.
# ``data_edit_history.undo_group_id`` is a NON-UNIQUE grouping key, kept
# deliberately separate from ``batch_uuid`` (which stays the per-row
# unique id — dropping its UNIQUE constraint would need a table rebuild
# for zero benefit, and row identity is not grouping). Bulk clip edits
# share one id; every other row stores NULL and behaves as a singleton
# group of one, so pre-group rows need no backfill at all. A group
# undoes/redoes as one step via op_undo/redo_data_edit_group; the
# per-record stack order still applies inside the group.
SCHEMA_V10 = """
ALTER TABLE data_edit_history ADD COLUMN undo_group_id TEXT;
"""


def _migration_v10(conn: sqlite3.Connection) -> None:
    # Diverged ledgers may claim v6 ("data_edit_undo_capture") without ever
    # creating the table (see test_diverged_branch_ledger...): a bare ALTER
    # would fail with "no such table", so ensure the table first. The v6
    # body is CREATE TABLE IF NOT EXISTS, so this is safe on every state:
    # missing table → created with all v6 columns, then the group column;
    # existing table without the column → just the ALTER; already-migrated
    # → no-op. Healing a diverged DB for data-edit paths is a bonus, not
    # a behavior change: inserts already required the column.
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "data_edit_history" not in tables:
        conn.executescript(SCHEMA_V6)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(data_edit_history)")}
    if "undo_group_id" not in columns:
        conn.executescript(SCHEMA_V10)


MIGRATIONS: List[Tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "initial_schema", _migration_v1),
    (2, "clip_records", _migration_v2),
    (3, "activity_events", _migration_v3),
    (4, "activity_events_phase2_columns", _migration_v4),
    (5, "revision_columns", _migration_v5),
    (6, "data_edit_undo_capture", _migration_v6),
    (7, "rename_item_undo_state", _migration_v7),
    (8, "clip_identity", _migration_v8),
    (9, "content_type", _migration_v9),
    (10, "data_edit_undo_groups", _migration_v10),
]


class MigrationEngine:
    """Manages transactional database schema upgrades.

    Migrations are tracked by **name**, not by numeric version alone. The
    ledger is shared by feature branches whose numbering has diverged — two
    branches independently claimed version 4 — and a version-only check
    silently skips any migration whose number a database already carries under
    a different name (a missed `ALTER TABLE` later surfaces as a
    ``No item with that key`` crash). The version number is kept for ordering
    and display; when another branch already owns it, the row is recorded
    under the next free number instead.
    """

    @classmethod
    def apply_all(cls, conn: sqlite3.Connection) -> int:
        """Apply every migration whose name is not yet in the ledger.

        Sequential per migration, each in its own transaction: a database
        missing a migration its siblings already applied heals on next open.
        """
        applied = cls._applied_names(conn)
        applied_count = 0

        for ver, name, fn in MIGRATIONS:
            if name in applied:
                continue
            logger.info(f"Applying database migration v{ver} ({name})...")
            with conn:
                fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (cls._record_version(conn, ver), name, time.strftime("%Y-%m-%dT%H:%M:%S")),
                )
            applied.add(name)
            applied_count += 1

        return applied_count

    @staticmethod
    def _applied_names(conn: sqlite3.Connection) -> set:
        """Names already recorded, empty when the ledger table does not exist."""
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'")
        if not cur.fetchone():
            return set()
        return {row[0] for row in cur.execute("SELECT name FROM schema_migrations")}

    @staticmethod
    def _record_version(conn: sqlite3.Connection, wanted: int) -> int:
        """The declared version, or the next free number when another branch owns it.

        ``schema_migrations.version`` is the primary key; branches that numbered
        their migrations independently can collide on it, and the ledger must
        still record both rows.
        """
        taken = conn.execute("SELECT 1 FROM schema_migrations WHERE version = ?", (wanted,)).fetchone()
        if taken is None:
            return wanted
        row = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM schema_migrations").fetchone()
        return int(row[0])

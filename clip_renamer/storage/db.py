"""Single clean-slate SQLite WAL database with BEGIN IMMEDIATE and atomic DDL migrations."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

_SEED_ASSET = Path(__file__).parent / "assets" / "seed_actresses.json"

SCHEMA_V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version    INTEGER PRIMARY KEY,
        name       TEXT NOT NULL UNIQUE,
        applied_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS clips (
        clip_id           TEXT PRIMARY KEY,
        path_key          TEXT NOT NULL UNIQUE,
        current_path      TEXT NOT NULL,
        original_path     TEXT NOT NULL,
        original_basename TEXT NOT NULL,
        filename          TEXT NOT NULL,
        movie_title       TEXT NOT NULL DEFAULT '',
        year              INTEGER,
        tmdb_movie_id     INTEGER,
        media_type        TEXT NOT NULL DEFAULT '',
        resolution        TEXT NOT NULL DEFAULT '',
        media_format      TEXT NOT NULL DEFAULT '',
        duration_sec      REAL,
        platform          TEXT NOT NULL DEFAULT '',
        standard          TEXT NOT NULL DEFAULT '',
        scene_tag         TEXT NOT NULL DEFAULT '',
        size_bytes        INTEGER,
        mtime             REAL,
        missing           INTEGER NOT NULL DEFAULT 0,
        revision          INTEGER NOT NULL DEFAULT 1,
        updated_at        TEXT NOT NULL,
        last_seen_at      TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS clip_cast (
        clip_id      TEXT NOT NULL REFERENCES clips(clip_id) ON DELETE CASCADE,
        actress_code TEXT NOT NULL,
        position     INTEGER NOT NULL,
        PRIMARY KEY (clip_id, actress_code)
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS clips_fts USING fts5(
        clip_id UNINDEXED,
        movie_title,
        filename,
        scene_tag,
        platform,
        standard,
        cast_names,
        tokenize = 'unicode61'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workspaces (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT NOT NULL UNIQUE,
        recipe_json TEXT NOT NULL,
        view_json   TEXT NOT NULL DEFAULT '{}',
        is_active   INTEGER NOT NULL DEFAULT 0,
        updated_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workspace_clips (
        workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        clip_id      TEXT NOT NULL REFERENCES clips(clip_id) ON DELETE CASCADE,
        position     INTEGER NOT NULL,
        PRIMARY KEY (workspace_id, clip_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS actresses (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        canonical_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        code           TEXT NOT NULL UNIQUE COLLATE NOCASE,
        tmdb_id        INTEGER UNIQUE,
        imdb_id        TEXT,
        known_for      TEXT NOT NULL DEFAULT '',
        biography      TEXT NOT NULL DEFAULT '',
        birthday       TEXT NOT NULL DEFAULT '',
        place_of_birth TEXT NOT NULL DEFAULT '',
        profile_path   TEXT NOT NULL DEFAULT '',
        local_photo    TEXT NOT NULL DEFAULT '',
        popularity     REAL NOT NULL DEFAULT 0.0,
        is_favorite    INTEGER NOT NULL DEFAULT 0,
        tags_json      TEXT NOT NULL DEFAULT '[]',
        revision       INTEGER NOT NULL DEFAULT 1,
        updated_at     TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS actress_aliases (
        actress_id INTEGER NOT NULL REFERENCES actresses(id) ON DELETE CASCADE,
        alias      TEXT NOT NULL COLLATE NOCASE,
        PRIMARY KEY (actress_id, alias)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tmdb_movies (
        tmdb_id      INTEGER NOT NULL,
        media_type   TEXT NOT NULL,
        title        TEXT NOT NULL COLLATE NOCASE,
        year         INTEGER,
        poster_path  TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL,
        cached_at    TEXT NOT NULL,
        PRIMARY KEY (tmdb_id, media_type)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tmdb_people (
        tmdb_id      INTEGER PRIMARY KEY,
        name         TEXT NOT NULL COLLATE NOCASE,
        profile_path TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL,
        cached_at    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS journal_entries (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        workspace_id INTEGER REFERENCES workspaces(id) ON DELETE SET NULL,
        group_id     TEXT,
        kind         TEXT NOT NULL,
        actor        TEXT NOT NULL,
        summary      TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        state        TEXT NOT NULL DEFAULT 'applied',
        created_at   TEXT NOT NULL,
        undone_at    TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rename_items (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        journal_id INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
        clip_id    TEXT NOT NULL,
        src_path   TEXT NOT NULL,
        dst_path   TEXT NOT NULL,
        nfo_path   TEXT,
        undo_state TEXT NOT NULL DEFAULT 'applied',
        status     TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_clips_movie          ON clips(tmdb_movie_id)",
    "CREATE INDEX IF NOT EXISTS idx_clips_updated        ON clips(updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_clips_last_seen      ON clips(last_seen_at)",
    "CREATE INDEX IF NOT EXISTS idx_clip_cast_code       ON clip_cast(actress_code)",
    "CREATE INDEX IF NOT EXISTS idx_workspace_clips_pos  ON workspace_clips(workspace_id, position)",
    "CREATE INDEX IF NOT EXISTS idx_actress_aliases_name ON actress_aliases(alias)",
    "CREATE INDEX IF NOT EXISTS idx_tmdb_movies_title    ON tmdb_movies(title)",
    "CREATE INDEX IF NOT EXISTS idx_tmdb_people_name     ON tmdb_people(name)",
    "CREATE INDEX IF NOT EXISTS idx_journal_workspace    ON journal_entries(workspace_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_journal_group        ON journal_entries(group_id)",
    "CREATE INDEX IF NOT EXISTS idx_rename_items_journal ON rename_items(journal_id)",
    "CREATE INDEX IF NOT EXISTS idx_rename_items_clip    ON rename_items(clip_id)",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AppDatabase:
    """Thread-safe SQLite WAL connection with BEGIN IMMEDIATE, proper savepoints, and zero SELECT 1 probes."""

    def __init__(self, db_path: str | Path, *, read_only: bool = False) -> None:
        self.db_path = str(db_path)
        self.read_only = read_only
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._conn: sqlite3.Connection | None = None
        self._connect()
        if not read_only:
            self.apply_migrations()

    def _connect(self) -> sqlite3.Connection:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        if self.read_only and self.db_path != ":memory:":
            uri = f"file:{self.db_path}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=30.0, check_same_thread=False, isolation_level=None)
        else:
            conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if not self.read_only and self.db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        self._conn = conn
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            return self._connect()
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
                self._tx_depth = 0

    def data_version(self) -> int:
        """O(1) SQLite built-in counter that increments whenever another connection commits."""
        with self._lock:
            row = self.conn.execute("PRAGMA data_version").fetchone()
            return int(row[0]) if row is not None else 0

    def backup_to(self, dest_path: str | Path) -> Path:
        """Create a hot-consistent SQLite snapshot at dest_path using the online backup API."""
        target = Path(dest_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dst = sqlite3.connect(str(target))
            try:
                self.conn.backup(dst)
                dst.commit()
            finally:
                dst.close()
        return target

    def replace_from_file(self, src_path: str | Path) -> None:
        """Replace the active database from a verified SQLite file and ensure migrations are current."""
        src = Path(src_path)
        with self._lock:
            if self.db_path == ":memory:":
                src_conn = sqlite3.connect(str(src))
                try:
                    src_conn.backup(self.conn)
                finally:
                    src_conn.close()
                self.apply_migrations()
                return

            target = Path(self.db_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            self.close()
            for suffix in ("-wal", "-shm"):
                with contextlib.suppress(OSError):
                    Path(f"{target}{suffix}").unlink()
            fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
            os.close(fd)
            try:
                shutil.copyfile(src, tmp_name)
                os.replace(tmp_name, target)
            except Exception:
                with contextlib.suppress(OSError):
                    Path(tmp_name).unlink()
                raise
            self._connect()
            if not self.read_only:
                self.apply_migrations()

    @contextmanager
    def transaction(self, *, immediate: bool = True) -> Generator[sqlite3.Connection, None, None]:
        """Transactional scope using BEGIN IMMEDIATE at depth 0 and proper RELEASE SAVEPOINT."""
        with self._lock:
            c = self.conn
            depth = self._tx_depth
            if depth == 0:
                c.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            else:
                c.execute(f"SAVEPOINT sp_{depth}")
            self._tx_depth += 1
            try:
                yield c
            except Exception:
                self._tx_depth -= 1
                if depth == 0:
                    c.execute("ROLLBACK")
                else:
                    c.execute(f"ROLLBACK TO SAVEPOINT sp_{depth}")
                    c.execute(f"RELEASE SAVEPOINT sp_{depth}")
                raise
            else:
                self._tx_depth -= 1
                if depth == 0:
                    c.execute("COMMIT")
                else:
                    c.execute(f"RELEASE SAVEPOINT sp_{depth}")

    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, params)

    def executemany(self, sql: str, seq_of_params: Sequence[Sequence[Any]]) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.executemany(sql, seq_of_params)

    def fetchone(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def _backup_legacy_db_if_needed(self) -> None:
        """Preserve any pre-v2 SQLite database as `<db_path>.v1.bak` before clean-slate reset."""
        if self.db_path == ":memory:":
            return
        bak_path = Path(f"{self.db_path}.v1.bak")
        if bak_path.exists():
            return
        dst = sqlite3.connect(str(bak_path))
        try:
            self.conn.backup(dst)
        finally:
            dst.close()

    def apply_migrations(self) -> None:
        """Apply clean-slate v1 schema atomically inside a single transaction (no executescript)."""
        legacy_tables = {"clip_records", "rename_batches", "activity_events", "data_edit_history"}
        existing = {
            str(r["name"]) for r in self.fetchall("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")
        }
        has_v2 = False
        if "schema_migrations" in existing:
            cols = {str(r["name"]) for r in self.fetchall("PRAGMA table_info(schema_migrations)")}
            if "name" in cols:
                has_v2 = (
                    self.fetchone("SELECT 1 FROM schema_migrations WHERE name = ?", ("v2_clean_slate",)) is not None
                )
        if not has_v2 and (existing & legacy_tables or "rename_items" in existing):
            self._backup_legacy_db_if_needed()
            with self.transaction(immediate=True) as c:
                for tbl in (
                    "data_edit_history",
                    "activity_events",
                    "rename_items",
                    "rename_batches",
                    "clip_records",
                    "actresses",
                    "schema_migrations",
                ):
                    c.execute(f"DROP TABLE IF EXISTS {tbl}")

        with self.transaction(immediate=True) as c:
            c.execute(SCHEMA_V1_STATEMENTS[0])
            row = c.execute("SELECT 1 FROM schema_migrations WHERE name = ?", ("v2_clean_slate",)).fetchone()
            if row is None:
                for stmt in SCHEMA_V1_STATEMENTS[1:]:
                    c.execute(stmt)
                c.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, ?, ?)",
                    (1, "v2_clean_slate", utc_now_iso()),
                )

            mig2 = c.execute("SELECT 1 FROM schema_migrations WHERE name = ?", ("v2_platform_standard",)).fetchone()
            if mig2 is None:
                clip_cols = {str(r["name"]) for r in c.execute("PRAGMA table_info(clips)").fetchall()}
                if "platform" not in clip_cols:
                    from clip_renamer.domain.source_tags import (
                        STANDARD_ALIASES,
                        normalize_platform,
                        normalize_standard,
                    )

                    c.execute("ALTER TABLE clips ADD COLUMN platform TEXT NOT NULL DEFAULT ''")
                    if "standard" not in clip_cols:
                        c.execute("ALTER TABLE clips ADD COLUMN standard TEXT NOT NULL DEFAULT ''")
                    if "source" in clip_cols:
                        for cr in c.execute("SELECT clip_id, source FROM clips WHERE source != ''").fetchall():
                            raw_src = str(cr["source"] or "").strip()
                            key = "".join(ch for ch in raw_src.lower() if ch not in " .-_")
                            if key in STANDARD_ALIASES:
                                c.execute(
                                    "UPDATE clips SET standard = ? WHERE clip_id = ?",
                                    (normalize_standard(raw_src), cr["clip_id"]),
                                )
                            else:
                                c.execute(
                                    "UPDATE clips SET platform = ? WHERE clip_id = ?",
                                    (normalize_platform(raw_src), cr["clip_id"]),
                                )
                    for wr in c.execute("SELECT id, recipe_json FROM workspaces").fetchall():
                        rjson = str(wr["recipe_json"] or "")
                        if "{source}" in rjson:
                            c.execute(
                                "UPDATE workspaces SET recipe_json = ? WHERE id = ?",
                                (rjson.replace("{source}", "{platform}.{standard}"), wr["id"]),
                            )
                    c.execute("DROP TABLE IF EXISTS clips_fts")
                    c.execute(SCHEMA_V1_STATEMENTS[3])
                    for clip_r in c.execute(
                        "SELECT clip_id, movie_title, filename, scene_tag, platform, standard FROM clips"
                    ).fetchall():
                        cast_rows = c.execute(
                            "SELECT actress_code FROM clip_cast WHERE clip_id = ? ORDER BY position",
                            (clip_r["clip_id"],),
                        ).fetchall()
                        c.execute(
                            "INSERT INTO clips_fts(clip_id, movie_title, filename, scene_tag, platform, standard, cast_names) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (
                                clip_r["clip_id"],
                                clip_r["movie_title"],
                                clip_r["filename"],
                                clip_r["scene_tag"],
                                clip_r["platform"],
                                clip_r["standard"],
                                " ".join(str(x["actress_code"]) for x in cast_rows),
                            ),
                        )
                c.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, ?, ?)",
                    (2, "v2_platform_standard", utc_now_iso()),
                )


def ensure_seed_actresses(db: AppDatabase, seed_path: Path | None = None) -> int:
    """Lazy-load sanitized seed_actresses.json and bulk-insert only when actresses table is empty."""
    row = db.fetchone("SELECT COUNT(*) AS cnt FROM actresses")
    if row is not None and int(row["cnt"]) > 0:
        return 0
    path = seed_path or _SEED_ASSET
    if not path.is_file():
        return 0
    raw_records: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw_records, list) or not raw_records:
        return 0
    records = [cast(dict[str, Any], r) for r in cast(list[Any], raw_records) if isinstance(r, dict)]
    now = utc_now_iso()
    inserted = 0
    with db.transaction(immediate=True) as c:
        for item in records:
            name = str(item.get("canonical_name") or "").strip()
            code = str(item.get("code") or "").strip()
            if not name or not code:
                continue
            cur = c.execute(
                """
                INSERT OR IGNORE INTO actresses (
                    canonical_name, code, tmdb_id, imdb_id, known_for, biography,
                    birthday, place_of_birth, profile_path, local_photo,
                    popularity, is_favorite, tags_json, revision, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    name,
                    code,
                    item.get("tmdb_id"),
                    item.get("imdb_id"),
                    str(item.get("known_for") or ""),
                    str(item.get("biography") or ""),
                    str(item.get("birthday") or ""),
                    str(item.get("place_of_birth") or ""),
                    str(item.get("profile_path") or ""),
                    str(item.get("local_photo") or ""),
                    float(item.get("popularity") or 0.0),
                    1 if item.get("is_favorite") else 0,
                    json.dumps(item.get("tags") or []),
                    now,
                ),
            )
            if cur.rowcount > 0:
                inserted += 1
                actress_id = cur.lastrowid
                raw_aliases: Any = item.get("aliases")
                aliases = cast(list[Any], raw_aliases) if isinstance(raw_aliases, list) else []
                if actress_id and aliases:
                    c.executemany(
                        "INSERT OR IGNORE INTO actress_aliases(actress_id, alias) VALUES (?, ?)",
                        [(actress_id, str(a).strip()) for a in aliases if str(a).strip()],
                    )
    return inserted

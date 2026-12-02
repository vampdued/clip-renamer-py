"""Cohesive SQLite repositories: Clips (FTS5 + clip_cast), Workspaces, Actresses (aliases), TMDB Cache, and Journal."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from typing import Any, cast

from clip_renamer.domain.clip import (
    Actress,
    Clip,
    JournalEntry,
    JournalKind,
    JournalState,
    RenameItemRecord,
    RenameOptions,
    Workspace,
    normalize_path_key,
)
from clip_renamer.domain.template import CANONICAL_PATTERN
from clip_renamer.storage.db import AppDatabase, utc_now_iso

_CHUNK_SIZE = 450


def _chunks(items: Sequence[Any], size: int = _CHUNK_SIZE) -> Iterable[Sequence[Any]]:
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


class ClipRepository:
    """Authoritative repository for Clips, normalized clip_cast, and clips_fts."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def _hydrate_rows(self, rows: Sequence[sqlite3.Row]) -> list[Clip]:
        if not rows:
            return []
        ids = [str(r["clip_id"]) for r in rows]
        cast_map: dict[str, list[str]] = {cid: [] for cid in ids}
        for chunk in _chunks(ids):
            placeholders = ",".join("?" for _ in chunk)
            cast_rows = self.db.fetchall(
                f"SELECT clip_id, actress_code FROM clip_cast WHERE clip_id IN ({placeholders}) ORDER BY clip_id, position",
                chunk,
            )
            for cr in cast_rows:
                cast_map[str(cr["clip_id"])].append(str(cr["actress_code"]))
        result: list[Clip] = []
        for r in rows:
            cid = str(r["clip_id"])
            result.append(
                Clip(
                    clip_id=cid,
                    current_path=str(r["current_path"]),
                    original_path=str(r["original_path"]),
                    original_basename=str(r["original_basename"]),
                    filename=str(r["filename"]),
                    movie_title=str(r["movie_title"]),
                    year=int(r["year"]) if r["year"] is not None else None,
                    tmdb_movie_id=int(r["tmdb_movie_id"]) if r["tmdb_movie_id"] is not None else None,
                    media_type=str(r["media_type"]),
                    resolution=str(r["resolution"]),
                    media_format=str(r["media_format"]),
                    duration_sec=float(r["duration_sec"]) if r["duration_sec"] is not None else None,
                    platform=str(r["platform"]),
                    standard=str(r["standard"]),
                    scene_tag=str(r["scene_tag"]),
                    cast=tuple(cast_map.get(cid, ())),
                    size_bytes=int(r["size_bytes"]) if r["size_bytes"] is not None else None,
                    mtime=float(r["mtime"]) if r["mtime"] is not None else None,
                    missing=bool(r["missing"]),
                    revision=int(r["revision"]),
                    updated_at=str(r["updated_at"]),
                    last_seen_at=str(r["last_seen_at"]),
                )
            )
        return result

    def get(self, clip_id: str) -> Clip | None:
        row = self.db.fetchone("SELECT * FROM clips WHERE clip_id = ?", (clip_id,))
        return self._hydrate_rows([row])[0] if row else None

    def get_by_path(self, path: str) -> Clip | None:
        row = self.db.fetchone("SELECT * FROM clips WHERE path_key = ?", (normalize_path_key(path),))
        return self._hydrate_rows([row])[0] if row else None

    def get_many(self, clip_ids: Sequence[str]) -> dict[str, Clip]:
        if not clip_ids:
            return {}
        rows: list[sqlite3.Row] = []
        for chunk in _chunks(list(dict.fromkeys(clip_ids))):
            placeholders = ",".join("?" for _ in chunk)
            rows.extend(self.db.fetchall(f"SELECT * FROM clips WHERE clip_id IN ({placeholders})", chunk))
        return {c.clip_id: c for c in self._hydrate_rows(rows)}

    def get_many_by_paths(self, paths: Sequence[str]) -> dict[str, Clip]:
        keys = list(dict.fromkeys(normalize_path_key(p) for p in paths if p))
        if not keys:
            return {}
        rows: list[sqlite3.Row] = []
        for chunk in _chunks(keys):
            placeholders = ",".join("?" for _ in chunk)
            rows.extend(self.db.fetchall(f"SELECT * FROM clips WHERE path_key IN ({placeholders})", chunk))
        return {c.path_key: c for c in self._hydrate_rows(rows)}

    def upsert_many(self, clips: Sequence[Clip]) -> None:
        """Bulk upsert clips, normalized clip_cast, and clips_fts inside one transaction."""
        if not clips:
            return
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as c:
            c.executemany(
                """
                INSERT INTO clips (
                    clip_id, path_key, current_path, original_path, original_basename, filename,
                    movie_title, year, tmdb_movie_id, media_type, resolution, media_format,
                    duration_sec, platform, standard, scene_tag, size_bytes, mtime, missing,
                    revision, updated_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(clip_id) DO UPDATE SET
                    path_key = excluded.path_key,
                    current_path = excluded.current_path,
                    filename = excluded.filename,
                    movie_title = excluded.movie_title,
                    year = excluded.year,
                    tmdb_movie_id = excluded.tmdb_movie_id,
                    media_type = excluded.media_type,
                    resolution = excluded.resolution,
                    media_format = excluded.media_format,
                    duration_sec = excluded.duration_sec,
                    platform = excluded.platform,
                    standard = excluded.standard,
                    scene_tag = excluded.scene_tag,
                    size_bytes = excluded.size_bytes,
                    mtime = excluded.mtime,
                    missing = excluded.missing,
                    revision = excluded.revision,
                    updated_at = excluded.updated_at,
                    last_seen_at = excluded.last_seen_at
                """,
                [
                    (
                        clip.clip_id,
                        clip.path_key,
                        clip.current_path,
                        clip.original_path,
                        clip.original_basename,
                        clip.filename,
                        clip.movie_title,
                        clip.year,
                        clip.tmdb_movie_id,
                        clip.media_type,
                        clip.resolution,
                        clip.media_format,
                        clip.duration_sec,
                        clip.platform,
                        clip.standard,
                        clip.scene_tag,
                        clip.size_bytes,
                        clip.mtime,
                        1 if clip.missing else 0,
                        clip.revision,
                        clip.updated_at or now,
                        clip.last_seen_at or now,
                    )
                    for clip in clips
                ],
            )
            ids = [clip.clip_id for clip in clips]
            for chunk in _chunks(ids):
                placeholders = ",".join("?" for _ in chunk)
                c.execute(f"DELETE FROM clip_cast WHERE clip_id IN ({placeholders})", chunk)
                c.execute(f"DELETE FROM clips_fts WHERE clip_id IN ({placeholders})", chunk)
            cast_rows = [(clip.clip_id, code, pos) for clip in clips for pos, code in enumerate(clip.cast)]
            if cast_rows:
                c.executemany(
                    "INSERT INTO clip_cast(clip_id, actress_code, position) VALUES (?, ?, ?)",
                    cast_rows,
                )
            c.executemany(
                "INSERT INTO clips_fts(clip_id, movie_title, filename, scene_tag, platform, standard, cast_names) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        clip.clip_id,
                        clip.movie_title,
                        clip.filename,
                        clip.scene_tag,
                        clip.platform,
                        clip.standard,
                        " ".join(clip.cast),
                    )
                    for clip in clips
                ],
            )

    def search(self, query: str = "", *, limit: int = 200, offset: int = 0) -> tuple[list[Clip], int]:
        """Instant FTS5 prefix search across 10k+ clips."""
        q = query.strip()
        if not q:
            total_row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM clips")
            total = int(total_row["cnt"]) if total_row else 0
            rows = self.db.fetchall(
                "SELECT * FROM clips ORDER BY updated_at DESC, clip_id ASC LIMIT ? OFFSET ?",
                (limit, offset),
            )
            return self._hydrate_rows(rows), total

        tokens = [t.replace('"', "") for t in q.split() if t.strip()]
        fts_expr = " AND ".join(f'"{t}"*' for t in tokens)
        total_row = self.db.fetchone(
            "SELECT COUNT(*) AS cnt FROM clips_fts WHERE clips_fts MATCH ?",
            (fts_expr,),
        )
        total = int(total_row["cnt"]) if total_row else 0
        rows = self.db.fetchall(
            """
            SELECT c.*
            FROM clips c
            JOIN clips_fts f ON f.clip_id = c.clip_id
            WHERE clips_fts MATCH ?
            ORDER BY c.updated_at DESC
            LIMIT ? OFFSET ?
            """,
            (fts_expr, limit, offset),
        )
        return self._hydrate_rows(rows), total

    def count(self) -> int:
        row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM clips")
        return int(row["cnt"]) if row else 0

    def list_all(self) -> list[Clip]:
        rows = self.db.fetchall("SELECT * FROM clips ORDER BY updated_at DESC, clip_id ASC")
        return self._hydrate_rows(rows)


class WorkspaceRepository:
    """SQLite-backed workspaces replacing .crproj JSON, reconciler, and crash sidecars."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def _to_model(self, row: sqlite3.Row) -> Workspace:
        recipe_loaded: Any = json.loads(str(row["recipe_json"])) if row["recipe_json"] else {}
        recipe_raw = cast(dict[str, Any], recipe_loaded) if isinstance(recipe_loaded, dict) else {}
        view_loaded: Any = json.loads(str(row["view_json"])) if row["view_json"] else {}
        view_raw = cast(dict[str, Any], view_loaded) if isinstance(view_loaded, dict) else {}
        return Workspace(
            id=int(row["id"]),
            name=str(row["name"]),
            recipe=RenameOptions.from_dict(recipe_raw, CANONICAL_PATTERN),
            view_state=view_raw,
            is_active=bool(row["is_active"]),
            updated_at=str(row["updated_at"]),
        )

    def ensure_default(self, default_recipe: RenameOptions | None = None) -> Workspace:
        row = self.db.fetchone("SELECT * FROM workspaces WHERE is_active = 1 LIMIT 1")
        if row is not None:
            return self._to_model(row)
        any_row = self.db.fetchone("SELECT * FROM workspaces ORDER BY id ASC LIMIT 1")
        if any_row is not None:
            with self.db.transaction(immediate=True) as c:
                c.execute("UPDATE workspaces SET is_active = 1 WHERE id = ?", (int(any_row["id"]),))
            return self._to_model(
                self.db.fetchone("SELECT * FROM workspaces WHERE id = ?", (int(any_row["id"]),)) or any_row
            )
        return self.create(
            "Default", recipe=default_recipe or RenameOptions(template_pattern=CANONICAL_PATTERN), activate=True
        )

    def create(self, name: str, *, recipe: RenameOptions | None = None, activate: bool = True) -> Workspace:
        now = utc_now_iso()
        rec = recipe or RenameOptions(template_pattern=CANONICAL_PATTERN)
        with self.db.transaction(immediate=True) as c:
            if activate:
                c.execute("UPDATE workspaces SET is_active = 0 WHERE is_active = 1")
            cur = c.execute(
                """
                INSERT INTO workspaces(name, recipe_json, view_json, is_active, updated_at)
                VALUES (?, ?, '{}', ?, ?)
                """,
                (name.strip() or "Untitled", json.dumps(rec.to_dict()), 1 if activate else 0, now),
            )
            ws_id = int(cur.lastrowid or 0)
            row = c.execute("SELECT * FROM workspaces WHERE id = ?", (ws_id,)).fetchone()
        assert row is not None
        return self._to_model(row)

    def list_all(self) -> list[Workspace]:
        rows = self.db.fetchall("SELECT * FROM workspaces ORDER BY is_active DESC, updated_at DESC, id ASC")
        return [self._to_model(r) for r in rows]

    def get(self, workspace_id: int) -> Workspace | None:
        row = self.db.fetchone("SELECT * FROM workspaces WHERE id = ?", (workspace_id,))
        return self._to_model(row) if row else None

    def get_by_name(self, name: str) -> Workspace | None:
        row = self.db.fetchone("SELECT * FROM workspaces WHERE name = ?", (name,))
        return self._to_model(row) if row else None

    def set_active(self, workspace_id: int) -> Workspace:
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as c:
            c.execute("UPDATE workspaces SET is_active = 0 WHERE is_active = 1")
            c.execute("UPDATE workspaces SET is_active = 1, updated_at = ? WHERE id = ?", (now, workspace_id))
            row = c.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        if row is None:
            raise KeyError(f"Workspace {workspace_id} not found")
        return self._to_model(row)

    def update_recipe(self, workspace_id: int, recipe: RenameOptions) -> Workspace:
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as c:
            c.execute(
                "UPDATE workspaces SET recipe_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(recipe.to_dict()), now, workspace_id),
            )
            row = c.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        if row is None:
            raise KeyError(f"Workspace {workspace_id} not found")
        return self._to_model(row)

    def get_clip_ids(self, workspace_id: int) -> list[str]:
        rows = self.db.fetchall(
            "SELECT clip_id FROM workspace_clips WHERE workspace_id = ? ORDER BY position ASC",
            (workspace_id,),
        )
        return [str(r["clip_id"]) for r in rows]

    def set_clip_ids(self, workspace_id: int, clip_ids: Sequence[str]) -> None:
        deduped = list(dict.fromkeys(clip_ids))
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as c:
            c.execute("DELETE FROM workspace_clips WHERE workspace_id = ?", (workspace_id,))
            if deduped:
                c.executemany(
                    "INSERT INTO workspace_clips(workspace_id, clip_id, position) VALUES (?, ?, ?)",
                    [(workspace_id, cid, pos) for pos, cid in enumerate(deduped)],
                )
            c.execute("UPDATE workspaces SET updated_at = ? WHERE id = ?", (now, workspace_id))

    def delete(self, workspace_id: int) -> None:
        with self.db.transaction(immediate=True) as c:
            c.execute("DELETE FROM workspaces WHERE id = ?", (workspace_id,))


class ActressRepository:
    """Actress codebook repository with normalized indexed actress_aliases."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def _hydrate(self, rows: Sequence[sqlite3.Row]) -> list[Actress]:
        if not rows:
            return []
        ids = [int(r["id"]) for r in rows]
        alias_map: dict[int, list[str]] = {aid: [] for aid in ids}
        for chunk in _chunks(ids):
            placeholders = ",".join("?" for _ in chunk)
            arows = self.db.fetchall(
                f"SELECT actress_id, alias FROM actress_aliases WHERE actress_id IN ({placeholders}) ORDER BY alias",
                chunk,
            )
            for ar in arows:
                alias_map[int(ar["actress_id"])].append(str(ar["alias"]))
        out: list[Actress] = []
        for r in rows:
            aid = int(r["id"])
            tags_loaded: Any = json.loads(str(r["tags_json"])) if r["tags_json"] else []
            tags_raw = cast(list[Any], tags_loaded) if isinstance(tags_loaded, list) else []
            out.append(
                Actress(
                    id=aid,
                    canonical_name=str(r["canonical_name"]),
                    code=str(r["code"]),
                    tmdb_id=int(r["tmdb_id"]) if r["tmdb_id"] is not None else None,
                    imdb_id=str(r["imdb_id"]) if r["imdb_id"] else None,
                    aliases=tuple(alias_map.get(aid, ())),
                    known_for=str(r["known_for"]),
                    biography=str(r["biography"]),
                    birthday=str(r["birthday"]),
                    place_of_birth=str(r["place_of_birth"]),
                    profile_path=str(r["profile_path"]),
                    local_photo=str(r["local_photo"]),
                    popularity=float(r["popularity"] or 0.0),
                    is_favorite=bool(r["is_favorite"]),
                    tags=tuple(str(t) for t in tags_raw),
                    revision=int(r["revision"]),
                    updated_at=str(r["updated_at"]),
                )
            )
        return out

    def get_all(self) -> list[Actress]:
        rows = self.db.fetchall("SELECT * FROM actresses ORDER BY is_favorite DESC, canonical_name COLLATE NOCASE ASC")
        return self._hydrate(rows)

    def get_by_code(self, code: str) -> Actress | None:
        row = self.db.fetchone("SELECT * FROM actresses WHERE code = ? COLLATE NOCASE", (code.strip(),))
        return self._hydrate([row])[0] if row else None

    def get_by_canonical_name(self, name: str) -> Actress | None:
        row = self.db.fetchone("SELECT * FROM actresses WHERE canonical_name = ? COLLATE NOCASE", (name.strip(),))
        return self._hydrate([row])[0] if row else None

    def get_by_tmdb_id(self, tmdb_id: int) -> Actress | None:
        row = self.db.fetchone("SELECT * FROM actresses WHERE tmdb_id = ?", (int(tmdb_id),))
        return self._hydrate([row])[0] if row else None

    def get_by_name_or_alias(self, name: str) -> Actress | None:
        key = name.strip()
        if not key:
            return None
        row = self.db.fetchone("SELECT * FROM actresses WHERE canonical_name = ? COLLATE NOCASE", (key,))
        if row is None:
            row = self.db.fetchone(
                """
                SELECT a.* FROM actresses a
                JOIN actress_aliases al ON al.actress_id = a.id
                WHERE al.alias = ? COLLATE NOCASE
                LIMIT 1
                """,
                (key,),
            )
        return self._hydrate([row])[0] if row else None

    def search_prefix(self, prefix: str, *, limit: int = 25) -> list[Actress]:
        q = prefix.strip()
        if not q:
            rows = self.db.fetchall(
                "SELECT * FROM actresses ORDER BY is_favorite DESC, popularity DESC, canonical_name ASC LIMIT ?",
                (limit,),
            )
            return self._hydrate(rows)
        like = f"%{q}%"
        rows = self.db.fetchall(
            """
            SELECT DISTINCT a.*
            FROM actresses a
            LEFT JOIN actress_aliases al ON al.actress_id = a.id
            WHERE a.canonical_name LIKE ? COLLATE NOCASE
               OR a.code LIKE ? COLLATE NOCASE
               OR al.alias LIKE ? COLLATE NOCASE
            ORDER BY a.is_favorite DESC, a.popularity DESC, a.canonical_name ASC
            LIMIT ?
            """,
            (like, like, like, limit),
        )
        return self._hydrate(rows)

    def upsert(self, actress: Actress) -> Actress:
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as c:
            if actress.id is not None:
                c.execute(
                    """
                    UPDATE actresses SET
                        canonical_name = ?, code = ?, tmdb_id = ?, imdb_id = ?,
                        known_for = ?, biography = ?, birthday = ?, place_of_birth = ?,
                        profile_path = ?, local_photo = ?, popularity = ?, is_favorite = ?,
                        tags_json = ?, revision = revision + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        actress.canonical_name,
                        actress.code,
                        actress.tmdb_id,
                        actress.imdb_id,
                        actress.known_for,
                        actress.biography,
                        actress.birthday,
                        actress.place_of_birth,
                        actress.profile_path,
                        actress.local_photo,
                        actress.popularity,
                        1 if actress.is_favorite else 0,
                        json.dumps(list(actress.tags)),
                        now,
                        actress.id,
                    ),
                )
                aid = actress.id
            else:
                cur = c.execute(
                    """
                    INSERT INTO actresses (
                        canonical_name, code, tmdb_id, imdb_id, known_for, biography,
                        birthday, place_of_birth, profile_path, local_photo,
                        popularity, is_favorite, tags_json, revision, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(code) DO UPDATE SET
                        canonical_name = excluded.canonical_name,
                        tmdb_id = COALESCE(excluded.tmdb_id, actresses.tmdb_id),
                        imdb_id = COALESCE(excluded.imdb_id, actresses.imdb_id),
                        known_for = excluded.known_for,
                        biography = excluded.biography,
                        birthday = excluded.birthday,
                        place_of_birth = excluded.place_of_birth,
                        profile_path = excluded.profile_path,
                        local_photo = excluded.local_photo,
                        popularity = excluded.popularity,
                        is_favorite = excluded.is_favorite,
                        tags_json = excluded.tags_json,
                        revision = actresses.revision + 1,
                        updated_at = excluded.updated_at
                    """,
                    (
                        actress.canonical_name,
                        actress.code,
                        actress.tmdb_id,
                        actress.imdb_id,
                        actress.known_for,
                        actress.biography,
                        actress.birthday,
                        actress.place_of_birth,
                        actress.profile_path,
                        actress.local_photo,
                        actress.popularity,
                        1 if actress.is_favorite else 0,
                        json.dumps(list(actress.tags)),
                        now,
                    ),
                )
                row_id = cur.lastrowid
                if not row_id:
                    found = c.execute(
                        "SELECT id FROM actresses WHERE code = ? COLLATE NOCASE", (actress.code,)
                    ).fetchone()
                    row_id = int(found["id"]) if found else 0
                aid = int(row_id)

            c.execute("DELETE FROM actress_aliases WHERE actress_id = ?", (aid,))
            if actress.aliases:
                c.executemany(
                    "INSERT OR IGNORE INTO actress_aliases(actress_id, alias) VALUES (?, ?)",
                    [(aid, a.strip()) for a in actress.aliases if a.strip()],
                )
            row = c.execute("SELECT * FROM actresses WHERE id = ?", (aid,)).fetchone()
        assert row is not None
        return self._hydrate([row])[0]

    def delete(self, code: str) -> bool:
        with self.db.transaction(immediate=True) as c:
            cur = c.execute("DELETE FROM actresses WHERE code = ? COLLATE NOCASE", (code.strip(),))
            return cur.rowcount > 0


class TmdbCacheRepository:
    """Unified TMDB cache tables inside clip_renamer.db (eliminates separate tmdb_cache.db)."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def get_movie(self, tmdb_id: int, media_type: str = "movie") -> dict[str, Any] | None:
        row = self.db.fetchone(
            "SELECT payload_json FROM tmdb_movies WHERE tmdb_id = ? AND media_type = ?",
            (tmdb_id, media_type),
        )
        return json.loads(str(row["payload_json"])) if row else None

    def find_movie_by_title(self, title: str, year: int | None = None) -> dict[str, Any] | None:
        if year is not None:
            row = self.db.fetchone(
                "SELECT payload_json FROM tmdb_movies WHERE title = ? COLLATE NOCASE AND year = ? LIMIT 1",
                (title.strip(), year),
            )
            if row:
                return json.loads(str(row["payload_json"]))
        row = self.db.fetchone(
            "SELECT payload_json FROM tmdb_movies WHERE title = ? COLLATE NOCASE ORDER BY cached_at DESC LIMIT 1",
            (title.strip(),),
        )
        return json.loads(str(row["payload_json"])) if row else None

    def save_movie(
        self, tmdb_id: int, media_type: str, title: str, year: int | None, poster_path: str, payload: dict[str, Any]
    ) -> None:
        with self.db.transaction(immediate=True) as c:
            c.execute(
                """
                INSERT INTO tmdb_movies(tmdb_id, media_type, title, year, poster_path, payload_json, cached_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tmdb_id, media_type) DO UPDATE SET
                    title = excluded.title,
                    year = excluded.year,
                    poster_path = excluded.poster_path,
                    payload_json = excluded.payload_json,
                    cached_at = excluded.cached_at
                """,
                (tmdb_id, media_type, title, year, poster_path, json.dumps(payload), utc_now_iso()),
            )

    def search_people(self, prefix: str, *, limit: int = 20) -> list[dict[str, Any]]:
        like = f"%{prefix.strip()}%"
        rows = self.db.fetchall(
            "SELECT payload_json FROM tmdb_people WHERE name LIKE ? COLLATE NOCASE ORDER BY name ASC LIMIT ?",
            (like, limit),
        )
        return [json.loads(str(r["payload_json"])) for r in rows]

    def save_person(self, tmdb_id: int, name: str, profile_path: str, payload: dict[str, Any]) -> None:
        with self.db.transaction(immediate=True) as c:
            c.execute(
                """
                INSERT INTO tmdb_people(tmdb_id, name, profile_path, payload_json, cached_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(tmdb_id) DO UPDATE SET
                    name = excluded.name,
                    profile_path = excluded.profile_path,
                    payload_json = excluded.payload_json,
                    cached_at = excluded.cached_at
                """,
                (tmdb_id, name, profile_path, json.dumps(payload), utc_now_iso()),
            )


class JournalRepository:
    """Unified persistent CommandJournal replacing UndoStack + rename_batches + data_edit_history."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def append(
        self,
        *,
        workspace_id: int | None,
        kind: JournalKind,
        actor: str,
        summary: str,
        payload: dict[str, Any],
        group_id: str | None = None,
        rename_items: Sequence[tuple[str, str, str, str | None, str]] = (),
    ) -> JournalEntry:
        """Append an entry (and optional rename_items) atomically."""
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as c:
            cur = c.execute(
                """
                INSERT INTO journal_entries(workspace_id, group_id, kind, actor, summary, payload_json, state, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'applied', ?)
                """,
                (workspace_id, group_id, kind, actor, summary, json.dumps(payload), now),
            )
            jid = int(cur.lastrowid or 0)
            if rename_items:
                c.executemany(
                    """
                    INSERT INTO rename_items(journal_id, clip_id, src_path, dst_path, nfo_path, undo_state, status)
                    VALUES (?, ?, ?, ?, ?, 'applied', ?)
                    """,
                    [(jid, cid, src, dst, nfo, status) for cid, src, dst, nfo, status in rename_items],
                )
        entry = self.get(jid)
        assert entry is not None
        return entry

    def _hydrate(self, rows: Sequence[sqlite3.Row]) -> list[JournalEntry]:
        if not rows:
            return []
        jids = [int(r["id"]) for r in rows]
        items_map: dict[int, list[RenameItemRecord]] = {jid: [] for jid in jids}
        for chunk in _chunks(jids):
            placeholders = ",".join("?" for _ in chunk)
            irows = self.db.fetchall(
                f"SELECT * FROM rename_items WHERE journal_id IN ({placeholders}) ORDER BY id ASC",
                chunk,
            )
            for ir in irows:
                items_map[int(ir["journal_id"])].append(
                    RenameItemRecord(
                        id=int(ir["id"]),
                        journal_id=int(ir["journal_id"]),
                        clip_id=str(ir["clip_id"]),
                        src_path=str(ir["src_path"]),
                        dst_path=str(ir["dst_path"]),
                        nfo_path=str(ir["nfo_path"]) if ir["nfo_path"] else None,
                        undo_state="undone" if str(ir["undo_state"]) == "undone" else "applied",
                        status=str(ir["status"]),
                    )
                )
        out: list[JournalEntry] = []
        for r in rows:
            jid = int(r["id"])
            out.append(
                JournalEntry(
                    id=jid,
                    workspace_id=int(r["workspace_id"]) if r["workspace_id"] is not None else None,
                    group_id=str(r["group_id"]) if r["group_id"] else None,
                    kind=str(r["kind"]),  # type: ignore[arg-type]
                    actor=str(r["actor"]),
                    summary=str(r["summary"]),
                    payload=json.loads(str(r["payload_json"])) if r["payload_json"] else {},
                    state=str(r["state"]),  # type: ignore[arg-type]
                    created_at=str(r["created_at"]),
                    undone_at=str(r["undone_at"]) if r["undone_at"] else None,
                    rename_items=tuple(items_map.get(jid, ())),
                )
            )
        return out

    def get(self, journal_id: int) -> JournalEntry | None:
        row = self.db.fetchone("SELECT * FROM journal_entries WHERE id = ?", (journal_id,))
        return self._hydrate([row])[0] if row else None

    def list_recent(self, *, workspace_id: int | None = None, limit: int = 100) -> list[JournalEntry]:
        if workspace_id is not None:
            rows = self.db.fetchall(
                "SELECT * FROM journal_entries WHERE workspace_id = ? OR workspace_id IS NULL ORDER BY id DESC LIMIT ?",
                (workspace_id, limit),
            )
        else:
            rows = self.db.fetchall("SELECT * FROM journal_entries ORDER BY id DESC LIMIT ?", (limit,))
        return self._hydrate(rows)

    def latest_undoable(self, workspace_id: int | None) -> JournalEntry | None:
        row = self.db.fetchone(
            """
            SELECT * FROM journal_entries
            WHERE (workspace_id = ? OR workspace_id IS NULL) AND state IN ('applied', 'partial')
            ORDER BY id DESC LIMIT 1
            """,
            (workspace_id,),
        )
        return self._hydrate([row])[0] if row else None

    def latest_redoable(self, workspace_id: int | None) -> JournalEntry | None:
        row = self.db.fetchone(
            """
            SELECT * FROM journal_entries
            WHERE (workspace_id = ? OR workspace_id IS NULL) AND state IN ('undone', 'partial')
            ORDER BY id DESC LIMIT 1
            """,
            (workspace_id,),
        )
        return self._hydrate([row])[0] if row else None

    def set_state(self, journal_id: int, state: JournalState) -> None:
        undone_at = utc_now_iso() if state == "undone" else None
        with self.db.transaction(immediate=True) as c:
            c.execute(
                "UPDATE journal_entries SET state = ?, undone_at = ? WHERE id = ?",
                (state, undone_at, journal_id),
            )

    def mark_rename_items_state(self, journal_id: int, item_ids: Sequence[int], undo_state: str) -> JournalState:
        """Chunked update of rename_items.undo_state + rollup into journal_entries.state."""
        with self.db.transaction(immediate=True) as c:
            for chunk in _chunks(list(item_ids)):
                placeholders = ",".join("?" for _ in chunk)
                c.execute(
                    f"UPDATE rename_items SET undo_state = ? WHERE journal_id = ? AND id IN ({placeholders})",
                    [undo_state, journal_id, *chunk],
                )
            counts = c.execute(
                """
                SELECT
                    SUM(CASE WHEN undo_state = 'applied' THEN 1 ELSE 0 END) AS applied_cnt,
                    SUM(CASE WHEN undo_state = 'undone' THEN 1 ELSE 0 END) AS undone_cnt
                FROM rename_items WHERE journal_id = ?
                """,
                (journal_id,),
            ).fetchone()
            applied_cnt = int(counts["applied_cnt"] or 0) if counts else 0
            undone_cnt = int(counts["undone_cnt"] or 0) if counts else 0
            if applied_cnt == 0 and undone_cnt > 0:
                new_state: JournalState = "undone"
            elif undone_cnt == 0:
                new_state = "applied"
            else:
                new_state = "partial"
            c.execute(
                "UPDATE journal_entries SET state = ?, undone_at = ? WHERE id = ?",
                (new_state, utc_now_iso() if new_state == "undone" else None, journal_id),
            )
            return new_state

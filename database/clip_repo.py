"""database/clip_repo.py — Clip Records: the durable current-state projection of each clip.

A **Clip Record** answers "what is this clip?" — one record per clip, replaced in
place as the clip is re-resolved. It is deliberately *not* a rename event: the
``rename_batches``/``rename_items`` tables answer "what did I do at 14:02?" and
back undo, while a Clip Record survives independently of how the file got here.

The record is a projection, not a copy of the clip. Three consequences follow,
and all three are intentional (see ADR-0006):

- Identity is the normalised current path, so a clip moved outside the
  application becomes a **Stale Clip Record** rather than disappearing.
- The cast is inlined per member as ``{code, name, tmdb_person_id}`` so a
  consumer can display it without a join; the heavy identity fields stay once in
  the ``actresses`` table.
- A movie's poster and full cast are *not* copied in. They belong to the Movie
  Enrichment cache and are referenced by ``tmdb_movie_id``; a clip's cast
  assignment is never inferred wholesale from its movie's cast.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import clip_identity
from .connection import AppDatabase
from .revisions import StaleRevisionError
from actress_resolver import ActressResolver

logger = logging.getLogger(__name__)

#: How many fresh IDs the repository will try when a mint collides. A collision
#: is astronomically unlikely (~50 bits), but the operational failure mode must
#: be a retry, never a duplicate or a crash.
_MAX_MINT_ATTEMPTS = 10


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def path_key(path: str) -> str:
    """The identity of a clip's file path: normalised, and case-folded on Windows."""
    return os.path.normcase(os.path.normpath(str(path)))


#: The minimal content discriminator the enrichment flow writes. ``other`` is
#: the honest default when neither TMDB nor an explicit override has spoken.
CONTENT_TYPES = ("movie", "tv", "other")


def derive_content_type(
    media_type: Optional[str] = None,
    tmdb_movie_id: Optional[int] = None,
    existing: Optional[str] = None,
) -> str:
    """Return the Clip Record's content type from the evidence available.

    Compatibility rule (Q18): the stored value wins when it is one of the
    enum members; otherwise a TMDB ``media_type``/id derives movie/tv, and an
    unevidenced legacy row derives ``other``. Enrichment only writes a
    *different* value from a TMDB match or an explicit override.
    """
    current = str(existing or "").strip().lower()
    if current in CONTENT_TYPES:
        return current
    media = str(media_type or "").strip().lower()
    if media == "tv":
        return "tv"
    if media == "movie" or tmdb_movie_id is not None:
        return "movie"
    return "other"


@dataclass
class CastMember:
    """One performer in a clip's Clip Cast Assignment."""

    code: str = ""
    name: str = ""
    tmdb_person_id: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "name": self.name, "tmdb_person_id": self.tmdb_person_id}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CastMember":
        return cls(
            code=str(data.get("code") or ""),
            name=str(data.get("name") or ""),
            tmdb_person_id=data.get("tmdb_person_id"),
        )


@dataclass
class ClipRecordModel:
    """The resolved identity of one clip, as it stands now."""

    path: str
    #: The immutable Clip ID (``cr_`` + ten Crockford Base32 chars), minted on
    #: the first write and never changed by an update or a rekey.
    clip_id: Optional[str] = None
    original_path: str = ""
    filename: str = ""
    movie_title: str = ""
    year: str = ""
    tmdb_movie_id: Optional[int] = None
    media_type: str = ""
    content_type: str = ""
    resolution: str = ""
    media_format: str = ""
    duration: str = ""
    source: str = ""
    scene_tag: str = ""
    cast: List[CastMember] = field(default_factory=list)
    #: File size in bytes and modification time in Unix seconds. Used by the
    #: future library publisher to reconcile a moved or replaced file.
    size_bytes: Optional[int] = None
    mtime: Optional[int] = None
    renamed_at: Optional[str] = None
    last_seen_at: str = ""
    updated_at: str = ""
    #: Staleness token for Phase 6 revision-checked edits. 1 at creation,
    #: incremented by :meth:`ClipRepository.upsert` on every update.
    revision: int = 1
    #: Stable record id (the SQLite rowid): the addressing token for
    #: Phase 6's ``clip.edit`` ``record_id`` parameter, alongside the path.
    record_id: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "record_id": self.record_id,
            "clip_id": self.clip_id,
            "path": self.path,
            "original_path": self.original_path,
            "filename": self.filename,
            "movie_title": self.movie_title,
            "year": self.year,
            "tmdb_movie_id": self.tmdb_movie_id,
            "media_type": self.media_type,
            "content_type": self.content_type,
            "resolution": self.resolution,
            "media_format": self.media_format,
            "duration": self.duration,
            "source": self.source,
            "scene_tag": self.scene_tag,
            "cast": [member.to_dict() for member in self.cast],
            "size_bytes": self.size_bytes,
            "mtime": self.mtime,
            "renamed_at": self.renamed_at,
            "last_seen_at": self.last_seen_at,
            "updated_at": self.updated_at,
            "revision": self.revision,
        }

    @property
    def is_stale(self) -> bool:
        """True when the clip has not been seen since it was last recorded."""
        return bool(self.path) and not os.path.exists(self.path)


_ALLOWED_SORT_COLUMNS = frozenset({"updated_at", "movie_title", "filename", "clip_id", "year"})


@dataclass
class ClipQueryFilter:
    """Structured search, filter, and pagination options for querying Clip Records."""

    search_text: Optional[str] = None
    movie_title: Optional[str] = None
    year: Optional[str] = None
    media_format: Optional[str] = None
    source: Optional[str] = None
    sort_by: str = "updated_at"
    sort_order: str = "desc"
    limit: int = 100
    offset: int = 0


class ClipRepository:
    """Data Access Layer for Clip Records."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def _row_to_model(self, row: Any) -> ClipRecordModel:
        try:
            parsed_cast = json.loads(row["cast_json"] or "[]")
            cast_data = parsed_cast if isinstance(parsed_cast, list) else []
        except (TypeError, ValueError):
            cast_data = []
        # record_id is selected as `rowid AS record_id` by this repo's own
        # queries; tolerate its absence so raw `SELECT *` rows keep working.
        record_id = None
        try:
            keys = row.keys()
        except AttributeError:
            keys = ()
        if "record_id" in keys:
            record_id = row["record_id"]
        # ``content_type`` arrived in schema v9. A raw projection that predates
        # it (or a hand-built test row) derives the value rather than crashing.
        raw_content_type = row["content_type"] if "content_type" in keys else ""
        return ClipRecordModel(
            record_id=record_id,
            clip_id=row["clip_id"],
            path=row["path"],
            original_path=row["original_path"],
            filename=row["filename"],
            movie_title=row["movie_title"],
            year=row["year"],
            tmdb_movie_id=row["tmdb_movie_id"],
            media_type=row["media_type"],
            content_type=derive_content_type(
                row["media_type"],
                row["tmdb_movie_id"],
                raw_content_type,
            ),
            resolution=row["resolution"],
            media_format=row["media_format"],
            duration=row["duration"],
            source=row["source"],
            scene_tag=row["scene_tag"],
            cast=[
                CastMember.from_dict(entry)
                for entry in (cast_data if isinstance(cast_data, list) else [])
                if isinstance(entry, dict)
            ],
            size_bytes=row["size_bytes"],
            mtime=row["mtime"],
            renamed_at=row["renamed_at"],
            last_seen_at=row["last_seen_at"],
            updated_at=row["updated_at"],
            revision=int(row["revision"]) if row["revision"] is not None else 1,
        )

    def count(self) -> int:
        """Returns the number of Clip Records held."""
        row = self.db.fetchone("SELECT COUNT(*) FROM clip_records")
        return int(row[0]) if row else 0

    def get_by_path(self, path: str) -> Optional[ClipRecordModel]:
        """Retrieve the Clip Record for a file path, or None."""
        row = self.db.fetchone("SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?", (path_key(path),))
        return self._row_to_model(row) if row else None

    def get_by_clip_id(self, clip_id: Optional[str]) -> Optional[ClipRecordModel]:
        """Retrieve a Clip Record by its immutable Clip ID, or None.

        The lookup is case-insensitive and uses the unique alternate key, so it
        never parses a filename. An invalid/non-string id is simply "not found".
        """
        normalized = clip_identity.normalize_clip_id(clip_id)
        if normalized is None:
            return None
        row = self.db.fetchone(
            "SELECT rowid AS record_id, * FROM clip_records WHERE clip_id = ?",
            (normalized,),
        )
        return self._row_to_model(row) if row else None

    def get_by_record_id(self, record_id: int) -> Optional[ClipRecordModel]:
        """Retrieve a Clip Record by its stable record id (the rowid), or None."""
        row = self.db.fetchone("SELECT rowid AS record_id, * FROM clip_records WHERE rowid = ?", (record_id,))
        return self._row_to_model(row) if row else None

    def get_all(self, limit: Optional[int] = None) -> List[ClipRecordModel]:
        """Retrieve every Clip Record, most recently updated first."""
        sql = "SELECT rowid AS record_id, * FROM clip_records ORDER BY updated_at DESC, movie_title ASC"
        if limit is not None:
            rows = self.db.fetchall(f"{sql} LIMIT ?", (limit,))
        else:
            rows = self.db.fetchall(sql)
        return [self._row_to_model(row) for row in rows]

    #: Columns Phase 6's ``clip.edit`` may write, keyed by column name. The
    #: control-plane op maps the agent-facing field names onto these; the
    #: allowlist here is defense in depth — no other column can be smuggled
    #: through the checked path.
    _EDITABLE_COLUMNS = frozenset(
        {
            "movie_title",
            "year",
            "filename",
            "cast_json",
            "tmdb_movie_id",
            "media_type",
            "content_type",
            "source",
            "scene_tag",
            "resolution",
            "media_format",
            "duration",
        }
    )

    def list_records(
        self,
        path_substring: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[ClipRecordModel]:
        """Clip Records for Phase 6's ``clips.list``: path-substring filterable, pageable.

        Ordered most-recently-updated first (same as :meth:`get_all`).
        """
        where, params = self._path_filter_clause(path_substring)
        rows = self.db.fetchall(
            f"SELECT rowid AS record_id, * FROM clip_records{where}"
            " ORDER BY updated_at DESC, movie_title ASC LIMIT ? OFFSET ?",
            (*params, max(1, limit), max(0, offset)),
        )
        return [self._row_to_model(row) for row in rows]

    def count_records(self, path_substring: Optional[str] = None) -> int:
        """Total Clip Records matching the ``list_records`` filter (for paging)."""
        where, params = self._path_filter_clause(path_substring)
        row = self.db.fetchone(f"SELECT COUNT(*) FROM clip_records{where}", params)
        return int(row[0]) if row else 0

    @staticmethod
    def _path_filter_clause(path_substring: Optional[str]) -> tuple[str, tuple]:
        if not path_substring:
            return "", ()
        # Escape LIKE wildcards so the filter is a plain substring match.
        escaped = path_substring.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return " WHERE path LIKE ? ESCAPE '\\'", (f"%{escaped}%",)

    def query_records(
        self,
        filter_spec: Optional[ClipQueryFilter] = None,
    ) -> Tuple[List[ClipRecordModel], int]:
        """Returns (page_records, total_count) matching the filter criteria strictly within clip_records."""
        spec = filter_spec or ClipQueryFilter()
        where_clauses: List[str] = []
        params: List[Any] = []

        if spec.search_text and spec.search_text.strip():
            tokens = spec.search_text.strip().split()
            for token in tokens:
                escaped = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                token_clauses = [
                    "movie_title LIKE ? ESCAPE '\\'",
                    "year LIKE ? ESCAPE '\\'",
                    "filename LIKE ? ESCAPE '\\'",
                    "scene_tag LIKE ? ESCAPE '\\'",
                    "clip_id LIKE ? ESCAPE '\\'",
                    "cast_json LIKE ? ESCAPE '\\'",
                ]
                where_clauses.append(f"({' OR '.join(token_clauses)})")
                params.extend([pattern] * len(token_clauses))

        if spec.movie_title and spec.movie_title.strip():
            escaped_title = spec.movie_title.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where_clauses.append("movie_title LIKE ? ESCAPE '\\'")
            params.append(f"%{escaped_title}%")

        if spec.year and spec.year.strip():
            where_clauses.append("year = ?")
            params.append(spec.year.strip())

        if spec.media_format and spec.media_format.strip():
            where_clauses.append("media_format = ?")
            params.append(spec.media_format.strip())

        if spec.source and spec.source.strip():
            where_clauses.append("source = ?")
            params.append(spec.source.strip())

        where_str = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        count_sql = f"SELECT COUNT(*) FROM clip_records{where_str}"
        count_row = self.db.fetchone(count_sql, tuple(params))
        total_count = int(count_row[0]) if count_row else 0

        sort_col = spec.sort_by if spec.sort_by in _ALLOWED_SORT_COLUMNS else "updated_at"
        sort_dir = "ASC" if spec.sort_order.lower() == "asc" else "DESC"
        order_by = f"ORDER BY {sort_col} {sort_dir}, rowid DESC"

        limit = max(1, spec.limit)
        offset = max(0, spec.offset)
        data_sql = f"SELECT rowid AS record_id, * FROM clip_records{where_str} {order_by} LIMIT ? OFFSET ?"
        data_params = tuple(params) + (limit, offset)
        rows = self.db.fetchall(data_sql, data_params)
        records = [self._row_to_model(row) for row in rows]
        return records, total_count

    def update_checked(
        self,
        path: str,
        expected_revision: int,
        updates: Dict[str, Any],
    ) -> ClipRecordModel:
        """Compare-then-write: the single choke point for revision-checked clip edits.

        Applies ``updates`` (column names from :attr:`_EDITABLE_COLUMNS`) in
        ONE statement — ``UPDATE ... WHERE path_key = ? AND revision = ?`` —
        so the compare and the write are atomic: two racing writers can never
        both succeed, and neither can silently clobber the other. The revision
        bump (``revision = revision + 1``) is evaluated at write time.

        Returns the post-write model (new revision included). On a revision
        mismatch raises :class:`StaleRevisionError` carrying the CURRENT
        record, so the caller can echo it back for a retry. Callers must have
        resolved the record first (missing path -> the re-read finds nothing
        and the error carries ``current=None``).
        """
        unknown = set(updates) - self._EDITABLE_COLUMNS
        if unknown:
            raise ValueError(f"clip.edit cannot write columns: {sorted(unknown)}")
        if not updates:
            raise ValueError("clip.edit with no fields to change")
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
            raise ValueError(f"expected_revision must be an integer, got {expected_revision!r}")

        set_clause = ", ".join(f"{col} = ?" for col in updates)
        values = [updates[col] for col in updates]
        now = _now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                f"UPDATE clip_records SET {set_clause}, updated_at = ?, revision = revision + 1"
                " WHERE path_key = ? AND revision = ?",
                (*values, now, path_key(path), expected_revision),
            )
            if cur.rowcount == 0:
                row = conn.execute(
                    "SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?",
                    (path_key(path),),
                ).fetchone()
                raise StaleRevisionError(self._row_to_model(row) if row else None)
            row = conn.execute(
                "SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?",
                (path_key(path),),
            ).fetchone()
        # The transaction is committed here; the re-read above ran inside it,
        # so the returned model is exactly what was written.
        return self._row_to_model(row)

    def undo_checked(
        self,
        path: str,
        expected_revision: int,
        updates: Dict[str, Any],
        restore_revision: int,
    ) -> ClipRecordModel:
        """Compare-then-write for Phase 7's undo: the inverse path.

        Like :meth:`update_checked` — one atomic statement, ``UPDATE ... WHERE
        path_key = ? AND revision = ?`` — but restores an EXPLICIT revision
        token instead of bumping: undoing edit E (``revision_before`` = B,
        ``revision_after`` = A) applies E's inverse with ``expected_revision``
        = A and lands the record back at B — values and token. That is what
        makes undo a stack per record: after the newer edit is undone, the
        older edit's expected token matches again, so it can be undone next.
        (Templates need no equivalent: their SHA-256 token is content-derived,
        so restoring the old pattern restores the old token naturally.)

        Returns the post-write model. On a revision mismatch raises
        :class:`StaleRevisionError` carrying the CURRENT record — the caller
        turns it into the out-of-order error naming the newer edit id.
        """
        unknown = set(updates) - self._EDITABLE_COLUMNS
        if unknown:
            raise ValueError(f"clip undo cannot write columns: {sorted(unknown)}")
        if not updates:
            raise ValueError("clip undo with no fields to change")
        for label, token in (("expected_revision", expected_revision), ("restore_revision", restore_revision)):
            if not isinstance(token, int) or isinstance(token, bool):
                raise ValueError(f"{label} must be an integer, got {token!r}")

        set_clause = ", ".join(f"{col} = ?" for col in updates)
        values = [updates[col] for col in updates]
        now = _now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                f"UPDATE clip_records SET {set_clause}, updated_at = ?, revision = ?"
                " WHERE path_key = ? AND revision = ?",
                (*values, now, restore_revision, path_key(path), expected_revision),
            )
            if cur.rowcount == 0:
                row = conn.execute(
                    "SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?",
                    (path_key(path),),
                ).fetchone()
                raise StaleRevisionError(self._row_to_model(row) if row else None)
            row = conn.execute(
                "SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?",
                (path_key(path),),
            ).fetchone()
        return self._row_to_model(row)

    @staticmethod
    def _validated_clip_id(record: ClipRecordModel) -> Optional[str]:
        """The incoming Clip ID, normalized; ``None`` when the record has none."""
        if not record.clip_id:
            return None
        normalized = clip_identity.normalize_clip_id(record.clip_id)
        if normalized is None:
            raise ValueError(f"Not a valid Clip ID: {record.clip_id!r}")
        return normalized

    @staticmethod
    def _is_clip_id_collision(exc: sqlite3.IntegrityError) -> bool:
        return "clip_id" in str(exc).lower()

    @staticmethod
    def _merge_destination_row(conn: sqlite3.Connection, dest: Any, source_id: int, effective_id: str) -> None:
        """Remove an untracked destination row before rekeying a Clip ID over it.

        A path-keyed legacy row may occupy the destination without an ID. The
        ID-bearing row is canonical, so the untracked duplicate is deleted
        rather than left as an orphan. Two different IDs are never merged: that
        is the overwrite-with-different-clip case and must be refused.
        """
        if dest is None or int(dest["record_id"]) == source_id:
            return
        dest_id = dest["clip_id"]
        if dest_id and dest_id != effective_id:
            raise ValueError(
                f"Cannot rekey clip {effective_id!r} onto path {dest['path']!r}: that path belongs to clip {dest_id!r}."
            )
        conn.execute("DELETE FROM clip_records WHERE rowid = ?", (dest["record_id"],))

    def upsert(self, record: ClipRecordModel) -> ClipRecordModel:
        """Insert or update a Clip Record, resolving identity by Clip ID first.

        Resolution order is the identity contract:

        1. an explicitly supplied ``clip_id`` that already exists -> update that
           row and rekey it to ``record.path`` (never insert a duplicate);
        2. the normalised path key -> update that row and carry its existing
           ID, because an ID is immutable;
        3. otherwise insert a new row and **mint** a fresh ID.

        Records without an ID keep the historical path-keyed behaviour and gain
        an ID on this write (lazy migration). A mint collision retries with a
        fresh ID; the database's partial unique index is the backstop.

        The revision bump lives here and ONLY here for identity writes (explicit
        repo code, not a DB trigger — triggers are invisible to tests): the
        INSERT side leaves ``revision`` to its column default (1); the UPDATE
        side runs ``revision = revision + 1`` evaluated at write time, so two
        concurrent writers can never lose a bump. Every identity write funnels
        through this method — :meth:`ClipRecorder.record` is the caller.
        Revision-checked field edits use :meth:`update_checked` /
        :meth:`undo_checked`, which write one statement each. ``RETURNING``
        feeds the post-write revision back into the model.
        """
        incoming = self._validated_clip_id(record)
        key = path_key(record.path)
        cast_json = json.dumps([member.to_dict() for member in record.cast], ensure_ascii=False)
        now = _now()
        if not record.last_seen_at:
            record.last_seen_at = now
        if not record.updated_at:
            record.updated_at = now

        for attempt in range(_MAX_MINT_ATTEMPTS):
            minted = False
            try:
                with self.db.transaction() as conn:
                    row = None
                    if incoming:
                        row = conn.execute(
                            "SELECT rowid AS record_id, * FROM clip_records WHERE clip_id = ?",
                            (incoming,),
                        ).fetchone()
                    if row is None:
                        row = conn.execute(
                            "SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?",
                            (key,),
                        ).fetchone()

                    row_id = int(row["record_id"]) if row is not None else None
                    existing_id = row["clip_id"] if row is not None else None
                    if existing_id and incoming and existing_id != incoming:
                        raise ValueError(
                            f"Path {record.path!r} already belongs to clip {existing_id!r}; "
                            f"refusing to replace it with {incoming!r}."
                        )

                    effective_id = existing_id or incoming
                    if not effective_id:
                        effective_id = clip_identity.mint_clip_id()
                        minted = True

                    if row is not None and row["path_key"] != key:
                        # The ID resolved to a row at an older path: rekey that
                        # row in place, removing any untracked path duplicate.
                        dest = conn.execute(
                            "SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?",
                            (key,),
                        ).fetchone()
                        self._merge_destination_row(conn, dest, row_id, effective_id)

                    if row is None:
                        cur = conn.execute(
                            """
                            INSERT INTO clip_records (
                                path_key, path, original_path, filename, movie_title, year,
                                tmdb_movie_id, media_type, content_type, resolution, media_format, duration,
                                source, scene_tag, cast_json, clip_id, size_bytes, mtime,
                                renamed_at, last_seen_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            RETURNING rowid AS record_id, revision
                            """,
                            (
                                key,
                                record.path,
                                record.original_path,
                                record.filename,
                                record.movie_title,
                                record.year,
                                record.tmdb_movie_id,
                                record.media_type,
                                record.content_type,
                                record.resolution,
                                record.media_format,
                                record.duration,
                                record.source,
                                record.scene_tag,
                                cast_json,
                                effective_id,
                                record.size_bytes,
                                record.mtime,
                                record.renamed_at,
                                record.last_seen_at,
                                record.updated_at,
                            ),
                        )
                    else:
                        cur = conn.execute(
                            """
                            UPDATE clip_records SET
                                path_key = ?, path = ?, original_path = ?, filename = ?,
                                movie_title = ?, year = ?, tmdb_movie_id = ?, media_type = ?,
                                content_type = ?, resolution = ?, media_format = ?, duration = ?, source = ?,
                                scene_tag = ?, cast_json = ?, clip_id = ?,
                                size_bytes = COALESCE(?, size_bytes),
                                mtime = COALESCE(?, mtime),
                                renamed_at = ?, last_seen_at = ?, updated_at = ?,
                                revision = revision + 1
                            WHERE rowid = ?
                            RETURNING rowid AS record_id, revision
                            """,
                            (
                                key,
                                record.path,
                                record.original_path,
                                record.filename,
                                record.movie_title,
                                record.year,
                                record.tmdb_movie_id,
                                record.media_type,
                                record.content_type,
                                record.resolution,
                                record.media_format,
                                record.duration,
                                record.source,
                                record.scene_tag,
                                cast_json,
                                effective_id,
                                record.size_bytes,
                                record.mtime,
                                record.renamed_at,
                                record.last_seen_at,
                                record.updated_at,
                                row_id,
                            ),
                        )

                    written = cur.fetchone()
                    record.record_id = int(written[0])
                    record.revision = int(written[1])
                    record.clip_id = effective_id
                return record
            except sqlite3.IntegrityError as exc:
                if minted and self._is_clip_id_collision(exc) and attempt + 1 < _MAX_MINT_ATTEMPTS:
                    logger.info("Clip ID mint collided; retrying with a fresh ID.")
                    continue
                raise

    def rekey(
        self,
        old_path: str,
        new_path: str,
        *,
        filename: Optional[str] = None,
        size_bytes: Optional[int] = None,
        mtime: Optional[int] = None,
        renamed_at: Optional[str] = None,
        clip_id: Optional[str] = None,
    ) -> Optional[ClipRecordModel]:
        """Move a Clip Record from ``old_path`` to ``new_path`` in place.

        The row keeps its Clip ID, cast, TMDB identity, and original path; only
        the current path, filename, rename timestamp, last-seen timestamp, and
        (when supplied) the stat fields change. Exactly one row remains: an
        untracked destination row is removed, while a destination belonging to
        a *different* Clip ID is refused rather than silently merged.

        ``clip_id`` is a fallback locator when the old path no longer matches
        (for example after an external move). Returns ``None`` when no record
        exists at either identity; callers then create a minimal record.

        This is the repository primitive ticket #15's rename execution and
        ticket #16's undo/re-apply build on.
        """
        record = self.get_by_path(old_path) if old_path else None
        fallback_id = clip_identity.normalize_clip_id(clip_id) if clip_id else None
        if clip_id and fallback_id is None:
            raise ValueError(f"Not a valid Clip ID: {clip_id!r}")
        if record is None and fallback_id:
            record = self.get_by_clip_id(fallback_id)
        if record is None:
            return None
        if fallback_id and record.clip_id and record.clip_id != fallback_id:
            raise ValueError(f"Path {old_path!r} belongs to clip {record.clip_id!r}, not {fallback_id!r}.")
        source_id = int(record.record_id)
        key = path_key(new_path)
        now = _now()

        for attempt in range(_MAX_MINT_ATTEMPTS):
            minted = False
            try:
                with self.db.transaction() as conn:
                    row = conn.execute(
                        "SELECT rowid AS record_id, * FROM clip_records WHERE rowid = ?",
                        (source_id,),
                    ).fetchone()
                    if row is None:  # deleted between the lookup and the write
                        return None

                    effective_id = row["clip_id"] or fallback_id
                    if not effective_id:
                        effective_id = clip_identity.mint_clip_id()
                        minted = True

                    dest = conn.execute(
                        "SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?",
                        (key,),
                    ).fetchone()
                    self._merge_destination_row(conn, dest, source_id, effective_id)

                    updated = conn.execute(
                        """
                        UPDATE clip_records SET
                            path_key = ?, path = ?, filename = ?,
                            size_bytes = COALESCE(?, size_bytes),
                            mtime = COALESCE(?, mtime),
                            clip_id = ?, renamed_at = ?, last_seen_at = ?, updated_at = ?,
                            revision = revision + 1
                        WHERE rowid = ?
                        RETURNING rowid AS record_id, *
                        """,
                        (
                            key,
                            new_path,
                            filename or os.path.basename(new_path),
                            size_bytes,
                            mtime,
                            effective_id,
                            renamed_at or now,
                            now,
                            now,
                            source_id,
                        ),
                    ).fetchone()
                return self._row_to_model(updated)
            except sqlite3.IntegrityError as exc:
                if minted and self._is_clip_id_collision(exc) and attempt + 1 < _MAX_MINT_ATTEMPTS:
                    logger.info("Clip ID mint collided during rekey; retrying with a fresh ID.")
                    continue
                raise

    def stale_since(self, cutoff: str) -> List[ClipRecordModel]:
        """Clip Records last seen at or before ``cutoff`` (an ISO timestamp)."""
        rows = self.db.fetchall(
            "SELECT rowid AS record_id, * FROM clip_records WHERE last_seen_at <= ? ORDER BY last_seen_at ASC",
            (cutoff,),
        )
        return [self._row_to_model(row) for row in rows]

    def delete(self, path: str) -> bool:
        """Permanently removes the Clip Record for a file path."""
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM clip_records WHERE path_key = ?", (path_key(path),))
            return cur.rowcount > 0

    def clear_all(self) -> None:
        """Removes every Clip Record."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM clip_records")


class ClipRecorder:
    """Projects a clip's resolved identity into a Clip Record.

    Takes its dependencies so it can be exercised against a temporary database,
    and knows nothing about Qt, the window, or the network. The clip is read
    duck-typed, so any object carrying the documented attributes will do.
    """

    def __init__(self, clip_repo: ClipRepository, actress_repo: Any = None, tmdb_cache: Any = None, clock=None) -> None:
        self.clip_repo = clip_repo
        self.actress_repo = actress_repo
        self._clock = clock or _now
        self._resolver = ActressResolver(tmdb_cache=tmdb_cache, actress_repo=actress_repo)

    def record(
        self,
        clip: Any,
        *,
        current_path: Optional[str] = None,
        original_path: Optional[str] = None,
        movie: Optional[Dict[str, Any]] = None,
        renamed: bool = False,
    ) -> ClipRecordModel:
        """Project ``clip`` into a Clip Record and persist it.

        ``movie`` is an already-resolved TMDB movie dict (``id``/``title``/
        ``year``/``media_type``); when absent the clip's own fields are used and
        no TMDB identity is claimed. ``renamed`` marks the moment the clip's file
        moved, which is preserved across later re-resolutions.

        The projection **merges** into the existing record rather than replacing
        it blindly: a poorer observation (no TMDB match, no cast, no probed
        media fields, an empty original path) keeps the values already known.
        An existing Clip ID always wins, so re-resolving a clip can never
        re-mint its identity. When the clip moved, the record found at
        ``original_path`` supplies both the ID and the metadata, and
        :meth:`ClipRepository.upsert` rekeys that same row to ``current_path``.
        """
        path = str(current_path or getattr(clip, "filepath", "") or "")
        existing = self.clip_repo.get_by_path(path) if path else None
        if existing is None and original_path:
            # Post-rename projection: the durable record still sits at the
            # source path until this write rekeys it. Carrying its ID here is
            # what stops a rename from orphaning the old row.
            existing = self.clip_repo.get_by_path(str(original_path))
        now = self._clock()
        if existing is not None and not existing.clip_id and path and path_key(existing.path) != path_key(path):
            # A legacy record at the source path has no ID yet, so upsert
            # cannot find it by identity. Rekey it first: that mints its ID
            # and leaves exactly one row at the new path.
            moved = self.clip_repo.rekey(
                existing.path,
                path,
                filename=os.path.basename(path),
                renamed_at=now if renamed else existing.renamed_at,
            )
            if moved is not None:
                existing = moved
        media = getattr(clip, "media_info", None) or {}
        movie = movie or {}

        tmdb_movie_id = movie.get("id")
        if tmdb_movie_id is not None:
            try:
                tmdb_movie_id = int(tmdb_movie_id)
            except (TypeError, ValueError):
                tmdb_movie_id = None
        if tmdb_movie_id is None and existing is not None:
            tmdb_movie_id = existing.tmdb_movie_id
        incoming_media_type = (
            str(movie.get("media_type") or "")
            or str(getattr(clip, "media_type", "") or "")
            or (existing.media_type if existing else "")
        )
        # ``other`` is the unevidenced fallback, not durable evidence. When a
        # TMDB/probe observation now supplies a media type, it must be able to
        # upgrade a legacy row (whose stored column was empty and whose read
        # value is derived ``other``) rather than being blocked by that default.
        preferred_content_type = ""
        for candidate in (
            str(getattr(clip, "content_type", "") or ""),
            existing.content_type if existing else "",
        ):
            text = candidate.strip().lower()
            if not text:
                continue
            if text == "other" and (incoming_media_type or tmdb_movie_id is not None):
                continue
            preferred_content_type = text
            break
        incoming_content_type = derive_content_type(
            incoming_media_type,
            tmdb_movie_id,
            preferred_content_type,
        )

        incoming_names = getattr(clip, "cast", None)
        incoming_cast = self._resolve_cast(incoming_names or [])
        cast = incoming_cast or (existing.cast if existing else [])

        incoming_clip_id = clip_identity.normalize_clip_id(getattr(clip, "clip_id", None))
        if incoming_clip_id is None:
            incoming_clip_id = clip_identity.extract_clip_id(getattr(clip, "filename", "") or "")
        if incoming_clip_id is None:
            incoming_clip_id = clip_identity.extract_clip_id(path)

        incoming_title = str(movie.get("title") or getattr(clip, "movie_name", "") or "").strip()
        incoming_year = str(movie.get("year") or getattr(clip, "year", "") or "").strip()

        incoming_filename = str(getattr(clip, "filename", "") or "")
        if renamed and path:
            incoming_filename = os.path.basename(path)
        if not incoming_filename:
            incoming_filename = os.path.basename(path)

        size_bytes = getattr(clip, "size_bytes", None)
        mtime = getattr(clip, "mtime", None)
        if path:
            try:
                stat = os.stat(path)
                if size_bytes is None:
                    size_bytes = stat.st_size
                if mtime is None:
                    mtime = int(stat.st_mtime)
            except OSError:
                pass
        if existing is not None:
            if size_bytes is None:
                size_bytes = existing.size_bytes
            if mtime is None:
                mtime = existing.mtime

        record = ClipRecordModel(
            path=path,
            clip_id=(existing.clip_id if existing and existing.clip_id else incoming_clip_id),
            # Provenance is first-seen: once known, a later rename (whose
            # ``original_path`` is merely the previous location) must not
            # overwrite it.
            original_path=str(
                (existing.original_path if existing and existing.original_path else "") or original_path or path
            ),
            filename=incoming_filename or (existing.filename if existing else ""),
            movie_title=incoming_title or (existing.movie_title if existing else ""),
            year=incoming_year or (existing.year if existing else ""),
            tmdb_movie_id=tmdb_movie_id,
            media_type=incoming_media_type,
            content_type=incoming_content_type,
            resolution=str(media.get("resolution") or "").strip() or (existing.resolution if existing else ""),
            media_format=str(media.get("media_format") or "").strip() or (existing.media_format if existing else ""),
            duration=str(media.get("duration") or "").strip() or (existing.duration if existing else ""),
            source=str(getattr(clip, "source", "") or "") or (existing.source if existing else ""),
            scene_tag=str(getattr(clip, "scene_tag", "") or "") or (existing.scene_tag if existing else ""),
            cast=cast,
            size_bytes=size_bytes,
            mtime=mtime,
            renamed_at=now if renamed else (existing.renamed_at if existing else None),
            last_seen_at=now,
            updated_at=now,
        )
        return self.clip_repo.upsert(record)

    def invalidate(self) -> None:
        """Forget cached resolution state, e.g. after the Codebook changes."""
        self._resolver.invalidate()

    def _resolve_cast(self, names: List[str]) -> List[CastMember]:
        """Map performer names onto Actress Codes and TMDB person ids.

        Resolves through the shared :class:`ActressResolver` — the same
        rulebook as the filename path — so the cast assignment agrees
        with the codes in the filename. A name that resolves to nothing
        keeps a visible gap (empty code) rather than being dropped.
        """
        members: List[CastMember] = []
        for raw in names:
            clean = str(raw or "").strip()
            if not clean:
                continue
            hit = self._resolver.resolve(clean)
            if hit.code is not None:
                members.append(CastMember(code=hit.code, name=hit.canonical_name, tmdb_person_id=hit.tmdb_person_id))
            else:
                # Keep the performer, leave the code empty: a gap should be visible
                # rather than silently dropped from the clip's cast assignment.
                members.append(CastMember(code="", name=clean, tmdb_person_id=None))
        return members

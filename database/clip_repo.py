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
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .connection import AppDatabase
from .revisions import StaleRevisionError
from actress_resolver import ActressResolver

logger = logging.getLogger(__name__)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def path_key(path: str) -> str:
    """The identity of a clip's file path: normalised, and case-folded on Windows."""
    return os.path.normcase(os.path.normpath(str(path)))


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
    original_path: str = ""
    filename: str = ""
    movie_title: str = ""
    year: str = ""
    tmdb_movie_id: Optional[int] = None
    media_type: str = ""
    resolution: str = ""
    media_format: str = ""
    duration: str = ""
    source: str = ""
    scene_tag: str = ""
    cast: List[CastMember] = field(default_factory=list)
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
            "path": self.path,
            "original_path": self.original_path,
            "filename": self.filename,
            "movie_title": self.movie_title,
            "year": self.year,
            "tmdb_movie_id": self.tmdb_movie_id,
            "media_type": self.media_type,
            "resolution": self.resolution,
            "media_format": self.media_format,
            "duration": self.duration,
            "source": self.source,
            "scene_tag": self.scene_tag,
            "cast": [member.to_dict() for member in self.cast],
            "renamed_at": self.renamed_at,
            "last_seen_at": self.last_seen_at,
            "updated_at": self.updated_at,
            "revision": self.revision,
        }

    @property
    def is_stale(self) -> bool:
        """True when the clip has not been seen since it was last recorded."""
        return bool(self.path) and not os.path.exists(self.path)


class ClipRepository:
    """Data Access Layer for Clip Records."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def _row_to_model(self, row: Any) -> ClipRecordModel:
        try:
            cast_data = json.loads(row["cast_json"] or "[]")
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
        return ClipRecordModel(
            record_id=record_id,
            path=row["path"],
            original_path=row["original_path"],
            filename=row["filename"],
            movie_title=row["movie_title"],
            year=row["year"],
            tmdb_movie_id=row["tmdb_movie_id"],
            media_type=row["media_type"],
            resolution=row["resolution"],
            media_format=row["media_format"],
            duration=row["duration"],
            source=row["source"],
            scene_tag=row["scene_tag"],
            cast=[CastMember.from_dict(entry) for entry in cast_data if isinstance(entry, dict)],
            renamed_at=row["renamed_at"],
            last_seen_at=row["last_seen_at"],
            updated_at=row["updated_at"],
            revision=int(row["revision"]) if row["revision"] is not None else 1,
        )

    def count(self) -> int:
        """Returns the number of Clip Records held."""
        row = self.db.fetchone("SELECT COUNT(*) FROM clip_records")
        return int(row[0]) if row else 0

    def get(self, path: str) -> Optional[ClipRecordModel]:
        """Retrieve the Clip Record for a file path, or None."""
        row = self.db.fetchone("SELECT rowid AS record_id, * FROM clip_records WHERE path_key = ?", (path_key(path),))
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
    _EDITABLE_COLUMNS = frozenset({"movie_title", "year", "filename", "cast_json"})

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

    def upsert(self, record: ClipRecordModel) -> ClipRecordModel:
        """Insert or replace a Clip Record in place, keyed by its normalised path.

        The revision bump lives here and ONLY here (explicit repo code, not a
        DB trigger — triggers are invisible to tests): the INSERT side leaves
        ``revision`` to its column default (1); the ``ON CONFLICT DO UPDATE``
        side runs ``revision = clip_records.revision + 1`` evaluated at write
        time, so two concurrent writers can never lose a bump. Every writer
        funnels through this method — :meth:`ClipRecorder.record` is the only
        caller (the GUI's recorder and the Phase 6 ``clip.edit`` op both use
        it). ``RETURNING`` feeds the post-write revision back into the model.
        """
        key = path_key(record.path)
        cast_json = json.dumps([member.to_dict() for member in record.cast], ensure_ascii=False)
        now = _now()
        if not record.last_seen_at:
            record.last_seen_at = now
        if not record.updated_at:
            record.updated_at = now

        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO clip_records (
                    path_key, path, original_path, filename, movie_title, year,
                    tmdb_movie_id, media_type, resolution, media_format, duration,
                    source, scene_tag, cast_json, renamed_at, last_seen_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path_key) DO UPDATE SET
                    path = excluded.path,
                    original_path = excluded.original_path,
                    filename = excluded.filename,
                    movie_title = excluded.movie_title,
                    year = excluded.year,
                    tmdb_movie_id = excluded.tmdb_movie_id,
                    media_type = excluded.media_type,
                    resolution = excluded.resolution,
                    media_format = excluded.media_format,
                    duration = excluded.duration,
                    source = excluded.source,
                    scene_tag = excluded.scene_tag,
                    cast_json = excluded.cast_json,
                    renamed_at = excluded.renamed_at,
                    last_seen_at = excluded.last_seen_at,
                    updated_at = excluded.updated_at,
                    revision = clip_records.revision + 1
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
                    record.resolution,
                    record.media_format,
                    record.duration,
                    record.source,
                    record.scene_tag,
                    cast_json,
                    record.renamed_at,
                    record.last_seen_at,
                    record.updated_at,
                ),
            )
            bumped = cur.fetchone()
            if bumped:
                record.record_id = int(bumped[0])
                record.revision = int(bumped[1])
            else:
                record.revision = 1
        return record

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
        """
        path = str(current_path or getattr(clip, "filepath", "") or "")
        existing = self.clip_repo.get(path) if path else None
        media = getattr(clip, "media_info", None) or {}
        movie = movie or {}
        now = self._clock()

        tmdb_movie_id = movie.get("id")
        if tmdb_movie_id is not None:
            try:
                tmdb_movie_id = int(tmdb_movie_id)
            except (TypeError, ValueError):
                tmdb_movie_id = None

        record = ClipRecordModel(
            path=path,
            original_path=str(
                original_path or (existing.original_path if existing and existing.original_path else path)
            ),
            filename=str(getattr(clip, "filename", "") or os.path.basename(path)),
            movie_title=str(movie.get("title") or getattr(clip, "movie_name", "") or "").strip(),
            year=str(movie.get("year") or getattr(clip, "year", "") or "").strip(),
            tmdb_movie_id=tmdb_movie_id,
            media_type=str(movie.get("media_type") or ""),
            resolution=str(media.get("resolution") or ""),
            media_format=str(media.get("media_format") or ""),
            duration=str(media.get("duration") or ""),
            source=str(getattr(clip, "source", "") or ""),
            scene_tag=str(getattr(clip, "scene_tag", "") or ""),
            cast=self._resolve_cast(getattr(clip, "heroines", None) or []),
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

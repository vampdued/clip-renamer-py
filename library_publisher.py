"""library_publisher.py — publish Clip Records to V.FaP's Library Store.

The headless producer side of the Clip ID contract (ADR-0012). It writes the
operational Clip Record into V.FaP's ``catalogue.sqlite`` directly, so no PHP
process is required. The publisher agrees with the consumer rulebook in V.FaP's
``lib/clip_lookup.php`` rather than inventing a second one:

- resolve a scene by Clip ID first, then legacy ``video_path``;
- adopt a legacy scene (same path, no ID yet) instead of creating a duplicate;
- skip and report a path that already carries a *different* Clip ID;
- project the record's cast (actresses upserted by TMDB person ID, then name)
  and replace the scene's Clip Cast Assignment with the producer's set;
- write or update the TMDB movie link when a movie ID is known, and never
  delete a scene link;
- mark same-file copies ``duplicate_pending`` against the oldest scene, with
  both Clip IDs surviving;
- track ``missing_since`` from the file's presence: set when the file is gone,
  cleared when it is back. Rows are never deleted.

Publishing is idempotent and best-effort: publishing the same record twice
writes exactly one title and one scene, and any failure raises
:class:`LibraryPublishError` for the caller to log — it never fails a rename.
With no library configured the publish is a no-op. This module is headless and
Qt-free; it opens only the library catalogue, never the operational database.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from dataclasses import dataclass
import pathlib
from typing import Any, Dict, Iterable, List, Literal, Optional

import clip_identity
from database.clip_repo import CastMember, ClipRecordModel

logger = logging.getLogger(__name__)

#: The publish outcome. ``Literal`` keeps the four states the dataclass comment
#: used to carry as a string union.
PublishReason = Literal["published", "no_library_configured", "conflict", "error"]

#: Preflight action classification for V.FaP catalogue conflict simulation.
PreflightAction = Literal["create_title_and_scene", "link_existing_title", "adopt_legacy", "conflict_skip"]


@dataclass
class PreflightCandidate:
    record: ClipRecordModel
    action: PreflightAction
    duplicate_pending: bool = False
    conflict_reason: Optional[str] = None
    existing_scene_id: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "clip_id": self.record.clip_id,
            "path": self.record.path,
            "movie_title": self.record.movie_title,
            "action": self.action,
            "duplicate_pending": self.duplicate_pending,
            "conflict_reason": self.conflict_reason,
            "existing_scene_id": self.existing_scene_id,
        }


@dataclass
class PublishPreflightReport:
    candidates: List[PreflightCandidate]
    total_ready: int
    total_conflicts: int
    total_adoptions: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidates": [c.to_dict() for c in self.candidates],
            "total_ready": self.total_ready,
            "total_conflicts": self.total_conflicts,
            "total_adoptions": self.total_adoptions,
        }


#: Tables the publisher needs in the library catalogue.
_REQUIRED_TABLES = ("titles", "scenes", "actresses", "scene_cast", "scene_links")

#: The scene link kind the publisher owns. Rows of any other kind are manually
#: managed and are never touched (see lib/clip_lookup.php's kind vocabulary).
_TMDB_LINK_KIND = "tmdb"

#: TMDB movie page URL template for the scene link.
_TMDB_MOVIE_URL = "https://www.themoviedb.org/movie/{}"

#: Scene columns added by V.FaP's ``0002_clip_identity`` migration. Their
#: absence means the catalogue predates Clip ID support: the publish is
#: refused rather than half-written.
_REQUIRED_SCENE_COLUMNS = frozenset(
    {
        "clip_id",
        "original_filename",
        "current_filename",
        "size_bytes",
        "mtime",
        "resolution",
        "source",
        "media_format",
        "duration",
        "last_seen_at",
        "missing_since",
        "duplicate_pending",
        "duplicate_of",
    }
)

#: Columns the publisher needs on ``titles``. V.FaP's baseline has ``tmdb_id``;
#: it is the first matching key for a movie, before name/year.
_REQUIRED_TITLE_COLUMNS = frozenset({"tmdb_id"})


class LibraryPublishError(Exception):
    """The Clip Record could not be published: schema, I/O, or SQL failure."""


@dataclass
class PublishResult:
    """The outcome of one publish: always JSON-serializable via :meth:`to_dict`."""

    clip_id: str
    published: bool
    #: "published" | "no_library_configured" | "conflict" | "error"
    reason: PublishReason
    title_id: Optional[int] = None
    scene_id: Optional[int] = None
    created_title: bool = False
    created_scene: bool = False
    adopted_legacy: bool = False
    #: The other Clip ID already on the path, when reason == "conflict".
    conflict_clip_id: Optional[str] = None
    #: Human-readable failure, when reason == "error".
    error: Optional[str] = None
    #: How many cast members the publish projected onto the scene.
    cast_count: int = 0
    #: True when a TMDB movie link was written for the scene.
    tmdb_linked: bool = False
    #: The scene's duplicate/missing state after the publish.
    duplicate_pending: bool = False
    file_missing: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """The JSON shape: stable core keys, with ``conflict_clip_id`` and
        ``error`` present only when they carry a value."""
        payload: Dict[str, Any] = {
            "clip_id": self.clip_id,
            "published": self.published,
            "reason": self.reason,
            "title_id": self.title_id,
            "scene_id": self.scene_id,
            "created_title": self.created_title,
            "created_scene": self.created_scene,
            "adopted_legacy": self.adopted_legacy,
            "cast_count": self.cast_count,
            "tmdb_linked": self.tmdb_linked,
            "duplicate_pending": self.duplicate_pending,
            "file_missing": self.file_missing,
        }
        if self.conflict_clip_id is not None:
            payload["conflict_clip_id"] = self.conflict_clip_id
        if self.error is not None:
            payload["error"] = self.error
        return payload


def publish_record_best_effort(record: ClipRecordModel, library_path: Any) -> PublishResult:
    """Publish one already-resolved record without ever raising.

    The GUI resolves the Clip Record on the main thread, then hands this
    function to a worker thread. That keeps the operational SQLite connection
    on its owning thread while the potentially slow library write runs off the
    GUI thread. A failure is returned as ``reason="error"`` so the caller can
    surface it in activity; it can never roll back or fail the rename.
    """
    clip_id = clip_identity.normalize_clip_id(record.clip_id) or ""
    try:
        return publish_clip_record(record, library_path)
    except LibraryPublishError as exc:
        logger.warning("Auto-publish failed for %s: %s", clip_id, exc)
        return PublishResult(
            clip_id=clip_id,
            published=False,
            reason="error",
            error=str(exc),
        )
    except Exception as exc:  # pragma: no cover - defensive, publish_clip_record wraps its own errors
        logger.warning("Auto-publish failed for %s: %s", clip_id, exc)
        return PublishResult(
            clip_id=clip_id,
            published=False,
            reason="error",
            error=str(exc),
        )


def check_library_schema(conn: sqlite3.Connection) -> None:
    """Raise :class:`LibraryPublishError` unless the catalogue can take a publish.

    The catalogue must have the ``titles``/``scenes`` tables, the Clip ID
    columns from V.FaP's ``0002_clip_identity`` migration, and the
    ``actresses``/``scene_cast``/``scene_links`` tables the cast/link projection
    writes to. A catalogue that predates the migration is refused with a
    message that says how to fix it (open it in V.FaP once), never migrated
    in place: migrations belong to the PHP consumer.
    """
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing_tables = [name for name in _REQUIRED_TABLES if name not in tables]
    if missing_tables:
        raise LibraryPublishError(
            f"Library catalogue is missing tables: {', '.join(missing_tables)}. "
            "Point the publisher at V.FaP's catalogue.sqlite."
        )
    columns = {row[1] for row in conn.execute("PRAGMA table_info(scenes)")}
    missing_columns = sorted(_REQUIRED_SCENE_COLUMNS - columns)
    if missing_columns:
        raise LibraryPublishError(
            "Library catalogue schema is too old for Clip ID publishing "
            f"(scenes is missing: {', '.join(missing_columns)}). "
            "Open the catalogue in V.FaP once to run its migrations, then publish again."
        )
    title_columns = {row[1] for row in conn.execute("PRAGMA table_info(titles)")}
    missing_title_columns = sorted(_REQUIRED_TITLE_COLUMNS - title_columns)
    if missing_title_columns:
        raise LibraryPublishError(
            "Library catalogue schema is too old for Clip ID publishing "
            f"(titles is missing: {', '.join(missing_title_columns)}). "
            "Open the catalogue in V.FaP once to run its migrations, then publish again."
        )


def _display_title(record: ClipRecordModel) -> str:
    """The scene/title display name: the movie title, or the filename stem."""
    title = (record.movie_title or "").strip()
    if title:
        return title
    stem = os.path.splitext(os.path.basename(record.path or ""))[0]
    return clip_identity.strip_clip_id(stem) or stem or "Untitled"


def _year_int(value: Any) -> Optional[int]:
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None


def _clean_text(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def _upsert_title(
    conn: sqlite3.Connection,
    name: str,
    year: Optional[int],
    tmdb_id: Any,
    now: int,
) -> tuple[int, bool]:
    """Return ``(title_id, created)`` for the movie's title row.

    A TMDB movie ID is the strongest key: when it is known, an existing row
    carrying that ID wins outright even if its display name/year drifted. Only
    then fall back to ``(name, year)``. A name/year match with a NULL TMDB ID
    adopts the record's ID; a row with a *different* ID is never overwritten.
    ``year IS ?`` is the null-safe equality, so a NULL year still upserts
    idempotently instead of inserting a duplicate on every publish (SQLite's
    UNIQUE constraint treats NULLs as distinct).
    """
    movie_id = _coerce_int(tmdb_id)
    if movie_id is not None:
        row = conn.execute("SELECT id FROM titles WHERE tmdb_id = ? LIMIT 1", (movie_id,)).fetchone()
        if row is not None:
            return int(row[0]), False

    row = conn.execute(
        "SELECT id, tmdb_id FROM titles WHERE name = ? AND year IS ?",
        (name, year),
    ).fetchone()
    if row is not None:
        if movie_id is not None and row["tmdb_id"] is None:
            conn.execute(
                "UPDATE titles SET tmdb_id = ?, updated_at = ? WHERE id = ?",
                (movie_id, now, int(row["id"])),
            )
        return int(row["id"]), False
    cursor = conn.execute(
        "INSERT INTO titles (name, year, tmdb_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (name, year, movie_id, now, now),
    )
    return int(cursor.lastrowid), True


def _scene_columns(record: ClipRecordModel, now: int) -> Dict[str, Any]:
    """The projected scene columns, shared by insert and update."""
    return {
        "video_path": record.path,
        "current_filename": os.path.basename(record.path or ""),
        "size_bytes": record.size_bytes,
        "mtime": record.mtime,
        "resolution": _clean_text(record.resolution),
        "source": _clean_text(record.source),
        "media_format": _clean_text(record.media_format),
        "duration": _clean_text(record.duration),
        "last_seen_at": now,
    }


def _find_path_conflict(
    conn: sqlite3.Connection,
    video_path: str,
    clip_id: str,
    *,
    exclude_scene_id: Optional[int] = None,
) -> Optional[sqlite3.Row]:
    """Return a scene at ``video_path`` that carries a different Clip ID.

    The rule is path-first and identity-first at the same time: any row at the
    record's path with a non-empty ID that is not this clip is a conflict, even
    when the record also has a scene row of its own. Empty (legacy) IDs are not
    conflicts; they are the rows the publisher is allowed to adopt.
    """
    wanted = clip_id.strip().lower()
    rows = conn.execute(
        "SELECT id, clip_id FROM scenes WHERE video_path = ?",
        (video_path,),
    ).fetchall()
    for row in rows:
        row_id = int(row["id"])
        if exclude_scene_id is not None and row_id == exclude_scene_id:
            continue
        raw = (row["clip_id"] or "").strip()
        if not raw:
            continue
        other = clip_identity.normalize_clip_id(raw) or raw
        if other.strip().lower() != wanted:
            return row
    return None


def publish_clip_record(record: ClipRecordModel, library_path: Any) -> PublishResult:
    """Write one Clip Record into the library catalogue, idempotently.

    Resolution follows the consumer rulebook: Clip ID first (case-insensitive),
    then legacy ``video_path``. A legacy scene with no ID adopts this record's
    ID; a path already carrying any other ID — valid or garbage — is skipped
    with nothing written, and reported, never merged or overwritten. Exactly
    one title and one scene carry the Clip ID afterwards.

    Raises :class:`LibraryPublishError` on schema, I/O, or SQL failure — the
    caller logs it as activity; it never fails a rename.

    The full projection then runs: the scene's Clip Cast Assignment is replaced
    with the record's cast (actresses upserted by TMDB person ID, then name),
    the TMDB movie link is written or updated when a movie ID is known, a
    same-file copy is marked ``duplicate_pending`` against the oldest scene, and
    the missing marker follows the file's presence — set when the file is gone,
    cleared when it is back. Scene links are never deleted: a changed movie ID
    adds its link without destroying a link the user added by hand.
    """
    clip_id = clip_identity.normalize_clip_id(record.clip_id)
    if clip_id is None:
        raise LibraryPublishError("Cannot publish a Clip Record with no Clip ID.")
    video_path = (record.path or "").strip()
    if not video_path:
        raise LibraryPublishError("Cannot publish a Clip Record with no path.")

    now = int(time.time())
    title = _display_title(record)
    year = _year_int(record.year)
    projected = _scene_columns(record, now)
    original_filename = os.path.basename(record.original_path or "") or None
    file_missing = not os.path.exists(video_path)

    conn = sqlite3.connect(str(library_path), timeout=30)
    try:
        conn.row_factory = sqlite3.Row
        check_library_schema(conn)

        created_scene = False
        adopted_legacy = False

        scene = conn.execute(
            "SELECT * FROM scenes WHERE clip_id = ? COLLATE NOCASE LIMIT 1",
            (clip_id,),
        ).fetchone()
        conflict = _find_path_conflict(
            conn,
            video_path,
            clip_id,
            exclude_scene_id=int(scene["id"]) if scene is not None else None,
        )
        if conflict is not None:
            raw_conflict_id = (conflict["clip_id"] or "").strip()
            return PublishResult(
                clip_id=clip_id,
                published=False,
                reason="conflict",
                scene_id=int(conflict["id"]),
                conflict_clip_id=clip_identity.normalize_clip_id(raw_conflict_id) or raw_conflict_id,
                file_missing=file_missing,
            )
        if scene is not None:
            title_id, created_title = _upsert_title(conn, title, year, record.tmdb_movie_id, now)
            scene_id = int(scene["id"])
            _update_scene(
                conn,
                scene,
                title_id,
                title,
                projected,
                original_filename,
                now,
                file_missing=file_missing,
            )
        else:
            legacy = conn.execute(
                "SELECT * FROM scenes WHERE video_path = ? ORDER BY created_at ASC, id ASC LIMIT 1",
                (video_path,),
            ).fetchone()
            if legacy is not None:
                title_id, created_title = _upsert_title(conn, title, year, record.tmdb_movie_id, now)
                scene_id = int(legacy["id"])
                _update_scene(
                    conn,
                    legacy,
                    title_id,
                    title,
                    projected,
                    original_filename,
                    now,
                    adopt=clip_id,
                    file_missing=file_missing,
                )
                adopted_legacy = True

            else:
                title_id, created_title = _upsert_title(conn, title, year, record.tmdb_movie_id, now)
                cursor = conn.execute(
                    """INSERT INTO scenes
                       (title_id, title, type, video_path, sort, created_at, updated_at,
                        clip_id, original_filename, current_filename,
                        size_bytes, mtime, resolution, source, media_format, duration,
                        last_seen_at, missing_since)
                       VALUES (?, ?, 'scene', ?, 0, ?, ?,
                               ?, ?, ?,
                               ?, ?, ?, ?, ?, ?,
                               ?, ?)""",
                    (
                        title_id,
                        title,
                        projected["video_path"],
                        now,
                        now,
                        clip_id,
                        original_filename,
                        projected["current_filename"],
                        projected["size_bytes"],
                        projected["mtime"],
                        projected["resolution"],
                        projected["source"],
                        projected["media_format"],
                        projected["duration"],
                        projected["last_seen_at"],
                        now if file_missing else None,
                    ),
                )
                scene_id = int(cursor.lastrowid)
                created_scene = True

        cast_count = _project_cast(conn, scene_id, record.cast, now)
        tmdb_linked = _project_tmdb_link(conn, scene_id, record.tmdb_movie_id, title, now)
        duplicate_pending = _apply_duplicate_state(conn, scene_id, projected["size_bytes"], projected["mtime"])
        conn.commit()
        return PublishResult(
            clip_id=clip_id,
            published=True,
            reason="published",
            title_id=title_id,
            scene_id=scene_id,
            created_title=created_title,
            created_scene=created_scene,
            adopted_legacy=adopted_legacy,
            cast_count=cast_count,
            tmdb_linked=tmdb_linked,
            duplicate_pending=duplicate_pending,
            file_missing=file_missing,
        )
    except LibraryPublishError:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise LibraryPublishError(f"Could not write to the library catalogue: {exc}") from exc
    finally:
        conn.close()


def inspect_publish_conflicts(
    records: List[ClipRecordModel],
    library_path: Any,
) -> PublishPreflightReport:
    """Performs read-only simulation of V.FaP catalogue upsert using sqlite3 mode=ro.

    Inspects proposed publications against V.FaP's catalogue.sqlite without modifying
    any database or filesystem state. Returns a breakdown of ready, adoption, and
    conflict candidates.
    """
    if not library_path or not os.path.exists(str(library_path)):
        raise LibraryPublishError(f"Library catalogue does not exist at '{library_path}'.")

    uri = pathlib.Path(str(library_path)).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        conn.row_factory = sqlite3.Row
        check_library_schema(conn)

        candidates: List[PreflightCandidate] = []
        for record in records:
            clip_id = clip_identity.normalize_clip_id(record.clip_id)
            video_path = (record.path or "").strip()
            if not clip_id or not video_path:
                candidates.append(
                    PreflightCandidate(
                        record=record,
                        action="conflict_skip",
                        conflict_reason="Cannot publish without both a Clip ID and a file path.",
                    )
                )
                continue

            scene = conn.execute(
                "SELECT * FROM scenes WHERE clip_id = ? COLLATE NOCASE LIMIT 1",
                (clip_id,),
            ).fetchone()

            conflict = _find_path_conflict(
                conn,
                video_path,
                clip_id,
                exclude_scene_id=int(scene["id"]) if scene is not None else None,
            )
            if conflict is not None:
                raw_conflict_id = (conflict["clip_id"] or "").strip()
                norm_conflict_id = clip_identity.normalize_clip_id(raw_conflict_id) or raw_conflict_id
                candidates.append(
                    PreflightCandidate(
                        record=record,
                        action="conflict_skip",
                        conflict_reason=f"Path already carries different Clip ID: {norm_conflict_id}",
                        existing_scene_id=int(conflict["id"]),
                    )
                )
                continue

            existing_scene_id: Optional[int] = None
            action: PreflightAction
            if scene is not None:
                existing_scene_id = int(scene["id"])
                action = "link_existing_title"
            else:
                legacy = conn.execute(
                    "SELECT * FROM scenes WHERE video_path = ? ORDER BY created_at ASC, id ASC LIMIT 1",
                    (video_path,),
                ).fetchone()
                if legacy is not None:
                    existing_scene_id = int(legacy["id"])
                    action = "adopt_legacy"
                else:
                    movie_id = _coerce_int(record.tmdb_movie_id)
                    title_row = None
                    if movie_id is not None:
                        title_row = conn.execute(
                            "SELECT id FROM titles WHERE tmdb_id = ? LIMIT 1", (movie_id,)
                        ).fetchone()
                    if title_row is None:
                        title_name = _display_title(record)
                        year_val = _year_int(record.year)
                        title_row = conn.execute(
                            "SELECT id FROM titles WHERE name = ? AND year IS ?",
                            (title_name, year_val),
                        ).fetchone()
                    if title_row is not None:
                        action = "link_existing_title"
                    else:
                        action = "create_title_and_scene"

            duplicate_pending = False
            if record.size_bytes is not None and record.mtime is not None:
                dup_rows = conn.execute(
                    "SELECT id FROM scenes WHERE size_bytes = ? AND mtime = ?",
                    (record.size_bytes, record.mtime),
                ).fetchall()
                other_scenes = [r for r in dup_rows if existing_scene_id is None or int(r["id"]) != existing_scene_id]
                if len(other_scenes) > 0:
                    duplicate_pending = True

            candidates.append(
                PreflightCandidate(
                    record=record,
                    action=action,
                    duplicate_pending=duplicate_pending,
                    existing_scene_id=existing_scene_id,
                )
            )

        total_ready = sum(1 for c in candidates if c.action != "conflict_skip")
        total_conflicts = sum(1 for c in candidates if c.action == "conflict_skip")
        total_adoptions = sum(1 for c in candidates if c.action == "adopt_legacy")

        return PublishPreflightReport(
            candidates=candidates,
            total_ready=total_ready,
            total_conflicts=total_conflicts,
            total_adoptions=total_adoptions,
        )
    finally:
        conn.close()


def _coerce_int(value: Any) -> Optional[int]:
    """A positive int from a loosely-typed id field, else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _upsert_actress(conn: sqlite3.Connection, member: CastMember, now: int) -> Optional[int]:
    """Return the ``actresses`` id for one cast member.

    Lookup order is TMDB person ID first, then name. A TMDB hit wins outright;
    a name hit with an empty ``tmdb_id`` adopts the member's TMDB id, while a
    name hit carrying a *different* non-null TMDB id is left alone — two
    identities are never merged — and the row is used as-is. Returns None for
    a member with neither a usable name nor a TMDB id.
    """
    tmdb_id = _coerce_int(getattr(member, "tmdb_person_id", None))
    name = (getattr(member, "name", "") or "").strip()
    code = (getattr(member, "code", "") or "").strip()
    if tmdb_id is not None:
        row = conn.execute("SELECT id FROM actresses WHERE tmdb_id = ? LIMIT 1", (tmdb_id,)).fetchone()
        if row is not None:
            return int(row["id"])
    if name:
        row = conn.execute("SELECT id, tmdb_id FROM actresses WHERE name = ? LIMIT 1", (name,)).fetchone()
        if row is not None:
            actress_id = int(row["id"])
            if tmdb_id is not None and row["tmdb_id"] is None:
                conn.execute(
                    "UPDATE actresses SET tmdb_id = ?, updated_at = ? WHERE id = ?",
                    (tmdb_id, now, actress_id),
                )
            return actress_id
    display = name or code
    if not display and tmdb_id is None:
        logger.debug("Skipping cast member with no name or TMDB id")
        return None
    cursor = conn.execute(
        "INSERT INTO actresses (name, tmdb_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (display or f"tmdb:{tmdb_id}", tmdb_id, now, now),
    )
    return int(cursor.lastrowid)


def _project_cast(conn: sqlite3.Connection, scene_id: int, cast: Optional[Iterable[CastMember]], now: int) -> int:
    """Replace the scene's Clip Cast Assignment with the producer's set.

    Every member is upserted (TMDB person ID first, then name) and the
    ``scene_cast`` junction is rewritten to exactly the resulting id set —
    an empty producer set clears the scene's cast. Returns the member count.
    """
    actress_ids: list[int] = []
    for member in cast or []:
        actress_id = _upsert_actress(conn, member, now)
        if actress_id is not None and actress_id not in actress_ids:
            actress_ids.append(actress_id)
    conn.execute("DELETE FROM scene_cast WHERE scene_id = ?", (scene_id,))
    for actress_id in actress_ids:
        conn.execute(
            "INSERT OR IGNORE INTO scene_cast (scene_id, actress_id) VALUES (?, ?)",
            (scene_id, actress_id),
        )
    return len(actress_ids)


def _project_tmdb_link(conn: sqlite3.Connection, scene_id: int, tmdb_movie_id: Any, label: str, now: int) -> bool:
    """Write or update the scene's TMDB movie link without deleting any link.

    A link is identified by ``(scene_id, kind, url)``. Publishing the same
    movie twice updates that row's label instead of inserting a duplicate; a
    changed movie ID adds its link and leaves the old one alone. This is
    deliberately non-destructive: V.FaP's scene editor lets a human add a
    ``tmdb`` link too, and the publisher has no provenance column with which to
    tell the two apart. Returns True when the record has a movie ID to write.
    """
    movie_id = _coerce_int(tmdb_movie_id)
    if movie_id is None:
        return False
    url = _TMDB_MOVIE_URL.format(movie_id)
    link_label = (label or "").strip() or None
    existing = conn.execute(
        "SELECT id FROM scene_links WHERE scene_id = ? AND kind = ? AND url = ?",
        (scene_id, _TMDB_LINK_KIND, url),
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE scene_links SET label = ? WHERE id = ?",
            (link_label, int(existing["id"])),
        )
    else:
        conn.execute(
            "INSERT INTO scene_links (scene_id, kind, url, label, created_at) VALUES (?, ?, ?, ?, ?)",
            (scene_id, _TMDB_LINK_KIND, url, link_label, now),
        )
    return True


def _apply_duplicate_state(conn: sqlite3.Connection, scene_id: int, size_bytes: Any, mtime: Any) -> bool:
    """Settle the duplicate flags for every copy of one file.

    Scenes sharing ``(size_bytes, mtime)`` are copies of one file; the oldest
    (by ``created_at``, then id) wins the group: its flags are cleared and
    every other copy gets ``duplicate_pending`` with ``duplicate_of`` pointing
    at it. A newly adopted legacy scene can dethrone an earlier publish, so
    the whole group is rewritten, not just the published row. Both Clip IDs
    survive — only the pending flags move. Returns True when the published
    scene was marked as a pending duplicate.
    """
    if size_bytes is None or mtime is None:
        return False
    group = conn.execute(
        "SELECT id, created_at FROM scenes WHERE size_bytes = ? AND mtime = ?",
        (size_bytes, mtime),
    ).fetchall()
    if len(group) < 2:
        conn.execute(
            "UPDATE scenes SET duplicate_pending = 0, duplicate_of = NULL WHERE id = ?",
            (scene_id,),
        )
        return False
    oldest_id = min((int(row["created_at"] or 0), int(row["id"])) for row in group)[1]
    for row in group:
        member_id = int(row["id"])
        if member_id == oldest_id:
            conn.execute(
                "UPDATE scenes SET duplicate_pending = 0, duplicate_of = NULL WHERE id = ?",
                (member_id,),
            )
        else:
            conn.execute(
                "UPDATE scenes SET duplicate_pending = 1, duplicate_of = ? WHERE id = ?",
                (oldest_id, member_id),
            )
    return oldest_id != scene_id


def _update_scene(
    conn: sqlite3.Connection,
    scene: sqlite3.Row,
    title_id: int,
    title: str,
    projected: Dict[str, Any],
    original_filename: Optional[str],
    now: int,
    adopt: Optional[str] = None,
    file_missing: bool = False,
) -> None:
    """Re-project a Clip Record onto an existing scene row.

    ``adopt`` carries a Clip ID for a legacy row that has none yet. The
    original filename is only filled when the row has none — mirroring
    V.FaP's ``clip_resolve`` — and an existing non-null Clip ID is never
    overwritten. A missing file keeps its first ``missing_since`` timestamp
    (never bumped on re-publish); a file that is back clears the marker.
    """
    assignments = [
        "title_id = ?",
        "title = ?",
        "video_path = ?",
        "current_filename = ?",
        "size_bytes = ?",
        "mtime = ?",
        "resolution = ?",
        "source = ?",
        "media_format = ?",
        "duration = ?",
        "last_seen_at = ?",
        "updated_at = ?",
    ]
    args: list = [
        title_id,
        title,
        projected["video_path"],
        projected["current_filename"],
        projected["size_bytes"],
        projected["mtime"],
        projected["resolution"],
        projected["source"],
        projected["media_format"],
        projected["duration"],
        projected["last_seen_at"],
        now,
    ]
    if adopt is not None:
        assignments.append("clip_id = ?")
        args.append(adopt)
    if original_filename and not (scene["original_filename"] or "").strip():
        assignments.append("original_filename = ?")
        args.append(original_filename)
    if file_missing:
        assignments.append("missing_since = COALESCE(missing_since, ?)")
        args.append(now)
    else:
        assignments.append("missing_since = NULL")
    args.append(int(scene["id"]))
    conn.execute(f"UPDATE scenes SET {', '.join(assignments)} WHERE id = ?", args)
    logger.debug("Re-projected library scene %s", scene["id"])

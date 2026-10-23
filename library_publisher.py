"""library_publisher.py — publish Clip Records to V.FaP's Library Store.

The headless producer side of the Clip ID contract (ADR-0012). It writes the
operational Clip Record into V.FaP's ``catalogue.sqlite`` directly, so no PHP
process is required. The publisher agrees with the consumer rulebook in V.FaP's
``lib/clip_lookup.php`` rather than inventing a second one:

- resolve a scene by Clip ID first, then legacy ``video_path``;
- adopt a legacy scene (same path, no ID yet) instead of creating a duplicate;
- skip and report a path that already carries a *different* Clip ID.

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
from typing import Any, Dict, Literal, Optional

import clip_identity
from database.clip_repo import ClipRecordModel

logger = logging.getLogger(__name__)

#: The publish outcome. ``Literal`` keeps the four states the dataclass comment
#: used to carry as a string union.
PublishReason = Literal["published", "no_library_configured", "conflict", "error"]

#: Tables the publisher needs in the library catalogue.
_REQUIRED_TABLES = ("titles", "scenes")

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
        }
        if self.conflict_clip_id is not None:
            payload["conflict_clip_id"] = self.conflict_clip_id
        if self.error is not None:
            payload["error"] = self.error
        return payload


def check_library_schema(conn: sqlite3.Connection) -> None:
    """Raise :class:`LibraryPublishError` unless the catalogue can take a publish.

    The catalogue must have the ``titles``/``scenes`` tables *and* the Clip ID
    columns from V.FaP's ``0002_clip_identity`` migration. A catalogue that
    predates the migration is refused with a message that says how to fix it
    (open it in V.FaP once), never migrated in place: migrations belong to the
    PHP consumer.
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


def _upsert_title(conn: sqlite3.Connection, name: str, year: Optional[int], now: int) -> tuple[int, bool]:
    """Return ``(title_id, created)`` for the ``(name, year)`` title row.

    ``year IS ?`` is the null-safe equality, so a NULL year still upserts
    idempotently instead of inserting a duplicate on every publish (SQLite's
    UNIQUE constraint treats NULLs as distinct).
    """
    row = conn.execute("SELECT id FROM titles WHERE name = ? AND year IS ?", (name, year)).fetchone()
    if row is not None:
        return int(row[0]), False
    cursor = conn.execute(
        "INSERT INTO titles (name, year, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (name, year, now, now),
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


def publish_clip_record(record: ClipRecordModel, library_path: Any) -> PublishResult:
    """Write one Clip Record into the library catalogue, idempotently.

    Resolution follows the consumer rulebook: Clip ID first (case-insensitive),
    then legacy ``video_path``. A legacy scene with no ID adopts this record's
    ID; a path already carrying any other ID — valid or garbage — is skipped
    with nothing written, and reported, never merged or overwritten. Exactly
    one title and one scene carry the Clip ID afterwards.

    Raises :class:`LibraryPublishError` on schema, I/O, or SQL failure — the
    caller logs it as activity; it never fails a rename.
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

    conn = sqlite3.connect(str(library_path), timeout=30)
    try:
        conn.row_factory = sqlite3.Row
        check_library_schema(conn)

        scene = conn.execute(
            "SELECT * FROM scenes WHERE clip_id = ? COLLATE NOCASE LIMIT 1",
            (clip_id,),
        ).fetchone()
        if scene is not None:
            title_id, created_title = _upsert_title(conn, title, year, now)
            scene_id = int(scene["id"])
            _update_scene(conn, scene, title_id, title, projected, original_filename, now)
            conn.commit()
            return PublishResult(
                clip_id=clip_id,
                published=True,
                reason="published",
                title_id=title_id,
                scene_id=scene_id,
                created_title=created_title,
            )

        legacy = conn.execute(
            "SELECT * FROM scenes WHERE video_path = ? ORDER BY created_at ASC, id ASC LIMIT 1",
            (video_path,),
        ).fetchone()
        if legacy is not None:
            raw_legacy_id = (legacy["clip_id"] or "").strip() or None
            if raw_legacy_id is not None:
                # The row carries an ID that is not this clip's (a valid one
                # would have matched the lookup above, so a garbage value is
                # another clip's broken row all the same). Skip with nothing
                # written — never merge two identities and never overwrite one.
                return PublishResult(
                    clip_id=clip_id,
                    published=False,
                    reason="conflict",
                    scene_id=int(legacy["id"]),
                    conflict_clip_id=clip_identity.normalize_clip_id(raw_legacy_id) or raw_legacy_id,
                )
            title_id, created_title = _upsert_title(conn, title, year, now)
            scene_id = int(legacy["id"])
            _update_scene(conn, legacy, title_id, title, projected, original_filename, now, adopt=clip_id)
            conn.commit()
            return PublishResult(
                clip_id=clip_id,
                published=True,
                reason="published",
                title_id=title_id,
                scene_id=scene_id,
                created_title=created_title,
                adopted_legacy=True,
            )

        title_id, created_title = _upsert_title(conn, title, year, now)
        cursor = conn.execute(
            """INSERT INTO scenes
               (title_id, title, type, video_path, sort, created_at, updated_at,
                clip_id, original_filename, current_filename,
                size_bytes, mtime, resolution, source, media_format, duration,
                last_seen_at, missing_since)
               VALUES (?, ?, 'scene', ?, 0, ?, ?,
                       ?, ?, ?,
                       ?, ?, ?, ?, ?, ?,
                       ?, NULL)""",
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
            ),
        )
        conn.commit()
        return PublishResult(
            clip_id=clip_id,
            published=True,
            reason="published",
            title_id=title_id,
            scene_id=int(cursor.lastrowid),
            created_title=created_title,
            created_scene=True,
        )
    except LibraryPublishError:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise LibraryPublishError(f"Could not write to the library catalogue: {exc}") from exc
    finally:
        conn.close()


def _update_scene(
    conn: sqlite3.Connection,
    scene: sqlite3.Row,
    title_id: int,
    title: str,
    projected: Dict[str, Any],
    original_filename: Optional[str],
    now: int,
    adopt: Optional[str] = None,
) -> None:
    """Re-project a Clip Record onto an existing scene row.

    ``adopt`` carries a Clip ID for a legacy row that has none yet. The
    original filename is only filled when the row has none — mirroring
    V.FaP's ``clip_resolve`` — and an existing non-null Clip ID is never
    overwritten.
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
        "missing_since = NULL",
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
    args.append(int(scene["id"]))
    conn.execute(f"UPDATE scenes SET {', '.join(assignments)} WHERE id = ?", args)
    logger.debug("Re-projected library scene %s", scene["id"])

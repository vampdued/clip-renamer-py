"""clip_metadata_reconciler.py - Reconcile a working set with Clip Records.

The Clip Record is the durable, canonical metadata home; a saved ``.crproj``
or a crash-recovery sidecar is a *working set* snapshot. They can drift when
another surface (GUI, MCP, CLI) edits a record while a project is open. This
module owns the comparison and the one-way hydration rulebook:

* match by immutable ``clip_id`` first, then by the normalised path;
* compare the exact integer ``record_revision`` - no timestamp guessing;
* ``0`` means "unknown" (an old project or a legacy row), never "current";
* a project revision *higher* than the record is a conflict and is never
  silently merged or overwritten.

It is headless: no Qt, no database I/O beyond the injected repository, and no
network. The GUI, project loader, and recovery flow all use the same
comparison so their stale badges cannot disagree.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, List, Optional, Sequence, Tuple

import clip_identity
from database.clip_repo import CastMember, ClipRecordModel, ClipRepository
from rename_engine import VideoFile


class RevisionState(str, Enum):
    """How a working-set row relates to its current Clip Record."""

    CURRENT = "current"
    STALE = "stale"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"
    MISSING = "missing"
    IDENTITY_CONFLICT = "identity_conflict"


@dataclass(frozen=True)
class ClipComparison:
    """The reconciliation verdict for one working-set clip."""

    path: str
    clip_id: Optional[str]
    project_revision: int
    record_revision: int
    state: RevisionState
    record: Optional[ClipRecordModel] = None
    changed_fields: Tuple[str, ...] = ()

    @property
    def can_hydrate(self) -> bool:
        """True when a record exists and hydrating is not a refused conflict."""
        return self.record is not None and self.state in (RevisionState.STALE, RevisionState.UNKNOWN)

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "clip_id": self.clip_id,
            "project_revision": self.project_revision,
            "record_revision": self.record_revision,
            "state": self.state.value,
            "changed_fields": list(self.changed_fields),
            "record_id": self.record.record_id if self.record else None,
        }


@dataclass(frozen=True)
class RefreshReport:
    """Counts from one reconciliation pass (for the GUI status line)."""

    compared: int = 0
    current: int = 0
    hydrated: int = 0
    stale: int = 0
    conflict: int = 0
    unknown: int = 0
    missing: int = 0
    identity_conflict: int = 0

    def to_dict(self) -> dict:
        return {
            "compared": self.compared,
            "current": self.current,
            "hydrated": self.hydrated,
            "stale": self.stale,
            "conflict": self.conflict,
            "unknown": self.unknown,
            "missing": self.missing,
            "identity_conflict": self.identity_conflict,
        }


def _project_revision(video: VideoFile) -> int:
    value = getattr(video, "record_revision", 0)
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _cast_names(cast: Sequence[CastMember]) -> List[str]:
    return [member.name or member.code for member in cast if (member.name or member.code)]


def _media_value(video: VideoFile, key: str) -> str:
    media = getattr(video, "media_info", None) or {}
    return str(media.get(key) or "")


def changed_fields(video: VideoFile, record: ClipRecordModel) -> Tuple[str, ...]:
    """Durable fields whose working-set value differs from the Clip Record.

    The comparison is the basis of the stale badge: revision drift alone is
    enough to mark a row, but showing *what* differs makes the explicit
    refresh understandable. Empty record values never count as a difference
    (they carry no evidence to overwrite a working-set value).
    """
    differences: List[str] = []
    if record.clip_id and video.clip_id and record.clip_id != video.clip_id:
        differences.append("clip_id")
    for field_name, record_value, video_value in (
        ("title", record.movie_title, getattr(video, "movie_name", "")),
        ("year", record.year, getattr(video, "year", "")),
        ("tmdb_movie_id", record.tmdb_movie_id, getattr(video, "tmdb_movie_id", None)),
        ("media_type", record.media_type, getattr(video, "media_type", "")),
        ("content_type", record.content_type, getattr(video, "content_type", "")),
        ("source", record.source, getattr(video, "source", "")),
        ("scene", record.scene_tag, getattr(video, "scene_tag", "")),
        ("resolution", record.resolution, _media_value(video, "resolution")),
        ("media_format", record.media_format, _media_value(video, "media_format")),
        ("duration", record.duration, _media_value(video, "duration")),
    ):
        if record_value in (None, "", []):
            continue
        if str(record_value) != str(video_value or ""):
            differences.append(field_name)
    record_cast = _cast_names(record.cast)
    video_cast = [str(name) for name in (getattr(video, "heroines", None) or []) if str(name)]
    if record_cast and record_cast != video_cast:
        differences.append("cast")
    return tuple(differences)


class ClipMetadataReconciler:
    """Compare and hydrate working-set clips against the Clip Record store."""

    def __init__(self, clip_repo: ClipRepository) -> None:
        self.clip_repo = clip_repo

    def record_for(self, video: VideoFile) -> Optional[ClipRecordModel]:
        """Resolve a working-set clip's record: Clip ID first, then path."""
        record: Optional[ClipRecordModel] = None
        if getattr(video, "clip_id", None):
            try:
                record = self.clip_repo.get_by_clip_id(video.clip_id)
            except Exception:
                record = None
        if record is None and getattr(video, "filepath", None):
            try:
                record = self.clip_repo.get(video.filepath)
            except Exception:
                record = None
        return record

    def compare(self, video: VideoFile) -> ClipComparison:
        """Compare one working-set clip with its current Clip Record."""
        record = self.record_for(video)
        project_revision = _project_revision(video)
        if record is None:
            return ClipComparison(
                path=str(getattr(video, "filepath", "")),
                clip_id=getattr(video, "clip_id", None),
                project_revision=project_revision,
                record_revision=0,
                state=RevisionState.MISSING,
            )

        record_revision = int(record.revision or 0)
        state: RevisionState
        stored_id = clip_identity.normalize_clip_id(getattr(video, "clip_id", None))
        record_id = clip_identity.normalize_clip_id(record.clip_id)
        if stored_id is not None and record_id is not None and stored_id != record_id:
            state = RevisionState.IDENTITY_CONFLICT
        elif project_revision == record_revision:
            state = RevisionState.CURRENT
        elif project_revision == 0:
            state = RevisionState.UNKNOWN
        elif project_revision < record_revision:
            state = RevisionState.STALE
        else:
            # The working set claims a revision the durable record has never
            # reached. That is not stale data to overwrite - it is a conflict.
            state = RevisionState.CONFLICT

        return ClipComparison(
            path=str(getattr(video, "filepath", "")),
            clip_id=stored_id or record_id,
            project_revision=project_revision,
            record_revision=record_revision,
            state=state,
            record=record,
            changed_fields=changed_fields(video, record),
        )

    def compare_all(self, videos: Iterable[VideoFile]) -> List[ClipComparison]:
        return [self.compare(video) for video in videos]

    def hydrate(self, video: VideoFile, record: ClipRecordModel) -> None:
        """Apply a Clip Record to a working-set clip (non-empty values only).

        The record is canonical for durable metadata, but an empty record
        value carries no evidence and must not wipe a working-set override.
        This is the single field mapping shared by recovery auto-hydration,
        the explicit stale-row refresh, and live-rescan hydration.
        """
        video.record_revision = int(record.revision or 0)
        if record.clip_id:
            video.clip_id = record.clip_id
        if record.movie_title:
            video.movie_name = record.movie_title
        if record.year:
            video.year = record.year
        if record.tmdb_movie_id is not None:
            video.tmdb_movie_id = record.tmdb_movie_id
        if record.media_type:
            video.media_type = record.media_type
        if record.content_type:
            video.content_type = record.content_type
        if record.source:
            video.source = record.source
        if record.scene_tag:
            video.scene_tag = record.scene_tag
        cast_names = _cast_names(record.cast)
        if cast_names:
            video.heroines = cast_names
        media = getattr(video, "media_info", None)
        if not isinstance(media, dict):
            media = {}
            video.media_info = media
        for key, value in (
            ("resolution", record.resolution),
            ("media_format", record.media_format),
            ("duration", record.duration),
        ):
            if value:
                media[key] = value

    def refresh(
        self,
        videos: Sequence[VideoFile],
        *,
        include: Sequence[RevisionState] = (RevisionState.STALE, RevisionState.UNKNOWN),
    ) -> RefreshReport:
        """Hydrate every eligible clip and return the pass's counts.

        A conflict is *never* hydrated: the working set has a higher revision
        than the record, and overwriting it would silently discard a newer
        claim. The caller gets the count so it can surface a warning.
        """
        wanted = set(include)
        counts = {
            RevisionState.CURRENT: 0,
            RevisionState.STALE: 0,
            RevisionState.CONFLICT: 0,
            RevisionState.UNKNOWN: 0,
            RevisionState.MISSING: 0,
            RevisionState.IDENTITY_CONFLICT: 0,
        }
        hydrated = 0
        for video in videos:
            comparison = self.compare(video)
            counts[comparison.state] += 1
            if comparison.state in wanted and comparison.record is not None:
                self.hydrate(video, comparison.record)
                hydrated += 1
        return RefreshReport(
            compared=len(videos),
            current=counts[RevisionState.CURRENT],
            hydrated=hydrated,
            stale=counts[RevisionState.STALE],
            conflict=counts[RevisionState.CONFLICT],
            unknown=counts[RevisionState.UNKNOWN],
            missing=counts[RevisionState.MISSING],
            identity_conflict=counts[RevisionState.IDENTITY_CONFLICT],
        )

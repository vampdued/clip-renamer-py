"""Canonical immutable domain models and field validators (0 I/O, 0 Qt)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from clip_renamer.domain.identity import is_valid_clip_id, normalize_clip_id
from clip_renamer.domain.source_tags import normalize_platform, normalize_standard

ALLOWED_MEDIA_FORMATS: frozenset[str] = frozenset({"", "DOVI", "HDR10+", "HDR10", "HLG", "SDR"})
ALLOWED_MEDIA_TYPES: frozenset[str] = frozenset({"", "movie", "tv"})
_RES_RE = re.compile(r"^(?:4K|8K|\d{3,4}p)$", re.IGNORECASE)

CollisionStrategy = Literal["ask", "skip", "suffix", "overwrite"]
PlanItemStatus = Literal["unchanged", "will-rename", "exists", "missing", "duplicate-name", "path-too-long"]
JournalKind = Literal["clip_edit", "workspace_clips", "rename_batch", "catalog_edit"]
JournalState = Literal["applied", "partial", "undone"]


class _UnsetType:
    """Sentinel distinguishing 'not supplied' from explicit empty/None clearing."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = _UnsetType()


class DomainValidationError(ValueError):
    """Raised when a clip or catalog field violates a domain invariant."""

    def __init__(self, field_name: str, message: str) -> None:
        self.field_name = field_name
        super().__init__(f"{field_name}: {message}")


def normalize_path_key(path: str) -> str:
    """Canonical case-folded normalized path key for O(1) lookup and SQLite uniqueness."""
    if not path:
        return ""
    return os.path.normcase(os.path.normpath(path))


def validate_year(value: int | str | None) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise DomainValidationError("year", "must be an integer year")
    try:
        year = int(str(value).strip())
    except ValueError as exc:
        raise DomainValidationError("year", f"invalid year {value!r}") from exc
    if not (1888 <= year <= 2150):
        raise DomainValidationError("year", f"year {year} out of valid range 1888..2150")
    return year


def validate_resolution(value: str | None) -> str:
    if not value:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if not _RES_RE.match(text):
        raise DomainValidationError("resolution", f"invalid resolution {value!r} (expected e.g. 1080p, 2160p, 4K)")
    upper = text.upper()
    return upper if upper in ("4K", "8K") else text.lower()


def validate_media_format(value: str | None) -> str:
    if not value:
        return ""
    raw = str(value).strip().upper()
    aliases = {"DOLBY VISION": "DOVI", "DV": "DOVI", "HDR": "HDR10"}
    norm = aliases.get(raw, raw)
    if norm not in ALLOWED_MEDIA_FORMATS:
        raise DomainValidationError(
            "media_format",
            f"unsupported media_format {value!r}; expected one of {sorted(ALLOWED_MEDIA_FORMATS - {''})}",
        )
    return norm


def validate_media_type(value: str | None) -> str:
    if not value:
        return ""
    norm = str(value).strip().lower()
    if norm not in ALLOWED_MEDIA_TYPES:
        raise DomainValidationError("media_type", f"expected 'movie', 'tv', or '', got {value!r}")
    return norm


def validate_duration(value: float | int | str | None) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise DomainValidationError("duration_sec", "must be numeric seconds")
    try:
        sec = float(value)
    except ValueError as exc:
        raise DomainValidationError("duration_sec", f"invalid duration {value!r}") from exc
    if sec < 0:
        raise DomainValidationError("duration_sec", "duration cannot be negative")
    return round(sec, 3)


def resolution_sort_key(resolution: str) -> int:
    if not resolution:
        return 0
    upper = resolution.upper()
    if upper == "8K":
        return 4320
    if upper == "4K":
        return 2160
    digits = re.sub(r"[^0-9]", "", resolution)
    return int(digits) if digits else 0


@dataclass(frozen=True, slots=True)
class Clip:
    """Single canonical immutable representation of a video clip across GUI, CLI, MCP, and SQLite."""

    clip_id: str
    current_path: str
    original_path: str
    original_basename: str
    filename: str
    movie_title: str = ""
    year: int | None = None
    tmdb_movie_id: int | None = None
    media_type: str = ""
    resolution: str = ""
    media_format: str = ""
    duration_sec: float | None = None
    platform: str = ""
    standard: str = ""
    scene_tag: str = ""
    cast: tuple[str, ...] = ()
    size_bytes: int | None = None
    mtime: float | None = None
    missing: bool = False
    revision: int = 1
    updated_at: str = ""
    last_seen_at: str = ""

    def __post_init__(self) -> None:
        if self.clip_id:
            norm_id = normalize_clip_id(self.clip_id)
            if not is_valid_clip_id(norm_id):
                raise DomainValidationError("clip_id", f"invalid clip_id {self.clip_id!r}")
            object.__setattr__(self, "clip_id", norm_id)
        object.__setattr__(self, "year", validate_year(self.year))
        object.__setattr__(self, "resolution", validate_resolution(self.resolution))
        object.__setattr__(self, "media_format", validate_media_format(self.media_format))
        object.__setattr__(self, "media_type", validate_media_type(self.media_type))
        object.__setattr__(self, "duration_sec", validate_duration(self.duration_sec))
        object.__setattr__(self, "platform", normalize_platform(self.platform))
        object.__setattr__(self, "standard", normalize_standard(self.standard))
        object.__setattr__(self, "movie_title", (self.movie_title or "").strip())
        object.__setattr__(self, "scene_tag", (self.scene_tag or "").strip())
        deduped_cast = tuple(dict.fromkeys(c.strip() for c in self.cast if c and c.strip()))
        object.__setattr__(self, "cast", deduped_cast)

    @property
    def path_key(self) -> str:
        return normalize_path_key(self.current_path)

    @property
    def directory(self) -> str:
        return os.path.dirname(self.current_path)

    @property
    def ext(self) -> str:
        return os.path.splitext(self.filename or self.current_path)[1].lower()

    @property
    def resolution_px(self) -> int:
        return resolution_sort_key(self.resolution)

    def with_edit(self, edit: ClipEdit, *, bump_revision: bool = True, updated_at: str = "") -> Clip:
        """Return a new Clip applying only explicitly set fields (supports explicit clearing)."""
        changes: dict[str, Any] = {}
        if edit.movie_title is not UNSET:
            changes["movie_title"] = edit.movie_title or ""
        if edit.year is not UNSET:
            changes["year"] = edit.year
        if edit.tmdb_movie_id is not UNSET:
            changes["tmdb_movie_id"] = edit.tmdb_movie_id
        if edit.media_type is not UNSET:
            changes["media_type"] = edit.media_type or ""
        if edit.resolution is not UNSET:
            changes["resolution"] = edit.resolution or ""
        if edit.media_format is not UNSET:
            changes["media_format"] = edit.media_format or ""
        if edit.duration_sec is not UNSET:
            changes["duration_sec"] = edit.duration_sec
        if edit.platform is not UNSET:
            changes["platform"] = edit.platform or ""
        if edit.standard is not UNSET:
            changes["standard"] = edit.standard or ""
        if edit.scene_tag is not UNSET:
            changes["scene_tag"] = edit.scene_tag or ""
        if edit.cast is not UNSET:
            changes["cast"] = tuple(edit.cast) if edit.cast else ()
        if edit.missing is not UNSET:
            changes["missing"] = bool(edit.missing)
        if bump_revision:
            changes["revision"] = self.revision + 1
        if updated_at:
            changes["updated_at"] = updated_at
        return replace(self, **changes)

    def retarget(
        self, new_path: str, *, missing: bool = False, bump_revision: bool = True, updated_at: str = ""
    ) -> Clip:
        """Return a new Clip moved to new_path while preserving clip_id and original_basename."""
        new_name = os.path.basename(new_path)
        return replace(
            self,
            current_path=new_path,
            filename=new_name,
            missing=missing,
            revision=self.revision + 1 if bump_revision else self.revision,
            updated_at=updated_at or self.updated_at,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "current_path": self.current_path,
            "original_path": self.original_path,
            "original_basename": self.original_basename,
            "filename": self.filename,
            "movie_title": self.movie_title,
            "year": self.year,
            "tmdb_movie_id": self.tmdb_movie_id,
            "media_type": self.media_type,
            "resolution": self.resolution,
            "media_format": self.media_format,
            "duration_sec": self.duration_sec,
            "platform": self.platform,
            "standard": self.standard,
            "scene_tag": self.scene_tag,
            "cast": list(self.cast),
            "size_bytes": self.size_bytes,
            "mtime": self.mtime,
            "missing": self.missing,
            "revision": self.revision,
            "updated_at": self.updated_at,
            "last_seen_at": self.last_seen_at,
        }


@dataclass(frozen=True, slots=True)
class ClipEdit:
    """Detached partial edit payload supporting explicit clearing ("" / None / ())."""

    movie_title: Any = UNSET
    year: Any = UNSET
    tmdb_movie_id: Any = UNSET
    media_type: Any = UNSET
    resolution: Any = UNSET
    media_format: Any = UNSET
    duration_sec: Any = UNSET
    platform: Any = UNSET
    standard: Any = UNSET
    scene_tag: Any = UNSET
    cast: Any = UNSET
    missing: Any = UNSET

    def is_empty(self) -> bool:
        return all(
            getattr(self, name) is UNSET
            for name in (
                "movie_title",
                "year",
                "tmdb_movie_id",
                "media_type",
                "resolution",
                "media_format",
                "duration_sec",
                "platform",
                "standard",
                "scene_tag",
                "cast",
                "missing",
            )
        )

    def to_patch_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name in (
            "movie_title",
            "year",
            "tmdb_movie_id",
            "media_type",
            "resolution",
            "media_format",
            "duration_sec",
            "platform",
            "standard",
            "scene_tag",
            "cast",
            "missing",
        ):
            val = getattr(self, name)
            if val is not UNSET:
                out[name] = list(val) if name == "cast" and val is not None else val
        return out

    @classmethod
    def from_patch_dict(cls, patch: dict[str, Any]) -> ClipEdit:
        kwargs: dict[str, Any] = {}
        for name in (
            "movie_title",
            "year",
            "tmdb_movie_id",
            "media_type",
            "resolution",
            "media_format",
            "duration_sec",
            "platform",
            "standard",
            "scene_tag",
            "cast",
            "missing",
        ):
            if name in patch:
                val = patch[name]
                kwargs[name] = tuple(val) if name == "cast" and val is not None else val
        return cls(**kwargs)


@dataclass(frozen=True, slots=True)
class PreviewEntry:
    """Pure derived preview computed from a Clip + active Workspace recipe."""

    clip_id: str
    proposed_name: str
    dst_path: str
    status: PlanItemStatus


@dataclass(frozen=True, slots=True)
class RenameOptions:
    template_pattern: str
    template_preset: str = "Standard (Default)"
    collision_strategy: CollisionStrategy = "ask"
    generate_nfo: bool = False
    include_media_format: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_pattern": self.template_pattern,
            "template_preset": self.template_preset,
            "collision_strategy": self.collision_strategy,
            "generate_nfo": self.generate_nfo,
            "include_media_format": self.include_media_format,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], default_pattern: str) -> RenameOptions:
        strategy = str(data.get("collision_strategy", "ask"))
        if strategy not in ("ask", "skip", "suffix", "overwrite"):
            strategy = "ask"
        return cls(
            template_pattern=str(data.get("template_pattern") or default_pattern),
            template_preset=str(data.get("template_preset") or "Standard (Default)"),
            collision_strategy=strategy,  # type: ignore[arg-type]
            generate_nfo=bool(data.get("generate_nfo", False)),
            include_media_format=bool(data.get("include_media_format", True)),
        )


@dataclass(frozen=True, slots=True)
class RenamePlanItem:
    clip_id: str
    src_path: str
    dst_path: str
    proposed_name: str
    status: PlanItemStatus
    reason: str = ""


@dataclass(frozen=True, slots=True)
class RenamePlan:
    workspace_id: int | None
    options: RenameOptions
    items: tuple[RenamePlanItem, ...]

    @property
    def pending_items(self) -> tuple[RenamePlanItem, ...]:
        return tuple(i for i in self.items if i.status not in ("unchanged", "missing", "path-too-long"))

    @property
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {
            "total": len(self.items),
            "will-rename": 0,
            "unchanged": 0,
            "exists": 0,
            "duplicate-name": 0,
            "missing": 0,
            "path-too-long": 0,
        }
        for item in self.items:
            out[item.status] = out.get(item.status, 0) + 1
        return out


@dataclass(frozen=True, slots=True)
class RenameBatchResult:
    journal_id: int | None
    renamed: int
    skipped: int
    errors: tuple[str, ...] = ()
    moves: tuple[tuple[str, str, str], ...] = ()  # (clip_id, src_path, dst_path)


@dataclass(frozen=True, slots=True)
class UndoResult:
    journal_id: int
    reverted: int
    skipped: int
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Actress:
    id: int | None
    canonical_name: str
    code: str
    tmdb_id: int | None = None
    imdb_id: str | None = None
    aliases: tuple[str, ...] = ()
    known_for: str = ""
    biography: str = ""
    birthday: str = ""
    place_of_birth: str = ""
    profile_path: str = ""
    local_photo: str = ""
    popularity: float = 0.0
    is_favorite: bool = False
    tags: tuple[str, ...] = ()
    revision: int = 1
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "canonical_name": self.canonical_name,
            "code": self.code,
            "tmdb_id": self.tmdb_id,
            "imdb_id": self.imdb_id,
            "aliases": list(self.aliases),
            "known_for": self.known_for,
            "biography": self.biography,
            "birthday": self.birthday,
            "place_of_birth": self.place_of_birth,
            "profile_path": self.profile_path,
            "local_photo": self.local_photo,
            "popularity": self.popularity,
            "is_favorite": self.is_favorite,
            "tags": list(self.tags),
            "revision": self.revision,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class Workspace:
    id: int
    name: str
    recipe: RenameOptions
    view_state: dict[str, Any] = field(default_factory=dict)
    is_active: bool = False
    updated_at: str = ""


@dataclass(frozen=True, slots=True)
class RenameItemRecord:
    id: int
    journal_id: int
    clip_id: str
    src_path: str
    dst_path: str
    nfo_path: str | None
    undo_state: Literal["applied", "undone"]
    status: str


@dataclass(frozen=True, slots=True)
class JournalEntry:
    id: int
    workspace_id: int | None
    group_id: str | None
    kind: JournalKind
    actor: str
    summary: str
    payload: dict[str, Any]
    state: JournalState
    created_at: str
    undone_at: str | None = None
    rename_items: tuple[RenameItemRecord, ...] = ()

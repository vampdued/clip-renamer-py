"""clip_enrichment.py - One-call, record-only metadata enrichment.

The deep module behind the GUI's movie fetch, the CLI, and MCP. It turns one
or more clip targets into *proposals* (read-only), then commits accepted
proposals through the Clip Record store with exact revision checks.

Design rules this module owns
-----------------------------
* **Record-only.** It never renames, moves, or deletes a media file. The
  filename is not even a writable field.
* **Batch-first.** ``propose([...])`` is the primitive; one clip is a
  one-item list. A bad item never aborts the batch.
* **Proposals are inert.** ``propose`` writes no Clip Record. ``apply`` is a
  separate, explicit call and refuses a stale/conflicting proposal.
* **Conservative auto-fill.** TMDB supplies title, year, cast, TMDB id,
  media type, and (from it) content type. Probing supplies resolution,
  media format, and duration. ``source``/``scene`` are only written from an
  explicit override. Any non-empty existing value is treated as manual and
  preserved unless the caller explicitly overrides it.
* **Auto-select only exact/unique.** An ambiguous or missing TMDB match
  returns candidates and writes nothing.
* **Provenance is transient.** Every field carries ``source`` in the
  proposal; no durable provenance column is added.

The module has no Qt dependency. Network and probing are injected, so tests
can exercise every rule without a token or ffprobe.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from database.clip_repo import (
    CONTENT_TYPES,
    CastMember,
    ClipRecordModel,
    ClipRepository,
    StaleRevisionError,
    derive_content_type,
)
from media_utils import MediaInspector
from source_tags import normalize_source

logger = logging.getLogger(__name__)

_PLACEHOLDERS = {"", "unknown", "n/a", "na", "unk", ".", "none", "null"}
_MEDIA_FORMATS = {"SDR", "HDR", "HDR10", "HDR10+", "DoVi", "HLG"}
_YEAR_RE = re.compile(r"^(19[5-9]\d|20\d{2}|2100)$")
# F-036: the 1950 floor is a pragmatic bound (pre-1950 years are vanishingly
# rare in this library and usually OCR/parse errors); 2100 caps typos.
_RESOLUTION_RE = re.compile(r"^\d{3,4}p$", re.IGNORECASE)
_DURATION_RE = re.compile(r"^(?:\d{1,2}:\d{2}|\d{1,2}:\d{2}:\d{2})$")


class EnrichmentValidationError(ValueError):
    """A caller-supplied field cannot be represented in a Clip Record."""


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _PLACEHOLDERS
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


def _same(field_name: str, left: Any, right: Any) -> bool:
    if field_name == "cast":
        return _cast_key(left) == _cast_key(right)
    if field_name == "tmdb_movie_id":
        return (left or None) == (right or None)
    return _text(left) == _text(right)


def _cast_key(value: Any) -> Tuple[Tuple[str, str, Optional[int]], ...]:
    entries: List[Tuple[str, str, Optional[int]]] = []
    if not isinstance(value, (list, tuple)):
        return ()
    for raw in value:
        if isinstance(raw, Mapping):
            entries.append(
                (
                    _text(raw.get("code")),
                    _text(raw.get("name")),
                    raw.get("tmdb_person_id") if isinstance(raw.get("tmdb_person_id"), int) else None,
                )
            )
        elif not _is_blank(raw):
            entries.append(("", _text(raw), None))
    return tuple(entries)


def normalize_title(value: Any) -> str:
    """Normalize a title (F-035: validates nothing — text cleanup only)."""
    return _text(value)


def validate_year(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    if not _YEAR_RE.fullmatch(text):
        raise EnrichmentValidationError(f"year must be a four-digit year, got {value!r}")
    return text


def validate_resolution(value: Any) -> str:
    text = _text(value)
    if _is_blank(text):
        return ""
    if not _RESOLUTION_RE.fullmatch(text):
        raise EnrichmentValidationError(f"resolution must look like 1080p or 2160p, got {value!r}")
    return text.lower()


def validate_media_format(value: Any) -> str:
    text = _text(value)
    if _is_blank(text):
        return ""
    canonical = text.upper().replace("DOLBY VISION", "DOVI")
    if canonical == "DOVI":
        canonical = "DoVi"
    if canonical not in _MEDIA_FORMATS:
        raise EnrichmentValidationError(f"media_format must be one of {sorted(_MEDIA_FORMATS)}, got {value!r}")
    return canonical


def validate_duration(value: Any) -> str:
    text = _text(value)
    if _is_blank(text):
        return ""
    if not _DURATION_RE.fullmatch(text):
        raise EnrichmentValidationError(f"duration must look like 04:53 or 1:04:53, got {value!r}")
    return text


def validate_content_type(value: Any) -> str:
    text = _text(value).lower()
    if not text:
        return ""
    if text not in CONTENT_TYPES:
        raise EnrichmentValidationError(f"content_type must be one of {list(CONTENT_TYPES)}, got {value!r}")
    return text


def validate_media_type(value: Any) -> str:
    text = _text(value).lower()
    if not text:
        return ""
    if text not in ("movie", "tv"):
        raise EnrichmentValidationError(f"media_type must be 'movie' or 'tv', got {value!r}")
    return text


def validate_tmdb_id(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise EnrichmentValidationError(f"tmdb_movie_id must be a positive integer, got {value!r}")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise EnrichmentValidationError(f"tmdb_movie_id must be a positive integer, got {value!r}") from None
    if number <= 0:
        raise EnrichmentValidationError(f"tmdb_movie_id must be a positive integer, got {value!r}")
    return number


def validate_source(value: Any) -> str:
    return normalize_source(_text(value))


def normalize_scene(value: Any) -> str:
    """Normalize a scene tag (F-035: validates nothing — text cleanup only)."""
    return _text(value)


@dataclass(frozen=True)
class EnrichmentField:
    """One canonical enrichment field (F-033).

    ``name`` is the agent-facing vocabulary (``"title"``); ``record_attr`` the
    ClipRecordModel attribute (``"movie_title"``); ``video_attr`` /
    ``media_info_key`` locate the value on a working-set VideoFile
    (``"movie_name"`` / ``"resolution"``); ``column`` is the clip_records DB
    column; ``validator`` validates a proposed value (None for ``cast``,
    whose payload is normalized by the ``_cast_payload`` method);
    ``override_aliases`` are accepted spellings in ``overrides``;
    ``current_fn`` overrides the plain ``getattr`` for ``_current_value``.
    """

    name: str
    record_attr: str
    video_attr: Optional[str]
    media_info_key: Optional[str]
    column: str
    validator: Optional[Callable[[Any], Any]]
    override_aliases: Tuple[str, ...] = ()
    current_fn: Optional[Callable[[ClipRecordModel], Any]] = None


def _cast_current(record: ClipRecordModel) -> Any:
    return [member.to_dict() for member in record.cast]


def _content_type_current(record: ClipRecordModel) -> Any:
    return derive_content_type(record.media_type, record.tmdb_movie_id, record.content_type)


#: The single source of truth for the enrichment vocabulary. EDIT_FIELDS,
#: _VALIDATORS, the override aliases, _current_value, _edit_fields,
#: _columns_for, and the reconciler's changed_fields/hydrate are all derived
#: from this table — add a field here and nowhere else.
ENRICHMENT_FIELDS: Tuple[EnrichmentField, ...] = (
    EnrichmentField("title", "movie_title", "movie_name", None, "movie_title", normalize_title, ("movie_title",)),
    EnrichmentField("year", "year", "year", None, "year", validate_year),
    EnrichmentField("cast", "cast", "heroines", None, "cast_json", None, ("cast_names",), _cast_current),
    EnrichmentField(
        "tmdb_movie_id", "tmdb_movie_id", "tmdb_movie_id", None, "tmdb_movie_id", validate_tmdb_id, ("tmdb_id",)
    ),
    EnrichmentField("media_type", "media_type", "media_type", None, "media_type", validate_media_type),
    EnrichmentField(
        "content_type",
        "content_type",
        "content_type",
        None,
        "content_type",
        validate_content_type,
        (),
        _content_type_current,
    ),
    EnrichmentField("resolution", "resolution", None, "resolution", "resolution", validate_resolution),
    EnrichmentField("media_format", "media_format", None, "media_format", "media_format", validate_media_format),
    EnrichmentField("duration", "duration", None, "duration", "duration", validate_duration),
    EnrichmentField("source", "source", "source", None, "source", validate_source),
    EnrichmentField("scene", "scene_tag", "scene_tag", None, "scene_tag", normalize_scene, ("scene_tag",)),
)

_FIELD_BY_NAME: Dict[str, EnrichmentField] = {spec.name: spec for spec in ENRICHMENT_FIELDS}

#: Fields an enrichment proposal may carry. The names are the agent-facing
#: ``clip.edit`` vocabulary plus ``cast`` (JSON) and ``content_type``.
EDIT_FIELDS: Tuple[str, ...] = tuple(spec.name for spec in ENRICHMENT_FIELDS)

_VALIDATORS: Dict[str, Callable[[Any], Any]] = {
    spec.name: spec.validator for spec in ENRICHMENT_FIELDS if spec.validator is not None
}

#: Accepted override spellings -> canonical field name.
_OVERRIDE_ALIASES: Dict[str, str] = {alias: spec.name for spec in ENRICHMENT_FIELDS for alias in spec.override_aliases}


def _normalize_title(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", _text(value).casefold())


def _default_probe(path: str) -> Dict[str, Any]:
    return MediaInspector().get_media_info(path)


@dataclass(frozen=True)
class MovieCandidate:
    tmdb_id: Optional[int]
    title: str
    year: str
    media_type: str = "movie"
    poster_path: str = ""
    url: str = ""
    cast: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tmdb_id": self.tmdb_id,
            "id": self.tmdb_id,
            "title": self.title,
            "year": self.year,
            "media_type": self.media_type,
            "poster_path": self.poster_path,
            "url": self.url,
            "cast": list(self.cast),
        }


@dataclass(frozen=True)
class FieldChange:
    """One proposed field, with transient provenance and acceptance state."""

    field: str
    current: Any
    proposed: Any
    source: str
    accepted: bool = False
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "field": self.field,
            "current": self.current,
            "proposed": self.proposed,
            "source": self.source,
            "accepted": self.accepted,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ProposalWarning:
    code: str
    message: str
    field: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "field": self.field}


@dataclass(frozen=True)
class EnrichmentRequest:
    """One target and its caller-supplied choices."""

    src: Optional[str] = None
    record_id: Optional[int] = None
    clip_id: Optional[str] = None
    tmdb_id: Optional[int] = None
    media_type: str = ""
    query: str = ""
    year: str = ""
    overrides: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EnrichmentRequest":
        if not isinstance(data, Mapping):
            raise EnrichmentValidationError("each enrichment target must be an object")
        overrides = data.get("overrides") or {}
        if not isinstance(overrides, Mapping):
            raise EnrichmentValidationError("overrides must be an object")
        record_id = data.get("record_id")
        if record_id is not None and not isinstance(record_id, bool):
            try:
                record_id = int(record_id)
            except (TypeError, ValueError):
                raise EnrichmentValidationError("record_id must be an integer") from None
        elif isinstance(record_id, bool):
            raise EnrichmentValidationError("record_id must be an integer")
        return cls(
            src=_text(data.get("src") or data.get("path")) or None,
            record_id=record_id,
            clip_id=_text(data.get("clip_id")) or None,
            tmdb_id=validate_tmdb_id(data.get("tmdb_id") or data.get("tmdb_movie_id")),
            media_type=_text(data.get("media_type")),
            query=_text(data.get("query") or data.get("title")),
            year=_text(data.get("year")),
            overrides=dict(overrides),
        )

    def identity_count(self) -> int:
        return sum(1 for value in (self.src, self.record_id, self.clip_id) if value is not None and value != "")

    def target_label(self) -> str:
        if self.record_id is not None:
            return f"record {self.record_id}"
        if self.clip_id:
            return f"clip {self.clip_id}"
        return self.src or "unaddressed clip"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "src": self.src,
            "record_id": self.record_id,
            "clip_id": self.clip_id,
            "tmdb_id": self.tmdb_id,
            "media_type": self.media_type,
            "query": self.query,
            "year": self.year,
            "overrides": dict(self.overrides),
        }


@dataclass
class EnrichmentProposal:
    request: EnrichmentRequest
    status: str
    path: str = ""
    record_id: Optional[int] = None
    clip_id: Optional[str] = None
    record_revision: int = 0
    fields: List[FieldChange] = field(default_factory=list)
    candidates: List[MovieCandidate] = field(default_factory=list)
    warnings: List[ProposalWarning] = field(default_factory=list)
    selected_movie: Optional[MovieCandidate] = None

    @property
    def accepted_fields(self) -> List[FieldChange]:
        return [change for change in self.fields if change.accepted]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request": self.request.to_dict(),
            "status": self.status,
            "path": self.path,
            "record_id": self.record_id,
            "clip_id": self.clip_id,
            "record_revision": self.record_revision,
            "fields": [change.to_dict() for change in self.fields],
            "accepted_fields": [change.field for change in self.accepted_fields],
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "warnings": [warning.to_dict() for warning in self.warnings],
            "selected_movie": self.selected_movie.to_dict() if self.selected_movie else None,
        }


@dataclass
class EnrichmentApplyResult:
    status: str
    path: str = ""
    record_id: Optional[int] = None
    clip_id: Optional[str] = None
    changed_fields: List[str] = field(default_factory=list)
    revision_before: Optional[int] = None
    revision_after: Optional[int] = None
    message: str = ""
    record: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "path": self.path,
            "record_id": self.record_id,
            "clip_id": self.clip_id,
            "changed_fields": list(self.changed_fields),
            "revision_before": self.revision_before,
            "revision_after": self.revision_after,
            "message": self.message,
            "record": self.record,
        }


#: A commit callback lets the control-plane adapter route an accepted
#: proposal through ``clip.edit`` (undo capture, activity, revision checks)
#: instead of writing columns itself. The default is the repository choke.
CommitFn = Callable[[ClipRecordModel, Dict[str, Any], int], Optional[ClipRecordModel]]


class ClipEnrichment:
    """Propose and apply record-only enrichment for one or many clips."""

    def __init__(
        self,
        clip_repo: ClipRepository,
        *,
        tmdb_client: Any = None,
        probe: Optional[Callable[[str], Any]] = None,
        actress_resolver: Any = None,
    ) -> None:
        self.clip_repo = clip_repo
        self.tmdb = tmdb_client
        self.probe = probe or _default_probe
        self.actress_resolver = actress_resolver

    # --------------------------------------------------------------- propose ---
    def propose(self, requests: Sequence[Any]) -> List[EnrichmentProposal]:
        """Build read-only proposals. A bad item never aborts the batch."""
        proposals: List[EnrichmentProposal] = []
        for raw in requests:
            try:
                request = raw if isinstance(raw, EnrichmentRequest) else EnrichmentRequest.from_dict(raw)
            except Exception as exc:
                proposals.append(self._invalid_proposal(raw, str(exc)))
                continue
            try:
                proposals.append(self._propose_one(request))
            except Exception as exc:
                logger.exception("Enrichment proposal failed for %s: %s", request.target_label(), exc)
                proposals.append(self._invalid_proposal(request, f"enrichment failed: {exc}", request=request))
        return proposals

    def _invalid_proposal(
        self,
        raw: Any,
        message: str,
        *,
        request: Optional[EnrichmentRequest] = None,
    ) -> EnrichmentProposal:
        req = request
        if req is None:
            try:
                req = EnrichmentRequest.from_dict(raw) if isinstance(raw, Mapping) else EnrichmentRequest()
            except Exception:
                req = EnrichmentRequest()
        path = req.src or ""
        return EnrichmentProposal(
            request=req,
            status="invalid",
            path=path,
            warnings=[ProposalWarning("invalid_request", message)],
        )

    def _resolve_record(self, request: EnrichmentRequest) -> Optional[ClipRecordModel]:
        if request.identity_count() != 1:
            raise EnrichmentValidationError("address each target with exactly one of 'src', 'record_id', or 'clip_id'")
        if request.record_id is not None:
            return self.clip_repo.get_by_record_id(request.record_id)
        if request.clip_id:
            return self.clip_repo.get_by_clip_id(request.clip_id)
        return self.clip_repo.get_by_path(str(request.src))

    def _propose_one(self, request: EnrichmentRequest) -> EnrichmentProposal:
        record = self._resolve_record(request)
        if record is None:
            return EnrichmentProposal(
                request=request,
                status="missing",
                path=request.src or "",
                warnings=[ProposalWarning("record_missing", f"No Clip Record for {request.target_label()}.")],
            )

        fields: List[FieldChange] = []
        warnings: List[ProposalWarning] = []
        candidates: List[MovieCandidate] = []
        selected: Optional[MovieCandidate] = None
        status = "ready"

        query = request.query or record.movie_title
        year = request.year or record.year
        requested_media_type = validate_media_type(request.media_type) if request.media_type else ""
        attempted_tmdb = bool(request.tmdb_id or query)

        if attempted_tmdb:
            if self.tmdb is None:
                status = "invalid"
                warnings.append(ProposalWarning("tmdb_unavailable", "A TMDB client is not configured."))
            else:
                try:
                    selected, candidates = self._tmdb_match(
                        request,
                        record,
                        query=query,
                        year=year,
                        media_type=requested_media_type,
                    )
                except EnrichmentValidationError as exc:
                    status = "invalid"
                    warnings.append(ProposalWarning("invalid_tmdb_target", str(exc)))
                except Exception as exc:
                    status = "no_match"
                    warnings.append(ProposalWarning("tmdb_error", f"TMDB lookup failed: {exc}"))
                if selected is None and status == "ready":
                    status = "ambiguous" if candidates else "no_match"
                    if candidates:
                        warnings.append(
                            ProposalWarning(
                                "ambiguous_match",
                                "More than one TMDB match; choose one explicitly before applying.",
                            )
                        )
                    else:
                        warnings.append(ProposalWarning("no_match", "No exact TMDB match; nothing will be written."))

        if selected is not None:
            self._add_movie_fields(fields, record, selected, warnings)

        self._add_probe_fields(fields, record, warnings)
        self._add_override_fields(fields, record, request.overrides, warnings)
        if any(warning.code == "invalid_override" for warning in warnings):
            status = "invalid"

        if record.path and not _path_exists(record.path):
            warnings.append(ProposalWarning("file_missing", "The media file is missing; probe fields are unchanged."))

        return EnrichmentProposal(
            request=request,
            status=status,
            path=record.path,
            record_id=record.record_id,
            clip_id=record.clip_id,
            record_revision=record.revision,
            fields=fields,
            candidates=candidates,
            warnings=warnings,
            selected_movie=selected,
        )

    def _tmdb_match(
        self,
        request: EnrichmentRequest,
        record: ClipRecordModel,
        *,
        query: str,
        year: str,
        media_type: str,
    ) -> Tuple[Optional[MovieCandidate], List[MovieCandidate]]:
        if request.tmdb_id:
            cached = self._find_movie_by_id(request.tmdb_id)
            if cached is not None:
                candidate = self._candidate_from_mapping(cached)
                return candidate, [candidate]
            # No details endpoint: the caller/record must supply enough identity.
            candidate = MovieCandidate(
                tmdb_id=request.tmdb_id,
                title=request.query or record.movie_title,
                year=request.year or record.year,
                media_type=media_type or record.media_type or "movie",
            )
            if not candidate.title:
                raise EnrichmentValidationError(
                    "an explicit tmdb_id needs a cached movie, a query/title, or an existing record title"
                )
            return candidate, [candidate]

        cached = self._find_movie_by_title(query, year)
        if cached is not None:
            candidate = self._candidate_from_mapping(cached)
            return candidate, [candidate]

        if not hasattr(self.tmdb, "has_token") or not self.tmdb.has_token():
            raise EnrichmentValidationError("No TMDB token or Worker URL is configured and the movie is not cached.")
        results = self.tmdb.search_media(query, media_type=media_type or "all")
        candidates = [self._candidate_from_mapping(item) for item in (results or [])]
        candidates = [candidate for candidate in candidates if candidate.tmdb_id is not None]
        selected = self._select_exact(candidates, query, year)
        return selected, [] if selected is not None else candidates

    def _select_exact(
        self,
        candidates: Sequence[MovieCandidate],
        query: str,
        year: str,
    ) -> Optional[MovieCandidate]:
        wanted = _normalize_title(query)
        exact = [candidate for candidate in candidates if _normalize_title(candidate.title) == wanted]
        if year:
            exact_year = [candidate for candidate in exact if _text(candidate.year) == _text(year)]
            if exact_year:
                exact = exact_year
        if len(exact) == 1:
            return exact[0]
        if len(candidates) == 1 and (not year or _text(candidates[0].year) == _text(year)):
            return candidates[0]
        return None

    def _find_movie_by_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        finder = getattr(self.tmdb, "find_movie_by_id", None)
        if finder is None:
            return None
        try:
            return finder(tmdb_id)
        except Exception:
            return None

    def _find_movie_by_title(self, title: str, year: str) -> Optional[Dict[str, Any]]:
        finder = getattr(self.tmdb, "find_movie_by_title", None)
        if finder is None or not title:
            return None
        try:
            return finder(title, year or None)
        except Exception:
            return None

    def _candidate_from_mapping(self, data: Mapping[str, Any]) -> MovieCandidate:
        tmdb_id = data.get("id") or data.get("tmdb_id")
        try:
            tmdb_id = int(tmdb_id) if tmdb_id is not None else None
        except (TypeError, ValueError):
            tmdb_id = None
        year = _text(data.get("year"))
        if not year:
            date = _text(data.get("release_date") or data.get("first_air_date"))
            year = date[:4] if len(date) >= 4 else ""
        cast = data.get("cast") or ()
        names: List[str] = []
        if isinstance(cast, (list, tuple)):
            for entry in cast:
                if isinstance(entry, Mapping):
                    name = _text(entry.get("name") or entry.get("original_name"))
                else:
                    name = _text(entry)
                if name and name not in names:
                    names.append(name)
        return MovieCandidate(
            tmdb_id=tmdb_id,
            title=_text(data.get("title") or data.get("name")),
            year=year,
            media_type=_text(data.get("media_type")) or "movie",
            poster_path=_text(data.get("poster_path")),
            url=_text(data.get("url")),
            cast=tuple(names),
        )

    def _add_movie_fields(
        self,
        fields: List[FieldChange],
        record: ClipRecordModel,
        movie: MovieCandidate,
        warnings: List[ProposalWarning],
    ) -> None:
        title = normalize_title(movie.title)
        year = validate_year(movie.year) if movie.year else ""
        media_type = validate_media_type(movie.media_type) if movie.media_type else ""
        content_type = "tv" if media_type == "tv" else ("movie" if movie.tmdb_id else "")
        cast_names = list(movie.cast)
        if not cast_names:
            cast_names, credits_warning = self._credits_for(movie)
            if credits_warning:
                warnings.append(credits_warning)
            if cast_names:
                self._cache_movie(movie, cast_names)
        if title:
            self._add_field(fields, record, "title", title, "tmdb")
        if year:
            self._add_field(fields, record, "year", year, "tmdb")
        if movie.tmdb_id is not None:
            self._add_field(fields, record, "tmdb_movie_id", movie.tmdb_id, "tmdb")
        if media_type:
            self._add_field(fields, record, "media_type", media_type, "tmdb")
        if content_type:
            self._add_field(fields, record, "content_type", content_type, "tmdb")
        if cast_names:
            self._add_field(fields, record, "cast", self._cast_payload(cast_names), "tmdb")

    def _credits_for(self, movie: MovieCandidate) -> Tuple[List[str], Optional[ProposalWarning]]:
        if movie.tmdb_id is None:
            return [], None
        fetcher = getattr(self.tmdb, "get_media_credits", None)
        if fetcher is None:
            return [], None
        try:
            rows = fetcher(movie.tmdb_id, media_type=movie.media_type or "movie", female_only=False, limit=8)
        except Exception as exc:
            return [], ProposalWarning("credits_error", f"Could not load cast: {exc}")
        names: List[str] = []
        for row in rows or []:
            name = _text(row.get("name") or row.get("original_name")) if isinstance(row, Mapping) else _text(row)
            if name and name not in names:
                names.append(name)
        return names, None

    def _cache_movie(self, movie: MovieCandidate, cast_names: Sequence[str]) -> None:
        saver = getattr(self.tmdb, "save_movie", None)
        if saver is None or movie.tmdb_id is None:
            return
        try:
            saver(
                {
                    "id": movie.tmdb_id,
                    "title": movie.title,
                    "year": movie.year,
                    "media_type": movie.media_type or "movie",
                    "poster_path": movie.poster_path,
                    "url": movie.url,
                    "cast": list(cast_names),
                }
            )
        except Exception as exc:
            logger.warning("Could not cache enriched movie %s: %s", movie.tmdb_id, exc)

    def _cast_payload(self, entries: Iterable[Any]) -> List[Dict[str, Any]]:
        payload: List[Dict[str, Any]] = []
        for raw in entries:
            if isinstance(raw, Mapping):
                payload.append(
                    {
                        "code": _text(raw.get("code")),
                        "name": _text(raw.get("name")),
                        "tmdb_person_id": raw.get("tmdb_person_id")
                        if isinstance(raw.get("tmdb_person_id"), int)
                        else None,
                    }
                )
                continue
            name = _text(raw)
            if not name:
                continue
            member = CastMember(name=name)
            resolver = self.actress_resolver
            if resolver is not None:
                try:
                    hit = resolver.resolve(name)
                    if getattr(hit, "code", None):
                        member = CastMember(
                            code=hit.code,
                            name=getattr(hit, "canonical_name", "") or name,
                            tmdb_person_id=getattr(hit, "tmdb_person_id", None),
                        )
                except Exception:
                    pass
            payload.append(member.to_dict())
        return payload

    def _add_probe_fields(
        self,
        fields: List[FieldChange],
        record: ClipRecordModel,
        warnings: List[ProposalWarning],
    ) -> None:
        if not record.path or not _path_exists(record.path):
            return
        try:
            raw = self.probe(record.path)
        except Exception as exc:
            warnings.append(ProposalWarning("probe_error", f"Probe failed: {exc}"))
            return
        if hasattr(raw, "media_info"):
            raw = raw.media_info
        if not isinstance(raw, Mapping):
            warnings.append(ProposalWarning("probe_error", "Probe returned no media info."))
            return
        for field_name, validator in (
            ("resolution", validate_resolution),
            ("media_format", validate_media_format),
            ("duration", validate_duration),
        ):
            value = raw.get(field_name)
            if _is_blank(value):
                continue
            try:
                clean = validator(value)
            except EnrichmentValidationError as exc:
                warnings.append(ProposalWarning("invalid_probe", str(exc), field=field_name))
                continue
            if clean:
                self._add_field(fields, record, field_name, clean, "probe")

    def _add_override_fields(
        self,
        fields: List[FieldChange],
        record: ClipRecordModel,
        overrides: Mapping[str, Any],
        warnings: List[ProposalWarning],
    ) -> None:
        for raw_name, raw_value in (overrides or {}).items():
            name = _OVERRIDE_ALIASES.get(_text(raw_name), _text(raw_name))
            if name not in EDIT_FIELDS:
                warnings.append(
                    ProposalWarning("unknown_override", f"Unknown override field {raw_name!r}.", _text(raw_name))
                )
                continue
            try:
                if name == "cast":
                    if not isinstance(raw_value, (list, tuple)):
                        raise EnrichmentValidationError("cast override must be a list")
                    value = self._cast_payload(raw_value)
                else:
                    value = _VALIDATORS[name](raw_value)
            except EnrichmentValidationError as exc:
                warnings.append(ProposalWarning("invalid_override", str(exc), field=name))
                continue
            self._add_field(fields, record, name, value, "override")

    def _add_field(
        self,
        fields: List[FieldChange],
        record: ClipRecordModel,
        name: str,
        proposed: Any,
        source: str,
    ) -> None:
        current = self._current_value(record, name)
        if _same(name, current, proposed):
            accepted = False
            reason = "already current"
        elif source == "override":
            accepted = True
            reason = "explicit override"
        elif name == "content_type" and source == "tmdb" and _text(current).lower() in ("", "other"):
            accepted = True
            reason = "derived from the selected TMDB match"
        elif _is_blank(current):
            accepted = True
            reason = f"fills the empty value from {source}"
        else:
            accepted = False
            reason = "existing non-empty value preserved (override it explicitly to replace)"
        change = FieldChange(
            field=name,
            current=current,
            proposed=proposed,
            source=source,
            accepted=accepted,
            reason=reason,
        )
        # A later source (override after probe/TMDB) replaces the earlier one.
        for index, existing in enumerate(fields):
            if existing.field == name:
                fields[index] = change
                return
        fields.append(change)

    @staticmethod
    def _current_value(record: ClipRecordModel, name: str) -> Any:
        spec = _FIELD_BY_NAME.get(name)
        if spec is None:
            return ""
        if spec.current_fn is not None:
            return spec.current_fn(record)
        return getattr(record, spec.record_attr)

    # ----------------------------------------------------------------- apply ---
    def apply(
        self,
        proposals: Sequence[EnrichmentProposal],
        *,
        commit: Optional[CommitFn] = None,
    ) -> List[EnrichmentApplyResult]:
        """Apply accepted proposals, per-clip atomically and batch best-effort."""
        return [self._apply_one(proposal, commit=commit) for proposal in proposals]

    def _apply_one(
        self,
        proposal: EnrichmentProposal,
        *,
        commit: Optional[CommitFn],
    ) -> EnrichmentApplyResult:
        base = {
            "path": proposal.path,
            "record_id": proposal.record_id,
            "clip_id": proposal.clip_id,
        }
        if proposal.status != "ready":
            return EnrichmentApplyResult(
                status=proposal.status,
                message=f"Proposal is {proposal.status}; nothing was written.",
                **base,
            )
        accepted = [
            change for change in proposal.accepted_fields if not _same(change.field, change.current, change.proposed)
        ]
        if not accepted:
            return EnrichmentApplyResult(
                status="no_changes",
                message="No accepted field differs from the current record.",
                **base,
            )

        current = self._reload(proposal)
        if current is None:
            return EnrichmentApplyResult(
                status="missing",
                message="The Clip Record no longer exists; nothing was written.",
                **base,
            )
        expected = int(proposal.record_revision or 0)
        if expected <= 0:
            return EnrichmentApplyResult(
                status="unknown_revision",
                message="The proposal has no revision token; re-propose before applying.",
                revision_before=current.revision,
                **base,
            )
        if current.revision != expected:
            status = "stale" if current.revision > expected else "conflict"
            return EnrichmentApplyResult(
                status=status,
                message=(f"Record revision changed from {expected} to {current.revision}; re-propose before applying."),
                revision_before=current.revision,
                **base,
            )

        try:
            edit_fields = self._edit_fields(accepted)
        except EnrichmentValidationError as exc:
            return EnrichmentApplyResult(
                status="invalid",
                message=str(exc),
                revision_before=current.revision,
                **base,
            )

        try:
            if commit is not None:
                updated = commit(current, edit_fields, expected)
                if updated is None:
                    updated = self._reload(proposal)
            else:
                columns = self._columns_for(edit_fields)
                updated = self.clip_repo.update_checked(current.path, expected, columns)
        except StaleRevisionError as exc:
            latest = exc.current
            return EnrichmentApplyResult(
                status="stale",
                message="The record changed while applying; nothing was written.",
                revision_before=latest.revision if latest is not None else current.revision,
                **base,
            )
        except Exception as exc:
            return EnrichmentApplyResult(
                status="error",
                message=f"Apply failed: {exc}",
                revision_before=current.revision,
                **base,
            )

        if updated is None:
            return EnrichmentApplyResult(
                status="error",
                message="The commit reported success but the record could not be re-read.",
                revision_before=current.revision,
                **base,
            )
        return EnrichmentApplyResult(
            status="applied",
            path=updated.path,
            record_id=updated.record_id,
            clip_id=updated.clip_id,
            changed_fields=[change.field for change in accepted],
            revision_before=current.revision,
            revision_after=updated.revision,
            message=f"Applied {len(accepted)} field(s).",
            record=updated.to_dict(),
        )

    def _reload(self, proposal: EnrichmentProposal) -> Optional[ClipRecordModel]:
        if proposal.record_id is not None:
            return self.clip_repo.get_by_record_id(proposal.record_id)
        if proposal.clip_id:
            return self.clip_repo.get_by_clip_id(proposal.clip_id)
        return self.clip_repo.get_by_path(proposal.path) if proposal.path else None

    def _edit_fields(self, accepted: Sequence[FieldChange]) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for change in accepted:
            if change.field == "cast":
                # Normalized once at proposal build (F-034); pass through unchanged.
                result["cast"] = change.proposed or []
            else:
                result[change.field] = change.proposed
        return result

    def _columns_for(self, edit_fields: Mapping[str, Any]) -> Dict[str, Any]:
        columns: Dict[str, Any] = {}
        for name, value in edit_fields.items():
            if name == "cast":
                # The payload was normalized at proposal build (F-034); _cast_payload
                # is idempotent on payloads, so serialize directly.
                columns["cast_json"] = json.dumps(value or [], ensure_ascii=False)
                continue
            spec = _FIELD_BY_NAME.get(name)
            if spec is None or spec.validator is None:
                raise EnrichmentValidationError(f"unsupported enrichment field {name!r}")
            columns[spec.column] = spec.validator(value)
        return columns


def _path_exists(path: str) -> bool:
    return bool(path) and os.path.exists(path)

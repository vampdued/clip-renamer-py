"""Thread-safe TmdbClient and ClipEnrichment behind an injected TmdbTransport port (0 Qt)."""

from __future__ import annotations

import difflib
import hashlib
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast

from clip_renamer.core.catalog import ActressCatalog
from clip_renamer.domain.clip import UNSET, Clip, ClipEdit
from clip_renamer.storage.repositories import TmdbCacheRepository


class TmdbTransport(Protocol):
    """External seam for TMDB network calls (2 adapters: HttpTmdbTransport in prod, FakeTmdbTransport in tests)."""

    def has_credentials(self) -> bool: ...

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...

    def download_image(self, image_path: str, size: str = "w185") -> bytes | None: ...


@dataclass(frozen=True, slots=True)
class MovieCandidate:
    tmdb_id: int
    media_type: str
    title: str
    year: int | None
    poster_path: str = ""
    female_cast: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class PersonCandidate:
    tmdb_id: int
    name: str
    profile_path: str = ""
    popularity: float = 0.0
    known_for: str = ""
    match_kind: str = "exact"  # 'exact' | 'close'
    score: float = 1.0


def _similarity_score(query: str, candidate: str) -> float:
    q = query.strip().lower()
    c = candidate.strip().lower()
    if not q or not c:
        return 0.0
    if c == q or c.startswith(q):
        return 1.0
    full = difflib.SequenceMatcher(None, q, c).ratio()
    q_tokens = q.split()
    c_tokens = c.split()
    if not q_tokens or not c_tokens:
        return full
    tok_scores = [max(difflib.SequenceMatcher(None, qt, ct).ratio() for ct in c_tokens) for qt in q_tokens]
    return round(0.45 * full + 0.55 * (sum(tok_scores) / len(tok_scores)), 4)


class TmdbClient:
    """Thread-safe TMDB client with typo-tolerant person search, SQLite cache, and deterministic photo cache."""

    def __init__(
        self,
        transport: TmdbTransport,
        cache: TmdbCacheRepository,
        *,
        catalog: ActressCatalog | None = None,
        photos_dir: Path | None = None,
    ) -> None:
        self._transport = transport
        self._cache = cache
        self._catalog = catalog
        self._photos_dir = photos_dir
        self._lock = threading.RLock()

    def has_credentials(self) -> bool:
        return self._transport.has_credentials()

    def photo_cache_path(self, profile_path: str, tmdb_id: int | None = None) -> Path | None:
        if not self._photos_dir or not profile_path:
            return None
        if tmdb_id:
            name = f"tmdb_{tmdb_id}.jpg"
        else:
            digest = hashlib.sha256(profile_path.encode("utf-8")).hexdigest()[:16]
            name = f"tmdb_{digest}.jpg"
        return self._photos_dir / name

    def download_photo(self, profile_path: str, tmdb_id: int | None = None) -> str:
        target = self.photo_cache_path(profile_path, tmdb_id)
        if target is None:
            return ""
        if target.is_file():
            return str(target)
        data = self._transport.download_image(profile_path)
        if not data:
            return ""
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return str(target)

    def search_movies(self, query: str, *, year: int | None = None) -> list[MovieCandidate]:
        q = query.strip()
        if not q:
            return []
        cached = self._cache.find_movie_by_title(q, year=year)
        if cached and not self._transport.has_credentials():
            return [self._candidate_from_payload(cached)]

        params: dict[str, Any] = {"query": q, "include_adult": "false", "page": 1}
        if year is not None:
            params["year"] = year
        data = self._transport.get_json("/search/multi", params=params)
        raw_results: Any = data.get("results")
        results = cast(list[Any], raw_results) if isinstance(raw_results, list) else []
        out: list[MovieCandidate] = []
        for raw_item in results:
            if not isinstance(raw_item, dict):
                continue
            item = cast(dict[str, Any], raw_item)
            mtype = str(item.get("media_type") or "movie")
            if mtype not in ("movie", "tv"):
                continue
            title = str(item.get("title") or item.get("name") or "").strip()
            if not title:
                continue
            date_str = str(item.get("release_date") or item.get("first_air_date") or "")
            parsed_year = int(date_str[:4]) if len(date_str) >= 4 and date_str[:4].isdigit() else None
            out.append(
                MovieCandidate(
                    tmdb_id=int(item["id"]),
                    media_type=mtype,
                    title=title,
                    year=parsed_year,
                    poster_path=str(item.get("poster_path") or ""),
                )
            )
        return out

    def get_movie_with_cast(
        self, tmdb_id: int, media_type: str = "movie", *, force_refresh: bool = False
    ) -> MovieCandidate:
        if not force_refresh:
            cached = self._cache.get_movie(tmdb_id, media_type)
            if cached and cached.get("female_cast") is not None:
                return self._candidate_from_payload(cached)

        endpoint = f"/{media_type}/{tmdb_id}"
        details = self._transport.get_json(endpoint, params={"append_to_response": "credits"})
        title = str(details.get("title") or details.get("name") or "").strip()
        date_str = str(details.get("release_date") or details.get("first_air_date") or "")
        parsed_year = int(date_str[:4]) if len(date_str) >= 4 and date_str[:4].isdigit() else None
        poster = str(details.get("poster_path") or "")
        credits_raw: Any = details.get("credits")
        credits_dict = cast(dict[str, Any], credits_raw) if isinstance(credits_raw, dict) else {}
        cast_raw_any: Any = credits_dict.get("cast")
        cast_raw = cast(list[Any], cast_raw_any) if isinstance(cast_raw_any, list) else []
        female_cast: list[dict[str, Any]] = []
        for raw_c in cast_raw:
            if not isinstance(raw_c, dict):
                continue
            c = cast(dict[str, Any], raw_c)
            if c.get("gender") == 1 and c.get("id"):
                female_cast.append(
                    {
                        "tmdb_id": int(c["id"]),
                        "name": str(c.get("name") or ""),
                        "character": str(c.get("character") or ""),
                        "profile_path": str(c.get("profile_path") or ""),
                        "order": int(c.get("order") or 999),
                    }
                )
        female_cast.sort(key=lambda x: int(x["order"]))
        payload: dict[str, Any] = {
            "tmdb_id": tmdb_id,
            "media_type": media_type,
            "title": title,
            "year": parsed_year,
            "poster_path": poster,
            "female_cast": female_cast,
        }
        with self._lock:
            self._cache.save_movie(tmdb_id, media_type, title, parsed_year, poster, payload)
        return self._candidate_from_payload(payload)

    def search_person(self, query: str, *, female_only: bool = True) -> list[PersonCandidate]:
        """Typo-tolerant person search (ADR-0011): literal query first, bounded fallback on weak hits."""
        q = query.strip()
        if not q:
            return []
        hits = self._raw_person_search(q, female_only=female_only, match_kind="exact")
        if any(h.score >= 0.80 for h in hits):
            return hits

        # Bounded fallback: check cached people / codebook names for typo recovery
        fallback_queries: list[str] = []
        if self._catalog is not None:
            for a in self._catalog.list_all():
                if _similarity_score(q, a.canonical_name) >= 0.75:
                    fallback_queries.append(a.canonical_name)
                    if len(fallback_queries) >= 2:
                        break
        if not fallback_queries and len(q.split()) >= 2:
            tokens = sorted(q.split(), key=len, reverse=True)
            fallback_queries = tokens[:2]

        merged: dict[int, PersonCandidate] = {h.tmdb_id: h for h in hits}
        for fq in fallback_queries[:2]:
            for cand in self._raw_person_search(fq, female_only=female_only, match_kind="close", score_against=q):
                if cand.score >= 0.65 and (cand.tmdb_id not in merged or cand.score > merged[cand.tmdb_id].score):
                    merged[cand.tmdb_id] = cand
        ranked = sorted(merged.values(), key=lambda c: (-c.score, -c.popularity))
        return ranked

    def _raw_person_search(
        self,
        query: str,
        *,
        female_only: bool,
        match_kind: str,
        score_against: str | None = None,
    ) -> list[PersonCandidate]:
        data = self._transport.get_json("/search/person", params={"query": query, "include_adult": "false", "page": 1})
        raw_results: Any = data.get("results")
        results = cast(list[Any], raw_results) if isinstance(raw_results, list) else []
        target = score_against or query
        explicit_female: list[PersonCandidate] = []
        unknown_gender: list[PersonCandidate] = []
        for raw_item in results:
            if not isinstance(raw_item, dict):
                continue
            item = cast(dict[str, Any], raw_item)
            if not item.get("id"):
                continue
            gender = int(item.get("gender") or 0)
            if female_only and gender in (2, 3):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            kf_raw: Any = item.get("known_for")
            kf_items = cast(list[Any], kf_raw)[:3] if isinstance(kf_raw, list) else []
            kf_parts: list[str] = []
            for raw_k in kf_items:
                if isinstance(raw_k, dict):
                    k = cast(dict[str, Any], raw_k)
                    title_or_name = k.get("title") or k.get("name")
                    if title_or_name:
                        kf_parts.append(str(title_or_name))
            kf = ", ".join(kf_parts)
            cand = PersonCandidate(
                tmdb_id=int(item["id"]),
                name=name,
                profile_path=str(item.get("profile_path") or ""),
                popularity=float(item.get("popularity") or 0.0),
                known_for=kf,
                match_kind=match_kind,
                score=_similarity_score(target, name),
            )
            with self._lock:
                self._cache.save_person(cand.tmdb_id, cand.name, cand.profile_path, item)
            if gender == 1 or not female_only:
                explicit_female.append(cand)
            else:
                unknown_gender.append(cand)
        combined = explicit_female if len(explicit_female) >= 3 else explicit_female + unknown_gender
        combined.sort(key=lambda c: (-c.score, -c.popularity))
        return combined

    @staticmethod
    def _candidate_from_payload(payload: dict[str, Any]) -> MovieCandidate:
        return MovieCandidate(
            tmdb_id=int(payload["tmdb_id"]),
            media_type=str(payload.get("media_type") or "movie"),
            title=str(payload.get("title") or ""),
            year=int(payload["year"]) if payload.get("year") is not None else None,
            poster_path=str(payload.get("poster_path") or ""),
            female_cast=tuple(payload.get("female_cast") or ()),
        )


class ClipEnrichment:
    """Pure proposal generator that produces validated ClipEdit patches without mutating storage directly."""

    def __init__(self, tmdb: TmdbClient) -> None:
        self.tmdb = tmdb

    def propose_movie_edit(self, clips: Sequence[Clip], movie: MovieCandidate) -> dict[str, ClipEdit]:
        """Build ClipEdit patches applying canonical movie title/year/TMDB ID while preserving per-clip cast."""
        patches: dict[str, ClipEdit] = {}
        for clip in clips:
            edit = ClipEdit(
                movie_title=movie.title if movie.title != clip.movie_title else UNSET,
                year=movie.year if movie.year != clip.year else UNSET,
                tmdb_movie_id=movie.tmdb_id if movie.tmdb_id != clip.tmdb_movie_id else UNSET,
                media_type=movie.media_type if movie.media_type != clip.media_type else UNSET,
            )
            if not edit.is_empty():
                patches[clip.clip_id] = edit
        return patches

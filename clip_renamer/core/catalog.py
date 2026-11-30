"""Unified ActressCatalog and snapshot-able ActressResolver (1 query per batch, 0 Qt)."""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import dataclass

from clip_renamer.domain.clip import Actress
from clip_renamer.storage.repositories import ActressRepository


@dataclass(frozen=True, slots=True)
class ResolvedActress:
    code: str
    canonical_name: str
    tmdb_id: int | None
    match_kind: str  # 'code' | 'exact' | 'alias' | 'fuzzy' | 'passthrough'


def _fuzzy_tokens_compatible(query_low: str, candidate_low: str) -> bool:
    """Reject multi-word fuzzy hits whose trailing/surname tokens belong to different people."""
    q_parts = query_low.split()
    c_parts = candidate_low.split()
    if len(q_parts) >= 2 and len(c_parts) >= 2:
        last_ratio = difflib.SequenceMatcher(None, q_parts[-1], c_parts[-1]).ratio()
        first_ratio = difflib.SequenceMatcher(None, q_parts[0], c_parts[0]).ratio()
        return first_ratio >= 0.55 and last_ratio >= 0.55
    return True


class ActressResolverSnapshot:
    """Immutable in-memory index built once per batch so 10k-clip planning executes 1 SQLite query."""

    def __init__(self, actresses: Sequence[Actress]) -> None:
        self._by_code: dict[str, Actress] = {}
        self._by_name: dict[str, Actress] = {}
        self._by_alias: dict[str, Actress] = {}
        for a in actresses:
            self._by_code[a.code.lower()] = a
            self._by_name[a.canonical_name.lower()] = a
            for alias in a.aliases:
                self._by_alias.setdefault(alias.lower(), a)
        self._corpus: list[str] = list(self._by_name.keys()) + [k for k in self._by_alias if k not in self._by_name]
        self._resolve_cache: dict[tuple[str, bool], ResolvedActress] = {}

    def resolve(self, raw: str, *, allow_fuzzy: bool = True) -> ResolvedActress:
        token = raw.strip()
        if not token:
            return ResolvedActress(code="", canonical_name="", tmdb_id=None, match_kind="passthrough")
        low = token.lower()
        cache_key = (low, allow_fuzzy)
        cached = self._resolve_cache.get(cache_key)
        if cached is not None:
            return cached
        if low in self._by_code:
            a = self._by_code[low]
            res = ResolvedActress(code=a.code, canonical_name=a.canonical_name, tmdb_id=a.tmdb_id, match_kind="code")
        elif low in self._by_name:
            a = self._by_name[low]
            res = ResolvedActress(code=a.code, canonical_name=a.canonical_name, tmdb_id=a.tmdb_id, match_kind="exact")
        elif low in self._by_alias:
            a = self._by_alias[low]
            res = ResolvedActress(code=a.code, canonical_name=a.canonical_name, tmdb_id=a.tmdb_id, match_kind="alias")
        elif allow_fuzzy and self._corpus:
            matches = difflib.get_close_matches(low, self._corpus, n=1, cutoff=0.75)
            if matches and _fuzzy_tokens_compatible(low, matches[0]):
                hit = matches[0]
                a = self._by_name.get(hit) or self._by_alias[hit]
                res = ResolvedActress(
                    code=a.code, canonical_name=a.canonical_name, tmdb_id=a.tmdb_id, match_kind="fuzzy"
                )
            else:
                res = ResolvedActress(code=token, canonical_name=token, tmdb_id=None, match_kind="passthrough")
        else:
            res = ResolvedActress(code=token, canonical_name=token, tmdb_id=None, match_kind="passthrough")
        self._resolve_cache[cache_key] = res
        return res

    def codes_for(self, raw_members: Sequence[str], *, allow_fuzzy: bool = True) -> tuple[str, ...]:
        seen: list[str] = []
        for m in raw_members:
            res = self.resolve(m, allow_fuzzy=allow_fuzzy)
            if res.code and res.code not in seen:
                seen.append(res.code)
        return tuple(seen)


class ActressCatalog:
    """Deep module owning actress CRUD, prefix search, and batch-snapshot cast resolution."""

    def __init__(self, repo: ActressRepository) -> None:
        self.repo = repo

    def snapshot(self) -> ActressResolverSnapshot:
        return ActressResolverSnapshot(self.repo.get_all())

    def resolve(self, raw: str, *, allow_fuzzy: bool = True) -> ResolvedActress:
        return self.snapshot().resolve(raw, allow_fuzzy=allow_fuzzy)

    def codes_for(self, raw_members: Sequence[str], *, allow_fuzzy: bool = True) -> tuple[str, ...]:
        if not raw_members:
            return ()
        return self.snapshot().codes_for(raw_members, allow_fuzzy=allow_fuzzy)

    def list_all(self) -> list[Actress]:
        return self.repo.get_all()

    def search(self, query: str, *, limit: int = 25) -> list[Actress]:
        return self.repo.search_prefix(query, limit=limit)

    def get_by_code(self, code: str) -> Actress | None:
        return self.repo.get_by_code(code)

    def upsert(self, actress: Actress) -> Actress:
        return self.repo.upsert(actress)

    def delete(self, code: str) -> bool:
        return self.repo.delete(code)

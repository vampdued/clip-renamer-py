"""actress_resolver.py — the single rulebook for performer name -> Actress Code.

Both the filename path (``rename_engine.match_heroines``) and the Clip
Record projection (``database.ClipRecorder._resolve_cast``) resolve through
:class:`ActressResolver`, so one performer name can no longer produce one
code in the filename and a different code in the Clip Record's cast
assignment.

Resolution order per name (the filename path's long-standing semantics):
  1. TMDB cache first (``find_by_name``) -> ``TMDB<id>``
  2. Codebook: case-sensitive exact key, then case-insensitive
     canonical-name / alias lookup
  3. difflib fuzzy over the codebook's names + aliases (0.75 cutoff)

The codebook lookups run against a built-once index (alias table + fuzzy
corpus) instead of rebuilding the difflib corpus per name. The index is
rebuilt when the codebook object is replaced, when its size changes, or
when :meth:`invalidate` is called after an in-place mutation — callers
that mutate the Codebook must call ``invalidate()`` (or go through
:attr:`rename_engine.RenameEngine.heroine_data`, whose setter does it).
The TMDB cache is consulted live on every lookup so newly enriched
persons resolve immediately.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from difflib import get_close_matches
from typing import Any, Dict, List, Optional

_FUZZY_CUTOFF = 0.75

_UNSET: Any = object()


def _to_int_or_none(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class ResolvedActress:
    """One performer name's resolution.

    ``code`` is None only when nothing matched at all; it may be an
    empty string when a codebook entry carries no code (the caller
    decides whether that counts as resolved).
    """

    code: Optional[str]
    canonical_name: str
    tmdb_person_id: Optional[int]


@dataclass(frozen=True)
class _IndexEntry:
    code: str
    canonical_name: str
    tmdb_person_id: Optional[int]


@dataclass(frozen=True)
class _CodebookIndex:
    # lower name/alias -> entry; first entry wins on collisions
    by_name: Dict[str, _IndexEntry]
    # deduplicated lower names/aliases, the difflib corpus
    corpus: List[str]


class ActressResolver:
    """Deep module owning performer name -> Actress Code resolution.

    ``codebook`` is the legacy ``heroine_codes.json``-shaped dict
    (``{canonical_name: {"code": ..., "aliases": [...], ...}}``). When it
    is None and ``actress_repo`` is given, the codebook is derived from
    the repository via ``as_codebook_dict()`` and re-derived whenever
    the repository's row count changes. ``tmdb_cache`` is anything with
    ``find_by_name`` (``TmdbCache`` or ``TmdbClient``); it is consulted
    live, never indexed.
    """

    def __init__(
        self,
        codebook: Optional[Dict[str, Dict[str, Any]]] = None,
        tmdb_cache: Any = None,
        actress_repo: Any = None,
    ) -> None:
        self._codebook = codebook
        self._tmdb_cache = tmdb_cache
        self._actress_repo = actress_repo
        self._lock = threading.RLock()
        self._index: Optional[_CodebookIndex] = None
        self._index_key: Any = None
        self._repo_codebook: Optional[Dict[str, Dict[str, Any]]] = None
        self._repo_codebook_count: Any = _UNSET

    # -- configuration ---------------------------------------------------

    def set_codebook(self, codebook: Optional[Dict[str, Dict[str, Any]]]) -> None:
        """Replace the codebook; the index rebuilds lazily on next use."""
        with self._lock:
            self._codebook = codebook
            self._index = None
            self._index_key = None

    def invalidate(self) -> None:
        """Forget the built index and any repo-derived codebook snapshot.

        Call after in-place mutations of the codebook or the actress
        repository that the staleness check cannot see (same object,
        same row count, changed values).
        """
        with self._lock:
            self._index = None
            self._index_key = None
            self._repo_codebook = None
            self._repo_codebook_count = _UNSET

    # -- public interface --------------------------------------------------

    def resolve(self, name: Any) -> ResolvedActress:
        """Resolve one performer name to its code, display name and TMDB id."""
        key = str(name or "").strip()
        if not key:
            return ResolvedActress(code=None, canonical_name="", tmdb_person_id=None)

        tmdb_hit = self._tmdb_lookup(key)
        if tmdb_hit is not None:
            return tmdb_hit

        codebook, index = self._ensure_index()
        if codebook:
            entry = codebook.get(key)
            if isinstance(entry, dict) and entry.get("code"):
                return ResolvedActress(
                    code=entry["code"],
                    canonical_name=key,
                    tmdb_person_id=_to_int_or_none(entry.get("tmdb_id")),
                )
            hit = index.by_name.get(key.lower())
            if hit is not None and hit.code:
                return ResolvedActress(
                    code=hit.code,
                    canonical_name=hit.canonical_name,
                    tmdb_person_id=hit.tmdb_person_id,
                )
            if index.corpus:
                close = get_close_matches(key.lower(), index.corpus, n=1, cutoff=_FUZZY_CUTOFF)
                if close:
                    hit = index.by_name.get(close[0])
                    if hit is not None and hit.code:
                        return ResolvedActress(
                            code=hit.code,
                            canonical_name=hit.canonical_name,
                            tmdb_person_id=hit.tmdb_person_id,
                        )
        return ResolvedActress(code=None, canonical_name=key, tmdb_person_id=None)

    def code_for(self, name: Any) -> Optional[str]:
        """The Actress Code for one name, or None when nothing matched."""
        return self.resolve(name).code

    def codes_for(self, names: Any) -> List[str]:
        """Codes for many names: skips blanks, dedupes, sorts.

        This is ``rename_engine.match_heroines``' contract, including the
        initials fallback when there is no data at all to resolve against.
        """
        codebook, _index = self._ensure_index()
        cleaned = [str(n or "").strip() for n in (names or [])]
        if not codebook and self._tmdb_cache is None:
            return [n[:3].upper().replace(" ", "") for n in cleaned if n][:3]
        matched: List[str] = []
        for key in cleaned:
            if not key:
                continue
            code = self.resolve(key).code
            if code and code not in matched:
                matched.append(code)
        return sorted(set(matched))

    # -- internals ---------------------------------------------------------

    def _tmdb_lookup(self, key: str) -> Optional[ResolvedActress]:
        cache = self._tmdb_cache
        if cache is None:
            return None
        try:
            hit = cache.find_by_name(key)
        except Exception:
            return None
        if not hit:
            return None
        tid = _to_int_or_none(hit.get("tmdb_id"))
        if tid is None:
            return None
        return ResolvedActress(
            code="TMDB%d" % tid,
            canonical_name=str(hit.get("name") or key),
            tmdb_person_id=tid,
        )

    def _repo_count(self) -> Any:
        repo = self._actress_repo
        if repo is None:
            return None
        try:
            return repo.count()
        except Exception:
            return None

    def _effective_codebook(self) -> tuple:
        """The codebook dict plus the repo row count for staleness."""
        if self._codebook is not None:
            return self._codebook, self._repo_count()
        repo = self._actress_repo
        if repo is None:
            return {}, None
        count = self._repo_count()
        if self._repo_codebook is None or count != self._repo_codebook_count:
            try:
                derived = repo.as_codebook_dict() or {}
            except Exception:
                derived = {}
            self._repo_codebook = derived
            self._repo_codebook_count = count
        return self._repo_codebook, count

    def _ensure_index(self) -> tuple:
        with self._lock:
            codebook, repo_count = self._effective_codebook()
            key = (id(codebook), len(codebook), repo_count)
            if self._index is None or self._index_key != key:
                self._index = self._build_index(codebook)
                self._index_key = key
            return codebook, self._index

    @staticmethod
    def _build_index(codebook: Dict[str, Dict[str, Any]]) -> _CodebookIndex:
        by_name: Dict[str, _IndexEntry] = {}
        for key, entry in list(codebook.items()):
            if not isinstance(entry, dict):
                continue
            record = _IndexEntry(
                code=entry.get("code") or "",
                canonical_name=str(key),
                tmdb_person_id=_to_int_or_none(entry.get("tmdb_id")),
            )
            by_name.setdefault(str(key).lower(), record)
            for alias in entry.get("aliases") or []:
                text = str(alias).strip()
                if text:
                    by_name.setdefault(text.lower(), record)
        return _CodebookIndex(by_name=by_name, corpus=list(by_name.keys()))

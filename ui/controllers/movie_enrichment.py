"""movie_enrichment.py — MovieEnrichment coordinator (Cast Bridge choreography).

Owns the on-demand Movie Enrichment flow behind the inspector's signals::

    cache-first lookup -> network search -> candidate popup or auto-apply
    -> credits fetch -> movie save -> bulk clip title/year updates

The window wires signals only; every UI effect leaves through the
coordinator's own signals, so the whole flow is testable without a window
fixture. All background work uses the single seq-guarded pattern from
``ui.seq_worker`` — a slow earlier search can never overwrite a newer one,
and failures go through the logger, never ``print()``.

Placement note: this module is inherently Qt-bound (QThreadPool workers,
signals for thread-safe delivery, and the Qt table controller), so splitting
a "headless core" off would be artificial. It lives next to the controller
it drives.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, Optional

from PySide6.QtCore import QObject, Signal, Slot

from ui.seq_worker import SeqSignals, start_seq_job

if TYPE_CHECKING:
    from ui.controllers.clip_table_controller import ClipTableController

logger = logging.getLogger(__name__)


class MovieEnrichment(QObject):
    """Coordinates TMDB movie search, match application, and cast bridging."""

    statusMessage = Signal(str, int)  # (text, timeout_ms) -> status bar
    candidatesReady = Signal(list)  # -> inspector.show_movie_candidates
    movieIdentityReady = Signal(str, str, str)  # (title, year, url) -> inspector fields
    movieCastReady = Signal(list)  # -> inspector cast chips
    previewRefreshRequested = Signal()  # -> window.update_preview_from_form

    def __init__(self, tmdb_client: Any, table_controller: "ClipTableController", parent: Optional[QObject] = None):
        super().__init__(parent)
        self._client = tmdb_client
        self._table = table_controller
        self._seq = 0
        self._last_query = ""
        self._applied_movie_id: Optional[int] = None
        self._search_signals = SeqSignals(self)
        self._search_signals.done.connect(self._on_search_done)
        self._search_signals.failed.connect(self._on_search_failed)
        self._credit_signals = SeqSignals(self)
        self._credit_signals.done.connect(self._on_credits_done)

    # ------------------------------------------------------------ entry points

    @Slot(str)
    def search_movie(self, query: str) -> None:
        """Searches TMDB for a movie/TV title: cache first, then the network."""
        query = (query or "").strip()
        if not query:
            return
        self._last_query = query

        # 1. Local cache first — instant and offline.
        cached = self._client.find_movie_by_title(query)
        if cached and cached.get("cast"):
            self.apply_movie(cached)
            self.statusMessage.emit(f"Loaded '{cached['title']}' from local cache.", 3000)
            return

        # 2. No token: fall back to whatever the cache holds.
        if not self._client.has_token():
            cached_hits = self._client.search_cached_movies(query)
            if cached_hits:
                self.candidatesReady.emit(cached_hits)
            else:
                self.statusMessage.emit(
                    "TMDB token not configured and no Worker URL — add one in Settings → TMDB API Token.",
                    4000,
                )
            return

        # 3. Network search, seq-guarded against stale results.
        self.statusMessage.emit(f"Searching TMDB for '{query}'…", 2000)
        self._seq += 1
        start_seq_job(self._seq, lambda: self._client.search_media(query), self._search_signals)

    @Slot(dict)
    def announce_movie(self, movie_data: Dict[str, Any]) -> None:
        """Fetch-side only (F-060): identity/cast/preview signals for a movie.

        Connected to the movie popup's ``movie_chosen`` signal. The panel's
        ``editsApplied`` route owns the write for that gesture, so this method
        never mutates clips — it only announces identity, cast, and preview
        refresh. (The coordinator's own search flows use :meth:`apply_movie`,
        which still writes directly; rerouting those through the record+undo
        path needs panel plumbing — F-059 follow-up.)
        """
        movie = dict(movie_data or {})
        title = movie.get("title", "")
        year = str(movie.get("year", ""))
        tmdb_id = movie.get("id")
        media_type = movie.get("media_type", "movie")
        url = movie.get("url") or (f"https://www.themoviedb.org/{media_type}/{tmdb_id}" if tmdb_id else "")
        self._applied_movie_id = tmdb_id

        self.movieIdentityReady.emit(title, year, url)
        self.previewRefreshRequested.emit()

        cast = movie.get("cast")
        if cast:
            self.movieCastReady.emit(list(cast))
        elif tmdb_id and self._client.has_token():
            start_seq_job(
                0,
                lambda: _credits_task(self._client, tmdb_id, media_type, movie),
                self._credit_signals,
            )

    @Slot(dict)
    def apply_movie(self, movie_data: Dict[str, Any]) -> None:
        """Applies a matched movie: identity, bulk clip update, then credits.

        Coordinator-internal entry point (search cache-hit / single-result
        auto-apply). Announces via :meth:`announce_movie`, then writes the
        values directly to the selected clips.
        """
        self.announce_movie(movie_data)
        movie = dict(movie_data or {})
        title = movie.get("title", "")
        year = str(movie.get("year", ""))

        selected = self._table.selected_videos()
        if selected:
            for video in selected:
                if title:
                    video.movie_name = title
                if year:
                    video.year = year
                self._table.update_preview_for_video(video)
            self._table.sync_all_rows()
            self._table.clips_mutated.emit(self._table.clips)

    # ------------------------------------------------------------------ search

    @Slot(int, object)
    def _on_search_done(self, seq: int, results: Any) -> None:
        if seq != self._seq:
            return  # stale: a newer search superseded this one
        results = results or []
        if not results:
            self.statusMessage.emit(f"No TMDB matches found for '{self._last_query}'.", 3500)
        elif len(results) == 1:
            self.apply_movie(results[0])
        else:
            self.candidatesReady.emit(results)

    @Slot(int, str)
    def _on_search_failed(self, seq: int, err: str) -> None:
        if seq != self._seq:
            return  # stale
        self.statusMessage.emit(f"TMDB search failed: {err}", 4000)

    # ------------------------------------------------------------------ credits

    @Slot(int, object)
    def _on_credits_done(self, seq: int, payload: Any) -> None:
        tmdb_id, credits, movie = payload
        if tmdb_id != self._applied_movie_id:
            return  # stale: the user moved on to another movie
        movie["cast"] = list(credits)
        self._client.save_movie(movie)
        self.movieCastReady.emit(list(credits))


def _credits_task(client: Any, tmdb_id: int, media_type: str, movie: Dict[str, Any]):
    """Fetches credits for one movie; never raises — failures become empty cast."""
    try:
        credits = client.get_media_credits(tmdb_id, media_type=media_type)
    except Exception as exc:
        logger.warning("TMDB credits fetch failed for movie %r: %s", tmdb_id, exc)
        credits = []
    return (tmdb_id, credits or [], movie)


__all__ = ["MovieEnrichment"]

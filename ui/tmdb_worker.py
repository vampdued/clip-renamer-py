"""ui/tmdb_worker.py — Async background worker for bulk actress TMDB enrichment.

Lives at ui/ level alongside seq_worker.py (F-066): it is a database-touching
worker thread, not a widget.
"""

from __future__ import annotations

import logging
import time
from typing import Optional

from PySide6.QtCore import QThread, Signal

from database.actress_repo import ActressRepository
import tmdb

logger = logging.getLogger(__name__)


class TmdbEnrichmentWorker(QThread):
    """Background worker scanning and enriching actresses with TMDB profiles, photos, and bios."""

    progress = Signal(int, int, str)  # current, total, name
    actress_updated = Signal(object)  # ActressModel
    finished_summary = Signal(int, int)  # success_count, error_count

    def __init__(
        self,
        actress_repo: ActressRepository,
        tmdb_client: Optional[tmdb.TmdbClient] = None,
        only_missing: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.actress_repo = actress_repo
        self.tmdb_client = tmdb_client or tmdb.get_default_client()
        self.only_missing = only_missing
        self._is_cancelled = False

    def cancel(self) -> None:
        """Flags the worker to stop gracefully at the next iteration."""
        self._is_cancelled = True

    def run(self) -> None:
        all_actresses = self.actress_repo.get_all(order_by="canonical_name")
        candidates = [a for a in all_actresses if a.tmdb_id is not None]

        if self.only_missing:
            candidates = [a for a in candidates if not a.biography or not a.local_photo or not a.birthday]

        total = len(candidates)
        if total == 0:
            self.finished_summary.emit(0, 0)
            return

        success_count = 0
        error_count = 0

        for idx, actress in enumerate(candidates):
            if self._is_cancelled:
                logger.info("TMDB batch enrichment cancelled by user.")
                break

            self.progress.emit(idx + 1, total, actress.canonical_name)

            try:
                rec = self.tmdb_client.enrich_person(
                    tmdb_id=int(actress.tmdb_id),
                    known_for=actress.known_for,
                    local_photo=actress.local_photo,
                    force_refresh=not self.only_missing,
                )
                if rec:
                    if rec.get("biography"):
                        actress.biography = rec["biography"]
                    if rec.get("birthday"):
                        actress.birthday = rec["birthday"]
                    if rec.get("place_of_birth"):
                        actress.place_of_birth = rec["place_of_birth"]
                    if rec.get("popularity"):
                        actress.popularity = rec["popularity"]
                    if rec.get("profile_path"):
                        actress.profile_path = rec["profile_path"]
                    if rec.get("local_photo"):
                        actress.local_photo = rec["local_photo"]
                    if rec.get("known_for"):
                        actress.known_for = rec["known_for"]

                    self.actress_repo.upsert(actress)
                    self.actress_updated.emit(actress)
                    success_count += 1
                else:
                    error_count += 1
            except Exception as e:
                logger.warning("Error enriching '%s' (#%s): %s", actress.canonical_name, actress.tmdb_id, e)
                error_count += 1

            # Friendly throttle for rate-limits and thread responsiveness
            time.sleep(0.04)

        self.finished_summary.emit(success_count, error_count)

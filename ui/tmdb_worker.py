"""ui/tmdb_worker.py — Async background worker for bulk actress TMDB enrichment.

Lives at ui/ level alongside seq_worker.py (F-066): it is a database-touching
worker thread, not a widget.

Writes go through the control plane (``op_codebook_edit``), never the repo
directly: enrichment is revision-checked, confirm-gated, and emits the
data-edit + activity rows dialog writes do.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtCore import QThread, Signal

from control_plane import (
    ControlPlane,
    NotFoundError,
    RevisionMismatchError,
    build_control_plane_from_handles,
    op_codebook_edit,
)
from dispatcher import dispatch, gui_context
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
        plane: Optional[ControlPlane] = None,
    ) -> None:
        super().__init__(parent)
        self.actress_repo = actress_repo
        self.tmdb_client = tmdb_client or tmdb.get_default_client()
        self.only_missing = only_missing
        # Production passes the dialog's plane (window instance id,
        # read-only flag). Without one, _plane() builds a fallback from
        # this worker's own repo handles — see there for the caveat.
        self.plane = plane
        self._fallback_plane: Optional[ControlPlane] = None
        self._is_cancelled = False

    def cancel(self) -> None:
        """Flags the worker to stop gracefully at the next iteration."""
        self._is_cancelled = True

    def _plane(self) -> ControlPlane:
        """The plane enrichment writes go through.

        Without an injected plane, build a fallback from the worker's own
        repo handles — same connection, never a second set of handles —
        so standalone and test use still writes through the checked path
        instead of the repo directly. The op only touches repos on that
        shared connection; the data dir is derived from the database
        location and its settings/plans paths go unused by this op. A
        fresh TMDB client is built for the plane because the worker's own
        client may be a test double without a cache (the engine needs
        one); the plane's client is never used by the edit op. Caveat:
        the fallback cannot know the app's read-only mode, so the GUI
        path must pass its plane for full gate fidelity.
        """
        if self.plane is not None:
            return self.plane
        if self._fallback_plane is None:
            self._fallback_plane = build_control_plane_from_handles(
                data_dir=Path(self.actress_repo.db.db_path).parent,
                db=self.actress_repo.db,
                actress_repo=self.actress_repo,
                tmdb_client=None,
                actor="user",
            )
        return self._fallback_plane

    def _write_enriched(self, actress, fields: Dict[str, Any]) -> Dict[str, Any]:
        """Write one enrichment through op_codebook_edit, revision-checked.

        confirmed=True: enrichment starts from the dialog's explicit
        Enrich action — the user gesture the confirm contract requires.
        The revision is re-read from the plane's repo immediately before
        the write. On a revision race, re-read once and retry: that
        preserves the old upsert's always-succeeds behavior for
        concurrent edits while keeping every other column untouched (the
        old upsert would have clobbered them with stale values).
        """
        plane = self._plane()
        repo = plane.actress_repo
        fresh = repo.get_by_id(actress.id)
        if fresh is None:
            raise NotFoundError(f"codebook entry {actress.id} vanished before enrichment could be written.")
        try:
            return dispatch(
                plane,
                op_codebook_edit,
                ctx=gui_context(getattr(plane, "instance_id", None)),
                _op_id="codebook_edit",
                entry_id=fresh.id,
                expected_revision=fresh.revision,
                fields=fields,
                confirmed=True,
            )
        except RevisionMismatchError:
            fresh = repo.get_by_id(actress.id)
            if fresh is None:
                raise NotFoundError(f"codebook entry {actress.id} vanished before enrichment could be written.")
            return dispatch(
                plane,
                op_codebook_edit,
                ctx=gui_context(getattr(plane, "instance_id", None)),
                _op_id="codebook_edit",
                entry_id=fresh.id,
                expected_revision=fresh.revision,
                fields=fields,
                confirmed=True,
            )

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
                    # Same merge semantics as before: only truthy record
                    # values overwrite, everything else stays stored.
                    fields: Dict[str, Any] = {}
                    if rec.get("biography"):
                        fields["biography"] = rec["biography"]
                    if rec.get("birthday"):
                        fields["birthday"] = rec["birthday"]
                    if rec.get("place_of_birth"):
                        fields["place_of_birth"] = rec["place_of_birth"]
                    if rec.get("popularity"):
                        fields["popularity"] = rec["popularity"]
                    if rec.get("profile_path"):
                        fields["profile_path"] = rec["profile_path"]
                    if rec.get("local_photo"):
                        fields["local_photo"] = rec["local_photo"]
                    if rec.get("known_for"):
                        fields["known_for"] = rec["known_for"]

                    if fields:
                        result = self._write_enriched(actress, fields)
                        for key, value in fields.items():
                            setattr(actress, key, value)
                        actress.revision = result["revision"]
                    # No writable field in the record: nothing to persist
                    # (previously this still bumped the revision via a
                    # no-op upsert). Still counts as a successful
                    # enrichment, with the model emitted unchanged.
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

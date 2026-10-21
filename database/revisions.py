"""database/revisions.py — shared staleness-guard plumbing for Phase 6 edits.

The compare-then-write choke points in the repositories
(:meth:`ClipRepository.update_checked`,
:meth:`ActressRepository.update_checked`) raise
:class:`StaleRevisionError` when the caller's revision token no longer
matches the row. It carries the *current* record so the control plane can
translate it into the agent-facing ``revision_mismatch`` error with the
current values echoed back for a retry.

Defined here — not in ``control_plane`` — because the ``database/`` package
must not import the control plane (that would be circular). ``control_plane``
catches this and converts it.
"""

from __future__ import annotations

from typing import Any, Optional


class StaleRevisionError(Exception):
    """A checked write lost the race, or the caller held a stale token.

    ``current`` is the record as it stands now (a ``ClipRecordModel`` /
    ``ActressModel``), or None when the row vanished between the read and
    the write.
    """

    def __init__(self, current: Optional[Any] = None) -> None:
        super().__init__("revision mismatch: the record changed since it was read")
        self.current = current

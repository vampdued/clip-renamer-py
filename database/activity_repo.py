"""database/activity_repo.py — Data Access Layer for the activity event feed.

The control plane (CLI / MCP) records one row per mutation here, and (Phase 2)
the GUI records its own user actions too — ``actor="user"`` rows with the
GUI's ``instance_id``. A running GUI polls this table to surface mutations
live. Writers are the control-plane operations and the GUI's user-action
hooks; readers are the GUI poll and the MCP/CLI history tools.

Feed writes are observability, not the operation: ``record()`` may raise on a
failed insert (e.g. a closed DB), and the never-raises guarantee lives at its
two callers — the control plane's ``_record_activity`` and the GUI's
``_record_user_activity``. (F-101: the old "best-effort" line contradicted this.)
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, TypedDict

from .connection import AppDatabase

logger = logging.getLogger(__name__)

#: Amortized retention: prune only when the new row id is a multiple of this,
#: keeping the most recent this-many rows per data dir.
FEED_RETENTION_ROWS = 10_000
FEED_PRUNE_EVERY = 500


class AffectedMove(TypedDict):
    """One file move for the GUI's rescan dispatch: {"old": ..., "new": ...}."""

    old: str
    new: str


class AffectedEvent(TypedDict, total=False):
    """The cross-process GUI-refresh contract for activity rows (F-010).

    Keys are the shapes the GUI's 1s activity poll dispatches on; a mistyped
    key silently no-ops the refresh, so emitters must construct this instead
    of ad-hoc dict literals. Serialized to ``affected_json`` verbatim — a
    TypedDict is a plain dict at runtime, so the wire shape is unchanged.
    """

    moves: List[AffectedMove]
    paths: List[str]
    clip_ids: List[str]
    codebook_ids: List[int]
    templates: List[str]


@dataclass
class ActivityEvent:
    """One recorded mutation, from a headless actor or the user's own GUI."""

    id: Optional[int] = None
    created_at: str = ""
    actor: str = ""  # 'cli' | 'mcp' | 'user'
    operation: str = ""  # 'execute' | 'undo' | 'codebook_add' | 'gui.*' | ...
    summary: str = ""
    details: Dict[str, Any] = field(default_factory=dict)
    #: Live-GUI instance that performed the action; None for CLI/MCP rows
    #: (unless the call targeted a GUI instance's data dir).
    instance_id: Optional[str] = None
    #: Structured rescan targets for the GUI's 1s poll dispatch — always an
    #: :class:`AffectedEvent` ({"paths": [...]}, {"codebook_ids": [...]},
    #: {"templates": [...]}, or {"moves": [{"old": ..., "new": ...}]}).
    affected: AffectedEvent = field(default_factory=AffectedEvent)


class ActivityRepository:
    """Append-only feed of control-plane and GUI-user mutations."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def record(
        self,
        actor: str,
        operation: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        *,
        instance_id: Optional[str] = None,
        affected: Optional[AffectedEvent] = None,
    ) -> ActivityEvent:
        """Append one event; returns it with its id.

        ``instance_id`` is the live-GUI instance performing the action (None
        for CLI/MCP); ``affected`` is the structured targets dict. May raise
        on a failed insert (e.g. a closed DB): the never-raises guarantee
        lives at the two callers — the control plane's ``_record_activity``
        and the GUI's ``_record_user_activity`` — which treat the feed as
        observability, not the operation. Only the amortized prune below is
        guarded inside this class.
        """
        event = ActivityEvent(
            created_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
            actor=actor,
            operation=operation,
            summary=summary,
            details=dict(details or {}),
            instance_id=instance_id,
            affected=AffectedEvent(affected or {}),
        )
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO activity_events"
                " (created_at, actor, operation, summary, details_json, instance_id, affected_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    event.created_at,
                    event.actor,
                    event.operation,
                    event.summary,
                    json.dumps(event.details if isinstance(event.details, dict) else {}, ensure_ascii=False),
                    event.instance_id,
                    json.dumps(event.affected if isinstance(event.affected, dict) else {}, ensure_ascii=False),
                ),
            )
            event.id = cur.lastrowid
        # Amortized retention, outside the operation's transaction: prune only
        # every 500th row, as a PK-bound delete (never a NOT-IN scan).
        if event.id and event.id % FEED_PRUNE_EVERY == 0:
            self._prune(event.id)
        return event

    def _prune(self, new_row_id: int) -> None:
        """Drop rows older than the retention window. Best-effort, never raises.

        Committed immediately (via the transaction manager), not left open:
        a bare ``db.execute(DELETE)`` would linger uncommitted under Python's
        legacy isolation mode and break the *next* transaction with
        "cannot start a transaction within a transaction".
        """
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    "DELETE FROM activity_events WHERE id <= (? - ?)",
                    (new_row_id, FEED_RETENTION_ROWS),
                )
        except Exception as exc:  # retention must never break the operation
            logger.warning("Activity feed prune failed: %s", exc)

    def latest_id(self) -> int:
        """Highest event id, or 0 when the feed is empty."""
        row = self.db.fetchone("SELECT MAX(id) AS max_id FROM activity_events")
        return int(row["max_id"]) if row and row["max_id"] is not None else 0

    def since(self, event_id: int, limit: int = 100) -> List[ActivityEvent]:
        """Events after ``event_id``, oldest first."""
        rows = self.db.fetchall(
            "SELECT id, created_at, actor, operation, summary, details_json,"
            " instance_id, affected_json"
            " FROM activity_events WHERE id > ? ORDER BY id ASC LIMIT ?",
            (event_id, max(1, limit)),
        )
        events = []
        for row in rows:
            try:
                parsed_d = json.loads(row["details_json"] or "{}")
                details = parsed_d if isinstance(parsed_d, dict) else {}
            except Exception:
                details = {}
            try:
                parsed_a = json.loads(row["affected_json"] or "{}")
                affected = parsed_a if isinstance(parsed_a, dict) else {}
            except Exception:
                affected = {}
            events.append(
                ActivityEvent(
                    id=row["id"],
                    created_at=row["created_at"],
                    actor=row["actor"],
                    operation=row["operation"],
                    summary=row["summary"],
                    details=details if isinstance(details, dict) else {},
                    instance_id=row["instance_id"],
                    affected=AffectedEvent(affected) if isinstance(affected, dict) else AffectedEvent(),
                )
            )
        return events

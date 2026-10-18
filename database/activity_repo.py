"""database/activity_repo.py — Data Access Layer for the activity event feed.

The control plane (CLI / MCP) records one row per mutation here; a running
GUI polls this table to surface those mutations live. Writers are the
control-plane operations only — the GUI never writes to this table.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .connection import AppDatabase


@dataclass
class ActivityEvent:
    """One recorded mutation from a headless actor."""

    id: Optional[int] = None
    created_at: str = ""
    actor: str = ""  # 'cli' | 'mcp' (the GUI never writes here)
    operation: str = ""  # 'execute' | 'undo' | 'codebook_add'
    summary: str = ""
    details: Dict[str, Any] = field(default_factory=dict)


class ActivityRepository:
    """Append-only feed of control-plane mutations."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def record(
        self,
        actor: str,
        operation: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> ActivityEvent:
        """Append one event; returns it with its id."""
        event = ActivityEvent(
            created_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
            actor=actor,
            operation=operation,
            summary=summary,
            details=dict(details or {}),
        )
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO activity_events (created_at, actor, operation, summary, details_json)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    event.created_at,
                    event.actor,
                    event.operation,
                    event.summary,
                    json.dumps(event.details, ensure_ascii=False),
                ),
            )
            event.id = cur.lastrowid
        return event

    def latest_id(self) -> int:
        """Highest event id, or 0 when the feed is empty."""
        row = self.db.fetchone("SELECT MAX(id) AS max_id FROM activity_events")
        return int(row["max_id"]) if row and row["max_id"] is not None else 0

    def since(self, event_id: int, limit: int = 100) -> List[ActivityEvent]:
        """Events after ``event_id``, oldest first."""
        rows = self.db.fetchall(
            "SELECT id, created_at, actor, operation, summary, details_json"
            " FROM activity_events WHERE id > ? ORDER BY id ASC LIMIT ?",
            (event_id, max(1, limit)),
        )
        events = []
        for row in rows:
            try:
                details = json.loads(row["details_json"] or "{}")
            except Exception:
                details = {}
            events.append(
                ActivityEvent(
                    id=row["id"],
                    created_at=row["created_at"],
                    actor=row["actor"],
                    operation=row["operation"],
                    summary=row["summary"],
                    details=details if isinstance(details, dict) else {},
                )
            )
        return events

"""ui/controllers/clip_edit_coordinator.py — Coordinate clip edits, undo capture, and activity logging."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List, Optional

import source_tags
from database.activity_repo import ActivityRepository, AffectedEvent
from database.clip_repo import ClipRecordModel, ClipRepository, path_key
from database.history_repo import DataEditModel, HistoryRepository

logger = logging.getLogger(__name__)


class ClipEditCoordinator:
    """Coordinates atomic record updates, cast serialization, undo history capture, and activity feed broadcasting."""

    def __init__(
        self,
        clip_repo: ClipRepository,
        history_repo: HistoryRepository,
        activity_repo: ActivityRepository,
        rescan_callback: Optional[Callable[[List[str]], None]] = None,
        instance_id: Optional[str] = None,
    ) -> None:
        self.clip_repo = clip_repo
        self.history_repo = history_repo
        self.activity_repo = activity_repo
        self.rescan_callback = rescan_callback
        self.instance_id = instance_id

    def apply_edit(
        self,
        path: str,
        expected_revision: int,
        updates: Dict[str, Any],
        actor: str = "gui",
    ) -> ClipRecordModel:
        """Applies revision-checked updates to a clip record, captures undo history, and emits activity.

        Raises:
            ValueError if clip record does not exist.
            StaleRevisionError if expected_revision does not match.
        """
        current = self.clip_repo.get_by_path(path)
        if current is None:
            raise ValueError(f"Clip record not found for path: {path}")

        cleaned_updates: Dict[str, Any] = {}
        inverse_columns: Dict[str, Any] = {}
        inverse_fields: Dict[str, Any] = {}
        forward_fields: Dict[str, Any] = {}

        for k, v in updates.items():
            if k == "cast":
                if isinstance(v, list):
                    cast_dicts = [m.to_dict() if hasattr(m, "to_dict") else m for m in v]
                else:
                    cast_dicts = []
                cleaned_updates["cast_json"] = json.dumps(cast_dicts, ensure_ascii=False)
                inverse_columns["cast_json"] = json.dumps([m.to_dict() for m in current.cast], ensure_ascii=False)
                inverse_fields["cast"] = [m.to_dict() for m in current.cast]
                forward_fields["cast"] = cast_dicts
            elif k == "source":
                norm_source = source_tags.normalize_source(str(v or ""))
                cleaned_updates["source"] = norm_source
                inverse_columns["source"] = current.source
                inverse_fields["source"] = current.source
                forward_fields["source"] = norm_source
            elif k in ClipRepository._EDITABLE_COLUMNS:
                cleaned_updates[k] = v
                prev_val = getattr(current, k, None)
                inverse_columns[k] = prev_val
                inverse_fields[k] = prev_val
                forward_fields[k] = v

        if not cleaned_updates:
            return current

        # Apply revision-checked update
        updated = self.clip_repo.update_checked(current.path, expected_revision, cleaned_updates)

        # Record undo capture row
        summary = f"Edited clip '{current.filename or current.path}' ({', '.join(sorted(updates.keys()))})"
        try:
            edit_model = DataEditModel(
                operation="clip.edit",
                target=path_key(current.path),
                revision_type="int",
                actor=actor,
                summary=summary,
                revision_before=str(current.revision),
                revision_after=str(updated.revision),
                inverse={"fields": inverse_fields},
                forward={"fields": forward_fields},
            )
            self.history_repo.record_data_edit(edit_model)
        except Exception as exc:
            logger.error("Failed to capture undo data edit for %s: %s", path, exc)

        # Broadcast to activity repo
        try:
            self.activity_repo.record(
                actor=actor,
                operation="clip.edit",
                summary=summary,
                details={
                    "fields": sorted(updates.keys()),
                    "revision_before": current.revision,
                    "revision_after": updated.revision,
                },
                instance_id=self.instance_id,
                affected=AffectedEvent({"paths": [current.path]}),
            )
        except Exception as exc:
            logger.debug("Failed to record activity for %s: %s", path, exc)

        # Rescan callback to notify main window working set
        if self.rescan_callback:
            try:
                self.rescan_callback([current.path])
            except Exception as exc:
                logger.debug("Rescan callback failed for %s: %s", path, exc)

        return updated

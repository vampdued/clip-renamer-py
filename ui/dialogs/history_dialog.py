"""history_dialog.py — Interactive rename history browser and batch rollback dialog.

The dialog lists rename batches (with per-item undo state and re-apply of the
undone part) AND captured data edits (the ``data_edit`` rows the edit tools
record) as their own rows — actor-tagged, with operation/target/summary —
undoable from here too. The selection model stays id-based: each row carries
``(kind, undo_id)`` in ``UserRole``, never a list index, so undo can never
address the wrong row. Batch undo/re-apply callbacks stay batch-only: undo
receives ``(undo_id, kind)``; re-apply receives the batch id.
Grouped History undo (schema v10): rows sharing one ``undo_group_id``
collapse to ONE row keyed by (``data_edit_group``, group id); a 1-row
group still renders as a plain single entry. Undo on a group row undoes
the whole group via the plane group op.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QMessageBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from design_system import DSButton, DSDialog
from design_system.tokens import active_tokens

#: Row kinds carried in the selection model (column 0's UserRole).
KIND_BATCH = "batch"
KIND_DATA_EDIT = "data_edit"
KIND_DATA_EDIT_GROUP = "data_edit_group"


class RenameHistoryDialog(DSDialog):
    """Browses previous batch operations and data edits, with rollback capabilities."""

    def __init__(
        self,
        history_data: List[Dict[str, Any]],
        undo_callback: Callable[[int, str], Any],  # receives (undo_id, kind), never a list index
        reapply_callback: Optional[Callable[[int], Any]] = None,  # batches only: receives the batch id
        parent: Optional[QWidget] = None,
        data_edits: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.data_edits: List[Dict[str, Any]] = list(data_edits or [])
        super().__init__(
            title="Rename History & Undo",
            subtitle=f"{len(history_data)} batch(es), {len(self.data_edits)} data edit(s) recorded",
            icon_name="history",
            parent=parent,
        )
        self.set_preferred_size(900, 580)
        self.setMinimumSize(720, 460)
        self.history_data = history_data
        self.undo_callback = undo_callback
        self.reapply_callback = reapply_callback

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.content_layout.addWidget(splitter, 1)

        summary_container = QWidget()
        summary_layout = QVBoxLayout(summary_container)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_title = QLabel("History")
        summary_title.setProperty("class", "section-title")
        summary_layout.addWidget(summary_title)
        self.summary_table = QTableWidget()
        self.summary_table.setColumnCount(3)
        self.summary_table.setHorizontalHeaderLabels(["Date & Time", "Kind", "Summary"])
        self.summary_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.summary_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.summary_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.summary_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.summary_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.summary_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.summary_table.verticalHeader().setVisible(False)
        summary_layout.addWidget(self.summary_table)
        splitter.addWidget(summary_container)

        details_container = QWidget()
        details_layout = QVBoxLayout(details_container)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_title = QLabel("Details")
        details_title.setProperty("class", "section-title")
        details_layout.addWidget(details_title)
        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.details_text.setObjectName("HistoryDetailsView")
        details_layout.addWidget(self.details_text)
        splitter.addWidget(details_container)
        splitter.setSizes([250, 500])

        self.reapply_button = DSButton(
            "Re-apply Selected…",
            variant="default",
            icon_name="undo",
            callback=self.on_reapply_clicked,
        )
        self.reapply_button.setEnabled(False)
        self.footer_layout.insertWidget(0, self.reapply_button)
        self.undo_button = DSButton("Undo Selected", variant="danger", icon_name="undo", callback=self.on_undo_clicked)
        self.undo_button.setEnabled(False)
        self.footer_layout.insertWidget(1, self.undo_button)
        self.add_action_button("Close", callback=self.reject)

        self.summary_table.itemSelectionChanged.connect(self.on_history_select)

        self.populate_summary_table()
        if self.summary_table.rowCount() > 0:
            self.summary_table.selectRow(0)

    @staticmethod
    def _format_ts(raw: Any) -> str:
        try:
            return datetime.fromisoformat(raw).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            return str(raw) if raw else "Invalid Date"

    # ------------------------------------------------------------------
    # Batch state helpers (per-item undo state)
    # ------------------------------------------------------------------

    @staticmethod
    def _counts(entry: Dict[str, Any]) -> Tuple[int, int]:
        """(applied, undone) item counts for a batch entry, tolerant of old data."""
        if "applied_items" in entry or "undone_items" in entry:
            return int(entry.get("applied_items", 0)), int(entry.get("undone_items", 0))
        renamed = [op for op in entry.get("renames", []) if not op.get("error")]
        if entry.get("is_undone"):
            return 0, len(renamed)
        return len(renamed), 0

    def _state_text(self, entry: Dict[str, Any]) -> str:
        applied, undone = self._counts(entry)
        if undone and applied:
            return f"Partial ({undone}/{applied + undone} undone)"
        if undone:
            return "Undone"
        return "Applied"

    # ------------------------------------------------------------------
    # Table population / selection model
    # ------------------------------------------------------------------

    def _add_row(self, ts: str, kind_label: str, summary: str, kind: str, undo_id: Any) -> None:
        row_pos = self.summary_table.rowCount()
        self.summary_table.insertRow(row_pos)
        ts_item = QTableWidgetItem(ts)
        ts_item.setData(Qt.ItemDataRole.UserRole, (kind, undo_id))
        self.summary_table.setItem(row_pos, 0, ts_item)
        self.summary_table.setItem(row_pos, 1, QTableWidgetItem(kind_label))
        self.summary_table.setItem(row_pos, 2, QTableWidgetItem(summary))

    @staticmethod
    def _group_data_edits(edits: List[Dict[str, Any]]) -> List[Any]:
        """Collapse shared-group rows into one display item per group.

        Returns items in first-occurrence order: ("single", edit) for
        NULL-group rows and 1-row groups, ("group", group_id, members)
        for groups of 2+. Grouping preserves the caller's iteration
        order exactly — it only collapses, never re-sorts — so the
        existing display order is unchanged.
        """
        groups: Dict[str, List[Dict[str, Any]]] = {}
        order: List[Any] = []
        for edit in edits:
            gid = edit.get("undo_group_id")
            if not gid:
                order.append(("single", edit))
                continue
            if gid not in groups:
                groups[gid] = []
                order.append(("group", gid))
            groups[gid].append(edit)
        items: List[Any] = []
        for item in order:
            if item[0] == "single":
                items.append(item)
            else:
                members = groups[item[1]]
                if len(members) == 1:
                    items.append(("single", members[0]))
                else:
                    items.append(("group", item[1], members))
        return items

    def populate_summary_table(self) -> None:
        self.summary_table.setRowCount(0)
        # Entries arrive chronological (oldest first); display newest first.
        # The selection model is id-based: each row carries (kind, undo_id),
        # never a list index, so undo can never address the wrong row.
        for entry in reversed(self.history_data):
            batch_id = entry.get("id")
            num_files = len(entry.get("renames", []))
            summary = f"{num_files} file(s)"
            state = self._state_text(entry)
            if state != "Applied":
                summary += f" — {state}"
            self._add_row(
                self._format_ts(entry.get("timestamp")),
                "Rename batch",
                summary,
                KIND_BATCH,
                batch_id,
            )
        for item in self._group_data_edits(list(reversed(self.data_edits))):
            if item[0] == "single":
                edit = item[1]
                summary = f"{edit.get('actor', '?')}: {edit.get('operation', '?')} → {edit.get('target', '?')}"
                if edit.get("is_undone"):
                    summary += " — undone"
                self._add_row(
                    self._format_ts(edit.get("created_at")),
                    "Data edit",
                    summary,
                    KIND_DATA_EDIT,
                    edit.get("id"),
                )
            else:
                _, gid, members = item
                undone = sum(1 for m in members if m.get("is_undone"))
                summary = f"{members[0].get('actor', '?')}: {len(members)} edits (grouped)"
                if undone == len(members):
                    summary += " — undone"
                elif undone:
                    summary += f" — Partial ({undone}/{len(members)} undone)"
                self._add_row(
                    self._format_ts(members[0].get("created_at")),
                    "Data edit group",
                    summary,
                    KIND_DATA_EDIT_GROUP,
                    gid,
                )

    def refresh(
        self,
        history_data: List[Dict[str, Any]],
        data_edits: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Reload with fresh history data (e.g. after an external mutation).

        Read-only view: safe to call while the dialog is open. The selection
        is preserved by (kind, id) so the action buttons keep addressing it.
        """
        current = self._selection_key()
        self.history_data = history_data
        self.data_edits = list(data_edits or [])
        self.populate_summary_table()
        if current[0] is not None:
            self._select_key(*current)

    def _select_key(self, kind: str, undo_id: Any) -> None:
        for row in range(self.summary_table.rowCount()):
            item = self.summary_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == (kind, undo_id):
                self.summary_table.selectRow(row)
                return

    def _entry_for(self, kind: Any, undo_id: Any) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """Return (kind, entry) for a selection-model key; (None, None) when unknown.

        Group rows resolve to a synthetic entry carrying the member rows;
        the undo path acts on the whole group, never one member.
        """
        if kind == KIND_BATCH and isinstance(undo_id, int):
            for entry in self.history_data:
                if entry.get("id") == undo_id:
                    return kind, entry
        elif kind == KIND_DATA_EDIT and isinstance(undo_id, int):
            for edit in self.data_edits:
                if edit.get("id") == undo_id:
                    return kind, edit
        elif kind == KIND_DATA_EDIT_GROUP and isinstance(undo_id, str):
            members = [e for e in self.data_edits if e.get("undo_group_id") == undo_id]
            if len(members) >= 2:
                return kind, {"group_id": undo_id, "edits": members}
        return None, None

    def _selection_key(self) -> Tuple[Optional[str], Any]:
        item = self.summary_table.item(self.summary_table.currentRow(), 0)
        if item is None:
            return None, None
        key = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(key, tuple) or len(key) != 2:
            return None, None
        return key[0], key[1]

    # ------------------------------------------------------------------
    # Details panes
    # ------------------------------------------------------------------

    def _batch_details_html(self, entry: Dict[str, Any]) -> str:
        details_lines = [f"<b>Timestamp:</b> {entry.get('timestamp', 'N/A')}<br>"]
        for op in entry.get("renames", []):
            suffix = " <i>(undone)</i>" if op.get("undo_state") == "undone" else ""
            identity = f" <i>({op['clip_id']})</i>" if op.get("clip_id") else ""
            details_lines.append(
                f"<code>{os.path.basename(op.get('src', '?'))}</code> → "
                f"<code>{os.path.basename(op.get('dst', '?'))}</code>{identity}{suffix}<br>"
            )

        applied, undone = self._counts(entry)
        if applied == 0 and undone:
            details_lines.append("<br><i>Every file in this batch has been undone.</i>")
        elif undone:
            details_lines.append(
                f"<br><i>{undone} of {applied + undone} file(s) are undone; the rest are still renamed.</i>"
            )
        return "".join(details_lines)

    def _data_edit_details_html(self, edit: Dict[str, Any]) -> str:
        lines = [
            f"<b>Data edit #{edit.get('id')}</b><br>",
            f"<b>Operation:</b> {edit.get('operation', 'N/A')}<br>",
            f"<b>Target:</b> <code>{edit.get('target', 'N/A')}</code><br>",
            f"<b>Actor:</b> {edit.get('actor', 'N/A')}<br>",
            f"<b>Summary:</b> {edit.get('summary', '')}<br>",
        ]
        forward = edit.get("forward")
        if isinstance(forward, dict) and forward:
            lines.append(f"<b>Applied:</b> <code>{json.dumps(forward, ensure_ascii=False)}</code><br>")
        if edit.get("is_undone"):
            lines.append("<br><i>This data edit has already been undone.</i>")
        return "".join(lines)

    def _data_edit_group_details_html(self, entry: Dict[str, Any]) -> str:
        members = entry.get("edits", [])
        undone = sum(1 for m in members if m.get("is_undone"))
        lines = [
            f"<b>Data-edit group ({len(members)} edits)</b><br>",
            f"<b>Actor:</b> {members[0].get('actor', 'N/A') if members else 'N/A'}<br>",
        ]
        for edit in members:
            suffix = " <i>(undone)</i>" if edit.get("is_undone") else ""
            lines.append(
                f"#{edit.get('id')} {edit.get('operation', '?')} → <code>{edit.get('target', '?')}</code>{suffix}<br>"
            )
        if undone == len(members) and members:
            lines.append("<br><i>Every edit in this group has been undone.</i>")
        elif undone:
            lines.append(
                f"<br><i>{undone} of {len(members)} edit(s) are undone; undoing the group reverts the rest.</i>"
            )
        else:
            lines.append("<br><i>Undoing this group reverts all of its edits as one step.</i>")
        return "".join(lines)

    def _set_actions_for(self, kind: Optional[str], entry: Optional[Dict[str, Any]]) -> None:
        if entry is None or kind is None:
            self.undo_button.setEnabled(False)
            self.reapply_button.setEnabled(False)
            return
        if kind == KIND_BATCH:
            applied, undone = self._counts(entry)
            self.undo_button.setEnabled(applied > 0)
            self.reapply_button.setEnabled(undone > 0 and self.reapply_callback is not None)
        elif kind == KIND_DATA_EDIT_GROUP:
            # Group undo acts on the whole group; re-apply stays batch-only,
            # exactly as for single data edits.
            members = entry.get("edits", [])
            self.undo_button.setEnabled(any(not m.get("is_undone") for m in members))
            self.reapply_button.setEnabled(False)
        else:  # data edits have no re-apply; undo is all-or-nothing per edit
            self.undo_button.setEnabled(not entry.get("is_undone"))
            self.reapply_button.setEnabled(False)

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    @Slot()
    def on_history_select(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            self.details_text.clear()
            self._set_actions_for(None, None)
            return

        kind, undo_id = self._selection_key()
        found_kind, entry = self._entry_for(kind, undo_id)
        if entry is None or found_kind is None:
            danger = active_tokens().ACCENT_DANGER
            self.details_text.setHtml(f"<font color='{danger}'>Error: Invalid history entry.</font>")
            self._set_actions_for(None, None)
            return

        if found_kind == KIND_BATCH:
            self.details_text.setHtml(self._batch_details_html(entry))
        elif found_kind == KIND_DATA_EDIT_GROUP:
            self.details_text.setHtml(self._data_edit_group_details_html(entry))
        else:
            self.details_text.setHtml(self._data_edit_details_html(entry))

        self._set_actions_for(found_kind, entry)

    @Slot()
    def on_undo_clicked(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            return

        kind, undo_id = self._selection_key()
        found_kind, entry = self._entry_for(kind, undo_id)
        if entry is None or found_kind is None:
            return

        if found_kind == KIND_DATA_EDIT:
            noun = f"data edit #{undo_id} ({entry.get('operation', '?')})"
        elif found_kind == KIND_DATA_EDIT_GROUP:
            noun = f"data-edit group ({len(entry.get('edits', []))} edits)"
        else:
            noun = f"batch #{undo_id}"
        reply = QMessageBox.question(
            self,
            "Confirm Undo",
            f"Are you sure you want to undo this {noun}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.undo_callback(undo_id, found_kind)
            self.accept()

    @Slot()
    def on_reapply_clicked(self) -> None:
        """Re-applies the undone part of the selected batch (confirm-gated).

        Batches only — data edits carry no forward replay. The files may
        have changed since the undo, so this is deliberately a separate,
        explicit action rather than a silent redo.
        """
        selected_items = self.summary_table.selectedItems()
        if not selected_items or self.reapply_callback is None:
            return

        kind, undo_id = self._selection_key()
        found_kind, entry = self._entry_for(kind, undo_id)
        if entry is None or found_kind != KIND_BATCH:
            return
        _, undone = self._counts(entry)

        reply = QMessageBox.question(
            self,
            "Confirm Re-apply",
            f"Re-apply this batch? {undone} file(s) will be renamed again.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.reapply_callback(undo_id)
            self.accept()

"""history_dialog.py — Interactive rename history browser and batch rollback dialog."""

from __future__ import annotations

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


class RenameHistoryDialog(DSDialog):
    """Browses previous batch operations with detailed diffs and rollback capabilities."""

    def __init__(
        self,
        history_data: List[Dict[str, Any]],
        undo_callback: Callable[[int], Any],  # receives the batch id, not a list index
        reapply_callback: Optional[Callable[[int], Any]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(
            title="Rename History & Undo",
            subtitle=f"{len(history_data)} batch(es) recorded",
            icon_name="history",
            parent=parent,
        )
        self.setMinimumSize(750, 550)
        self.history_data = history_data
        self.undo_callback = undo_callback
        self.reapply_callback = reapply_callback

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.content_layout.addWidget(splitter, 1)

        summary_container = QWidget()
        summary_layout = QVBoxLayout(summary_container)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_title = QLabel("Rename Batches")
        summary_title.setProperty("class", "section-title")
        summary_layout.addWidget(summary_title)
        self.summary_table = QTableWidget()
        self.summary_table.setColumnCount(3)
        self.summary_table.setHorizontalHeaderLabels(["Date & Time", "# Files", "State"])
        self.summary_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.summary_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.summary_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.summary_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.summary_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.summary_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.summary_table.verticalHeader().setVisible(False)
        summary_layout.addWidget(self.summary_table)
        splitter.addWidget(summary_container)

        details_container = QWidget()
        details_layout = QVBoxLayout(details_container)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_title = QLabel("Batch Details")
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
        self.undo_button = DSButton(
            "Undo Selected Batch", variant="danger", icon_name="undo", callback=self.on_undo_clicked
        )
        self.undo_button.setEnabled(False)
        self.footer_layout.insertWidget(1, self.undo_button)
        self.add_action_button("Close", callback=self.reject)

        self.summary_table.itemSelectionChanged.connect(self.on_history_select)

        self.populate_summary_table()
        if self.summary_table.rowCount() > 0:
            self.summary_table.selectRow(0)

    def populate_summary_table(self) -> None:
        self.summary_table.setRowCount(0)
        # Entries arrive chronological (oldest first); display newest first.
        # The selection model is batch-id based: each row carries its stable
        # batch id, never a list index, so undo can never address the wrong batch.
        for entry in reversed(self.history_data):
            batch_id = entry.get("id")
            try:
                ts_obj = datetime.fromisoformat(entry["timestamp"])
                ts_str = ts_obj.strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, TypeError):
                ts_str = entry.get("timestamp", "Invalid Date")

            num_files = len(entry.get("renames", []))

            row_pos = self.summary_table.rowCount()
            self.summary_table.insertRow(row_pos)

            ts_item = QTableWidgetItem(ts_str)
            ts_item.setData(Qt.ItemDataRole.UserRole, batch_id)
            self.summary_table.setItem(row_pos, 0, ts_item)
            self.summary_table.setItem(row_pos, 1, QTableWidgetItem(str(num_files)))
            self.summary_table.setItem(row_pos, 2, QTableWidgetItem(self._state_text(entry)))

    def refresh(self, history_data: List[Dict[str, Any]]) -> None:
        """Reload with fresh history data (e.g. after an external mutation).

        Read-only view: safe to call while the dialog is open. The selection is
        preserved by batch id so the action buttons keep addressing it.
        """
        current = None
        if self.summary_table.rowCount():
            item = self.summary_table.item(self.summary_table.currentRow(), 0)
            if item is not None:
                current = item.data(Qt.ItemDataRole.UserRole)
        self.history_data = history_data
        self.populate_summary_table()
        if current is not None:
            self._select_batch_id(current)

    def _select_batch_id(self, batch_id: Any) -> None:
        for row in range(self.summary_table.rowCount()):
            item = self.summary_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == batch_id:
                self.summary_table.selectRow(row)
                return

    def _entry_for_batch_id(self, batch_id: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(batch_id, int):
            return None
        for entry in self.history_data:
            if entry.get("id") == batch_id:
                return entry
        return None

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

    def _set_actions_for(self, entry: Optional[Dict[str, Any]]) -> None:
        applied, undone = self._counts(entry) if entry is not None else (0, 0)
        self.undo_button.setEnabled(applied > 0)
        self.reapply_button.setEnabled(undone > 0 and self.reapply_callback is not None)

    @Slot()
    def on_history_select(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            self.details_text.clear()
            self._set_actions_for(None)
            return

        history_index_item = self.summary_table.item(self.summary_table.currentRow(), 0)
        if not history_index_item:
            return

        batch_id = history_index_item.data(Qt.ItemDataRole.UserRole)
        entry = self._entry_for_batch_id(batch_id)
        if entry is None:
            danger = active_tokens().ACCENT_DANGER
            self.details_text.setHtml(f"<font color='{danger}'>Error: Invalid batch.</font>")
            self._set_actions_for(None)
            return

        details_lines = [f"<b>Timestamp:</b> {entry.get('timestamp', 'N/A')}<br>"]
        for op in entry.get("renames", []):
            suffix = " <i>(undone)</i>" if op.get("undo_state") == "undone" else ""
            details_lines.append(
                f"<code>{os.path.basename(op.get('src', '?'))}</code> → "
                f"<code>{os.path.basename(op.get('dst', '?'))}</code>{suffix}<br>"
            )

        applied, undone = self._counts(entry)
        if applied == 0 and undone:
            details_lines.append("<br><i>Every file in this batch has been undone.</i>")
        elif undone:
            details_lines.append(
                f"<br><i>{undone} of {applied + undone} file(s) are undone; the rest are still renamed.</i>"
            )

        self._set_actions_for(entry)
        self.details_text.setHtml("".join(details_lines))

    @Slot()
    def on_undo_clicked(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            return

        history_index_item = self.summary_table.item(self.summary_table.currentRow(), 0)
        batch_id = history_index_item.data(Qt.ItemDataRole.UserRole)
        if self._entry_for_batch_id(batch_id) is None:
            return

        reply = QMessageBox.question(
            self,
            "Confirm Undo",
            "Are you sure you want to undo this batch?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.undo_callback(batch_id)
            self.accept()

    @Slot()
    def on_reapply_clicked(self) -> None:
        """Re-applies the undone part of the selected batch (confirm-gated).

        The files may have changed since the undo, so this is deliberately a
        separate, explicit action rather than a silent redo.
        """
        selected_items = self.summary_table.selectedItems()
        if not selected_items or self.reapply_callback is None:
            return

        history_index_item = self.summary_table.item(self.summary_table.currentRow(), 0)
        batch_id = history_index_item.data(Qt.ItemDataRole.UserRole)
        entry = self._entry_for_batch_id(batch_id)
        if entry is None:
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
            self.reapply_callback(batch_id)
            self.accept()

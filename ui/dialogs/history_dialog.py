"""history_dialog.py — Interactive rename history browser and batch rollback dialog."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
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


class RenameHistoryDialog(QDialog):
    """Browses previous batch operations with detailed diffs and rollback capabilities."""

    def __init__(
        self,
        history_data: List[Dict[str, Any]],
        undo_callback: Callable[[int], Any],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rename History & Undo")
        self.setMinimumSize(750, 550)
        self.history_data = history_data
        self.undo_callback = undo_callback

        main_layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        main_layout.addWidget(splitter, 1)

        summary_container = QWidget()
        summary_layout = QVBoxLayout(summary_container)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.addWidget(QLabel("<b>Rename Batches:</b>"))
        self.summary_table = QTableWidget()
        self.summary_table.setColumnCount(2)
        self.summary_table.setHorizontalHeaderLabels(["Date & Time", "# Files"])
        self.summary_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.summary_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.summary_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.summary_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.summary_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.summary_table.verticalHeader().setVisible(False)
        summary_layout.addWidget(self.summary_table)
        splitter.addWidget(summary_container)

        details_container = QWidget()
        details_layout = QVBoxLayout(details_container)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.addWidget(QLabel("<b>Batch Details:</b>"))
        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        details_layout.addWidget(self.details_text)
        splitter.addWidget(details_container)
        splitter.setSizes([250, 500])

        self.button_box = QDialogButtonBox()
        self.undo_button = self.button_box.addButton("Undo Selected Batch", QDialogButtonBox.ButtonRole.ActionRole)
        self.undo_button.setEnabled(False)
        self.button_box.addButton(QDialogButtonBox.StandardButton.Close)
        main_layout.addWidget(self.button_box)

        self.button_box.rejected.connect(self.reject)
        self.undo_button.clicked.connect(self.on_undo_clicked)
        self.summary_table.itemSelectionChanged.connect(self.on_history_select)

        self.populate_summary_table()
        if self.summary_table.rowCount() > 0:
            self.summary_table.selectRow(0)

    def populate_summary_table(self) -> None:
        self.summary_table.setRowCount(0)
        for idx, entry in enumerate(reversed(self.history_data)):
            original_index = len(self.history_data) - 1 - idx
            try:
                ts_obj = datetime.fromisoformat(entry['timestamp'])
                ts_str = ts_obj.strftime('%Y-%m-%d %H:%M:%S')
            except (ValueError, TypeError):
                ts_str = entry.get('timestamp', "Invalid Date")

            num_files = len(entry.get('renames', []))

            row_pos = self.summary_table.rowCount()
            self.summary_table.insertRow(row_pos)

            ts_item = QTableWidgetItem(ts_str)
            ts_item.setData(Qt.ItemDataRole.UserRole, original_index)
            self.summary_table.setItem(row_pos, 0, ts_item)
            self.summary_table.setItem(row_pos, 1, QTableWidgetItem(str(num_files)))

    @Slot()
    def on_history_select(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            self.details_text.clear()
            self.undo_button.setEnabled(False)
            return

        history_index_item = self.summary_table.item(self.summary_table.currentRow(), 0)
        if not history_index_item:
            return

        history_index = history_index_item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(history_index, int) or not (0 <= history_index < len(self.history_data)):
            self.details_text.setHtml("<font color='red'>Error: Invalid index.</font>")
            self.undo_button.setEnabled(False)
            return

        entry = self.history_data[history_index]
        details_lines = [f"<b>Timestamp:</b> {entry.get('timestamp', 'N/A')}<br>"]
        for op in entry.get('renames', []):
            details_lines.append(
                f"<code>{os.path.basename(op.get('src', '?'))}</code> → <code>{os.path.basename(op.get('dst', '?'))}</code><br>"
            )

        self.details_text.setHtml("".join(details_lines))
        self.undo_button.setEnabled(True)

    @Slot()
    def on_undo_clicked(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            return

        history_index_item = self.summary_table.item(self.summary_table.currentRow(), 0)
        history_index = history_index_item.data(Qt.ItemDataRole.UserRole)

        reply = QMessageBox.question(
            self,
            "Confirm Undo",
            "Are you sure you want to undo this batch?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.undo_callback(history_index)
            self.accept()

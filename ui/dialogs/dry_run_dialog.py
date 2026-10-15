"""dry_run_dialog.py — Preview dialog simulating planned renames with collision highlights and CSV export."""

from __future__ import annotations

import csv
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class RenamePlanDialog(QDialog):
    """Dry-run preview table displaying candidate renames, collision indicators, and CSV export."""

    def __init__(self, plan: List[Dict[str, Any]], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dry-Run Rename Plan")
        self.setMinimumSize(900, 500)
        self.plan = plan
        self.execute_plan = False

        layout = QVBoxLayout(self)
        summary_label = QLabel(self._build_summary_html())
        summary_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(summary_label)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Original", "Proposed", "Status", "Destination Path"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)
        self.populate_table()

        button_box = QDialogButtonBox()
        self.export_btn = button_box.addButton("Export Plan", QDialogButtonBox.ButtonRole.ActionRole)
        self.rename_now_btn = button_box.addButton("Rename Now", QDialogButtonBox.ButtonRole.AcceptRole)
        button_box.addButton(QDialogButtonBox.StandardButton.Close)
        layout.addWidget(button_box)

        self.export_btn.clicked.connect(self.export_plan)
        self.rename_now_btn.clicked.connect(self._accept_and_execute)
        button_box.rejected.connect(self.reject)

    def _build_summary_html(self) -> str:
        total = len(self.plan)
        will = sum(1 for p in self.plan if p['status'].startswith('will-rename'))
        unchanged = sum(1 for p in self.plan if p['status'] == 'unchanged')
        exists = sum(1 for p in self.plan if 'exists' in p['status'])
        dup = sum(1 for p in self.plan if 'duplicate-name' in p['status'])
        return (
            f"<b>Total:</b> {total} &nbsp; | &nbsp; <b>Will Rename:</b> {will} &nbsp; | &nbsp; "
            f"<b>Unchanged:</b> {unchanged} &nbsp; | &nbsp; <b>Exists:</b> {exists} &nbsp; | &nbsp; "
            f"<b>Duplicates:</b> {dup}"
        )

    def populate_table(self) -> None:
        self.table.setRowCount(0)
        for entry in self.plan:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(entry['original_name']))
            self.table.setItem(row, 1, QTableWidgetItem(entry['proposed_name']))
            status_item = QTableWidgetItem(entry['status'])
            if entry['status'] == 'unchanged':
                status_item.setForeground(QColor('#888888'))
            elif 'exists' in entry['status'] or 'duplicate' in entry['status']:
                status_item.setForeground(QColor('#c0392b'))
            else:
                status_item.setForeground(QColor('#27ae60'))
            self.table.setItem(row, 2, status_item)
            self.table.setItem(row, 3, QTableWidgetItem(entry['dst_path']))

    def export_plan(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Rename Plan", "rename_plan.csv", "CSV Files (*.csv);;All Files (*.*)"
        )
        if not path:
            return
        try:
            with open(path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["row", "original", "proposed", "status", "src_path", "dst_path"])
                for p in self.plan:
                    writer.writerow(
                        [p['row'], p['original_name'], p['proposed_name'], p['status'], p['src_path'], p['dst_path']]
                    )
            QMessageBox.information(self, "Export", "Plan exported successfully.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", f"Could not export plan: {e}")

    def _accept_and_execute(self) -> None:
        self.execute_plan = True
        self.accept()

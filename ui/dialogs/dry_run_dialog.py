"""dry_run_dialog.py — Preview dialog simulating planned renames with collision highlights and CSV export."""

from __future__ import annotations

import csv
import os
from typing import Optional

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QHeaderView,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from design_system import DSButton, DSDialog, get_icon
from design_system.tokens import active_tokens
from rename_engine import RenamePlan


class RenamePlanDialog(DSDialog):
    """Dry-run preview table displaying candidate renames, collision indicators, and CSV export."""

    def __init__(self, plan: RenamePlan, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            title="Dry-run rename plan",
            subtitle=self._build_summary_text(plan),
            icon_name="preview",
            parent=parent,
        )
        self.set_preferred_size(920, 540)
        self.setMinimumSize(780, 440)
        self.plan = plan
        self.execute_plan = False

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Original", "Proposed", "Status", "Destination path"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.content_layout.addWidget(self.table, 1)
        self.populate_table()

        # Footer: export on the left, commit action on the far right
        self.export_btn = DSButton("Export plan", variant="ghost", icon_name="folder", callback=self.export_plan)
        self.footer_layout.insertWidget(0, self.export_btn)
        self.add_action_button("Close", callback=self.reject)
        self.rename_now_btn = self.add_action_button(
            "Rename files", variant="commit", callback=self._accept_and_execute
        )
        self.rename_now_btn.set_vector_icon("rename")
        self.rename_now_btn.setFocus()

    @staticmethod
    def _build_summary_text(plan: RenamePlan) -> str:
        return (
            f"Total: {plan.total_count} · Will rename: {len(plan.will_rename_items)} "
            f"· Unchanged: {plan.unchanged_count} · Exists: {plan.exists_count} "
            f"· Missing: {plan.missing_count} · Duplicates: {plan.duplicate_count}"
        )

    def populate_table(self) -> None:
        self.table.setRowCount(0)
        tokens = active_tokens()
        muted = QColor(tokens.TEXT_MUTED)
        danger = QColor(tokens.ACCENT_DANGER)
        commit = QColor(tokens.ACCENT_COMMIT)
        for entry in self.plan.items:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(entry.original_name))
            self.table.setItem(row, 1, QTableWidgetItem(entry.proposed_name))
            status_item = QTableWidgetItem(entry.status)
            icon_map = {"will-rename": "check_circle", "missing": "close", "exists": "info", "unchanged": "dot"}
            if entry.status in icon_map:
                status_item.setIcon(get_icon(icon_map[entry.status], size=14))
            if entry.status == "unchanged":
                status_item.setForeground(muted)
            elif "missing" in entry.status:
                status_item.setForeground(danger)
            elif "exists" in entry.status or "duplicate" in entry.status:
                status_item.setForeground(danger)
            else:
                status_item.setForeground(commit)
            self.table.setItem(row, 2, status_item)
            self.table.setItem(row, 3, QTableWidgetItem(os.path.normpath(entry.dst_path)))

    def export_plan(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Rename Plan", "rename_plan.csv", "CSV Files (*.csv);;All Files (*.*)"
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["row", "original", "proposed", "status", "src_path", "dst_path"])
                for idx, item in enumerate(self.plan.items):
                    writer.writerow(
                        [idx, item.original_name, item.proposed_name, item.status, item.src_path, item.dst_path]
                    )
            QMessageBox.information(self, "Export", "Plan exported successfully.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", f"Could not export plan: {e}")

    def _accept_and_execute(self) -> None:
        self.execute_plan = True
        self.accept()

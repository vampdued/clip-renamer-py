"""summary_dialog.py — Post-execution summary dialog reporting batch rename metrics, issues, and CSV export."""

from __future__ import annotations

import csv
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QMessageBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class RenameSummaryDialog(QDialog):
    """Post-execution modal reporting detailed batch statistics and failures."""

    def __init__(self, summary: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Batch Rename Summary")
        self.setMinimumSize(650, 450)
        layout = QVBoxLayout(self)
        header = QLabel("<b>Batch Results</b>")
        layout.addWidget(header)

        # Summary metrics
        metrics_html_parts: List[str] = []

        def row(label: str, value: Any) -> None:
            metrics_html_parts.append(
                f"<tr><td style='padding:2px 8px'><b>{label}</b></td><td style='padding:2px 8px'>{value}</td></tr>"
            )

        row("Total Considered", summary.get('total_considered', 0))
        row("Renamed", summary.get('renamed', 0))
        row("Skipped (unchanged)", summary.get('skipped', 0))
        row("Collisions Resolved", summary.get('collisions', 0))
        row("Safety Adjustments", summary.get('safety_adjustments', 0))
        row("Path Too Long Skips", summary.get('path_too_long_skips', 0))
        row("Errors", summary.get('errors_count', 0))
        metrics_table_html = "<table>" + "".join(metrics_html_parts) + "</table>"
        metrics_label = QLabel(metrics_table_html)
        metrics_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(metrics_label)

        # Detailed list
        details_label = QLabel("<b>Details</b>")
        layout.addWidget(details_label)
        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        layout.addWidget(self.details_text, 1)

        lines: List[str] = []
        for op in summary.get('operations', []):
            status = op.get('status', '')
            src = op.get('original_name', '?')
            dst = op.get('new_name', '')
            if dst:
                lines.append(f"{src} -> {dst} [{status}]")
            else:
                lines.append(f"{src} [{status}]")
        if summary.get('errors'):
            lines.append("\nErrors:")
            for err in summary['errors']:
                lines.append(f"  * {err}")
        self.details_text.setPlainText("\n".join(lines))

        # Buttons
        button_box = QDialogButtonBox()
        self.copy_btn = button_box.addButton("Copy Summary", QDialogButtonBox.ButtonRole.ActionRole)
        self.export_btn = button_box.addButton("Export CSV", QDialogButtonBox.ButtonRole.ActionRole)
        button_box.addButton(QDialogButtonBox.StandardButton.Close)
        layout.addWidget(button_box)

        self.copy_btn.clicked.connect(lambda: self._copy_summary(summary))
        self.export_btn.clicked.connect(lambda: self._export_csv(summary))
        button_box.rejected.connect(self.reject)

    def _copy_summary(self, summary: Dict[str, Any]) -> None:
        cb = QApplication.clipboard()
        cb.setText(self.details_text.toPlainText())
        self.copy_btn.setText("Copied!")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("Copy Summary"))

    def _export_csv(self, summary: Dict[str, Any]) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Rename Results", "rename_results.csv", "CSV Files (*.csv);;All Files (*.*)"
        )
        if not path:
            return
        try:
            with open(path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["original_name", "new_name", "status", "src_path", "dst_path"])
                for op in summary.get('operations', []):
                    writer.writerow(
                        [
                            op.get('original_name', ''),
                            op.get('new_name', ''),
                            op.get('status', ''),
                            op.get('src', ''),
                            op.get('dst', ''),
                        ]
                    )
            QMessageBox.information(self, "Export", "Results exported.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", f"Could not export results: {e}")

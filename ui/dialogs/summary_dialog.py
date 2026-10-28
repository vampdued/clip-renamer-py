"""summary_dialog.py — Post-execution summary dialog reporting batch rename metrics, issues, and CSV export."""

from __future__ import annotations

import csv
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QLabel,
    QMessageBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from design_system import DSDialog


class RenameSummaryDialog(DSDialog):
    """Post-execution modal reporting detailed batch statistics and failures."""

    def __init__(self, summary: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        renamed = summary.get("renamed", 0)
        skipped = summary.get("skipped", 0)
        errors = summary.get("errors_count", 0)
        err_label = "1 error" if errors == 1 else f"{errors} errors"
        super().__init__(
            title="Batch Rename Summary",
            subtitle=f"{renamed} renamed · {skipped} skipped · {err_label}",
            icon_name="check_square",
            parent=parent,
        )
        self.set_preferred_size(650, 450)
        self.setMinimumSize(560, 380)

        # Summary metrics
        metrics_html_parts: List[str] = []

        def row(label: str, value: Any) -> None:
            metrics_html_parts.append(
                f"<tr><td style='padding:2px 10px 2px 0'>{label}</td>"
                f"<td style='padding:2px 10px'><b>{value}</b></td></tr>"
            )

        row("Total Considered", summary.get("total_considered", 0))
        row("Renamed", summary.get("renamed", 0))
        row("Skipped (unchanged)", summary.get("skipped", 0))
        row("Collisions Resolved", summary.get("collisions", 0))
        row("Safety Adjustments", summary.get("safety_adjustments", 0))
        row("Path Too Long Skips", summary.get("path_too_long_skips", 0))
        row("Errors", summary.get("errors_count", 0))

        metrics_card = QFrame()
        metrics_card.setProperty("class", "panel-inset")
        card_layout = QVBoxLayout(metrics_card)
        card_layout.setContentsMargins(14, 10, 14, 10)
        metrics_label = QLabel("<table>" + "".join(metrics_html_parts) + "</table>")
        metrics_label.setTextFormat(Qt.TextFormat.RichText)
        card_layout.addWidget(metrics_label)
        self.content_layout.addWidget(metrics_card)

        # Detailed list
        details_label = QLabel("Details")
        details_label.setProperty("class", "section-title")
        self.content_layout.addWidget(details_label)

        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        self.content_layout.addWidget(self.details_text, 1)

        lines: List[str] = []
        for op in summary.get("operations", []):
            status = op.get("status", "")
            src = op.get("original_name", "?")
            dst = op.get("new_name", "")
            if dst:
                lines.append(f"{src} -> {dst} [{status}]")
            else:
                lines.append(f"{src} [{status}]")
        if summary.get("errors"):
            lines.append("\nErrors:")
            for err in summary["errors"]:
                lines.append(f"  * {err}")
        self.details_text.setPlainText("\n".join(lines))

        # Footer actions
        self.copy_btn = self.add_action_button(
            "Copy Summary", variant="ghost", callback=lambda: self._copy_summary(summary)
        )
        self.copy_btn.set_vector_icon("copy")
        self.export_btn = self.add_action_button("Export CSV", callback=lambda: self._export_csv(summary))
        self.export_btn.set_vector_icon("folder")
        self.add_action_button("Close", callback=self.reject)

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
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["original_name", "new_name", "status", "src_path", "dst_path"])
                for op in summary.get("operations", []):
                    writer.writerow(
                        [
                            op.get("original_name", ""),
                            op.get("new_name", ""),
                            op.get("status", ""),
                            op.get("src", ""),
                            op.get("dst", ""),
                        ]
                    )
            QMessageBox.information(self, "Export", "Results exported.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", f"Could not export results: {e}")

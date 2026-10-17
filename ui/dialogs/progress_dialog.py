"""progress_dialog.py — Modal progress dialog with animated percentage and elided file names."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from design_system import DSButton


class ProcessingDialog(QDialog):
    """Modal progress dialog for batch file operations and probe jobs."""

    cancelled = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Processing Files")
        self.setModal(True)
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        self.count_label = QLabel("Preparing to process files...")
        self.count_label.setProperty("class", "section-title")

        self.filename_label = QLabel("...")
        self.filename_label.setProperty("class", "hint-label")

        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p% (%v/%m)")
        self.progress_bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress_bar.setFixedHeight(26)
        self.progress_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.progress_bar.setObjectName("FileLoadProgressBar")

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        self.cancel_button = DSButton("Cancel", callback=self.reject)
        footer.addWidget(self.cancel_button)

        layout.addWidget(self.count_label)
        layout.addWidget(self.filename_label)
        layout.addWidget(self.progress_bar)
        layout.addLayout(footer)

        self.rejected.connect(self.cancelled.emit)

    def update_progress(self, value: int, total: int, filename: str) -> None:
        total = max(total, 1)
        completed = max(0, min(value - 1, total))
        if self.progress_bar.maximum() != total:
            self.progress_bar.setMaximum(total)
            self.progress_bar.setMinimum(0)
        if self.progress_bar.value() != completed:
            self.progress_bar.setValue(completed)
        percent = (completed / total) * 100 if total else 0
        self.progress_bar.setFormat(f"{percent:0.1f}% ({completed}/{total})")
        self.count_label.setText(f"Processing file {min(value, total)} of {total}:")
        font_metrics = self.filename_label.fontMetrics()
        elided_text = font_metrics.elidedText(filename, Qt.TextElideMode.ElideMiddle, self.filename_label.width() - 10)
        self.filename_label.setText(elided_text)
        self.filename_label.setToolTip(filename)

"""progress_dialog.py — Modal progress dialog with animated percentage and elided file names."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)


class ProcessingDialog(QDialog):
    """Modal progress dialog for batch file operations and probe jobs."""

    cancelled = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Processing Files")
        self.setModal(True)
        self.setMinimumWidth(450)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        self.count_label = QLabel("Preparing to process files...")
        self.filename_label = QLabel("...")

        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p% (%v/%m)")
        self.progress_bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress_bar.setFixedHeight(26)
        self.progress_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.progress_bar.setObjectName("FileLoadProgressBar")

        button_box = QDialogButtonBox()
        self.cancel_button = button_box.addButton(QDialogButtonBox.StandardButton.Cancel)

        layout.addWidget(self.count_label)
        layout.addWidget(self.filename_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(button_box)

        self.cancel_button.clicked.connect(self.reject)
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
        self.count_label.setText(f"<b>Processing file {min(value, total)} of {total}:</b>")
        font_metrics = self.filename_label.fontMetrics()
        elided_text = font_metrics.elidedText(filename, Qt.TextElideMode.ElideMiddle, self.filename_label.width() - 10)
        self.filename_label.setText(elided_text)
        self.filename_label.setToolTip(filename)

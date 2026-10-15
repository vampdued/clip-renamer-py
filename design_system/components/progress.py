"""design_system.components.progress — Reusable DSProgressBar."""

from __future__ import annotations
from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QProgressBar, QWidget


class DSProgressBar(QProgressBar):
    """High-contrast rounded progress bar with optional smooth status animation."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextVisible(True)
        self.setFormat("%p%")

"""design_system.components.tabs — Reusable DSSegmentedTabs pill controller."""

from __future__ import annotations
from typing import List, Optional
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget

from design_system.icons import get_icon


class DSSegmentedTabs(QFrame):
    """Pill-based segmented control for toggling views or tabbed forms with keyboard support."""

    currentChanged = Signal(int)

    def __init__(self, tabs: Optional[List[str]] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("DSSegmentContainer")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.layout = QHBoxLayout(self)
        self.layout.setContentsMargins(3, 3, 3, 3)
        self.layout.setSpacing(2)

        self._buttons: List[QPushButton] = []
        self._current_index = 0

        if tabs:
            for i, label in enumerate(tabs):
                self.add_tab(label)
            if self._buttons:
                self.set_current_index(0)

    def add_tab(self, label: str):
        idx = len(self._buttons)
        btn = QPushButton(label)
        btn.setObjectName("DSSegmentTab")
        btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        # Explicit size: a button left to its style default would draw a 16 px
        # pixmap at an implementation-defined size.
        btn.setIconSize(QSize(16, 16))
        btn.clicked.connect(lambda: self.set_current_index(idx))
        self._buttons.append(btn)
        self.layout.addWidget(btn)

    def set_tab_icon(self, index: int, icon_name: str, size: int = 16) -> None:
        """Puts a themed vector icon on one tab, rendered at ``size``."""
        if not (0 <= index < len(self._buttons)):
            return
        button = self._buttons[index]
        button.setIconSize(QSize(size, size))
        button.setIcon(get_icon(icon_name, size=size))

    def set_current_index(self, index: int):
        if not (0 <= index < len(self._buttons)):
            return
        self._current_index = index
        for i, btn in enumerate(self._buttons):
            is_active = i == index
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.currentChanged.emit(index)

    def current_index(self) -> int:
        return self._current_index

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            if self._current_index > 0:
                self.set_current_index(self._current_index - 1)
                event.accept()
        elif event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            if self._current_index < len(self._buttons) - 1:
                self.set_current_index(self._current_index + 1)
                event.accept()
        else:
            super().keyPressEvent(event)

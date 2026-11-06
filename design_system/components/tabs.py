"""design_system.components.tabs — Reusable DSSegmentedTabs pill controller."""

from __future__ import annotations
from typing import List, Optional
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget
from design_system.components.focus import DSFocusMixin


class DSSegmentButton(DSFocusMixin, QPushButton):
    """A segment button with the keyboard-only focus ring
    (design-system-polish item 6).

    A plain ``QPushButton`` has no hook for its own ``paintEvent``, so
    the mixin cannot be adopted on the segments as they stand — this
    subclass exists to carry it. Created by ``DSSegmentedTabs.add_tab``.
    """

    def __init__(self, label: str, parent: Optional[QWidget] = None):
        super().__init__(label, parent)
        self._ds_init_margins()

    def paintEvent(self, event):  # noqa: N802 (Qt override)
        super().paintEvent(event)
        painter = QPainter(self)
        self.ds_paint_focus_ring(painter)
        painter.end()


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

        self._buttons: List[DSSegmentButton] = []
        self._current_index = 0

        if tabs:
            for i, label in enumerate(tabs):
                self.add_tab(label)
            if self._buttons:
                self.set_current_index(0)

    def add_tab(self, label: str):
        idx = len(self._buttons)
        btn = DSSegmentButton(label)
        btn.setObjectName("DSSegmentTab")
        btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn.clicked.connect(lambda: self.set_current_index(idx))
        self._buttons.append(btn)
        self.layout.addWidget(btn)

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

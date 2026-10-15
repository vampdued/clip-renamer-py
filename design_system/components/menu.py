"""design_system.components.menu — Reusable DSMenu with vector icons and shortcut alignment."""

from __future__ import annotations
from typing import Optional, Callable
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QMenu, QWidget
from design_system.icons import get_icon


class DSMenu(QMenu):
    """Themed popup and context menu with direct vector icon support."""

    def __init__(self, title: str = "", parent: Optional[QWidget] = None):
        super().__init__(title, parent)

    def add_vector_action(
        self,
        text: str,
        icon_name: Optional[str] = None,
        shortcut: Optional[str] = None,
        callback: Optional[Callable] = None,
    ) -> QAction:
        """Helper to create and add a QAction with a vector SVG icon."""
        action = QAction(text, self)
        if icon_name:
            action.setIcon(get_icon(icon_name, size=16))
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if callback:
            action.triggered.connect(callback)
        self.addAction(action)
        return action

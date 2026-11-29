"""design_system.components.menu — Reusable DSMenu with vector icons and shortcut alignment."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QMenu, QWidget

from clip_renamer.design_system.icons import get_icon, register_icon_target


class DSMenu(QMenu):
    """Themed popup and context menu with direct vector icon support."""

    def __init__(self, title: str = "", parent: QWidget | None = None):
        super().__init__(title, parent)
        # Rounded token popups need a translucent frameless window; the QSS
        # border-radius draws the visible shape.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def add_vector_action(
        self,
        text: str,
        icon_name: str | None = None,
        shortcut: str | None = None,
        callback: Callable | None = None,
    ) -> QAction:
        """Helper to create and add a QAction with a vector SVG icon."""
        action = QAction(text, self)
        if icon_name:
            action.setProperty("vectorIconName", icon_name)
            action.setIcon(get_icon(icon_name, size=16))
            register_icon_target(self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if callback:
            action.triggered.connect(callback)
        self.addAction(action)
        return action

    def refresh_vector_icon(self):
        """Re-tints every vector action icon after a theme switch."""
        for action in self.actions():
            icon_name = action.property("vectorIconName")
            if icon_name:
                action.setIcon(get_icon(icon_name, size=16))
        for submenu in self.findChildren(DSMenu):
            submenu.refresh_vector_icon()

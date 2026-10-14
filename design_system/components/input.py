"""design_system.components.input — Reusable DSLineEdit and DSSearchInput."""
from __future__ import annotations
from typing import Optional
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWidgets import QLineEdit, QWidget
from design_system.icons import get_icon


class DSLineEdit(QLineEdit):
    """Standard modern line edit with optional leading vector icon and clear action."""

    def __init__(
        self,
        placeholder: str = "",
        leading_icon: Optional[str] = None,
        clearable: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        if placeholder:
            self.setPlaceholderText(placeholder)

        self._leading_action: Optional[QAction] = None
        self._clear_action: Optional[QAction] = None

        if leading_icon:
            self.set_leading_icon(leading_icon)

        if clearable:
            self.setClearButtonEnabled(True)

    def set_leading_icon(self, icon_name: str, color_override: Optional[str] = None):
        icon = get_icon(icon_name, color_override=color_override, size=16)
        if self._leading_action:
            self.removeAction(self._leading_action)
        self._leading_action = self.addAction(icon, QLineEdit.ActionPosition.LeadingPosition)


class DSSearchInput(DSLineEdit):
    """Search input with integrated search icon, automatic clear button, and escape key support."""

    searchChanged = Signal(str)

    def __init__(self, placeholder: str = "Search… (Ctrl+F)", parent: Optional[QWidget] = None):
        super().__init__(placeholder=placeholder, leading_icon="search", clearable=True, parent=parent)
        self.textChanged.connect(self.searchChanged.emit)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.clear()
            self.clearFocus()
            event.accept()
        else:
            super().keyPressEvent(event)

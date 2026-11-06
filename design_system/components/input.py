"""design_system.components.input — Reusable DSLineEdit and DSSearchInput."""

from __future__ import annotations
from typing import Optional
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QPainter
from PySide6.QtWidgets import QComboBox, QLineEdit, QWidget
from design_system.components.focus import DSFocusMixin
from design_system.icons import get_icon, register_icon_target
from design_system.tokens import active_tokens


class DSLineEdit(DSFocusMixin, QLineEdit):
    """Standard modern line edit with optional leading vector icon and clear action."""

    def __init__(
        self,
        placeholder: str = "",
        leading_icon: Optional[str] = None,
        clearable: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._ds_init_margins()
        if placeholder:
            self.setPlaceholderText(placeholder)

        self._leading_action: Optional[QAction] = None
        self._clear_action: Optional[QAction] = None
        self._leading_icon_name: Optional[str] = None
        self._leading_icon_color: Optional[str] = None
        self._leading_icon_size: int = 14

        if leading_icon:
            self.set_leading_icon(leading_icon)

        if clearable:
            self.setClearButtonEnabled(True)

    def set_leading_icon(self, icon_name: str, color_override: Optional[str] = None, size: int = 14):
        self._leading_icon_name = icon_name
        self._leading_icon_color = color_override
        self._leading_icon_size = size
        icon = get_icon(icon_name, color_override=color_override, size=size)
        if self._leading_action:
            self.removeAction(self._leading_action)
        self._leading_action = self.addAction(icon, QLineEdit.ActionPosition.LeadingPosition)
        register_icon_target(self)

    def refresh_vector_icon(self):
        """Re-renders the leading icon so it follows the active theme tint."""
        if self._leading_icon_name:
            self.set_leading_icon(
                self._leading_icon_name,
                color_override=self._leading_icon_color,
                size=self._leading_icon_size,
            )

    def _ds_init_margins(self) -> None:
        # Item 5 geometry fix: QLineEdit's sizeHint includes contents
        # margins, so the shared helper's 4px reservation grows the
        # widget by 8px (measured: 151x38 vs plain 143x30). The QSS
        # padding already clears the ring's 3px inset, so no margin is
        # reserved here — the ring paints over the padding zone.
        return None

    def paintEvent(self, event):  # noqa: N802 (Qt override)
        super().paintEvent(event)
        painter = QPainter(self)
        self.ds_paint_focus_ring(painter)
        painter.end()


class DSComboBox(DSFocusMixin, QComboBox):
    """Combo box with the keyboard-only focus ring (design-system-polish item 5).

    Created because no DS combo existed: combos were plain ``QComboBox``
    styled by QSS, with no hook for a ``paintEvent``. Constructor takes
    the same arguments as the plain usage it replaces.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._ds_init_margins()

    def paintEvent(self, event):  # noqa: N802 (Qt override)
        super().paintEvent(event)
        painter = QPainter(self)
        self.ds_paint_focus_ring(painter)
        painter.end()


class DSSearchInput(DSLineEdit):
    """Search input with integrated search icon, live vector clear action, and escape key support."""

    searchChanged = Signal(str)
    textCleared = Signal()

    def __init__(self, placeholder: str = "Search… (Ctrl+F)", parent: Optional[QWidget] = None):
        super().__init__(placeholder=placeholder, leading_icon=None, clearable=False, parent=parent)
        self.setObjectName("PillSearch")
        self.setMinimumWidth(240)
        self.setMaximumWidth(420)
        self._clear_color: Optional[str] = None
        self.set_leading_icon("search", color_override=active_tokens().TEXT_SECONDARY, size=16)
        self.setTextMargins(8, 0, 8, 0)

        # Setup live vector clear action
        self._clear_action = QAction(self)
        self._clear_action.setToolTip("Clear search (Esc)")
        self.set_clear_icon(self._clear_color or active_tokens().TEXT_MUTED)
        self.addAction(self._clear_action, QLineEdit.ActionPosition.TrailingPosition)
        self._clear_action.triggered.connect(self._on_clear_triggered)
        self._clear_action.setVisible(bool(self.text()))

        self.textChanged.connect(self._on_search_text_changed)

    def set_clear_icon(self, color: Optional[str] = None):
        """Sets the tint color of the vector clear action icon (defaults to the muted text token)."""
        self._clear_color = color
        icon = get_icon("close", color_override=color or active_tokens().TEXT_MUTED, size=14)
        if hasattr(self, "_clear_action") and self._clear_action:
            self._clear_action.setIcon(icon)

    def refresh_vector_icon(self):
        """Re-renders both the leading search icon and trailing clear icon."""
        self.set_leading_icon(
            "search", color_override=self._leading_icon_color or active_tokens().TEXT_SECONDARY, size=16
        )
        if self._clear_action:
            self.set_clear_icon(self._clear_color)

    def update_icons(self, icon_color: Optional[str] = None, clear_color: Optional[str] = None):
        """Updates both the leading search icon and trailing clear icon with theme colors."""
        if icon_color:
            self.set_leading_icon("search", color_override=icon_color)
        if clear_color or icon_color:
            self.set_clear_icon(clear_color or icon_color)

    def _on_clear_triggered(self):
        self.clear()
        self.textCleared.emit()
        self.setFocus()

    def _on_search_text_changed(self, text: str):
        if hasattr(self, "_clear_action") and self._clear_action:
            self._clear_action.setVisible(bool(text))
        self.searchChanged.emit(text)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.clear()
            self.clearFocus()
            self.textCleared.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

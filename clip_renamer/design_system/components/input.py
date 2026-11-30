"""design_system.components.input — Reusable DSLineEdit and DSSearchInput."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QAction, QEnterEvent, QPaintEvent
from PySide6.QtWidgets import QComboBox, QLineEdit, QWidget

from clip_renamer.design_system.icons import get_icon, register_icon_target
from clip_renamer.design_system.smooth_border import paint_smooth_box, resolve_input_colors
from clip_renamer.design_system.tokens import SpatialTokens, active_tokens


class DSLineEdit(QLineEdit):
    """Standard modern line edit with smooth antialiased borders, optional icon, and clear action."""

    def __init__(
        self,
        placeholder: str = "",
        leading_icon: str | None = None,
        clearable: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setProperty("smoothBorder", "true")
        if placeholder:
            self.setPlaceholderText(placeholder)

        self._leading_action: QAction | None = None
        self._clear_action: QAction | None = None
        self._leading_icon_name: str | None = None
        self._leading_icon_color: str | None = None
        self._leading_icon_size: int = 14

        if leading_icon:
            self.set_leading_icon(leading_icon)

        if clearable:
            self.setClearButtonEnabled(True)

    def enterEvent(self, event: QEnterEvent):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent):
        fill, border = resolve_input_colors(self)
        radius = float(SpatialTokens.RADIUS_MD)
        paint_smooth_box(self, fill, None, radius=radius)
        super().paintEvent(event)
        paint_smooth_box(self, None, border, radius=radius)

    def set_leading_icon(self, icon_name: str, color_override: str | None = None, size: int = 14):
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


class DSSearchInput(DSLineEdit):
    """Search input with integrated search icon, live vector clear action, and escape key support."""

    searchChanged = Signal(str)
    textCleared = Signal()

    def __init__(self, placeholder: str = "Search… (Ctrl+F)", parent: QWidget | None = None):
        super().__init__(placeholder=placeholder, leading_icon=None, clearable=False, parent=parent)
        self.setObjectName("PillSearch")
        self.setAccessibleName("Filter clips")
        self.setMinimumWidth(240)
        self.setMaximumWidth(420)
        self._clear_color: str | None = None
        self.set_leading_icon("search", color_override=active_tokens().TEXT_SECONDARY, size=16)
        self.setTextMargins(8, 0, 8, 0)

        # Setup live vector clear action
        self._clear_action = QAction("Clear search", self)
        self._clear_action.setToolTip("Clear search (Esc)")
        self.set_clear_icon(self._clear_color or active_tokens().TEXT_MUTED)
        self.addAction(self._clear_action, QLineEdit.ActionPosition.TrailingPosition)
        self._clear_action.triggered.connect(self._on_clear_triggered)
        self._clear_action.setVisible(bool(self.text()))

        self.textChanged.connect(self._on_search_text_changed)

    def set_clear_icon(self, color: str | None = None):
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

    def update_icons(self, icon_color: str | None = None, clear_color: str | None = None):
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


class DSComboBox(QComboBox):
    """Combo box with smooth antialiased 0.5px-centered rounded border and fill."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setProperty("smoothBorder", "true")

    def enterEvent(self, event: QEnterEvent):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent):
        fill, border = resolve_input_colors(self)
        paint_smooth_box(self, fill, border, radius=float(SpatialTokens.RADIUS_MD))
        super().paintEvent(event)

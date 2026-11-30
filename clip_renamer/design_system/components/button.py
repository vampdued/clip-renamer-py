"""design_system.components.button — Reusable DSButton with variant & size tokens."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QCursor, QEnterEvent, QMouseEvent, QPaintEvent
from PySide6.QtWidgets import QPushButton, QToolButton, QWidget

from clip_renamer.design_system.icons import get_icon, register_icon_target
from clip_renamer.design_system.smooth_border import paint_smooth_box, resolve_button_colors
from clip_renamer.design_system.tokens import SpatialTokens, active_tokens

ButtonVariant = Literal["default", "primary", "commit", "danger", "ghost"]
ButtonSize = Literal["sm", "md", "lg"]


class DSButton(QPushButton):
    """Modern accessible button with typed variants, sizing, and vector SVG icon support."""

    def __init__(
        self,
        text: str = "",
        variant: ButtonVariant = "default",
        size: ButtonSize = "md",
        icon_name: str | None = None,
        icon_color: str | None = None,
        callback: Callable | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(text, parent)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._variant = variant
        self._size = size
        self._icon_name = icon_name
        self._icon_color = icon_color
        self._hovered = False
        self._pressed = False

        self.setProperty("smoothBorder", "true")
        self.setProperty("hasMenu", "false")
        self.setProperty("menuOpen", "false")
        self.set_variant(variant)
        self.set_size(size)

        if icon_name:
            self.set_vector_icon(icon_name, color_override=icon_color)

        if callback:
            self.clicked.connect(callback)

        self.toggled.connect(self._on_toggled)
        register_icon_target(self)

    def setMenu(self, menu):
        old_menu = self.menu()
        if old_menu:
            try:
                old_menu.aboutToShow.disconnect(self._on_menu_about_to_show)
                old_menu.aboutToHide.disconnect(self._on_menu_about_to_hide)
            except (RuntimeError, TypeError):
                pass
        super().setMenu(menu)
        self.setProperty("hasMenu", "true" if menu else "false")
        self.setProperty("menuOpen", "false")
        if menu:
            menu.aboutToShow.connect(self._on_menu_about_to_show)
            menu.aboutToHide.connect(self._on_menu_about_to_hide)
        self.style().unpolish(self)
        self.style().polish(self)

    def _on_menu_about_to_show(self):
        self.setProperty("menuOpen", "true")
        self.style().unpolish(self)
        self.style().polish(self)

    def _on_menu_about_to_hide(self):
        self.setProperty("menuOpen", "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def set_variant(self, variant: ButtonVariant):
        self._variant = variant
        self.setProperty("variant", variant)
        self.style().unpolish(self)
        self.style().polish(self)
        self.refresh_vector_icon()

    def set_size(self, size: ButtonSize):
        self._size = size
        self.setProperty("buttonSize", size)
        self.setIconSize(QSize(*self._icon_px()))
        self.style().unpolish(self)
        self.style().polish(self)
        self.refresh_vector_icon()

    def _icon_px(self) -> tuple:
        px = 14 if self._size == "sm" else (20 if self._size == "lg" else 16)
        return (px, px)

    def set_vector_icon(self, name: str, color_override: str | None = None):
        self._icon_name = name
        self._icon_color = color_override
        self.refresh_vector_icon()

    def refresh_vector_icon(self):
        """Re-renders the icon so its tint always matches the button's live state."""
        if not self._icon_name:
            return
        tokens = active_tokens()

        if self._icon_color is not None:
            color: str | None = self._icon_color  # explicit override wins
        elif not self.isEnabled():
            color = tokens.TEXT_DISABLED
        elif self._variant == "primary":
            color = tokens.TEXT_ON_ACCENT
        elif self._variant == "commit":
            color = tokens.TEXT_ON_COMMIT
        elif self._variant == "danger":
            # outline red normally, but the hover fill is solid red.
            # The hover text uses the TEXT_ON_DANGER token, matching the
            # QPushButton[variant="danger"]:hover QSS rule.
            color = tokens.TEXT_ON_DANGER if self._hovered else tokens.ACCENT_DANGER
        elif self.isChecked():
            color = tokens.SELECTION_FG
        elif self._hovered:
            # Spec §7: icons inherit text2, and turn text on hover.
            color = tokens.TEXT_PRIMARY
        else:
            color = None  # global themed icon color

        icon_px = self._icon_px()[0]  # F-130: single source via the helper
        inset = 4 if self.text() else 0
        self.setIcon(get_icon(self._icon_name, color_override=color, size=icon_px, right_inset=inset))
        self.setIconSize(QSize(icon_px + inset, icon_px))

    def _on_toggled(self, _checked: bool):
        self.refresh_vector_icon()

    def setText(self, text: str):
        super().setText(text)
        if getattr(self, "_icon_name", None):
            self.refresh_vector_icon()

    def changeEvent(self, event: QEvent):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.refresh_vector_icon()

    def enterEvent(self, event: QEnterEvent):
        self._hovered = True
        self.refresh_vector_icon()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        self._hovered = False
        self._pressed = False
        self.refresh_vector_icon()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent):
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QPaintEvent):
        fill, border = resolve_button_colors(
            self,
            variant=self._variant,
            hovered=self._hovered,
            pressed=self._pressed,
        )
        paint_smooth_box(self, fill, border, radius=float(SpatialTokens.RADIUS_MD))
        super().paintEvent(event)


class DSToolButton(QToolButton):
    """Smooth-bordered icon tool button that automatically re-tints on theme switches."""

    def __init__(self, icon_name: str | None = None, icon_size: int = 14, parent: QWidget | None = None):
        super().__init__(parent)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setProperty("smoothBorder", "true")
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._hovered = False
        if icon_name:
            self.setIcon(get_icon(icon_name, size=icon_size))
        register_icon_target(self)

    def refresh_vector_icon(self) -> None:
        if self._icon_name:
            self.setIcon(get_icon(self._icon_name, size=self._icon_size))

    def enterEvent(self, event: QEnterEvent):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent):
        tokens = active_tokens()
        if not self.isEnabled():
            fill, border = tokens.BG_CANVAS, tokens.BORDER_SUBTLE
        elif self.hasFocus():
            fill, border = tokens.BG_SURFACE, tokens.BORDER_FOCUS
        elif self._hovered:
            fill, border = tokens.BG_HOVER, tokens.TEXT_MUTED
        else:
            fill, border = tokens.BG_SURFACE, tokens.BORDER_STRONG
        paint_smooth_box(self, fill, border, radius=float(SpatialTokens.RADIUS_MD))
        super().paintEvent(event)

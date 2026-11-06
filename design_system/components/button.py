"""design_system.components.button — Reusable DSButton with variant & size tokens."""

from __future__ import annotations
from typing import Optional, Literal, Callable
from PySide6.QtCore import Qt, QSize, QEvent
from PySide6.QtGui import QCursor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget
from design_system.components.focus import DSFocusMixin
from design_system.icons import get_icon, register_icon_target
from design_system.tokens import active_tokens


ButtonVariant = Literal["default", "primary", "commit", "danger", "ghost"]
ButtonSize = Literal["sm", "md", "lg"]


class DSButton(DSFocusMixin, QPushButton):
    """Modern accessible button with typed variants, sizing, and vector SVG icon support."""

    def __init__(
        self,
        text: str = "",
        variant: ButtonVariant = "default",
        size: ButtonSize = "md",
        icon_name: Optional[str] = None,
        icon_color: Optional[str] = None,
        callback: Optional[Callable] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(text, parent)
        self._ds_init_margins()
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._variant = variant
        self._size = size
        self._icon_name = icon_name
        self._icon_color = icon_color
        self._hovered = False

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
        # Focus-ring colour per variant (design-system-polish item 3):
        # a BORDER_FOCUS ring is invisible on a filled orange button, so
        # filled variants ring in their on-fill colour. Set from the
        # active tokens; a theme switch leaves this stale until the
        # variant is re-set — the accepted Stage 1 gap (item 19 closes
        # it in Slice 2). The values are identical in both themes today.
        tokens = active_tokens()
        if variant == "primary":
            self.ds_ring_color = tokens.TEXT_ON_ACCENT
        elif variant == "commit":
            self.ds_ring_color = tokens.TEXT_ON_COMMIT
        else:
            self.ds_ring_color = tokens.BORDER_FOCUS
        self.style().unpolish(self)
        self.style().polish(self)
        self.refresh_vector_icon()

    def paintEvent(self, event):  # noqa: N802 (Qt override)
        super().paintEvent(event)
        painter = QPainter(self)
        self.ds_paint_focus_ring(painter)
        painter.end()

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

    def set_vector_icon(self, name: str, color_override: Optional[str] = None):
        self._icon_name = name
        self._icon_color = color_override
        self.refresh_vector_icon()

    def refresh_vector_icon(self):
        """Re-renders the icon so its tint always matches the button's live state."""
        if not self._icon_name:
            return
        tokens = active_tokens()

        if self._icon_color is not None:
            color: Optional[str] = self._icon_color  # explicit override wins
        elif not self.isEnabled():
            color = tokens.TEXT_DISABLED
        elif self._variant == "primary":
            color = tokens.TEXT_ON_ACCENT
        elif self._variant == "commit":
            color = tokens.TEXT_ON_COMMIT
        elif self._variant == "danger":
            # outline red normally, but the hover fill is solid red.
            # F-131: the "#ffffff" here pairs with the
            # QPushButton[variant="danger"]:hover QSS rule, which hardcodes
            # the same value — keep the two in sync (no TEXT_ON_DANGER
            # token exists yet).
            color = "#ffffff" if self._hovered else tokens.ACCENT_DANGER
        elif self.isChecked():
            color = tokens.SELECTION_FG
        else:
            color = None  # global themed icon color

        icon_px = self._icon_px()[0]  # F-130: single source via the helper
        self.setIcon(self._compose_icon(self._icon_name, color, icon_px))

    def _compose_icon(self, name: str, color: Optional[str], px: int) -> QIcon:
        """Builds the button icon; labelled buttons get a right inset so the glyph
        doesn't touch the text (the QSS style draws icon and label with no gap)."""
        icon = get_icon(name, color_override=color, size=px)
        if not self.text() or icon.isNull():
            return icon

        base = icon.pixmap(px)
        if base.isNull() or base.width() == 0 or base.height() == 0:
            return icon
        dpr = base.devicePixelRatio() or 1.0
        gap = max(1, round(4 * dpr))
        padded = QPixmap(base.width() + gap, base.height())
        padded.setDevicePixelRatio(dpr)
        padded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(padded)
        painter.drawPixmap(0, 0, base)
        painter.end()
        self.setIconSize(QSize(px + 4, px))
        return QIcon(padded)

    def _on_toggled(self, _checked: bool):
        self.refresh_vector_icon()

    def setText(self, text: str):  # noqa: N802 (Qt override)
        super().setText(text)
        if getattr(self, "_icon_name", None):
            self.refresh_vector_icon()

    def changeEvent(self, event: QEvent):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.refresh_vector_icon()

    def enterEvent(self, event: QEvent):
        self._hovered = True
        self.refresh_vector_icon()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        self._hovered = False
        self.refresh_vector_icon()
        super().leaveEvent(event)

"""design_system.components.button — Reusable DSButton with variant & size tokens."""
from __future__ import annotations
from typing import Optional, Literal, Callable
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QCursor
from PySide6.QtWidgets import QPushButton, QWidget
from design_system.icons import get_icon


ButtonVariant = Literal["default", "primary", "commit", "danger", "ghost"]
ButtonSize = Literal["sm", "md", "lg"]


class DSButton(QPushButton):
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
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._variant = variant
        self._size = size
        self._icon_name = icon_name

        self.set_variant(variant)
        self.set_size(size)

        if icon_name:
            self.set_vector_icon(icon_name, color_override=icon_color)

        if callback:
            self.clicked.connect(callback)


    def set_variant(self, variant: ButtonVariant):
        self._variant = variant
        self.setProperty("variant", variant)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_size(self, size: ButtonSize):
        self._size = size
        self.setProperty("buttonSize", size)
        icon_px = 14 if size == "sm" else (20 if size == "lg" else 16)
        self.setIconSize(QSize(icon_px, icon_px))
        self.style().unpolish(self)
        self.style().polish(self)


    def set_vector_icon(self, name: str, color_override: Optional[str] = None):
        self._icon_name = name
        self._icon_color = color_override

        # High-contrast defaults for themed variants if not explicitly specified
        if color_override is None:
            if self._variant in ("primary", "commit"):
                color_override = "#ffffff"
            elif self._variant == "danger":
                color_override = "#ef4444"

        icon_px = 14 if self._size == "sm" else (20 if self._size == "lg" else 16)
        icon = get_icon(name, color_override=color_override, size=icon_px)
        self.setIcon(icon)

    def refresh_icon(self, color_override: Optional[str] = None):
        """Refreshes the vector icon, optionally updating its tint color."""
        if self._icon_name:
            self.set_vector_icon(self._icon_name, color_override=color_override or self._icon_color)


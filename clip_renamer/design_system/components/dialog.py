"""design_system.components.dialog — Reusable DSDialog modal window."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.design_system.components.button import ButtonVariant, DSButton
from clip_renamer.design_system.icons import get_icon


def clamp_dialog_to_screen(
    dialog: QWidget,
    target_size: QSize | None = None,
    max_pct_w: float = 0.94,
    max_pct_h: float = 0.92,
    center: bool = True,
    available_geometry: QRect | None = None,
) -> None:
    """Clamps a window dialog within its active screen's available geometry.

    Supports injection of available_geometry for deterministic offscreen unit testing.
    Accounts for device pixel ratio, taskbars, dock positions, and multi-monitor offsets.
    Relaxes rigid minimum size constraints if they exceed physical screen bounds.
    """
    if available_geometry is not None:
        avail = available_geometry
    else:
        parent = dialog.parent()
        screen = (
            dialog.screen()
            or (parent.screen() if isinstance(parent, QWidget) else None)
            or QApplication.primaryScreen()
        )
        if screen is None:
            return
        avail = screen.availableGeometry()

    max_w = max(100, int(avail.width() * max_pct_w))
    max_h = max(100, int(avail.height() * max_pct_h))

    # Constraint Relaxation: If static minimum size exceeds screen bounds, lower it
    if dialog.minimumWidth() > max_w:
        dialog.setMinimumWidth(max_w)
    if dialog.minimumHeight() > max_h:
        dialog.setMinimumHeight(max_h)

    # Determine requested size
    if target_size is not None and target_size.isValid():
        target_w = target_size.width()
        target_h = target_size.height()
    else:
        target_w = dialog.width()
        target_h = dialog.height()

    final_w = min(target_w, max_w)
    final_h = min(target_h, max_h)

    dialog.resize(final_w, final_h)

    if center:
        x = avail.x() + max(0, (avail.width() - final_w) // 2)
        y = avail.y() + max(0, (avail.height() - final_h) // 2)
        dialog.move(x, y)


class DSDialog(QDialog):
    """Standardized modal dialog with header, body container, and action footer."""

    def __init__(
        self,
        title: str = "",
        subtitle: str | None = None,
        icon_name: str | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self._preferred_size: QSize | None = None
        self._clamped_once = False

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(24, 24, 24, 24)  # kit: 24px dialog padding
        self.root_layout.setSpacing(14)

        # Header Row
        if title or icon_name:
            header_layout = QHBoxLayout()
            header_layout.setSpacing(12)

            if icon_name:
                icon_lbl = QLabel()
                icon_lbl.setPixmap(get_icon(icon_name, size=24).pixmap(24, 24))
                header_layout.addWidget(icon_lbl)

            titles_layout = QVBoxLayout()
            titles_layout.setSpacing(2)
            title_lbl = QLabel(title)
            title_lbl.setObjectName("DSDialogTitle")
            titles_layout.addWidget(title_lbl)

            if subtitle:
                sub_lbl = QLabel(subtitle)
                sub_lbl.setObjectName("DSDialogSubtitle")
                titles_layout.addWidget(sub_lbl)

            header_layout.addLayout(titles_layout, 1)
            self.root_layout.addLayout(header_layout)

            # Header divider
            divider = QFrame()
            divider.setObjectName("DSDialogDivider")
            divider.setFixedHeight(1)
            self.root_layout.addWidget(divider)

        # Content area
        self.content_widget = QWidget()
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(10)
        self.root_layout.addWidget(self.content_widget, 1)

        # Action footer
        self.footer_layout = QHBoxLayout()
        self.footer_layout.setSpacing(8)
        self.footer_layout.addStretch(1)
        self.root_layout.addLayout(self.footer_layout)

    def set_preferred_size(self, width: int, height: int) -> None:
        """Stores the desired unconstrained geometry for responsive clamping."""
        self._preferred_size = QSize(width, height)
        self.resize(width, height)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self.isWindow():
            return
        if not getattr(self, "_clamped_once", False):
            self._clamped_once = True
            pref = getattr(self, "_preferred_size", None)
            clamp_dialog_to_screen(self, target_size=pref)

    def add_action_button(
        self,
        text: str,
        variant: ButtonVariant = "default",
        callback: Callable | None = None,
    ) -> DSButton:
        """Appends an action button to the modal footer."""
        btn = DSButton(text, variant=variant)
        if callback:
            btn.clicked.connect(callback)
        self.footer_layout.addWidget(btn)
        return btn

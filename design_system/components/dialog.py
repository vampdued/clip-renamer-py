"""design_system.components.dialog — Reusable DSDialog modal window."""
from __future__ import annotations
from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QWidget, QFrame
)
from design_system.components.button import DSButton
from design_system.icons import get_icon


class DSDialog(QDialog):
    """Standardized modal dialog with header, body container, and action footer."""

    def __init__(
        self,
        title: str = "",
        subtitle: Optional[str] = None,
        icon_name: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(20, 18, 20, 18)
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
            title_lbl.setStyleSheet("font-size: 11pt; font-weight: 700;")
            titles_layout.addWidget(title_lbl)

            if subtitle:
                sub_lbl = QLabel(subtitle)
                sub_lbl.setStyleSheet("font-size: 8.5pt; color: palette(mid);")
                titles_layout.addWidget(sub_lbl)

            header_layout.addLayout(titles_layout, 1)
            self.root_layout.addLayout(header_layout)

            # Header divider
            divider = QFrame()
            divider.setFrameShape(QFrame.Shape.HLine)
            divider.setStyleSheet("color: palette(midlight);")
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

    def add_action_button(
        self,
        text: str,
        variant: str = "default",
        callback: Optional[callable] = None,
    ) -> DSButton:
        """Appends an action button to the modal footer."""
        btn = DSButton(text, variant=variant)
        if callback:
            btn.clicked.connect(callback)
        self.footer_layout.addWidget(btn)
        return btn

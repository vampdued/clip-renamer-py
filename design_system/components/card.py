"""design_system.components.card — Reusable DSCard container panel."""

from __future__ import annotations
from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QLabel, QWidget


class DSCard(QFrame):
    """Elevated surface card with structural border and optional header/action slots."""

    def __init__(
        self,
        title: Optional[str] = None,
        subtitle: Optional[str] = None,
        header_action: Optional[QWidget] = None,
        elevated: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("DSCardElevated" if elevated else "DSCard")

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(14, 12, 14, 12)
        self.root_layout.setSpacing(10)

        # Optional Header Row
        if title or header_action:
            self.header_layout = QHBoxLayout()
            self.header_layout.setSpacing(8)

            titles_layout = QVBoxLayout()
            titles_layout.setSpacing(2)

            if title:
                self.title_label = QLabel(title)
                self.title_label.setStyleSheet("font-weight: 700; font-size: 10pt;")
                titles_layout.addWidget(self.title_label)

            if subtitle:
                self.sub_label = QLabel(subtitle)
                self.sub_label.setStyleSheet("font-size: 8.5pt; color: palette(mid);")
                self.sub_label.setWordWrap(True)
                titles_layout.addWidget(self.sub_label)

            self.header_layout.addLayout(titles_layout, 1)

            if header_action:
                self.header_layout.addWidget(header_action, alignment=Qt.AlignmentFlag.AlignRight)

            self.root_layout.addLayout(self.header_layout)

        # Body container
        self.body_widget = QWidget()
        self.body_layout = QVBoxLayout(self.body_widget)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(8)
        self.root_layout.addWidget(self.body_widget, 1)

    def add_widget(self, widget: QWidget):
        """Helper to append a widget to the card's body."""
        self.body_layout.addWidget(widget)

    def add_layout(self, layout):
        """Helper to append a layout to the card's body."""
        self.body_layout.addLayout(layout)

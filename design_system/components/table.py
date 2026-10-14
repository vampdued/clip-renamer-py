"""design_system.components.table — Reusable DSTableWidget with tuned LCD contrast."""
from __future__ import annotations
from typing import Optional, List
from PySide6.QtCore import Qt, QModelIndex
from PySide6.QtWidgets import (
    QTableWidget, QHeaderView, QStyledItemDelegate, QStyleOptionViewItem, QWidget
)
from design_system.tokens import ColorTokens, TypographyTokens, get_tokens


class DSTableWidget(QTableWidget):
    """High-contrast LCD-friendly table widget with alternating rows and standard row heights."""

    def __init__(self, rows: int = 0, columns: int = 0, parent: Optional[QWidget] = None):
        super().__init__(rows, columns, parent)

        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(32)  # Standard 32px row height

        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setStretchLastSection(True)

    def set_columns(self, headers: List[str]):
        """Sets column count and header titles in one call."""
        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(headers)

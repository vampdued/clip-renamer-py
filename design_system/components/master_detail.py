"""design_system.components.master_detail — Reusable Master-Detail Layout Component."""

from __future__ import annotations
from typing import Optional, Tuple
from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QSplitter,
    QSizePolicy,
)


class DSMasterDetailView(QWidget):
    """Proportional, responsive two-pane Master-Detail container for PySide6.

    Manages master (browse) and detail (inspect) widgets within a responsive QSplitter,
    enforcing minimum pane widths and maintaining proportional ratios on resize.
    """

    def __init__(
        self,
        master_widget: QWidget,
        detail_widget: QWidget,
        parent: Optional[QWidget] = None,
        *,
        initial_ratio: Tuple[float, float] = (0.38, 0.62),
        min_master_width: int = 300,
        min_detail_width: int = 380,
        handle_width: int = 16,
    ):
        super().__init__(parent)
        self.initial_ratio = initial_ratio
        self.min_master_width = min_master_width
        self.min_detail_width = min_detail_width
        self.handle_width = handle_width
        self._initial_split_applied = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setObjectName("DSMasterDetailSplitter")
        self.splitter.setHandleWidth(handle_width)

        master_widget.setMinimumWidth(min_master_width)
        detail_widget.setMinimumWidth(min_detail_width)
        master_widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        detail_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.splitter.addWidget(master_widget)
        self.splitter.addWidget(detail_widget)
        self.master_widget = master_widget
        self.detail_widget = detail_widget

        # Set stretch factors according to initial ratio
        m_stretch = max(1, int(initial_ratio[0] * 100))
        d_stretch = max(1, int(initial_ratio[1] * 100))
        self.splitter.setStretchFactor(0, m_stretch)
        self.splitter.setStretchFactor(1, d_stretch)

        layout.addWidget(self.splitter)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._apply_initial_split()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_initial_split()

    def _apply_initial_split(self) -> None:
        if not self._initial_split_applied and self.width() >= (self.min_master_width + self.min_detail_width):
            self._initial_split_applied = True
            total = self.width() - self.splitter.handleWidth()
            m_w = max(self.min_master_width, int(total * self.initial_ratio[0]))
            d_w = max(self.min_detail_width, total - m_w)
            self.splitter.resize(self.size())
            self.splitter.setSizes([m_w, d_w])

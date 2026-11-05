"""ui.widgets.right_drawer — Right drawer container with chrome and stacked pages.

Encapsulates:
- Unified 32 px header bar with active tab title and quick collapse action
- QStackedWidget hosting primary and secondary tool presenters
- Duck-typed selection binding and theme propagation to the active page
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from design_system import DSButton


class RightDrawerContainer(QWidget):
    """Collapsible right drawer container with standardized header and page stack."""

    collapseRequested = Signal()
    pageChanged = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("RightDrawerContainer")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 1. Standardized 32 px header bar matching table header height
        self.header_frame = QFrame(self)
        self.header_frame.setObjectName("RightDrawerHeader")
        self.header_frame.setFixedHeight(32)

        header_layout = QHBoxLayout(self.header_frame)
        header_layout.setContentsMargins(10, 0, 4, 0)
        header_layout.setSpacing(6)
        header_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.title_label = QLabel(self.header_frame)
        self.title_label.setObjectName("RightDrawerTitle")
        header_layout.addWidget(self.title_label)
        header_layout.addStretch(1)

        self.close_btn = DSButton(
            variant="ghost",
            size="sm",
            icon_name="panel_right_close",
            parent=self.header_frame,
        )
        self.close_btn.setObjectName("RightDrawerCloseBtn")
        self.close_btn.setToolTip("Collapse Drawer (Ctrl+B)")
        self.close_btn.clicked.connect(self.collapseRequested.emit)
        header_layout.addWidget(self.close_btn)

        layout.addWidget(self.header_frame)

        # 2. Stacked widget for tool pages
        self._stack = QStackedWidget(self)
        self._stack.setObjectName("RightDrawerStack")
        layout.addWidget(self._stack, 1)

        self._pages: Dict[str, Tuple[str, QWidget]] = {}
        self._current_tab_id: Optional[str] = None

    def register_page(self, tab_id: str, title: str, widget: QWidget) -> None:
        """Register a new page in the drawer stack."""
        self._pages[tab_id] = (title, widget)
        self._stack.addWidget(widget)
        if self._current_tab_id is None:
            self.set_active_page(tab_id)

    def set_active_page(self, tab_id: str) -> None:
        """Activate a registered page by ID, updating title and emitting pageChanged."""
        if tab_id not in self._pages:
            return

        title, widget = self._pages[tab_id]
        self._stack.setCurrentWidget(widget)
        self.title_label.setText(title.upper())
        self._current_tab_id = tab_id
        self.pageChanged.emit(tab_id)

    def current_tab_id(self) -> Optional[str]:
        """Return the ID of the currently displayed page."""
        return self._current_tab_id

    def current_page(self) -> Optional[QWidget]:
        """Return the active page widget."""
        return self._stack.currentWidget()

    def page_widget(self, tab_id: str) -> Optional[QWidget]:
        """Return the widget registered for tab_id, or None if not found."""
        entry = self._pages.get(tab_id)
        return entry[1] if entry else None

    def bind_active_page(self, clips: Sequence[Any]) -> None:
        """Forward clip selection to the active presenter if it implements bind()."""
        widget = self._stack.currentWidget()
        if widget is not None and hasattr(widget, "bind"):
            widget.bind(clips)

    def clear_active_page(self) -> None:
        """Forward clear action to the active presenter if it implements clear()."""
        widget = self._stack.currentWidget()
        if widget is not None and hasattr(widget, "clear"):
            widget.clear()

    def refresh_theme(self, theme_name: str) -> None:
        """Propagate theme switch to all registered presenter pages."""
        for _title, widget in self._pages.values():
            if hasattr(widget, "refresh_theme"):
                widget.refresh_theme(theme_name)

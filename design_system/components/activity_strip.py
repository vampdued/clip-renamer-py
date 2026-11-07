"""design_system.components.activity_strip — Fixed vertical tool strip component.

Modeled after engineering CAD (STAAD.Pro) and modern IDE (VS Code) ergonomics:
- 36 px invariant fixed width anchored flush to the right window seam
- 32 × 32 px hit targets with 16 × 16 px crisp vector icons
- Exclusive tab selection with 2 px accent line indicator
- Clicking active tab emits collapseRequested; clicking inactive tab emits tabActivated
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QFrame, QToolButton, QVBoxLayout, QWidget

from design_system.icons import get_icon, register_icon_target


@dataclass
class ActivityTabItem:
    tab_id: str
    title: str
    icon_name: str
    shortcut: str
    button: QToolButton


class DSActivityStrip(QFrame):
    """Fixed-width vertical tool strip pinned flush to the window seam."""

    tabActivated = Signal(str)
    collapseRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("ActivityStrip")
        self.setFixedWidth(36)
        self.setFrameShape(QFrame.Shape.NoFrame)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(2, 4, 2, 4)
        self._layout.setSpacing(4)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        self._tabs: Dict[str, ActivityTabItem] = {}
        self._active_tab_id: Optional[str] = None

        register_icon_target(self)

    def add_tab(self, tab_id: str, title: str, icon_name: str, shortcut: str = "") -> QToolButton:
        """Register a new tool tab with icon, tooltip, and optional shortcut key."""
        btn = QToolButton(self)
        btn.setObjectName(f"ActivityTab_{tab_id}")
        btn.setProperty("class", "activity-strip-tab")
        btn.setFixedSize(32, 32)
        btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn.setIconSize(QSize(16, 16))
        btn.setIcon(get_icon(icon_name, size=16))

        tooltip = f"{title} ({shortcut})" if shortcut else title
        btn.setToolTip(tooltip)

        def _on_click():
            if self._active_tab_id == tab_id:
                self.collapseRequested.emit()
            else:
                self.set_active_tab(tab_id, emit_signal=True)

        btn.clicked.connect(_on_click)

        item = ActivityTabItem(
            tab_id=tab_id,
            title=title,
            icon_name=icon_name,
            shortcut=shortcut,
            button=btn,
        )
        self._tabs[tab_id] = item
        self._layout.addWidget(btn)
        return btn

    def set_active_tab(self, tab_id: Optional[str], emit_signal: bool = True) -> None:
        """Set the active tab, updating visual properties and emitting tabActivated."""
        if tab_id is not None and tab_id not in self._tabs:
            return

        self._active_tab_id = tab_id
        for tid, tab in self._tabs.items():
            is_active = tid == tab_id
            tab.button.setProperty("active", is_active)
            tab.button.style().unpolish(tab.button)
            tab.button.style().polish(tab.button)

        if emit_signal and tab_id is not None:
            self.tabActivated.emit(tab_id)

    def active_tab(self) -> Optional[str]:
        """Return the ID of the currently active tab, or None if collapsed."""
        return self._active_tab_id

    def clear_active_tab(self) -> None:
        """Deactivate all tabs without emitting tabActivated."""
        self.set_active_tab(None, emit_signal=False)

    def tab_button(self, tab_id: str) -> Optional[QToolButton]:
        """Return the button widget for the given tab ID."""
        tab = self._tabs.get(tab_id)
        return tab.button if tab else None

    def refresh_vector_icon(self) -> None:
        """Re-render cached icons with the active theme tint."""
        for tab in self._tabs.values():
            tab.button.setIcon(get_icon(tab.icon_name, size=16))

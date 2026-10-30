"""design_system.components.flow_layout — Native PySide6 wrapping flow layout."""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QWidget


class DSFlowLayout(QLayout):
    """Responsive wrapping flow layout implementing standard Qt height-for-width calculations.

    Items are arranged horizontally from left to right; when a line cannot fit an item,
    it wraps to the next line. Does not vertically stretch rows, preserving natural heights.
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        margin: int = 0,
        h_spacing: int = 4,
        v_spacing: int = 4,
    ) -> None:
        super().__init__(parent)
        self._item_list: List[QLayoutItem] = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item: QLayoutItem) -> None:
        """Appends a layout item to the flow sequence."""
        self._item_list.append(item)

    def horizontalSpacing(self) -> int:
        """Returns the horizontal spacing between items."""
        if self._h_spacing >= 0:
            return self._h_spacing
        return self.spacing()

    def verticalSpacing(self) -> int:
        """Returns the vertical spacing between wrapped rows."""
        if self._v_spacing >= 0:
            return self._v_spacing
        return self.spacing()

    def setHorizontalSpacing(self, spacing: int) -> None:
        """Sets the horizontal spacing between items."""
        self._h_spacing = spacing
        self.update()

    def setVerticalSpacing(self, spacing: int) -> None:
        """Sets the vertical spacing between wrapped rows."""
        self._v_spacing = spacing
        self.update()

    def count(self) -> int:
        """Returns the total number of items in the layout."""
        return len(self._item_list)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        """Returns the item at the specified index, or None if out of bounds."""
        if 0 <= index < len(self._item_list):
            return self._item_list[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        """Removes and returns the item at the specified index."""
        if 0 <= index < len(self._item_list):
            return self._item_list.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientations:
        """Flow layouts do not expand in any orientation by default."""
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        """Indicates that this layout's height depends on its width."""
        return True

    def heightForWidth(self, width: int) -> int:
        """Calculates required layout height for a given width."""
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        """Positions layout items within the given bounding rectangle."""
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        """Calculates preferred bounding size."""
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        """Calculates minimum layout size based on items and content margins."""
        size = QSize()
        for item in self._item_list:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        """Unified line wrapping calculator and positioner.

        Iterates through items, positioning them across horizontal lines and wrapping
        downward when a line's right edge would be exceeded. Invisible widgets are skipped.
        Returns the total computed layout height.
        """
        margins = self.contentsMargins()
        effective_rect = rect.adjusted(
            margins.left(),
            margins.top(),
            -margins.right(),
            -margins.bottom(),
        )
        x = effective_rect.x()
        y = effective_rect.y()
        line_height = 0

        h_space = self.horizontalSpacing()
        v_space = self.verticalSpacing()

        for item in self._item_list:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue

            item_size = item.sizeHint()
            if widget is not None:
                if not item_size.isValid():
                    item_size = widget.size()
                item_size = item_size.boundedTo(widget.maximumSize()).expandedTo(widget.minimumSize())
            next_x = x + item_size.width() + h_space

            if next_x - h_space > effective_rect.right() and line_height > 0:
                x = effective_rect.x()
                y = y + line_height + v_space
                next_x = x + item_size.width() + h_space
                line_height = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item_size))

            x = next_x
            line_height = max(line_height, item_size.height())

        return y + line_height - rect.y() + margins.bottom()

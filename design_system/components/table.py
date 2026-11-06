"""design_system.components.table — Reusable DSTableWidget with tuned LCD contrast and context menu."""

from __future__ import annotations
from typing import Optional, List, Set
from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QMouseEvent, QKeyEvent, QPaintEvent, QPainter, QColor, QPen
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QWidget
from design_system.components.focus import DSFocusMixin
from design_system.components.menu import DSMenu
from design_system.tokens import SpatialTokens, active_tokens


class DSCurrentRowDelegate(QStyledItemDelegate):
    """Draws the 1px current-row ring, one cell segment at a time (item 15).

    A delegate paints one cell at a time, so the row outline is composed
    per cell: top and bottom edges always, the left edge only on the
    first visible cell, the right edge only on the last visible cell.
    The current row comes from ``option.widget.currentIndex()`` and all
    visual values from style-option flags; the delegate holds no other
    app state. The ring means currency (current row); the 2px orange
    selection bar (left edge, from ``DSTableWidget.paintEvent``) means
    selection — a current row that is also selected shows both.

    An optional ``inner`` delegate paints the cell first (the default
    ``QStyledItemDelegate`` painting when absent). This exists so the
    per-column badge/monospace delegates can be wrapped instead of
    replaced — without it, their columns would leave gaps in the ring.
    """

    def __init__(self, parent: Optional[QWidget] = None, inner: Optional[QStyledItemDelegate] = None):
        super().__init__(parent)
        self._inner = inner

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):  # noqa: N802 (Qt override)
        if self._inner is not None:
            self._inner.paint(painter, option, index)
        else:
            super().paint(painter, option, index)
        view = option.widget
        if view is None or index.row() != view.currentIndex().row():
            return
        first_col, last_col = self._visible_columns(view, index.row())
        if first_col is None:
            return
        pen = QPen(QColor(active_tokens().BORDER_FOCUS))
        pen.setWidth(1)
        rect = option.rect
        painter.save()
        painter.setPen(pen)
        painter.drawLine(rect.topLeft(), rect.topRight())
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        if index.column() == first_col:
            painter.drawLine(rect.topLeft(), rect.bottomLeft())
        if index.column() == last_col:
            painter.drawLine(rect.topRight(), rect.bottomRight())
        painter.restore()

    @staticmethod
    def _visible_columns(view, row: int):
        """First/last column whose cell rect intersects the viewport."""
        first_col = None
        last_col = None
        model = view.model()
        viewport_rect = view.viewport().rect()
        for col in range(view.columnCount()):
            rect = view.visualRect(model.index(row, col))
            if rect.isValid() and rect.intersects(viewport_rect):
                if first_col is None:
                    first_col = col
                last_col = col
        return first_col, last_col


class DSTableWidget(DSFocusMixin, QTableWidget):
    """High-contrast LCD-friendly table widget with built-in context menu and keyboard shortcuts."""

    # Action signals
    itemPlayRequested = Signal(int)  # row index
    itemInspectRequested = Signal(int)  # row index
    itemOpenFolderRequested = Signal(int)  # row index
    selectSameFolderRequested = Signal(int)  # row index
    selectSameMovieRequested = Signal(int)  # row index
    itemsRemoveRequested = Signal(list)  # list of row indices
    itemsCopyRequested = Signal(list, str)  # (list of row indices, mode: 'name' | 'path')
    addFilesRequested = Signal()  # empty area context menu action

    def __init__(self, rows: int = 0, columns: int = 0, parent: Optional[QWidget] = None):
        super().__init__(rows, columns, parent)
        self._ds_init_margins()

        self.editable_columns: Set[int] = set()
        self.context_menu_enabled: bool = True

        self.setAlternatingRowColors(False)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.setItemDelegate(DSCurrentRowDelegate(self))
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(SpatialTokens().ROW_HEIGHT)  # dense studio rhythm

        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setStretchLastSection(True)

    def _ds_init_margins(self) -> None:
        # Item 7 geometry fix: the ring is painted on the viewport
        # (a QPainter on the scroll area itself cannot begin inside its
        # paintEvent — Qt quirk, verified), so reserving 4px of contents
        # margin would shrink the viewport and push the ring 7px from
        # the outer edge instead of 3px. No margin is reserved here.
        return None

    def paintEvent(self, event: QPaintEvent):
        super().paintEvent(event)
        # Both the selection bar and the focus ring are painted on the
        # viewport: a QPainter on the scroll area itself cannot begin
        # inside this paintEvent (verified — painter stays inactive).
        painter = QPainter(self.viewport())
        # Draw 2px selection bar on the left edge of selected rows (AGENTS-DESIGN.md Section 5 & 8)
        sel_rows = self.selected_row_indices()
        if sel_rows:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(active_tokens().ACCENT_PRIMARY))
            first_col = 0
            for row in sel_rows:
                rect = self.visualRect(self.model().index(row, first_col))
                if rect.isValid() and rect.intersects(event.rect()):
                    painter.drawRect(rect.x(), rect.y(), 2, rect.height())
        # Focus ring paints after the selection bar, and even when
        # nothing is selected (item 7) — the old early return skipped
        # it in the no-selection case.
        self.ds_paint_focus_ring(painter, rect=self.viewport().rect())
        painter.end()

    def set_columns(self, headers: List[str], center_columns: Optional[List[int]] = None):
        """Sets column count and header titles in one call, optionally centering specific columns."""
        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(headers)
        if center_columns:
            for col in center_columns:
                if 0 <= col < len(headers):
                    item = self.horizontalHeaderItem(col)
                    if item:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

    def selected_row_indices(self) -> List[int]:
        """Returns sorted list of unique selected row indices."""
        model = self.selectionModel()
        if not model:
            return []
        return sorted(list(set(idx.row() for idx in model.selectedRows())))

    def contextMenuEvent(self, event: QContextMenuEvent):
        """Displays a themed, context-adaptive right-click menu."""
        if not self.context_menu_enabled:
            super().contextMenuEvent(event)
            return

        row = self.rowAt(event.pos().y())
        menu = DSMenu(parent=self)

        if row == -1 or row >= self.rowCount():
            # Clicked on empty space below/beside table rows
            menu.add_vector_action(
                "Add Files…", icon_name="plus", shortcut="Ctrl+O", callback=self.addFilesRequested.emit
            )
            menu.add_vector_action("Select All", icon_name="select_all", shortcut="Ctrl+A", callback=self.selectAll)
        else:
            sel_rows = self.selected_row_indices()
            if row not in sel_rows:
                self.selectRow(row)
                sel_rows = [row]

            count = len(sel_rows)
            target_row = sel_rows[0]

            if count == 1:
                menu.add_vector_action(
                    "Play Video",
                    icon_name="play",
                    shortcut="Space",
                    callback=lambda: self.itemPlayRequested.emit(target_row),
                )
                menu.add_vector_action(
                    "Inspect in Sidebar",
                    icon_name="info",
                    shortcut="Enter",
                    callback=lambda: self.itemInspectRequested.emit(target_row),
                )
                menu.add_vector_action(
                    "Open Containing Folder",
                    icon_name="folder",
                    callback=lambda: self.itemOpenFolderRequested.emit(target_row),
                )
                menu.addSeparator()
                menu.add_vector_action(
                    "Select All in Same Folder",
                    icon_name="folder",
                    callback=lambda: self.selectSameFolderRequested.emit(target_row),
                )
                menu.add_vector_action(
                    "Select All with Same Movie",
                    icon_name="film",
                    callback=lambda: self.selectSameMovieRequested.emit(target_row),
                )
                menu.addSeparator()
                menu.add_vector_action(
                    "Copy New Filename",
                    icon_name="copy",
                    shortcut="Ctrl+C",
                    callback=lambda: self.itemsCopyRequested.emit(sel_rows, "name"),
                )
                menu.add_vector_action(
                    "Copy Original Path",
                    icon_name="copy",
                    shortcut="Ctrl+Shift+C",
                    callback=lambda: self.itemsCopyRequested.emit(sel_rows, "path"),
                )
                menu.addSeparator()
                menu.add_vector_action(
                    "Remove from List",
                    icon_name="trash",
                    shortcut="Del",
                    callback=lambda: self.itemsRemoveRequested.emit(sel_rows),
                )
            else:
                menu.add_vector_action(
                    f"Inspect in Bulk Edit ({count} files)",
                    icon_name="pencil",
                    shortcut="Enter",
                    callback=lambda: self.itemInspectRequested.emit(target_row),
                )
                menu.add_vector_action(
                    "Open Containing Folder",
                    icon_name="folder",
                    callback=lambda: self.itemOpenFolderRequested.emit(target_row),
                )
                menu.addSeparator()
                menu.add_vector_action(
                    "Select All in Same Folder",
                    icon_name="folder",
                    callback=lambda: self.selectSameFolderRequested.emit(target_row),
                )
                menu.add_vector_action(
                    "Select All with Same Movie",
                    icon_name="film",
                    callback=lambda: self.selectSameMovieRequested.emit(target_row),
                )
                menu.addSeparator()
                menu.add_vector_action(
                    f"Copy {count} New Filenames",
                    icon_name="copy",
                    shortcut="Ctrl+C",
                    callback=lambda: self.itemsCopyRequested.emit(sel_rows, "name"),
                )
                menu.add_vector_action(
                    f"Copy {count} Original Paths",
                    icon_name="copy",
                    shortcut="Ctrl+Shift+C",
                    callback=lambda: self.itemsCopyRequested.emit(sel_rows, "path"),
                )
                menu.addSeparator()
                menu.add_vector_action(
                    f"Remove {count} Files from List",
                    icon_name="trash",
                    shortcut="Del",
                    callback=lambda: self.itemsRemoveRequested.emit(sel_rows),
                )

        menu.exec(event.globalPos())

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        """Double-clicking non-editable cells triggers video playback; editable cells trigger inline edit."""
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        item = self.itemAt(pos)
        if item:
            row = item.row()
            col = item.column()
            if col in self.editable_columns:
                super().mouseDoubleClickEvent(event)
            else:
                self.itemPlayRequested.emit(row)
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        """Standard keyboard shortcuts for fast file manipulation."""
        key = event.key()
        modifiers = event.modifiers()
        sel = self.selected_row_indices()

        if key == Qt.Key.Key_Delete:
            if sel:
                self.itemsRemoveRequested.emit(sel)
                event.accept()
                return

        elif key == Qt.Key.Key_Space:
            if sel:
                self.itemPlayRequested.emit(sel[0])
                event.accept()
                return

        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if sel:
                self.itemInspectRequested.emit(sel[0])
                event.accept()
                return

        elif key == Qt.Key.Key_C and modifiers == (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            if sel:
                self.itemsCopyRequested.emit(sel, "path")
                event.accept()
                return

        elif key == Qt.Key.Key_C and modifiers == Qt.KeyboardModifier.ControlModifier:
            if sel:
                self.itemsCopyRequested.emit(sel, "name")
                event.accept()
                return

        super().keyPressEvent(event)

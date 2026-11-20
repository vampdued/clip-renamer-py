"""history_dialog.py — Interactive rename history browser and batch rollback dialog.

The dialog lists rename batches (with per-item undo state and re-apply of the
undone part) AND captured data edits (the ``data_edit`` rows the edit tools
record) as their own rows — actor-tagged, with operation/target/summary —
undoable from here too. The selection model stays id-based: each row carries
``(kind, undo_id)`` in ``UserRole``, never a list index, so undo can never
address the wrong row. Batch undo/re-apply callbacks stay batch-only: undo
receives ``(undo_id, kind)``; re-apply receives the batch id.
Grouped History undo (schema v10): rows sharing one ``undo_group_id``
collapse to ONE row keyed by (``data_edit_group``, group id); a 1-row
group still renders as a plain single entry. Undo on a group row undoes
the whole group via the plane group op.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from design_system import (
    DSButton,
    DSDialog,
    DSMasterDetailView,
    DSSearchInput,
    DSTableWidget,
)
from design_system.font_config import get_ui_font
from design_system.tokens import SpatialTokens, active_tokens

#: Row kinds carried in the selection model (column 0's UserRole).
KIND_BATCH = "batch"
KIND_DATA_EDIT = "data_edit"
KIND_DATA_EDIT_GROUP = "data_edit_group"


class RenameHistoryDialog(DSDialog):
    """Browses previous batch operations and data edits, with rollback capabilities."""

    def __init__(
        self,
        history_data: List[Dict[str, Any]],
        undo_callback: Callable[[int, str], Any],  # receives (undo_id, kind), never a list index
        reapply_callback: Optional[Callable[[int], Any]] = None,  # batches only: receives the batch id
        parent: Optional[QWidget] = None,
        data_edits: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.data_edits: List[Dict[str, Any]] = list(data_edits or [])
        super().__init__(
            title="Rename history",
            subtitle=f"{len(history_data)} {'batch' if len(history_data) == 1 else 'batches'}, {len(self.data_edits)} {'data edit' if len(self.data_edits) == 1 else 'data edits'} recorded",
            icon_name="history",
            parent=parent,
        )
        self.set_preferred_size(980, 640)
        self.setMinimumSize(740, 480)
        self.history_data = history_data
        self.undo_callback = undo_callback
        self.reapply_callback = reapply_callback
        self.current_filter_mode = "all"

        # --------------------------------------------------------------
        # Master Pane (Left): Filter toolbar + History table
        # --------------------------------------------------------------
        master_container = QWidget()
        master_layout = QVBoxLayout(master_container)
        master_layout.setContentsMargins(0, 0, SpatialTokens.SPACE_2, 0)
        master_layout.setSpacing(SpatialTokens.SPACE_2)

        master_header = QWidget()
        m_layout = QHBoxLayout(master_header)
        m_layout.setContentsMargins(0, 0, 0, 0)
        m_layout.setSpacing(SpatialTokens.SPACE_2)
        master_title = QLabel("History")
        master_title.setProperty("class", "section-title")
        m_layout.addWidget(master_title, alignment=Qt.AlignmentFlag.AlignVCenter)
        m_layout.addStretch(1)
        master_header.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)
        master_layout.addWidget(master_header)

        # Search Bar
        self.search_input = DSSearchInput(placeholder="Filter history… (Ctrl+F)")
        self.search_input.setMaximumWidth(16777215)
        self.search_input.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)
        self.search_input.searchChanged.connect(self._apply_filter)
        self.search_input.textCleared.connect(self._apply_filter)
        master_layout.addWidget(self.search_input)

        # Filter Segment Pills (Zero layout shift: identical 1px border in all states)
        filter_layout = QHBoxLayout()
        filter_layout.setSpacing(SpatialTokens.SPACE_2)
        filter_layout.setContentsMargins(0, 0, 0, 0)

        self.btn_filter_all = QPushButton("All")
        self.btn_filter_all.setObjectName("HistoryFilterTab")
        self.btn_filter_all.setProperty("active", "true")

        self.btn_filter_batches = QPushButton("Batches")
        self.btn_filter_batches.setObjectName("HistoryFilterTab")
        self.btn_filter_batches.setProperty("active", "false")

        self.btn_filter_edits = QPushButton("Data edits")
        self.btn_filter_edits.setObjectName("HistoryFilterTab")
        self.btn_filter_edits.setProperty("active", "false")

        for btn in (self.btn_filter_all, self.btn_filter_batches, self.btn_filter_edits):
            btn.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)

        self.btn_filter_all.clicked.connect(lambda: self._set_filter_mode("all"))
        self.btn_filter_batches.clicked.connect(lambda: self._set_filter_mode("batch"))
        self.btn_filter_edits.clicked.connect(lambda: self._set_filter_mode("data_edit"))

        filter_layout.addWidget(self.btn_filter_all)
        filter_layout.addWidget(self.btn_filter_batches)
        filter_layout.addWidget(self.btn_filter_edits)
        filter_layout.addStretch(1)
        master_layout.addLayout(filter_layout)

        # History Table
        self.summary_table = DSTableWidget()
        self.summary_table.setObjectName("HistoryTable")
        self.summary_table.context_menu_enabled = False
        self.summary_table.setColumnCount(3)
        self.summary_table.setHorizontalHeaderLabels(["Date & time", "Kind", "Summary"])
        self.summary_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.summary_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.summary_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.summary_table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.summary_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.summary_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.summary_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.summary_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        # Fixed columns are measured from the fonts in use, not hardcoded:
        # the old 145/95 elided the timestamp ("2026-10-27 ...") and the
        # kind ("Rename ...") — same zero-slack defect as the main table's
        # fixed columns (found 2026-11-06 eyeball).
        self.summary_table.setColumnWidth(0, self._fit_column_width("Date & time", ["2026-10-27 12:14:16"]))
        self.summary_table.setColumnWidth(1, self._fit_column_width("Kind", ["Rename batch", "Data edit"]))
        self.summary_table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.summary_table.verticalHeader().setVisible(False)
        self.summary_table.verticalHeader().setDefaultSectionSize(SpatialTokens.CONTROL_HEIGHT)
        master_layout.addWidget(self.summary_table, 1)

        # --------------------------------------------------------------
        # Details Pane (Right): Header + Rich styled card inspector
        # --------------------------------------------------------------
        details_container = QWidget()
        details_layout = QVBoxLayout(details_container)
        details_layout.setContentsMargins(SpatialTokens.SPACE_2, 0, 0, 0)
        details_layout.setSpacing(SpatialTokens.SPACE_2)

        details_header = QWidget()
        d_layout = QHBoxLayout(details_header)
        d_layout.setContentsMargins(0, 0, 0, 0)
        d_layout.setSpacing(SpatialTokens.SPACE_2)

        details_title = QLabel("Details")
        details_title.setProperty("class", "section-title")
        d_layout.addWidget(details_title, alignment=Qt.AlignmentFlag.AlignVCenter)
        d_layout.addStretch(1)

        self.copy_details_button = DSButton(
            "Copy details",
            variant="ghost",
            size="sm",
            icon_name="copy",
            callback=self._on_copy_details,
        )
        self.copy_details_button.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)
        d_layout.addWidget(self.copy_details_button, alignment=Qt.AlignmentFlag.AlignVCenter)
        details_header.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)
        details_layout.addWidget(details_header)

        self.details_text = QTextBrowser()
        self.details_text.setReadOnly(True)
        self.details_text.setOpenLinks(False)
        self.details_text.anchorClicked.connect(self._on_anchor_clicked)
        self.details_text.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.details_text.setObjectName("HistoryDetailsView")
        details_layout.addWidget(self.details_text, 1)

        # --------------------------------------------------------------
        # Responsive Master-Detail Splitter
        # --------------------------------------------------------------
        self.master_detail = DSMasterDetailView(
            master_container,
            details_container,
            initial_ratio=(0.46, 0.54),
            min_master_width=360,
            min_detail_width=380,
            handle_width=1,
        )
        self.content_layout.addWidget(self.master_detail, 1)

        # --------------------------------------------------------------
        # Footer Action Buttons
        # --------------------------------------------------------------
        self.reapply_button = DSButton(
            "Re-apply selected…",
            variant="default",
            size="md",
            icon_name="redo",
            callback=self.on_reapply_clicked,
        )
        self.reapply_button.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)
        self.reapply_button.setEnabled(False)
        self.footer_layout.insertWidget(0, self.reapply_button)

        self.undo_button = DSButton(
            "Undo selected",
            variant="danger",
            size="md",
            icon_name="undo",
            callback=self.on_undo_clicked,
        )
        self.undo_button.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)
        self.undo_button.setEnabled(False)
        self.footer_layout.insertWidget(1, self.undo_button)

        self.close_button = self.add_action_button("Close", callback=self.reject)
        self.close_button.setFixedHeight(SpatialTokens.CONTROL_HEIGHT)

        # Tab Order
        self.setTabOrder(self.search_input, self.btn_filter_all)
        self.setTabOrder(self.btn_filter_all, self.btn_filter_batches)
        self.setTabOrder(self.btn_filter_batches, self.btn_filter_edits)
        self.setTabOrder(self.btn_filter_edits, self.summary_table)
        self.setTabOrder(self.summary_table, self.details_text)
        self.setTabOrder(self.details_text, self.copy_details_button)
        self.setTabOrder(self.copy_details_button, self.reapply_button)
        self.setTabOrder(self.reapply_button, self.undo_button)
        self.setTabOrder(self.undo_button, self.close_button)

        self.summary_table.itemSelectionChanged.connect(self.on_history_select)

        self.populate_summary_table()
        if self.summary_table.rowCount() > 0:
            self.summary_table.selectRow(0)
        else:
            self._show_empty_details()

    # ------------------------------------------------------------------
    # Filtering & Category Segments
    # ------------------------------------------------------------------

    def _set_filter_mode(self, mode: str) -> None:
        self.current_filter_mode = mode
        self.btn_filter_all.setProperty("active", "true" if mode == "all" else "false")
        self.btn_filter_batches.setProperty("active", "true" if mode == "batch" else "false")
        self.btn_filter_edits.setProperty("active", "true" if mode == "data_edit" else "false")
        for btn in (self.btn_filter_all, self.btn_filter_batches, self.btn_filter_edits):
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._apply_filter()

    def _update_filter_counts(self) -> None:
        num_batches = len(self.history_data)
        group_items = self._group_data_edits(list(reversed(self.data_edits)))
        num_edits = len(group_items)
        total = num_batches + num_edits

        self.btn_filter_all.setText(f"All ({total})")
        self.btn_filter_batches.setText(f"Batches ({num_batches})")
        self.btn_filter_edits.setText(f"Data edits ({num_edits})")

    def _apply_filter(self) -> None:
        query = self.search_input.text().strip().lower()
        filter_mode = self.current_filter_mode

        first_visible_row = -1
        visible_count = 0

        for row in range(self.summary_table.rowCount()):
            item_0 = self.summary_table.item(row, 0)
            item_1 = self.summary_table.item(row, 1)
            item_2 = self.summary_table.item(row, 2)
            if item_0 is None:
                continue
            key = item_0.data(Qt.ItemDataRole.UserRole)
            kind = key[0] if isinstance(key, tuple) else ""

            # Check kind filter
            kind_match = True
            if filter_mode == "batch" and kind != KIND_BATCH:
                kind_match = False
            elif filter_mode == "data_edit" and kind not in (KIND_DATA_EDIT, KIND_DATA_EDIT_GROUP):
                kind_match = False

            # Check text query (includes extended search blob in UserRole + 1)
            text_match = True
            if query:
                search_blob = item_0.data(Qt.ItemDataRole.UserRole + 1) or ""
                row_text = f"{item_0.text()} {item_1.text() if item_1 else ''} {item_2.text() if item_2 else ''} {search_blob}".lower()
                text_match = query in row_text

            should_hide = not (kind_match and text_match)
            self.summary_table.setRowHidden(row, should_hide)
            if not should_hide:
                visible_count += 1
                if first_visible_row == -1:
                    first_visible_row = row

        current = self.summary_table.currentRow()
        if current >= 0 and self.summary_table.isRowHidden(current):
            if first_visible_row >= 0:
                self.summary_table.selectRow(first_visible_row)
            else:
                self.summary_table.clearSelection()
                self._show_empty_details("No matching history records")
                self._set_actions_for(None, None)
        elif current < 0 and first_visible_row >= 0:
            self.summary_table.selectRow(first_visible_row)
        elif visible_count == 0:
            self._show_empty_details("No matching history records")
            self._set_actions_for(None, None)

    # ------------------------------------------------------------------
    # Batch state helpers (per-item undo state)
    # ------------------------------------------------------------------

    def _fit_column_width(self, header_label: str, samples: List[str]) -> int:
        """Width that fits a header label and its longest sample value.

        Same accounting as the main table's content minimums (13px body,
        12px semibold header, QSS cell padding + 4px slack, plus the
        delegate focus-frame margins, header margins and frame width
        read from the live style — the ~9px the 2026-11-06 accounting
        missed on the main table, corrected 2026-11-07).
        """
        body_fm = QFontMetrics(get_ui_font(13))
        header_fm = QFontMetrics(get_ui_font(12, bold=True))
        widest = header_fm.horizontalAdvance(header_label)
        for sample in samples:
            widest = max(widest, body_fm.horizontalAdvance(sample))
        style = self.summary_table.style()
        pad = (
            2 * SpatialTokens.SPACE_2
            + 4
            + 2 * style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, self.summary_table)
            + 2 * style.pixelMetric(QStyle.PM_HeaderMargin, None, self.summary_table)
            + style.pixelMetric(QStyle.PM_DefaultFrameWidth, None, self.summary_table)
        )
        return widest + pad

    @staticmethod
    def _format_ts(raw: Any) -> str:
        try:
            return datetime.fromisoformat(raw).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            return str(raw) if raw else "Invalid Date"

    @staticmethod
    def _counts(entry: Dict[str, Any]) -> Tuple[int, int]:
        """(applied, undone) item counts for a batch entry, tolerant of old data."""
        if "applied_items" in entry or "undone_items" in entry:
            return int(entry.get("applied_items", 0)), int(entry.get("undone_items", 0))
        renamed = [op for op in entry.get("renames", []) if not op.get("error")]
        if entry.get("is_undone"):
            return 0, len(renamed)
        return len(renamed), 0

    def _state_text(self, entry: Dict[str, Any]) -> str:
        applied, undone = self._counts(entry)
        if undone and applied:
            return f"Partial ({undone}/{applied + undone} undone)"
        if undone:
            return "Undone"
        return "Applied"

    # ------------------------------------------------------------------
    # Table population / selection model
    # ------------------------------------------------------------------

    def _add_row(
        self,
        ts: str,
        kind_label: str,
        summary: str,
        kind: str,
        undo_id: Any,
        search_blob: str = "",
    ) -> None:
        row_pos = self.summary_table.rowCount()
        self.summary_table.insertRow(row_pos)
        ts_item = QTableWidgetItem(ts)
        ts_item.setData(Qt.ItemDataRole.UserRole, (kind, undo_id))
        if search_blob:
            ts_item.setData(Qt.ItemDataRole.UserRole + 1, search_blob)
        ts_item.setToolTip(ts)
        self.summary_table.setItem(row_pos, 0, ts_item)

        kind_item = QTableWidgetItem(kind_label)
        kind_item.setToolTip(kind_label)
        self.summary_table.setItem(row_pos, 1, kind_item)

        summary_item = QTableWidgetItem(summary)
        summary_item.setToolTip(summary)
        self.summary_table.setItem(row_pos, 2, summary_item)

    @staticmethod
    def _group_data_edits(edits: List[Dict[str, Any]]) -> List[Any]:
        """Collapse shared-group rows into one display item per group.

        Returns items in first-occurrence order: ("single", edit) for
        NULL-group rows and 1-row groups, ("group", group_id, members)
        for groups of 2+. Grouping preserves the caller's iteration
        order exactly — it only collapses, never re-sorts — so the
        existing display order is unchanged.
        """
        groups: Dict[str, List[Dict[str, Any]]] = {}
        order: List[Any] = []
        for edit in edits:
            gid = edit.get("undo_group_id")
            if not gid:
                order.append(("single", edit))
                continue
            if gid not in groups:
                groups[gid] = []
                order.append(("group", gid))
            groups[gid].append(edit)
        items: List[Any] = []
        for item in order:
            if item[0] == "single":
                items.append(item)
            else:
                members = groups[item[1]]
                if len(members) == 1:
                    items.append(("single", members[0]))
                else:
                    items.append(("group", item[1], members))
        return items

    def populate_summary_table(self) -> None:
        self.summary_table.setRowCount(0)
        # Entries arrive chronological (oldest first); display newest first.
        # The selection model is id-based: each row carries (kind, undo_id),
        # never a list index, so undo can never address the wrong row.
        for entry in reversed(self.history_data):
            batch_id = entry.get("id")
            renames = entry.get("renames", [])
            num_files = len(renames)
            summary = f"{num_files} {'file' if num_files == 1 else 'files'}"
            state = self._state_text(entry)
            if state != "Applied":
                summary += f" — {state}"

            # Assemble searchable terms (source/target filenames, clip ids)
            blob_parts = []
            for r in renames:
                blob_parts.append(os.path.basename(r.get("src", "")))
                blob_parts.append(os.path.basename(r.get("dst", "")))
                if r.get("clip_id"):
                    blob_parts.append(r["clip_id"])

            self._add_row(
                self._format_ts(entry.get("timestamp")),
                "Rename batch",
                summary,
                KIND_BATCH,
                batch_id,
                search_blob=" ".join(blob_parts),
            )

        for item in self._group_data_edits(list(reversed(self.data_edits))):
            if item[0] == "single":
                edit = item[1]
                summary = f"{edit.get('actor', '?')}: {edit.get('operation', '?')} → {edit.get('target', '?')}"
                if edit.get("is_undone"):
                    summary += " — undone"
                blob = f"{edit.get('actor', '')} {edit.get('operation', '')} {edit.get('target', '')} {edit.get('summary', '')}"
                self._add_row(
                    self._format_ts(edit.get("created_at")),
                    "Data edit",
                    summary,
                    KIND_DATA_EDIT,
                    edit.get("id"),
                    search_blob=blob,
                )
            else:
                _, gid, members = item
                undone = sum(1 for m in members if m.get("is_undone"))
                summary = f"{members[0].get('actor', '?')}: {len(members)} edits (grouped)"
                if undone == len(members):
                    summary += " — undone"
                elif undone:
                    summary += f" — Partial ({undone}/{len(members)} undone)"
                blob_parts = [members[0].get("actor", ""), gid]
                for m in members:
                    blob_parts.append(m.get("operation", ""))
                    blob_parts.append(m.get("target", ""))
                    blob_parts.append(m.get("summary", ""))
                self._add_row(
                    self._format_ts(members[0].get("created_at")),
                    "Data edit group",
                    summary,
                    KIND_DATA_EDIT_GROUP,
                    gid,
                    search_blob=" ".join(blob_parts),
                )

        self._update_filter_counts()
        self._apply_filter()

    def refresh(
        self,
        history_data: List[Dict[str, Any]],
        data_edits: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Reload with fresh history data (e.g. after an external mutation).

        Read-only view: safe to call while the dialog is open. The selection
        is preserved by (kind, id) so the action buttons keep addressing it.
        """
        current = self._selection_key()
        self.history_data = history_data
        self.data_edits = list(data_edits or [])
        self.populate_summary_table()
        if current[0] is not None:
            self._select_key(*current)

    def _select_key(self, kind: str, undo_id: Any) -> None:
        for row in range(self.summary_table.rowCount()):
            item = self.summary_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == (kind, undo_id):
                self.summary_table.selectRow(row)
                return

    def _entry_for(self, kind: Any, undo_id: Any) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """Return (kind, entry) for a selection-model key; (None, None) when unknown."""
        if kind == KIND_BATCH and isinstance(undo_id, int):
            for entry in self.history_data:
                if entry.get("id") == undo_id:
                    return kind, entry
        elif kind == KIND_DATA_EDIT and isinstance(undo_id, int):
            for edit in self.data_edits:
                if edit.get("id") == undo_id:
                    return kind, edit
        elif kind == KIND_DATA_EDIT_GROUP and isinstance(undo_id, str):
            members = [e for e in self.data_edits if e.get("undo_group_id") == undo_id]
            if len(members) >= 2:
                return kind, {"group_id": undo_id, "edits": members}
        return None, None

    def _selection_key(self) -> Tuple[Optional[str], Any]:
        item = self.summary_table.item(self.summary_table.currentRow(), 0)
        if item is None:
            return None, None
        key = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(key, tuple) or len(key) != 2:
            return None, None
        return key[0], key[1]

    # ------------------------------------------------------------------
    # Rich HTML Details View (Unified Card Styling & 4/8px Design Tokens)
    # ------------------------------------------------------------------

    @staticmethod
    def _card_table_open(tokens: Any, margin_bottom: int = SpatialTokens.SPACE_2) -> str:
        return (
            f'<table width="100%" cellpadding="12" cellspacing="0" style="'
            f'background-color: {tokens.BG_ELEVATED}; '
            f'border: 1px solid {tokens.BORDER_DEFAULT}; '
            f'border-radius: 6px; '
            f'margin-bottom: {margin_bottom}px;">'
            f'<tr><td>'
        )

    @staticmethod
    def _card_table_close() -> str:
        return "</td></tr></table>"

    def _show_empty_details(self, heading: str = "Select an entry to view details") -> None:
        tokens = active_tokens()
        subtext = (
            "No history records match your filter."
            if "matching" in heading
            else "Browse batches and data edits from the list on the left to inspect file diffs and rollback states."
        )
        card_open = RenameHistoryDialog._card_table_open(tokens, margin_bottom=SpatialTokens.SPACE_2)
        card_close = RenameHistoryDialog._card_table_close()
        self.details_text.setHtml(
            f'<div style="text-align: center; margin-top: 48px; font-family: Inter, Segoe UI, sans-serif;">'
            f"{card_open}"
            f'<div style="padding: 24px 16px;">'
            f'<div style="font-size: 15px; font-weight: 700; color: {tokens.TEXT_PRIMARY}; margin-bottom: 8px;">'
            f"{heading}"
            f"</div>"
            f'<div style="font-size: 13px; color: {tokens.TEXT_MUTED}; line-height: 18px; max-width: 340px; margin: 0 auto;">'
            f"{subtext}"
            f"</div>"
            f"</div>"
            f"{card_close}"
            f"</div>"
        )

    @staticmethod
    def _format_rename_card(op: Dict[str, Any], index: int, total: int, tokens: Any) -> str:
        src_base = os.path.basename(op.get("src", "?"))
        dst_base = os.path.basename(op.get("dst", "?"))
        clip_id = op.get("clip_id")
        is_undone = op.get("undo_state") == "undone"

        status_label = (
            f' <span style="color: {tokens.ACCENT_DANGER}; font-size: 12px; font-weight: 600;">(undone)</span>'
            if is_undone
            else ""
        )

        clip_id_row = ""
        if clip_id:
            clip_id_badge = (
                f'<span style="background-color: {tokens.BADGE_4K_BG}; color: {tokens.BADGE_4K_FG}; '
                f'border: 1px solid {tokens.BADGE_4K_BORDER}; border-radius: 4px; padding: 2px 7px; '
                f'font-family: Consolas, monospace; font-size: 12px; font-weight: 700;">'
                f"{clip_id}"
                f"</span>"
            )
            clip_id_row = (
                f"<tr>"
                f'<td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; font-size: 13px; vertical-align: middle;">Clip ID:</td>'
                f'<td style="vertical-align: middle;">'
                f"{clip_id_badge}&nbsp;&nbsp;&nbsp;"
                f'<a href="copy:{clip_id}" style="color: {tokens.TEXT_MUTED}; text-decoration: none; font-size: 12px;">[Copy ID]</a>'
                f"</td>"
                f"</tr>"
            )

        card_open = RenameHistoryDialog._card_table_open(tokens, margin_bottom=SpatialTokens.SPACE_2)
        card_close = RenameHistoryDialog._card_table_close()

        return (
            f"{card_open}"
            f'<div style="font-size: 12px; color: {tokens.TEXT_MUTED}; margin-bottom: 6px;">'
            f"File {index} of {total}{status_label}"
            f"</div>"
            f'<table width="100%" cellpadding="2" cellspacing="0">'
            f"<tr>"
            f'<td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; font-size: 13px; vertical-align: top;">From:</td>'
            f'<td style="font-family: Consolas, monospace; font-size: 12px; color: {tokens.TEXT_SECONDARY}; word-break: break-all;">'
            f"{src_base}"
            f"</td>"
            f"</tr>"
            f"<tr>"
            f'<td align="center" style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.ACCENT_PRIMARY}; font-size: 15px; line-height: 14px; font-weight: bold;">↓</td>'
            f"<td></td>"
            f"</tr>"
            f"<tr>"
            f'<td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.ACCENT_PRIMARY}; font-size: 13px; font-weight: 600; vertical-align: top;">To:</td>'
            f'<td style="font-family: Consolas, monospace; font-size: 13px; color: {tokens.TEXT_PRIMARY}; font-weight: 600; word-break: break-all;">'
            f"{dst_base}"
            f"</td>"
            f"</tr>"
            f"{clip_id_row}"
            f"</table>"
            f"{card_close}"
        )

    def _batch_details_html(self, entry: Dict[str, Any]) -> str:
        tokens = active_tokens()
        applied, undone = self._counts(entry)
        total = applied + undone

        if applied == 0 and undone:
            status_pill = f'<span style="background-color: {tokens.BADGE_DANGER_BG}; color: {tokens.BADGE_DANGER_FG}; border: 1px solid {tokens.BADGE_DANGER_BORDER}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Undone</span>'
            status_msg = "Every file in this batch has been undone."
        elif undone:
            status_pill = f'<span style="background-color: {tokens.BADGE_4K_BG}; color: {tokens.ACCENT_WARNING}; border: 1px solid {tokens.ACCENT_WARNING}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Partial ({undone}/{total})</span>'
            status_msg = (
                f"{undone} of {total} {'file is' if undone == 1 else 'files are'} undone; the rest are still renamed."
            )
        else:
            status_pill = f'<span style="background-color: {tokens.BADGE_4K_BG}; color: {tokens.BADGE_4K_FG}; border: 1px solid {tokens.BADGE_4K_BORDER}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Applied</span>'
            status_msg = f"All {total} {'file' if total == 1 else 'files'} renamed successfully."

        ts_raw = entry.get("timestamp", "N/A")
        formatted_ts = RenameHistoryDialog._format_ts(ts_raw)
        batch_id = entry.get("id", "N/A")

        card_open = RenameHistoryDialog._card_table_open(tokens, margin_bottom=SpatialTokens.SPACE_3)
        card_close = RenameHistoryDialog._card_table_close()

        header_card = (
            f"{card_open}"
            f'<table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 8px;">'
            f"<tr>"
            f'<td style="font-size: 16px; font-weight: 700; color: {tokens.TEXT_PRIMARY}; vertical-align: middle;">'
            f"Rename batch #{batch_id}"
            f"</td>"
            f'<td align="right" style="vertical-align: middle;">{status_pill}</td>'
            f"</tr>"
            f"</table>"
            f'<table cellpadding="3" cellspacing="0" style="font-size: 13px;">'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Timestamp:</td><td style="color: {tokens.TEXT_PRIMARY}; font-family: Consolas, monospace;">{formatted_ts}</td></tr>'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Scope:</td><td style="color: {tokens.TEXT_SECONDARY};">{total} file(s)</td></tr>'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Status:</td><td style="color: {tokens.TEXT_SECONDARY}; font-style: italic;">{status_msg}</td></tr>'
            f"</table>"
            f"{card_close}"
        )

        renames = entry.get("renames", [])
        file_cards = []
        for idx, op in enumerate(renames, 1):
            file_cards.append(RenameHistoryDialog._format_rename_card(op, idx, len(renames), tokens))

        renamed_header = (
            f'<div style="font-size: 12px; font-weight: 600; color: {tokens.TEXT_MUTED}; margin-bottom: 6px; text-transform: uppercase; letter-spacing: 0.5px;">'
            f"Renamed Files ({len(renames)})"
            f"</div>"
        )
        return header_card + renamed_header + "".join(file_cards)

    def _data_edit_details_html(self, edit: Dict[str, Any]) -> str:
        tokens = active_tokens()
        edit_id = edit.get("id")
        op = edit.get("operation", "N/A")
        target = edit.get("target", "N/A")
        actor = edit.get("actor", "N/A")
        summary = edit.get("summary", "")
        is_undone = edit.get("is_undone", False)

        status_badge = (
            f'<span style="background-color: {tokens.BADGE_DANGER_BG}; color: {tokens.BADGE_DANGER_FG}; border: 1px solid {tokens.BADGE_DANGER_BORDER}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Undone</span>'
            if is_undone
            else f'<span style="background-color: {tokens.BADGE_4K_BG}; color: {tokens.BADGE_4K_FG}; border: 1px solid {tokens.BADGE_4K_BORDER}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Applied</span>'
        )

        forward = edit.get("forward")
        forward_html = ""
        if isinstance(forward, dict) and forward:
            rows = []
            for k, v in forward.items():
                val_str = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
                rows.append(
                    f"<tr>"
                    f'<td style="color: {tokens.TEXT_MUTED}; font-size: 13px; width: {SpatialTokens.LABEL_COL_WIDTH}px; font-family: Consolas, monospace; vertical-align: top;">{k}:</td>'
                    f'<td style="color: {tokens.TEXT_PRIMARY}; font-size: 13px; font-family: Consolas, monospace; font-weight: 600; word-break: break-all;">{val_str}</td>'
                    f"</tr>"
                )
            forward_html = (
                f'<div style="margin-top: 10px; padding-top: 8px; border-top: 1px solid {tokens.BORDER_SUBTLE};">'
                f'<div style="color: {tokens.TEXT_MUTED}; font-size: 12px; margin-bottom: 4px; font-weight: 600;">Applied Changes:</div>'
                f'<table width="100%" cellpadding="2" cellspacing="0">{"".join(rows)}</table>'
                f"</div>"
            )

        undone_msg = ""
        if is_undone:
            undone_msg = f'<div style="margin-top: 10px; color: {tokens.ACCENT_DANGER}; font-style: italic; font-size: 13px;">This data edit has already been undone.</div>'

        card_open = RenameHistoryDialog._card_table_open(tokens, margin_bottom=SpatialTokens.SPACE_3)
        card_close = RenameHistoryDialog._card_table_close()

        return (
            f"{card_open}"
            f'<table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 8px;">'
            f"<tr>"
            f'<td style="font-size: 16px; font-weight: 700; color: {tokens.TEXT_PRIMARY}; vertical-align: middle;">'
            f"Data edit #{edit_id}"
            f"</td>"
            f'<td align="right" style="vertical-align: middle;">{status_badge}</td>'
            f"</tr>"
            f"</table>"
            f'<table cellpadding="3" cellspacing="0" style="font-size: 13px;">'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Operation:</td><td style="color: {tokens.TEXT_PRIMARY}; font-weight: 600;">{op}</td></tr>'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Target:</td><td style="font-family: Consolas, monospace; color: {tokens.TEXT_PRIMARY}; font-weight: 600; word-break: break-all;">{target}</td></tr>'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Actor:</td><td style="color: {tokens.TEXT_SECONDARY};">{actor}</td></tr>'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Summary:</td><td style="color: {tokens.TEXT_SECONDARY};">{summary}</td></tr>'
            f"</table>"
            f"{forward_html}"
            f"{undone_msg}"
            f"{card_close}"
        )

    def _data_edit_group_details_html(self, entry: Dict[str, Any]) -> str:
        tokens = active_tokens()
        members = entry.get("edits", [])
        undone = sum(1 for m in members if m.get("is_undone"))
        actor = members[0].get("actor", "N/A") if members else "N/A"

        if undone == len(members) and members:
            group_status = f'<span style="background-color: {tokens.BADGE_DANGER_BG}; color: {tokens.BADGE_DANGER_FG}; border: 1px solid {tokens.BADGE_DANGER_BORDER}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Undone</span>'
            status_msg = "Every edit in this group has been undone."
        elif undone:
            group_status = f'<span style="background-color: {tokens.BADGE_4K_BG}; color: {tokens.ACCENT_WARNING}; border: 1px solid {tokens.ACCENT_WARNING}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Partial ({undone}/{len(members)})</span>'
            status_msg = f"{undone} of {len(members)} edit(s) are undone; undoing the group reverts the rest."
        else:
            group_status = f'<span style="background-color: {tokens.BADGE_4K_BG}; color: {tokens.BADGE_4K_FG}; border: 1px solid {tokens.BADGE_4K_BORDER}; border-radius: 4px; padding: 2px 8px; font-size: 12px; font-weight: 600;">Applied</span>'
            status_msg = "Undoing this group reverts all of its edits as one step."

        member_cards = []
        for edit in members:
            is_u = edit.get("is_undone")
            suffix = (
                f' <span style="color: {tokens.ACCENT_DANGER}; font-size: 12px; font-weight: 600;">(undone)</span>'
                if is_u
                else ""
            )
            e_id = edit.get("id")
            e_op = edit.get("operation", "?")
            e_target = edit.get("target", "?")
            c_open = RenameHistoryDialog._card_table_open(tokens, margin_bottom=SpatialTokens.SPACE_2)
            c_close = RenameHistoryDialog._card_table_close()
            member_cards.append(
                f"{c_open}"
                f'<span style="color: {tokens.TEXT_MUTED}; font-family: Consolas, monospace; font-size: 12px;">#{e_id}</span> '
                f'<span style="color: {tokens.TEXT_PRIMARY}; font-weight: 600; font-size: 13px;">{e_op}</span> '
                f'<span style="color: {tokens.TEXT_MUTED}; font-size: 12px;">→</span> '
                f'<span style="color: {tokens.TEXT_SECONDARY}; font-family: Consolas, monospace; font-size: 12px;">{e_target}</span>'
                f"{suffix}"
                f"{c_close}"
            )

        card_open = RenameHistoryDialog._card_table_open(tokens, margin_bottom=SpatialTokens.SPACE_3)
        card_close = RenameHistoryDialog._card_table_close()

        return (
            f"{card_open}"
            f'<table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 8px;">'
            f"<tr>"
            f'<td style="font-size: 16px; font-weight: 700; color: {tokens.TEXT_PRIMARY}; vertical-align: middle;">'
            f"Data-edit group ({len(members)} edits)"
            f"</td>"
            f'<td align="right" style="vertical-align: middle;">{group_status}</td>'
            f"</tr>"
            f"</table>"
            f'<table cellpadding="3" cellspacing="0" style="font-size: 13px;">'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Actor:</td><td style="color: {tokens.TEXT_SECONDARY};">{actor}</td></tr>'
            f'<tr><td style="width: {SpatialTokens.LABEL_COL_WIDTH}px; color: {tokens.TEXT_MUTED}; vertical-align: top;">Status:</td><td style="color: {tokens.TEXT_SECONDARY}; font-style: italic;">{status_msg}</td></tr>'
            f"</table>"
            f"{card_close}"
            f'<div style="font-size: 12px; font-weight: 600; color: {tokens.TEXT_MUTED}; margin-bottom: 6px; text-transform: uppercase; letter-spacing: 0.5px;">'
            f"Edits in this Group"
            f"</div>"
            f'{"".join(member_cards)}'
        )

    def _set_actions_for(self, kind: Optional[str], entry: Optional[Dict[str, Any]]) -> None:
        if entry is None or kind is None:
            self.undo_button.setEnabled(False)
            self.reapply_button.setEnabled(False)
            return
        if kind == KIND_BATCH:
            applied, undone = self._counts(entry)
            self.undo_button.setEnabled(applied > 0)
            self.reapply_button.setEnabled(undone > 0 and self.reapply_callback is not None)
        elif kind == KIND_DATA_EDIT_GROUP:
            # Group undo acts on the whole group; re-apply stays batch-only.
            members = entry.get("edits", [])
            self.undo_button.setEnabled(any(not m.get("is_undone") for m in members))
            self.reapply_button.setEnabled(False)
        else:  # data edits have no re-apply; undo is all-or-nothing per edit
            self.undo_button.setEnabled(not entry.get("is_undone"))
            self.reapply_button.setEnabled(False)

    # ------------------------------------------------------------------
    # User Interactions & Clipboard
    # ------------------------------------------------------------------

    @Slot(object)
    def _on_anchor_clicked(self, url: Any) -> None:
        raw = url.toString() if hasattr(url, "toString") else str(url)
        if raw.startswith("copy:"):
            text_to_copy = raw[5:]
            cb = QApplication.clipboard()
            if cb:
                cb.setText(text_to_copy)

    @Slot()
    def _on_copy_details(self) -> None:
        text = self.details_text.toPlainText()
        if text:
            cb = QApplication.clipboard()
            if cb:
                cb.setText(text)
                self.copy_details_button.setText("Copied")
                QTimer.singleShot(1500, lambda: self.copy_details_button.setText("Copy details"))

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    @Slot()
    def on_history_select(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            self._show_empty_details()
            self._set_actions_for(None, None)
            return

        kind, undo_id = self._selection_key()
        found_kind, entry = self._entry_for(kind, undo_id)
        if entry is None or found_kind is None:
            danger = active_tokens().ACCENT_DANGER
            self.details_text.setHtml(f"<font color='{danger}'>Error: Invalid history entry.</font>")
            self._set_actions_for(None, None)
            return

        if found_kind == KIND_BATCH:
            self.details_text.setHtml(self._batch_details_html(entry))
        elif found_kind == KIND_DATA_EDIT_GROUP:
            self.details_text.setHtml(self._data_edit_group_details_html(entry))
        else:
            self.details_text.setHtml(self._data_edit_details_html(entry))

        self._set_actions_for(found_kind, entry)

    @Slot()
    def on_undo_clicked(self) -> None:
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            return

        kind, undo_id = self._selection_key()
        found_kind, entry = self._entry_for(kind, undo_id)
        if entry is None or found_kind is None:
            return

        if found_kind == KIND_DATA_EDIT:
            noun = f"data edit #{undo_id} ({entry.get('operation', '?')})"
        elif found_kind == KIND_DATA_EDIT_GROUP:
            noun = f"data-edit group ({len(entry.get('edits', []))} edits)"
        else:
            noun = f"batch #{undo_id}"
        reply = QMessageBox.question(
            self,
            "Confirm Undo",
            f"Are you sure you want to undo this {noun}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.undo_callback(undo_id, found_kind)
            self.accept()

    @Slot()
    def on_reapply_clicked(self) -> None:
        """Re-applies the undone part of the selected batch (confirm-gated).

        Batches only — data edits carry no forward replay. The files may
        have changed since the undo, so this is deliberately a separate,
        explicit action rather than a silent redo.
        """
        selected_items = self.summary_table.selectedItems()
        if not selected_items or self.reapply_callback is None:
            return

        kind, undo_id = self._selection_key()
        found_kind, entry = self._entry_for(kind, undo_id)
        if entry is None or found_kind != KIND_BATCH:
            return
        _, undone = self._counts(entry)

        reply = QMessageBox.question(
            self,
            "Confirm Re-apply",
            f"Re-apply this batch? {undone} {'file' if undone == 1 else 'files'} will be renamed again.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.reapply_callback(undo_id)
            self.accept()

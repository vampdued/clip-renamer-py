"""clip_database_dialog.py — Master-Detail Clip Database Manager."""

from __future__ import annotations

import logging
import os
import pathlib
import sqlite3
import threading
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from database.activity_repo import ActivityRepository
from database.clip_repo import CastMember, ClipQueryFilter, ClipRecordModel, ClipRepository
from database.history_repo import HistoryRepository
from database.revisions import StaleRevisionError
from design_system import (
    DSButton,
    DSCard,
    DSDialog,
    DSLineEdit,
    DSSearchInput,
    DSSegmentedTabs,
    DSTableWidget,
)
from design_system.tokens import active_tokens
from library_publisher import inspect_publish_conflicts, publish_record_best_effort
import source_tags
from ui.controllers.clip_edit_coordinator import ClipEditCoordinator
from ui.controllers.presence_worker import FilePresenceWorker, PresenceSignals
from ui.dialogs.publish_preflight_dialog import PublishPreflightDialog

logger = logging.getLogger(__name__)


def _format_size(size_bytes: Optional[int]) -> str:
    if size_bytes is None or size_bytes <= 0:
        return "—"
    num = float(size_bytes)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if num < 1024.0:
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024.0
    return f"{num:.1f} PB"


class ClipDatabaseDialog(DSDialog):
    """Full-featured database viewer and record management panel for Clip Records."""

    def __init__(
        self,
        clip_repo: ClipRepository,
        history_repo: HistoryRepository,
        activity_repo: ActivityRepository,
        library_path: Optional[str] = None,
        thread_pool: Optional[QThreadPool] = None,
        rescan_callback: Optional[Callable[[List[str]], None]] = None,
        instance_id: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(
            title="Clip Database Manager",
            subtitle="Operational Archive & V.FaP Library Projection",
            icon_name="database",
            parent=parent,
        )
        self.resize(1280, 800)
        self.setMinimumSize(1050, 650)

        self.clip_repo = clip_repo
        self.history_repo = history_repo
        self.activity_repo = activity_repo
        self.library_path = library_path
        self.thread_pool = thread_pool or QThreadPool.globalInstance()
        self.rescan_callback = rescan_callback

        self.edit_coordinator = ClipEditCoordinator(
            clip_repo=self.clip_repo,
            history_repo=self.history_repo,
            activity_repo=self.activity_repo,
            rescan_callback=self.rescan_callback,
            instance_id=instance_id,
        )

        # State
        self.current_filter = ClipQueryFilter(limit=100, offset=0, sort_by="updated_at", sort_order="desc")
        self.client_filter_mode = 0  # 0: All, 1: Online Only, 2: Offline, 3: Unpublished, 4: Conflicts
        self.records: List[ClipRecordModel] = []
        self.displayed_records: List[ClipRecordModel] = []
        self.total_records_count = 0
        self.presence_cache: Dict[str, bool] = {}
        self.v_fap_status_cache: Dict[str, str] = {}
        self.selected_record: Optional[ClipRecordModel] = None
        self.dirty_state = False
        self.staged_records: List[ClipRecordModel] = []

        # Background worker tracking
        self.cancel_token = threading.Event()
        self.presence_signals = PresenceSignals()
        self.presence_signals.presence_updated.connect(self._on_presence_updated)

        # Debounced search timer
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(300)
        self.search_timer.timeout.connect(self._on_search_timer_timeout)

        # Build UI layout
        self._init_ui()
        self.reload_data()

    def _init_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.content_layout.addWidget(splitter, 1)

        # ------------------------------------------------------------------
        # Left Master Pane (~70% width)
        # ------------------------------------------------------------------
        master_widget = QWidget()
        master_layout = QVBoxLayout(master_widget)
        master_layout.setContentsMargins(0, 0, 0, 0)
        master_layout.setSpacing(8)

        # 1. Toolbar: Search + Refresh + Pagination
        toolbar_layout = QHBoxLayout()
        toolbar_layout.setSpacing(8)

        self.search_input = DSSearchInput(placeholder="Search title, year, filename, scene, cast, clip id...")
        self.search_input.textChanged.connect(lambda: self.search_timer.start(300))
        toolbar_layout.addWidget(self.search_input, 1)

        self.refresh_btn = DSButton("Refresh", variant="ghost", icon_name="refresh", callback=self.reload_data)
        toolbar_layout.addWidget(self.refresh_btn)

        toolbar_layout.addSpacing(12)

        self.prev_btn = DSButton("<", variant="ghost", callback=self.prev_page)
        self.page_label = QLabel("Page 1 of 1 (0 records)")
        self.next_btn = DSButton(">", variant="ghost", callback=self.next_page)
        toolbar_layout.addWidget(self.prev_btn)
        toolbar_layout.addWidget(self.page_label)
        toolbar_layout.addWidget(self.next_btn)

        master_layout.addLayout(toolbar_layout)

        # 2. Filter Pill Bar
        self.filter_tabs = DSSegmentedTabs(["All Clips", "Online Only", "Offline", "Unpublished", "Conflicts"])
        self.filter_tabs.currentChanged.connect(self._on_filter_tab_changed)
        master_layout.addWidget(self.filter_tabs)

        # 3. Master Table
        self.table = DSTableWidget()
        self.table.setColumnCount(9)
        self.table.setHorizontalHeaderLabels(
            ["Status", "Clip ID", "Movie Title", "Year", "Scene Tag", "Cast", "Resolution", "Format", "V.FaP"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        header.sectionClicked.connect(self._on_header_section_clicked)

        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        master_layout.addWidget(self.table, 1)

        splitter.addWidget(master_widget)

        # ------------------------------------------------------------------
        # Right Detail Drawer (~30% width)
        # ------------------------------------------------------------------
        self.drawer_card = DSCard()
        self.drawer_card.setMinimumWidth(320)
        self.drawer_layout = self.drawer_card.body_layout
        self.drawer_layout.setSpacing(10)

        # Empty Mode Widget
        self.empty_view = QLabel("Select a clip to inspect and edit details.")
        self.empty_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tokens = active_tokens()
        self.empty_view.setStyleSheet(f"color: {tokens.TEXT_MUTED}; font-size: 13px;")
        self.drawer_layout.addWidget(self.empty_view)

        # Single-Select Mode Container
        self.single_view = QWidget()
        single_layout = QVBoxLayout(self.single_view)
        single_layout.setContentsMargins(0, 0, 0, 0)
        single_layout.setSpacing(8)

        self.clip_id_display = QLabel("—")
        self.clip_id_display.setStyleSheet("font-family: monospace; font-size: 14px; font-weight: 700;")
        single_layout.addWidget(self.clip_id_display)

        self.path_display = DSLineEdit(placeholder="File path", clearable=False)
        self.path_display.setReadOnly(True)
        single_layout.addWidget(self.path_display)

        self.specs_label = QLabel("—")
        self.specs_label.setStyleSheet(f"color: {tokens.TEXT_SECONDARY}; font-size: 11px;")
        single_layout.addWidget(self.specs_label)

        # Form fields
        form_frame = QFrame()
        form_layout = QVBoxLayout(form_frame)
        form_layout.setContentsMargins(0, 4, 0, 4)
        form_layout.setSpacing(6)

        form_layout.addWidget(QLabel("Movie Title:"))
        self.title_input = DSLineEdit(placeholder="Movie Title")
        self.title_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.title_input)

        form_layout.addWidget(QLabel("Year:"))
        self.year_input = DSLineEdit(placeholder="Release Year")
        self.year_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.year_input)

        form_layout.addWidget(QLabel("Cast (comma-separated):"))
        self.cast_input = DSLineEdit(placeholder="e.g. Pooja Hegde, Keerthy Suresh")
        self.cast_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.cast_input)

        form_layout.addWidget(QLabel("Scene Tag:"))
        self.scene_input = DSLineEdit(placeholder="Scene Tag")
        self.scene_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.scene_input)

        form_layout.addWidget(QLabel("Source:"))
        self.source_input = DSLineEdit(placeholder="e.g. BDREMUX, WEB-DL")
        self.source_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.source_input)

        single_layout.addWidget(form_frame)

        # Action buttons for single selection
        single_btn_layout = QHBoxLayout()
        single_btn_layout.setSpacing(6)
        self.save_btn = DSButton("Save Changes", variant="primary", callback=self.save_single_edit)
        self.save_btn.setEnabled(False)
        self.discard_btn = DSButton("Discard", variant="ghost", callback=self.discard_edits)
        self.discard_btn.setEnabled(False)
        single_btn_layout.addWidget(self.save_btn)
        single_btn_layout.addWidget(self.discard_btn)
        single_layout.addLayout(single_btn_layout)

        single_layout.addStretch(1)

        # Primary Bridges for single row
        self.single_stage_btn = DSButton(
            "Stage into Rename Table", variant="outline", icon_name="stage", callback=self.stage_selected
        )
        self.single_publish_btn = DSButton(
            "Publish to V.FaP...", variant="outline", icon_name="database", callback=self.publish_selected
        )
        single_layout.addWidget(self.single_stage_btn)
        single_layout.addWidget(self.single_publish_btn)

        self.drawer_layout.addWidget(self.single_view)

        # Multi-Select Mode Container
        self.multi_view = QWidget()
        multi_layout = QVBoxLayout(self.multi_view)
        multi_layout.setContentsMargins(0, 0, 0, 0)
        multi_layout.setSpacing(10)

        self.multi_summary_label = QLabel("0 clips selected")
        self.multi_summary_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        multi_layout.addWidget(self.multi_summary_label)

        self.multi_details_label = QLabel("Aggregate file size: —")
        self.multi_details_label.setStyleSheet(f"color: {tokens.TEXT_SECONDARY}; font-size: 12px;")
        multi_layout.addWidget(self.multi_details_label)

        multi_layout.addStretch(1)

        self.multi_stage_btn = DSButton(
            "Stage Selected into Rename Table", variant="primary", icon_name="stage", callback=self.stage_selected
        )
        self.multi_publish_btn = DSButton(
            "Publish Selected to V.FaP...", variant="outline", icon_name="database", callback=self.publish_selected
        )
        multi_layout.addWidget(self.multi_stage_btn)
        multi_layout.addWidget(self.multi_publish_btn)

        self.drawer_layout.addWidget(self.multi_view)

        splitter.addWidget(self.drawer_card)
        splitter.setCollapsible(0, False)
        splitter.setCollapsible(1, False)
        splitter.setStretchFactor(0, 7)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([850, 380])

        # Close button in footer
        self.add_action_button("Close", callback=self.close)

    # ----------------------------------------------------------------------
    # Data Loading & Pagination
    # ----------------------------------------------------------------------
    def reload_data(self) -> None:
        if self.dirty_state and not self._prompt_discard_dirty():
            return

        self.records, self.total_records_count = self.clip_repo.query_records(self.current_filter)
        self._inspect_v_fap_statuses_for_records()
        self._apply_client_filter()
        self._update_pagination_ui()
        self._trigger_presence_probe()
        if self.displayed_records and self.table.rowCount() > 0:
            if not self.table.selected_row_indices():
                self.table.selectRow(0)

    def _inspect_v_fap_statuses_for_records(self) -> None:
        if not self.library_path or not os.path.exists(str(self.library_path)):
            for rec in self.records:
                if rec.clip_id:
                    self.v_fap_status_cache[rec.clip_id] = "—"
            return

        try:
            uri = pathlib.Path(str(self.library_path)).resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT id, clip_id, video_path FROM scenes").fetchall()

            scenes_by_clip_id: Dict[str, Any] = {}
            scenes_by_path: Dict[str, Any] = {}
            for r in rows:
                cid = (r["clip_id"] or "").strip().lower()
                if cid:
                    scenes_by_clip_id[cid] = r
                vpath = (r["video_path"] or "").strip()
                if vpath:
                    scenes_by_path[os.path.normcase(os.path.normpath(vpath))] = r
            conn.close()

            for rec in self.records:
                if not rec.clip_id:
                    continue
                cid = rec.clip_id.strip().lower()
                norm_p = os.path.normcase(os.path.normpath(rec.path))
                if cid in scenes_by_clip_id:
                    if norm_p in scenes_by_path:
                        other_cid = (scenes_by_path[norm_p]["clip_id"] or "").strip().lower()
                        if other_cid and other_cid != cid:
                            self.v_fap_status_cache[rec.clip_id] = "Conflict"
                            continue
                    self.v_fap_status_cache[rec.clip_id] = "Published"
                elif norm_p in scenes_by_path:
                    other_cid = (scenes_by_path[norm_p]["clip_id"] or "").strip().lower()
                    if other_cid and other_cid != cid:
                        self.v_fap_status_cache[rec.clip_id] = "Conflict"
                    else:
                        self.v_fap_status_cache[rec.clip_id] = "Unpublished"
                else:
                    self.v_fap_status_cache[rec.clip_id] = "Unpublished"
        except Exception as exc:
            logger.debug("Failed to inspect V.FaP statuses: %s", exc)

    def _trigger_presence_probe(self) -> None:
        self.cancel_token.set()
        self.cancel_token = threading.Event()

        unprobed = [
            (r.clip_id, r.path) for r in self.displayed_records if r.clip_id and r.clip_id not in self.presence_cache
        ]
        if not unprobed:
            return

        worker = FilePresenceWorker(
            items=unprobed,
            signals=self.presence_signals,
            cancel_token=self.cancel_token,
            chunk_size=50,
        )
        self.thread_pool.start(worker)

    def _on_presence_updated(self, clip_id: str, is_online: bool) -> None:
        self.presence_cache[clip_id] = is_online
        tokens = active_tokens()

        for row in range(self.table.rowCount()):
            cid_item = self.table.item(row, 1)
            if cid_item and cid_item.text() == clip_id:
                status_item = self.table.item(row, 0)
                if status_item:
                    status_item.setText("●" if is_online else "●")
                    status_item.setForeground(QColor(tokens.ACCENT_COMMIT if is_online else tokens.ACCENT_DANGER))
                    status_item.setToolTip("Online" if is_online else "Missing / Offline on disk")
                break

    def _apply_client_filter(self) -> None:
        mode = self.client_filter_mode
        if mode == 0:
            self.displayed_records = list(self.records)
        elif mode == 1:
            self.displayed_records = [r for r in self.records if self.presence_cache.get(r.clip_id) is True]
        elif mode == 2:
            self.displayed_records = [r for r in self.records if self.presence_cache.get(r.clip_id) is False]
        elif mode == 3:
            self.displayed_records = [
                r for r in self.records if self.v_fap_status_cache.get(r.clip_id) == "Unpublished"
            ]
        elif mode == 4:
            self.displayed_records = [r for r in self.records if self.v_fap_status_cache.get(r.clip_id) == "Conflict"]
        else:
            self.displayed_records = list(self.records)

        self._populate_table()

    def _populate_table(self) -> None:
        tokens = active_tokens()
        self.table.setRowCount(len(self.displayed_records))
        mono_font = QFont("Consolas", 10)

        for row, rec in enumerate(self.displayed_records):
            # 0: Status dot
            is_online = self.presence_cache.get(rec.clip_id)
            if is_online is True:
                dot_text = "●"
                dot_color = tokens.ACCENT_COMMIT
                tooltip = "Online"
            elif is_online is False:
                dot_text = "●"
                dot_color = tokens.ACCENT_DANGER
                tooltip = "Missing / Offline"
            else:
                dot_text = "○"
                dot_color = tokens.TEXT_MUTED
                tooltip = "Checking presence..."

            item_status = QTableWidgetItem(dot_text)
            item_status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item_status.setForeground(QColor(dot_color))
            item_status.setToolTip(tooltip)
            self.table.setItem(row, 0, item_status)

            # 1: Clip ID
            item_cid = QTableWidgetItem(rec.clip_id or "—")
            item_cid.setFont(mono_font)
            item_cid.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 1, item_cid)

            # 2: Movie Title
            item_title = QTableWidgetItem(rec.movie_title or rec.filename or "—")
            self.table.setItem(row, 2, item_title)

            # 3: Year
            item_year = QTableWidgetItem(rec.year or "—")
            item_year.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 3, item_year)

            # 4: Scene Tag
            item_scene = QTableWidgetItem(rec.scene_tag or "—")
            self.table.setItem(row, 4, item_scene)

            # 5: Cast
            cast_names = ", ".join(m.name or m.code for m in rec.cast) or "—"
            item_cast = QTableWidgetItem(cast_names)
            self.table.setItem(row, 5, item_cast)

            # 6: Resolution
            item_res = QTableWidgetItem(rec.resolution or "—")
            item_res.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 6, item_res)

            # 7: Format
            item_fmt = QTableWidgetItem(rec.media_format or "—")
            item_fmt.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 7, item_fmt)

            # 8: V.FaP Status
            v_status = self.v_fap_status_cache.get(rec.clip_id or "", "—")
            item_vfap = QTableWidgetItem(v_status)
            item_vfap.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if v_status == "Published":
                item_vfap.setForeground(QColor(tokens.ACCENT_COMMIT))
            elif v_status == "Conflict":
                item_vfap.setForeground(QColor(tokens.ACCENT_DANGER))
            else:
                item_vfap.setForeground(QColor(tokens.TEXT_MUTED))
            self.table.setItem(row, 8, item_vfap)

        self._update_drawer_view()

    def _update_pagination_ui(self) -> None:
        limit = self.current_filter.limit
        offset = self.current_filter.offset
        current_page = (offset // limit) + 1 if limit > 0 else 1
        total_pages = max(1, (self.total_records_count + limit - 1) // limit) if limit > 0 else 1

        self.page_label.setText(f"Page {current_page} of {total_pages} ({self.total_records_count} total)")
        self.prev_btn.setEnabled(offset > 0)
        self.next_btn.setEnabled(offset + limit < self.total_records_count)

    def prev_page(self) -> None:
        if self.current_filter.offset > 0:
            if self.dirty_state and not self._prompt_discard_dirty():
                return
            self.current_filter.offset = max(0, self.current_filter.offset - self.current_filter.limit)
            self.reload_data()

    def next_page(self) -> None:
        if self.current_filter.offset + self.current_filter.limit < self.total_records_count:
            if self.dirty_state and not self._prompt_discard_dirty():
                return
            self.current_filter.offset += self.current_filter.limit
            self.reload_data()

    def _on_filter_tab_changed(self, index: int) -> None:
        self.client_filter_mode = index
        self._apply_client_filter()
        self._trigger_presence_probe()

    def _on_search_timer_timeout(self) -> None:
        if self.dirty_state and not self._prompt_discard_dirty():
            return
        query = self.search_input.text().strip()
        self.current_filter.search_text = query if query else None
        self.current_filter.offset = 0
        self.reload_data()

    def _on_header_section_clicked(self, section: int) -> None:
        sort_map = {
            1: "clip_id",
            2: "movie_title",
            3: "year",
        }
        col = sort_map.get(section)
        if not col:
            return

        if self.dirty_state and not self._prompt_discard_dirty():
            return

        if self.current_filter.sort_by == col:
            self.current_filter.sort_order = "desc" if self.current_filter.sort_order == "asc" else "asc"
        else:
            self.current_filter.sort_by = col
            self.current_filter.sort_order = "asc"

        self.current_filter.offset = 0
        self.reload_data()

    # ----------------------------------------------------------------------
    # Selection & Detail Drawer
    # ----------------------------------------------------------------------
    def _on_selection_changed(self) -> None:
        selected_rows = self.table.selected_row_indices()
        if len(selected_rows) == 1 and self.dirty_state:
            # Check dirty before leaving current row
            if not self._prompt_discard_dirty():
                return

        self._update_drawer_view()

    def _update_drawer_view(self) -> None:
        selected_rows = self.table.selected_row_indices()
        count = len(selected_rows)

        if count == 0:
            self.empty_view.setVisible(True)
            self.single_view.setVisible(False)
            self.multi_view.setVisible(False)
            self.selected_record = None
        elif count == 1:
            self.empty_view.setVisible(False)
            self.single_view.setVisible(True)
            self.multi_view.setVisible(False)
            row = selected_rows[0]
            if 0 <= row < len(self.displayed_records):
                self._populate_drawer_single(self.displayed_records[row])
        else:
            self.empty_view.setVisible(False)
            self.single_view.setVisible(False)
            self.multi_view.setVisible(True)
            self._populate_drawer_multi(
                [self.displayed_records[r] for r in selected_rows if 0 <= r < len(self.displayed_records)]
            )

    def _populate_drawer_single(self, record: ClipRecordModel) -> None:
        self.selected_record = record
        self._block_form_signals(True)

        self.clip_id_display.setText(record.clip_id or "—")
        self.path_display.setText(record.path)

        size_str = _format_size(record.size_bytes)
        dur_str = record.duration or "—"
        res_str = record.resolution or "—"
        fmt_str = record.media_format or "—"
        rev_str = f"Rev {record.revision}"
        self.specs_label.setText(f"{res_str} • {fmt_str} • {size_str} • {dur_str} • {rev_str}")

        self.title_input.setText(record.movie_title)
        self.year_input.setText(record.year)
        self.cast_input.setText(", ".join(m.name or m.code for m in record.cast))
        self.scene_input.setText(record.scene_tag)
        self.source_input.setText(record.source)

        self._block_form_signals(False)
        self.set_dirty(False)

    def _populate_drawer_multi(self, records: List[ClipRecordModel]) -> None:
        self.selected_record = None
        self.multi_summary_label.setText(f"{len(records)} clips selected")
        total_size = sum(r.size_bytes or 0 for r in records)
        self.multi_details_label.setText(f"Aggregate file size: {_format_size(total_size)}")

    def _block_form_signals(self, block: bool) -> None:
        self.title_input.blockSignals(block)
        self.year_input.blockSignals(block)
        self.cast_input.blockSignals(block)
        self.scene_input.blockSignals(block)
        self.source_input.blockSignals(block)

    def _on_field_changed(self) -> None:
        if not self.selected_record:
            return
        self.set_dirty(True)

    def set_dirty(self, dirty: bool) -> None:
        self.dirty_state = dirty
        self.save_btn.setEnabled(dirty)
        self.discard_btn.setEnabled(dirty)

    def _prompt_discard_dirty(self) -> bool:
        ret = QMessageBox.question(
            self,
            "Unsaved Changes",
            "You have unsaved changes in the detail inspector. Discard changes?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ret == QMessageBox.StandardButton.Discard:
            self.set_dirty(False)
            return True
        return False

    def discard_edits(self) -> None:
        if self.selected_record:
            self._populate_drawer_single(self.selected_record)

    # ----------------------------------------------------------------------
    # Edit Commit
    # ----------------------------------------------------------------------
    def save_single_edit(self) -> None:
        if not self.selected_record:
            return

        updates: Dict[str, Any] = {}
        new_title = self.title_input.text().strip()
        if new_title != self.selected_record.movie_title:
            updates["movie_title"] = new_title

        new_year = self.year_input.text().strip()
        if new_year != self.selected_record.year:
            updates["year"] = new_year

        new_scene = self.scene_input.text().strip()
        if new_scene != self.selected_record.scene_tag:
            updates["scene_tag"] = new_scene

        new_source = self.source_input.text().strip()
        if new_source != self.selected_record.source:
            updates["source"] = source_tags.normalize_source(new_source)

        new_cast_str = self.cast_input.text().strip()
        current_cast_str = ", ".join(m.name or m.code for m in self.selected_record.cast)
        if new_cast_str != current_cast_str:
            tokens = [t.strip() for t in new_cast_str.split(",") if t.strip()]
            updates["cast"] = [CastMember(name=t) for t in tokens]

        if not updates:
            self.set_dirty(False)
            return

        try:
            updated = self.edit_coordinator.apply_edit(
                path=self.selected_record.path,
                expected_revision=self.selected_record.revision,
                updates=updates,
            )
            self.selected_record = updated
            self.set_dirty(False)

            # Update records in memory
            for i, r in enumerate(self.records):
                if r.path == updated.path:
                    self.records[i] = updated
                    break
            for i, r in enumerate(self.displayed_records):
                if r.path == updated.path:
                    self.displayed_records[i] = updated
                    break

            self._populate_table()
            self._populate_drawer_single(updated)

            QMessageBox.information(self, "Saved", "Clip record updated successfully.")
        except StaleRevisionError:
            QMessageBox.warning(
                self,
                "Conflict Detected",
                "This record was modified by another operation. Reloading record from database.",
            )
            self.reload_data()
        except Exception as exc:
            QMessageBox.critical(self, "Edit Failed", f"Could not save changes: {exc}")

    # ----------------------------------------------------------------------
    # Actions & Bridges
    # ----------------------------------------------------------------------
    def get_selected_records(self) -> List[ClipRecordModel]:
        selected_rows = self.table.selected_row_indices()
        return [self.displayed_records[r] for r in selected_rows if 0 <= r < len(self.displayed_records)]

    def stage_selected(self) -> None:
        selected = self.get_selected_records()
        if not selected:
            return

        offline = [r for r in selected if self.presence_cache.get(r.clip_id) is False]
        if offline:
            ret = QMessageBox.warning(
                self,
                "Offline Clips Selected",
                f"{len(offline)} of the selected clips appear to be offline or missing on disk.\n"
                "Do you still want to stage them into the rename table?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ret != QMessageBox.StandardButton.Yes:
                return

        self.staged_records = list(selected)
        self.accept()

    def get_staged_records(self) -> List[ClipRecordModel]:
        return self.staged_records

    def publish_selected(self) -> None:
        selected = self.get_selected_records()
        if not selected:
            return

        if not self.library_path or not os.path.exists(str(self.library_path)):
            QMessageBox.warning(
                self,
                "V.FaP Catalogue Not Configured",
                "Please configure a valid V.FaP catalogue.sqlite path in Settings before publishing.",
            )
            return

        try:
            report = inspect_publish_conflicts(selected, self.library_path)
        except Exception as exc:
            QMessageBox.critical(self, "Preflight Check Failed", f"Could not inspect library catalogue: {exc}")
            return

        dlg = PublishPreflightDialog(report, self)
        if dlg.exec() != PublishPreflightDialog.Accepted:
            return

        ready_candidates = [c for c in report.candidates if c.action != "conflict_skip"]
        published_count = 0
        errors: List[str] = []

        for cand in ready_candidates:
            res = publish_record_best_effort(cand.record, self.library_path)
            if res.published:
                published_count += 1
            else:
                errors.append(f"{cand.record.filename}: {res.error or res.reason}")

        self.reload_data()

        if errors:
            QMessageBox.warning(
                self,
                "Publish Partial Success",
                f"Published {published_count} clip(s).\n{len(errors)} error(s):\n" + "\n".join(errors[:5]),
            )
        else:
            QMessageBox.information(
                self,
                "Publish Complete",
                f"Successfully published {published_count} clip(s) to V.FaP library catalogue.",
            )

    # ----------------------------------------------------------------------
    # Teardown
    # ----------------------------------------------------------------------
    def closeEvent(self, event) -> None:
        if self.dirty_state and not self._prompt_discard_dirty():
            event.ignore()
            return
        self.search_timer.stop()
        self.cancel_token.set()
        super().closeEvent(event)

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
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from control_plane import ControlPlaneError, RevisionMismatchError, op_clip_edit
from database.activity_repo import ActivityRepository
from database.clip_repo import ClipQueryFilter, ClipRecordModel, ClipRepository
from database.history_repo import HistoryRepository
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
        embedded: bool = False,
        plane: Any = None,
    ) -> None:
        title = "" if embedded else "Clip Database Manager"
        subtitle = None if embedded else "Operational Archive & V.FaP Library Projection"
        icon_name = None if embedded else "database"
        super().__init__(
            title=title,
            subtitle=subtitle,
            icon_name=icon_name,
            parent=parent,
        )
        self.embedded = embedded
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
            self.root_layout.setContentsMargins(0, 0, 0, 0)
        else:
            self.set_preferred_size(1240, 760)
            self.setMinimumSize(920, 520)

        self.clip_repo = clip_repo
        self.history_repo = history_repo
        self.activity_repo = activity_repo
        self.library_path = library_path
        self.thread_pool = thread_pool or QThreadPool.globalInstance()
        self.rescan_callback = rescan_callback
        # Phase 1c: saves route through the control plane (agent field
        # names, actor "user" via the plane, undo rows + activity from the
        # op). The live paths always supply a plane; without one, Save
        # refuses rather than writing through a second edit path.
        self.plane = plane
        self.instance_id = instance_id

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

        tokens = active_tokens()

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

        toolbar_layout.addSpacing(6)

        # Compact Pagination Cluster
        pagination_layout = QHBoxLayout()
        pagination_layout.setSpacing(4)
        self.prev_btn = DSButton("", variant="ghost", icon_name="chevron_left", callback=self.prev_page)
        self.prev_btn.setFixedSize(30, 30)
        self.prev_btn.setToolTip("Previous Page")

        self.page_label = QLabel("Page 1 of 1 (0 total)")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setStyleSheet(
            f"color: {tokens.TEXT_SECONDARY}; font-size: 11px; font-weight: 500; padding: 0 4px;"
        )

        self.next_btn = DSButton("", variant="ghost", icon_name="chevron_right", callback=self.next_page)
        self.next_btn.setFixedSize(30, 30)
        self.next_btn.setToolTip("Next Page")

        pagination_layout.addWidget(self.prev_btn)
        pagination_layout.addWidget(self.page_label)
        pagination_layout.addWidget(self.next_btn)
        toolbar_layout.addLayout(pagination_layout)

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

        # Center-align headers for concise fixed-width columns
        for col_idx in [0, 1, 3, 6, 7, 8]:
            item = self.table.horizontalHeaderItem(col_idx)
            if item:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 46)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 122)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 55)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(4, 110)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(5, 120)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(6, 75)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(7, 60)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(8, 80)
        header.sectionClicked.connect(self._on_header_section_clicked)

        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        master_layout.addWidget(self.table, 1)

        splitter.addWidget(master_widget)

        # ------------------------------------------------------------------
        # Right Detail Drawer (~30% width) inside ScrollArea
        # ------------------------------------------------------------------
        self.drawer_card = DSCard()
        self.drawer_card.setMinimumWidth(340)

        # Scrollable container inside the card
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        drawer_scroll_widget = QWidget()
        self.drawer_layout = QVBoxLayout(drawer_scroll_widget)
        self.drawer_layout.setContentsMargins(0, 0, 0, 0)
        self.drawer_layout.setSpacing(10)

        scroll_area.setWidget(drawer_scroll_widget)
        self.drawer_card.body_layout.addWidget(scroll_area, 1)

        # Empty Mode Widget
        self.empty_view = QLabel("Select a clip to inspect and edit details.")
        self.empty_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_view.setStyleSheet(f"color: {tokens.TEXT_MUTED}; font-size: 13px; padding: 40px 10px;")
        self.drawer_layout.addWidget(self.empty_view)

        # ------------------------------------------------------------------
        # Single-Select Mode Container
        # ------------------------------------------------------------------
        self.single_view = QWidget()
        single_layout = QVBoxLayout(self.single_view)
        single_layout.setContentsMargins(0, 0, 0, 0)
        single_layout.setSpacing(8)

        # 1. Header Row: Clip ID + Copy Button + Presence Badge Pill
        id_row = QHBoxLayout()
        id_row.setSpacing(6)
        id_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.clip_id_display = QLabel("—")
        self.clip_id_display.setStyleSheet(
            f"font-family: Consolas, monospace; font-size: 14px; font-weight: 700; color: {tokens.TEXT_PRIMARY};"
        )
        id_row.addWidget(self.clip_id_display)

        self.copy_id_btn = DSButton("", variant="ghost", icon_name="copy", callback=self._copy_clip_id)
        self.copy_id_btn.setFixedSize(26, 26)
        self.copy_id_btn.setToolTip("Copy Clip ID to clipboard")
        id_row.addWidget(self.copy_id_btn)

        id_row.addStretch(1)

        self.presence_badge = QLabel("● Online")
        self.presence_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.presence_badge.setStyleSheet(
            f"background-color: {tokens.BG_SUBTLE}; color: {tokens.TEXT_MUTED}; "
            f"border: 1px solid {tokens.BORDER_DEFAULT}; border-radius: 10px; "
            f"padding: 2px 8px; font-size: 10px; font-weight: 700;"
        )
        id_row.addWidget(self.presence_badge)
        single_layout.addLayout(id_row)

        # 2. File Path
        single_layout.addWidget(self._create_field_label("FILE PATH"))
        self.path_display = DSLineEdit(placeholder="File path", clearable=False)
        self.path_display.setReadOnly(True)
        single_layout.addWidget(self.path_display)

        # 3. Technical Specs Meta-Pills (2 clean rows to prevent horizontal overflow)
        single_layout.addWidget(self._create_field_label("TECHNICAL SPECIFICATIONS"))
        specs_container = QVBoxLayout()
        specs_container.setSpacing(4)

        specs_row1 = QHBoxLayout()
        specs_row1.setSpacing(6)
        specs_row1.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.pill_res_frame, self.pill_res_val = self._create_spec_pill("RES", "—", tokens)
        self.pill_fmt_frame, self.pill_fmt_val = self._create_spec_pill("FMT", "—", tokens)
        self.pill_dur_frame, self.pill_dur_val = self._create_spec_pill("DUR", "—", tokens)
        specs_row1.addWidget(self.pill_res_frame)
        specs_row1.addWidget(self.pill_fmt_frame)
        specs_row1.addWidget(self.pill_dur_frame)
        specs_row1.addStretch(1)

        specs_row2 = QHBoxLayout()
        specs_row2.setSpacing(6)
        specs_row2.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.pill_size_frame, self.pill_size_val = self._create_spec_pill("SIZE", "—", tokens)
        self.pill_rev_frame, self.pill_rev_val = self._create_spec_pill("REV", "—", tokens)
        specs_row2.addWidget(self.pill_size_frame)
        specs_row2.addWidget(self.pill_rev_frame)
        specs_row2.addStretch(1)

        specs_container.addLayout(specs_row1)
        specs_container.addLayout(specs_row2)
        single_layout.addLayout(specs_container)

        # Retain hidden specs_label for backward compatibility with test assertions
        self.specs_label = QLabel("—")
        self.specs_label.setVisible(False)
        single_layout.addWidget(self.specs_label)

        # 4. Form Fields Frame
        form_frame = QFrame()
        form_layout = QVBoxLayout(form_frame)
        form_layout.setContentsMargins(0, 4, 0, 4)
        form_layout.setSpacing(4)

        form_layout.addWidget(self._create_field_label("MOVIE TITLE"))
        self.title_input = DSLineEdit(placeholder="Movie Title")
        self.title_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.title_input)

        form_layout.addWidget(self._create_field_label("RELEASE YEAR"))
        self.year_input = DSLineEdit(placeholder="Release Year")
        self.year_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.year_input)

        form_layout.addWidget(self._create_field_label("CAST MEMBERS (COMMA-SEPARATED)"))
        self.cast_input = DSLineEdit(placeholder="e.g. Pooja Hegde, Keerthy Suresh")
        self.cast_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.cast_input)

        form_layout.addWidget(self._create_field_label("SCENE TAG"))
        self.scene_input = DSLineEdit(placeholder="Scene Tag")
        self.scene_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.scene_input)

        form_layout.addWidget(self._create_field_label("SOURCE TAG"))
        self.source_input = DSLineEdit(placeholder="e.g. BDREMUX, WEB-DL")
        self.source_input.textChanged.connect(self._on_field_changed)
        form_layout.addWidget(self.source_input)

        single_layout.addWidget(form_frame)

        # 5. Form Actions (Save / Discard)
        single_btn_layout = QHBoxLayout()
        single_btn_layout.setSpacing(6)
        self.save_btn = DSButton("Save Changes", variant="primary", callback=self.save_single_edit)
        self.save_btn.setEnabled(False)
        self.discard_btn = DSButton("Discard", variant="ghost", callback=self.discard_edits)
        self.discard_btn.setEnabled(False)
        single_btn_layout.addWidget(self.save_btn, 1)
        single_btn_layout.addWidget(self.discard_btn)
        single_layout.addLayout(single_btn_layout)

        # 6. Hairline Divider
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {tokens.BORDER_SUBTLE}; border: none; margin: 6px 0;")
        single_layout.addWidget(divider)

        # 7. Bridge Actions
        single_layout.addWidget(self._create_field_label("RECORD BRIDGES"))
        self.single_stage_btn = DSButton(
            "Stage into Rename Table", variant="primary", icon_name="stage", callback=self.stage_selected
        )
        self.single_publish_btn = DSButton(
            "Publish to V.FaP...", variant="default", icon_name="database", callback=self.publish_selected
        )
        single_layout.addWidget(self.single_stage_btn)
        single_layout.addWidget(self.single_publish_btn)

        single_layout.addStretch(1)
        self.drawer_layout.addWidget(self.single_view)

        # ------------------------------------------------------------------
        # Multi-Select Mode Container
        # ------------------------------------------------------------------
        self.multi_view = QWidget()
        multi_layout = QVBoxLayout(self.multi_view)
        multi_layout.setContentsMargins(0, 0, 0, 0)
        multi_layout.setSpacing(10)

        multi_layout.addWidget(self._create_field_label("BATCH SELECTION"))

        self.multi_summary_label = QLabel("0 clips selected")
        self.multi_summary_label.setStyleSheet(f"font-size: 15px; font-weight: 700; color: {tokens.TEXT_PRIMARY};")
        multi_layout.addWidget(self.multi_summary_label)

        # Batch Stats Box
        stats_card = QFrame()
        stats_card.setObjectName("StatsCard")
        stats_card.setStyleSheet(
            f"#StatsCard {{ background-color: {tokens.BG_SUBTLE}; border: 1px solid {tokens.BORDER_DEFAULT}; "
            f"border-radius: 6px; padding: 6px 10px; }} "
            f"#StatsCard QLabel {{ border: none; background: transparent; }}"
        )
        stats_layout = QVBoxLayout(stats_card)
        stats_layout.setContentsMargins(4, 4, 4, 4)
        stats_layout.setSpacing(4)

        self.multi_details_label = QLabel("Aggregate file size: —")
        self.multi_details_label.setStyleSheet(f"color: {tokens.TEXT_SECONDARY}; font-size: 12px; font-weight: 600;")
        stats_layout.addWidget(self.multi_details_label)

        self.multi_presence_label = QLabel("Disk Presence: —")
        self.multi_presence_label.setStyleSheet(f"color: {tokens.TEXT_MUTED}; font-size: 11px;")
        stats_layout.addWidget(self.multi_presence_label)

        self.multi_vfap_label = QLabel("V.FaP Status: —")
        self.multi_vfap_label.setStyleSheet(f"color: {tokens.TEXT_MUTED}; font-size: 11px;")
        stats_layout.addWidget(self.multi_vfap_label)

        multi_layout.addWidget(stats_card)

        # Explanatory Callout
        callout = QLabel(
            "Batch operations apply to all selected records. Staging loads them into the rename table. "
            "Publish reviews conflicts before writing to V.FaP catalogue."
        )
        callout.setWordWrap(True)
        callout.setStyleSheet(f"color: {tokens.TEXT_MUTED}; font-size: 11px; line-height: 1.4;")
        multi_layout.addWidget(callout)

        multi_layout.addStretch(1)

        multi_divider = QFrame()
        multi_divider.setFixedHeight(1)
        multi_divider.setStyleSheet(f"background-color: {tokens.BORDER_SUBTLE}; border: none; margin: 6px 0;")
        multi_layout.addWidget(multi_divider)

        multi_layout.addWidget(self._create_field_label("BATCH BRIDGES"))
        self.multi_stage_btn = DSButton(
            "Stage Selected into Rename Table", variant="primary", icon_name="stage", callback=self.stage_selected
        )
        self.multi_publish_btn = DSButton(
            "Publish Selected to V.FaP...", variant="default", icon_name="database", callback=self.publish_selected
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

    def _create_field_label(self, text: str) -> QLabel:
        tokens = active_tokens()
        lbl = QLabel(text)
        lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {tokens.TEXT_MUTED}; letter-spacing: 0.5px; margin-top: 2px;"
        )
        return lbl

    def _create_spec_pill(self, tag: str, val: str, tokens: Any) -> tuple[QFrame, QLabel]:
        pill = QFrame()
        pill.setStyleSheet(
            f"background-color: {tokens.BG_SUBTLE}; "
            f"border: 1px solid {tokens.BORDER_DEFAULT}; "
            f"border-radius: 4px; "
            f"padding: 2px 6px;"
        )
        p_layout = QHBoxLayout(pill)
        p_layout.setContentsMargins(0, 0, 0, 0)
        p_layout.setSpacing(4)

        t_lbl = QLabel(tag)
        t_lbl.setStyleSheet(
            f"color: {tokens.TEXT_MUTED}; font-size: 9px; font-weight: 700; border: none; background: transparent;"
        )
        v_lbl = QLabel(val)
        v_lbl.setStyleSheet(
            f"color: {tokens.TEXT_PRIMARY}; font-size: 10px; font-weight: 600; border: none; background: transparent;"
        )
        p_layout.addWidget(t_lbl)
        p_layout.addWidget(v_lbl)
        return pill, v_lbl

    def _copy_clip_id(self) -> None:
        if self.selected_record and self.selected_record.clip_id:
            QApplication.clipboard().setText(self.selected_record.clip_id)
            self.copy_id_btn.setToolTip("Copied!")
            QTimer.singleShot(1500, lambda: self.copy_id_btn.setToolTip("Copy Clip ID to clipboard"))

    def _update_presence_badge(self, is_online: Optional[bool]) -> None:
        tokens = active_tokens()
        if is_online is True:
            self.presence_badge.setText("● Online")
            self.presence_badge.setStyleSheet(
                f"background-color: {tokens.BADGE_1080_BG}; color: {tokens.ACCENT_COMMIT}; "
                f"border: 1px solid {tokens.BADGE_1080_BORDER}; border-radius: 10px; "
                f"padding: 2px 8px; font-size: 10px; font-weight: 700;"
            )
            self.presence_badge.setToolTip("File verified present on disk")
        elif is_online is False:
            self.presence_badge.setText("● Offline")
            self.presence_badge.setStyleSheet(
                f"background-color: {tokens.BADGE_DANGER_BG}; color: {tokens.ACCENT_DANGER}; "
                f"border: 1px solid {tokens.BADGE_DANGER_BORDER}; border-radius: 10px; "
                f"padding: 2px 8px; font-size: 10px; font-weight: 700;"
            )
            self.presence_badge.setToolTip("File path is missing or inaccessible on disk")
        else:
            self.presence_badge.setText("○ Checking...")
            self.presence_badge.setStyleSheet(
                f"background-color: {tokens.BG_SUBTLE}; color: {tokens.TEXT_MUTED}; "
                f"border: 1px solid {tokens.BORDER_DEFAULT}; border-radius: 10px; "
                f"padding: 2px 8px; font-size: 10px; font-weight: 700;"
            )
            self.presence_badge.setToolTip("Verifying file presence...")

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
                    status_item.setText("●")
                    status_item.setFont(QFont("Arial", 11, QFont.Weight.Bold))
                    status_item.setForeground(QColor(tokens.ACCENT_COMMIT if is_online else tokens.ACCENT_DANGER))
                    status_item.setToolTip("Online — file exists on disk" if is_online else "Missing / Offline on disk")
                break

        if self.selected_record and self.selected_record.clip_id == clip_id:
            self._update_presence_badge(is_online)
        elif self.multi_view.isVisible():
            selected = self.get_selected_records()
            if selected:
                self._populate_drawer_multi(selected)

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
            item_status.setFont(QFont("Arial", 11, QFont.Weight.Bold))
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
        self.path_display.setToolTip(record.path)

        size_str = _format_size(record.size_bytes)
        dur_str = record.duration or "—"
        res_str = record.resolution or "—"
        fmt_str = record.media_format or "—"
        rev_str = f"Rev {record.revision}"

        self.pill_res_val.setText(res_str)
        self.pill_fmt_val.setText(fmt_str)
        self.pill_size_val.setText(size_str)
        self.pill_dur_val.setText(dur_str)
        self.pill_rev_val.setText(str(record.revision))
        self.specs_label.setText(f"{res_str} • {fmt_str} • {size_str} • {dur_str} • {rev_str}")

        is_online = self.presence_cache.get(record.clip_id)
        self._update_presence_badge(is_online)

        self.title_input.setText(record.movie_title)
        self.year_input.setText(record.year)
        self.cast_input.setText(", ".join(m.name or m.code for m in record.cast))
        self.scene_input.setText(record.scene_tag)
        self.source_input.setText(record.source)

        self._block_form_signals(False)
        self.set_dirty(False)

    def _populate_drawer_multi(self, records: List[ClipRecordModel]) -> None:
        self.selected_record = None
        count = len(records)
        self.multi_summary_label.setText(f"{count} clips selected")
        total_size = sum(r.size_bytes or 0 for r in records)
        self.multi_details_label.setText(f"Aggregate file size: {_format_size(total_size)}")

        online_count = sum(1 for r in records if self.presence_cache.get(r.clip_id) is True)
        offline_count = sum(1 for r in records if self.presence_cache.get(r.clip_id) is False)
        checking_count = count - (online_count + offline_count)
        presence_parts = []
        if online_count:
            presence_parts.append(f"{online_count} online")
        if offline_count:
            presence_parts.append(f"{offline_count} offline")
        if checking_count:
            presence_parts.append(f"{checking_count} checking")
        self.multi_presence_label.setText(f"Disk Presence: {', '.join(presence_parts) if presence_parts else '—'}")

        pub_count = sum(1 for r in records if self.v_fap_status_cache.get(r.clip_id) == "Published")
        unpub_count = sum(1 for r in records if self.v_fap_status_cache.get(r.clip_id) == "Unpublished")
        conflict_count = sum(1 for r in records if self.v_fap_status_cache.get(r.clip_id) == "Conflict")
        vfap_parts = []
        if pub_count:
            vfap_parts.append(f"{pub_count} published")
        if unpub_count:
            vfap_parts.append(f"{unpub_count} unpublished")
        if conflict_count:
            vfap_parts.append(f"{conflict_count} conflict(s)")
        self.multi_vfap_label.setText(f"V.FaP Status: {', '.join(vfap_parts) if vfap_parts else '—'}")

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

        # Field-name map applied at the dialog call site (Phase 1c, item 7):
        # the dialog's form fields are agent names for the plane op, not
        # the repository columns the old coordinator accepted. ``cast``
        # goes in as performer name/code strings and the op resolves them
        # through the shared rulebook (known names gain their code; unknown
        # names are kept name-only, never dropped).
        fields: Dict[str, Any] = {}
        new_title = self.title_input.text().strip()
        if new_title != self.selected_record.movie_title:
            fields["title"] = new_title

        new_year = self.year_input.text().strip()
        if new_year != self.selected_record.year:
            fields["year"] = new_year

        new_scene = self.scene_input.text().strip()
        if new_scene != self.selected_record.scene_tag:
            fields["scene"] = new_scene

        new_source = self.source_input.text().strip()
        if new_source != self.selected_record.source:
            fields["source"] = source_tags.normalize_source(new_source)

        new_cast_str = self.cast_input.text().strip()
        current_cast_str = ", ".join(m.name or m.code for m in self.selected_record.cast)
        if new_cast_str != current_cast_str:
            fields["cast"] = [t.strip() for t in new_cast_str.split(",") if t.strip()]

        if not fields:
            self.set_dirty(False)
            return

        if self.plane is None:
            QMessageBox.critical(self, "Edit Failed", "Cannot save: this dialog was opened without a control plane.")
            return

        try:
            op_clip_edit(
                self.plane,
                src=self.selected_record.path,
                expected_revision=self.selected_record.revision,
                fields=fields,
                confirmed=True,
                instance_id=self.instance_id,
            )
        except RevisionMismatchError:
            QMessageBox.warning(
                self,
                "Conflict Detected",
                "This record was modified by another operation. Reloading record from database.",
            )
            self.reload_data()
            return
        except ControlPlaneError as exc:
            QMessageBox.critical(self, "Edit Failed", f"Could not save changes: {exc}")
            return

        updated = self.clip_repo.get_by_path(self.selected_record.path)
        if updated is None:
            self.reload_data()
            return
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

        # The op emitted the activity row; the window's working set still
        # needs its rescan, which the old coordinator used to trigger.
        if self.rescan_callback:
            try:
                self.rescan_callback([updated.path])
            except Exception as exc:
                logger.debug("Rescan callback failed for %s: %s", updated.path, exc)

        QMessageBox.information(self, "Saved", "Clip record updated successfully.")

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

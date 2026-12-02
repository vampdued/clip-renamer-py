"""Slim MainWindow shell (~250L) using QTableView + ClipTableModel + 1s PRAGMA data_version refresh (zero blockSignals)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from typing import Literal

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.core.facade import ClipRenamerCore, NullUpdateTransport
from clip_renamer.core.media import MediaProbeResult
from clip_renamer.core.updater import PreparedUpdate, UpdateCheckResult, should_auto_check
from clip_renamer.core.workspace import StoreChangeEvent
from clip_renamer.design_system import (
    DSButton,
    DSComboBox,
    DSFrame,
    DSPillLabel,
    DSSearchInput,
    SpatialTokens,
    ThemeManager,
    get_icon,
)
from clip_renamer.domain.clip import ClipEdit
from clip_renamer.ui.copy_format import format_lane_error, humanize_error, plural
from clip_renamer.ui.dialogs import (
    AboutDialog,
    BackupDialog,
    DryRunDialog,
    ExportExchangeDialog,
    HistoryDialog,
    ImportExchangeDialog,
    LibraryDialog,
    McpSetupDialog,
    RelinkDialog,
    RestoreBackupDialog,
    TemplateDialog,
    TmdbTokenDialog,
    UpdateDialog,
)
from clip_renamer.ui.models import CLIP_ID_ROLE, ClipFilterSortProxyModel, ClipTableModel, MediaBadgeDelegate
from clip_renamer.ui.panels import ClipInspectorPanel
from clip_renamer.ui.task_runner import TaskRunner
from clip_renamer.version import APP_NAME

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Thin PySide6 shell delegating all state to WorkspaceStore and all async work to TaskRunner."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self.setWindowTitle(f"{APP_NAME} — {self.core.store.workspace.name}")
        geom = core.config.window_geometry
        if len(geom) == 4 and geom[2] >= 640 and geom[3] >= 480:
            self.setGeometry(geom[0], geom[1], geom[2], geom[3])
        else:
            self.resize(1440, 860)

        self.task_runner = TaskRunner(self)
        self.task_runner.task_finished.connect(self._on_task_finished)
        self.task_runner.task_failed.connect(self._on_task_failed)

        self.table_model = ClipTableModel(self.core.store, self)
        self.proxy_model = ClipFilterSortProxyModel(self)
        self.proxy_model.setSourceModel(self.table_model)
        self._unsub_store = self.core.store.subscribe(self._on_store_changed)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._apply_search_filter)

        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(1000)
        self._sync_timer.timeout.connect(self._poll_external_changes)

        self._available_update: UpdateCheckResult | None = None
        self._bg_update_check_active = False

        self._build_menus()
        self._build_ui()
        self._refresh_workspace_combo()
        self._sync_timer.start()
        QTimer.singleShot(800, self._maybe_start_background_update_check)

    def _build_menus(self) -> None:
        mb = self.menuBar()

        file_m = mb.addMenu("&File")
        add_act = QAction("Add Clips…", self)
        add_act.setShortcut(QKeySequence("Ctrl+O"))
        add_act.triggered.connect(self.add_files_dialog)
        file_m.addAction(add_act)

        add_dir_act = QAction("Add Folder…", self)
        add_dir_act.triggered.connect(self.add_folder_dialog)
        file_m.addAction(add_dir_act)

        file_m.addSeparator()
        new_ws = QAction("New Workspace…", self)
        new_ws.triggered.connect(self.create_workspace_dialog)
        file_m.addAction(new_ws)

        relink_act = QAction("Relink Missing Clips…", self)
        relink_act.triggered.connect(self.open_relink_dialog)
        file_m.addAction(relink_act)

        file_m.addSeparator()
        export_act = QAction("Export Data…", self)
        export_act.triggered.connect(self.open_export_dialog)
        file_m.addAction(export_act)

        import_act = QAction("Import Data…", self)
        import_act.triggered.connect(self.open_import_dialog)
        file_m.addAction(import_act)

        file_m.addSeparator()
        backup_act = QAction("Backup Data…", self)
        backup_act.triggered.connect(self.open_backup_dialog)
        file_m.addAction(backup_act)

        restore_act = QAction("Restore Backup…", self)
        restore_act.triggered.connect(self.open_restore_dialog)
        file_m.addAction(restore_act)

        edit_m = mb.addMenu("&Edit")
        undo_act = QAction("Undo", self)
        undo_act.setShortcut(QKeySequence.StandardKey.Undo)
        undo_act.triggered.connect(self.undo_last)
        edit_m.addAction(undo_act)

        redo_act = QAction("Redo", self)
        redo_act.setShortcut(QKeySequence.StandardKey.Redo)
        redo_act.triggered.connect(self.redo_last)
        edit_m.addAction(redo_act)

        tools_m = mb.addMenu("&Tools")
        lib_act = QAction("Clip && Cast Library…", self)
        lib_act.triggered.connect(self.open_library_dialog)
        tools_m.addAction(lib_act)

        hist_act = QAction("History…", self)
        hist_act.triggered.connect(self.open_history_dialog)
        tools_m.addAction(hist_act)

        tpl_act = QAction("Naming Template…", self)
        tpl_act.triggered.connect(self.open_template_dialog)
        tools_m.addAction(tpl_act)

        tmdb_act = QAction("TMDB Credentials…", self)
        tmdb_act.triggered.connect(self.open_tmdb_token_dialog)
        tools_m.addAction(tmdb_act)

        mcp_act = QAction("Local AI / MCP Setup…", self)
        mcp_act.triggered.connect(self.open_mcp_setup_dialog)
        tools_m.addAction(mcp_act)

        view_m = mb.addMenu("&View")
        self.theme_act = QAction(
            "Switch to Dark Mode" if self.core.config.theme == "light" else "Switch to Light Mode", self
        )
        self.theme_act.triggered.connect(self.toggle_theme)
        view_m.addAction(self.theme_act)

        help_m = mb.addMenu("&Help")
        update_act = QAction("Check for Updates…", self)
        update_act.triggered.connect(lambda: self.open_update_dialog(use_cached=False))
        help_m.addAction(update_act)
        help_m.addSeparator()
        about_act = QAction("About", self)
        about_act.triggered.connect(self.open_about_dialog)
        help_m.addAction(about_act)

    def _build_ui(self) -> None:
        self.setAcceptDrops(True)
        central = QWidget()
        central.setObjectName("CentralWidget")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Command Bar (docked flush above splitter for Junction Hairline)
        cmd_bar = QFrame()
        cmd_bar.setObjectName("CommandBar")
        bar = QHBoxLayout(cmd_bar)
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(8)
        bar.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        ctrl_h = SpatialTokens().CONTROL_HEIGHT

        self.ws_combo = DSComboBox()
        self.ws_combo.setFixedHeight(ctrl_h)
        self.ws_combo.setAccessibleName("Active workspace")
        self.ws_combo.setToolTip("Switch active workspace")
        self.ws_combo.currentIndexChanged.connect(self._on_workspace_selected)
        self.add_btn = DSButton("Add Clips", variant="default", icon_name="file_plus", callback=self.add_files_dialog)
        self.add_btn.setFixedHeight(ctrl_h)
        self.add_btn.setToolTip("Add video clips to the active workspace (Ctrl+O)")
        self.add_btn.setAccessibleName("Add Clips")
        self.remove_btn = DSButton("Remove", variant="danger", icon_name="trash", callback=self.remove_selected_clips)
        self.remove_btn.setFixedHeight(ctrl_h)
        self.remove_btn.setEnabled(False)
        self.remove_btn.setAccessibleName("Remove selected clips")
        self.search_edit = DSSearchInput("Filter clips… (Ctrl+F)")
        self.search_edit.setObjectName("CommandBarSearch")
        self.search_edit.setFixedHeight(ctrl_h)
        self.search_edit.setToolTip("Filter clips by movie, filename, cast, scene, or ID (Ctrl+F)")
        self.search_edit.searchChanged.connect(lambda _t: self._search_timer.start())
        self.search_edit.textCleared.connect(self._apply_search_filter)

        self.count_pill = DSPillLabel("0 clips")
        self.count_pill.setObjectName("SelectionCountPill")
        self.count_pill.setFixedHeight(ctrl_h)
        self.count_pill.setAccessibleName("Workspace clip and selection count")

        self.rename_btn = DSButton(
            "Plan && Rename", variant="primary", icon_name="rename", callback=self.open_dry_run_dialog
        )
        self.rename_btn.setFixedHeight(ctrl_h)
        self.rename_btn.setAccessibleName("Plan and Rename")

        bar.addWidget(self.ws_combo)
        bar.addWidget(self.add_btn)
        bar.addWidget(self.remove_btn)
        bar.addWidget(self.search_edit, 1)
        bar.addStretch(1)
        bar.addWidget(self.count_pill)
        bar.addWidget(self.rename_btn)
        root.addWidget(cmd_bar)

        # Splitter: Left (Empty State / QTableView) | Right (ClipInspectorPanel)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setContentsMargins(0, 0, 0, 0)

        self.left_stack = QStackedWidget()
        self.left_stack.addWidget(self._build_empty_state())

        self.table_view = QTableView()
        self.table_view.setObjectName("ClipTable")
        self.table_view.setModel(self.proxy_model)
        self.table_view.setSortingEnabled(True)
        self.table_view.setShowGrid(False)
        self.table_view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table_view.setAlternatingRowColors(False)
        self.table_view.setWordWrap(False)
        self.table_view.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.verticalHeader().setDefaultSectionSize(SpatialTokens().ROW_HEIGHT)
        self.table_view.setItemDelegate(MediaBadgeDelegate(self.table_view))

        header = self.table_view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        col_widths = {0: 156, 1: 118, 2: 56, 3: 90, 4: 72, 5: 74, 6: 82, 7: 118, 8: 94}
        for col, width in col_widths.items():
            self.table_view.setColumnWidth(col, width)
        header.setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(True)

        self.table_view.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.left_stack.addWidget(self.table_view)
        self.left_stack.addWidget(self._build_filter_empty_state())

        self.proxy_model.modelReset.connect(self._sync_empty_state)
        self.proxy_model.rowsInserted.connect(self._sync_empty_state)
        self.proxy_model.rowsRemoved.connect(self._sync_empty_state)

        self.inspector = ClipInspectorPanel(self)
        self.inspector.editsApplied.connect(self._on_inspector_edits)
        self.inspector.tmdbEnrichRequested.connect(self._on_tmdb_enrich_requested)

        splitter.addWidget(self.left_stack)
        splitter.addWidget(self.inspector)
        splitter.setSizes([1060, 380])
        root.addWidget(splitter, 1)

        self.update_status_btn = DSButton(
            "",
            variant="primary",
            size="sm",
            icon_name="refresh",
            callback=lambda: self.open_update_dialog(use_cached=True),
        )
        self.update_status_btn.setObjectName("StatusUpdatePill")
        self.update_status_btn.setVisible(False)
        self.update_status_btn.setAccessibleName("Available application update")
        self.statusBar().addPermanentWidget(self.update_status_btn)

        self._sync_empty_state()
        self._update_counts()

    def _build_empty_state(self) -> QWidget:
        canvas = QWidget()
        canvas.setObjectName("EmptyStateCanvas")
        lay = QVBoxLayout(canvas)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = DSFrame(radius=float(SpatialTokens.RADIUS_LG), border_width=2.0, dashed=True)
        card.setObjectName("DropZoneCard")
        card_lay = QVBoxLayout(card)
        card_lay.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        card_lay.setSpacing(10)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(get_icon("plus_circle", size=36).pixmap(36, 36))
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Drop video clips or folders here")
        title.setObjectName("DropZoneTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        sub = QLabel("MP4, MKV, MOV, AVI, WEBM, M4V, TS, M2TS, WMV, FLV")
        sub.setObjectName("DropZoneSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cta = DSButton("Add Clips", variant="primary", icon_name="file_plus", callback=self.add_files_dialog)

        card_lay.addWidget(icon_lbl)
        card_lay.addWidget(title)
        card_lay.addWidget(sub)
        card_lay.addWidget(cta, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(card)
        return canvas

    def _build_filter_empty_state(self) -> QWidget:
        canvas = QWidget()
        canvas.setObjectName("FilterEmptyCanvas")
        lay = QVBoxLayout(canvas)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = DSFrame(radius=float(SpatialTokens.RADIUS_LG))
        card.setObjectName("FilterEmptyCard")
        card_lay = QVBoxLayout(card)
        card_lay.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        card_lay.setSpacing(10)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(get_icon("search", size=32).pixmap(32, 32))
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.filter_empty_title = QLabel("No clips match your filter")
        self.filter_empty_title.setObjectName("DropZoneTitle")
        self.filter_empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.filter_empty_title.setWordWrap(True)
        sub = QLabel("Try a different search term or clear the filter.")
        sub.setObjectName("DropZoneSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        clear_btn = DSButton(
            "Clear Filter",
            variant="primary",
            icon_name="clear",
            callback=self._clear_search_filter,
        )
        clear_btn.setToolTip("Clear active search filter")
        clear_btn.setAccessibleName("Clear Filter")

        card_lay.addWidget(icon_lbl)
        card_lay.addWidget(self.filter_empty_title)
        card_lay.addWidget(sub)
        card_lay.addWidget(clear_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(card)
        return canvas

    def _clear_search_filter(self) -> None:
        self.search_edit.clear()
        self._apply_search_filter()

    def _sync_empty_state(self) -> None:
        has_clips = len(self.core.store.clip_ids) > 0
        has_visible = self.proxy_model.rowCount() > 0
        if not has_clips:
            self.left_stack.setCurrentIndex(0)
        elif has_visible:
            self.left_stack.setCurrentIndex(1)
        else:
            q = self.search_edit.text().strip()
            self.filter_empty_title.setText(f'No clips match "{q}"' if q else "No clips match your filter")
            self.left_stack.setCurrentIndex(2)
        self.rename_btn.setEnabled(has_clips)
        self.rename_btn.setToolTip(
            "Preview and execute rename plan" if has_clips else "Add clips to the workspace first"
        )

    def _update_counts(self) -> None:
        total = len(self.core.store.clip_ids)
        sel = len(self._selected_clip_ids())
        self.remove_btn.setEnabled(sel > 0)
        self.remove_btn.setToolTip(
            f"Remove {sel} selected {'clip' if sel == 1 else 'clips'} from workspace"
            if sel > 0
            else "Select one or more clips to remove"
        )
        if sel > 0:
            self.count_pill.setText(f"{sel} of {total} selected")
        else:
            self.count_pill.setText(f"{total} clip" if total == 1 else f"{total} clips")
        self.setWindowTitle(f"{APP_NAME} — {self.core.store.workspace.name}")
        self.statusBar().showMessage(f"Workspace: {self.core.store.workspace.name}")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self._stage_and_probe(paths)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    # --- Actions ---

    def _selected_clip_ids(self) -> list[str]:
        rows = sorted({idx.row() for idx in self.table_view.selectionModel().selectedRows()})
        ids: list[str] = []
        for r in rows:
            cid = self.proxy_model.data(self.proxy_model.index(r, 0), CLIP_ID_ROLE)
            if isinstance(cid, str):
                ids.append(cid)
        return ids

    def _on_selection_changed(self) -> None:
        ids = self._selected_clip_ids()
        clips = [c for cid in ids if (c := self.core.store.get_clip(cid)) is not None]
        preview = self.core.store.get_preview(clips[0].clip_id) if len(clips) == 1 else None
        self.inspector.bind(clips, preview=preview)
        self._update_counts()

    def _on_store_changed(self, event: StoreChangeEvent) -> None:
        if event.kind in ("reset", "external_sync"):
            self._refresh_workspace_combo()
        self._sync_empty_state()
        self._on_selection_changed()

    def _apply_search_filter(self) -> None:
        self.proxy_model.set_search_query(self.search_edit.text())

    def _poll_external_changes(self) -> None:
        if self.core.store.sync_external_changes():
            self._refresh_workspace_combo()
            self.statusBar().showMessage("Workspace updated from external tool", 3000)

    def _refresh_workspace_combo(self) -> None:
        workspaces = self.core.store.list_workspaces()
        active_id = self.core.store.workspace.id
        self.ws_combo.blockSignals(True)
        try:
            self.ws_combo.clear()
            active_idx = 0
            for idx, ws in enumerate(workspaces):
                self.ws_combo.addItem(ws.name, ws.id)
                if ws.id == active_id:
                    active_idx = idx
            self.ws_combo.setCurrentIndex(active_idx)
        finally:
            self.ws_combo.blockSignals(False)

    def _on_workspace_selected(self, idx: int) -> None:
        ws_id = self.ws_combo.itemData(idx)
        if isinstance(ws_id, int) and ws_id != self.core.store.workspace.id:
            self.core.store.switch_workspace(ws_id)

    def create_workspace_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "New Workspace", "Workspace name:")
        if ok and name.strip():
            self.core.store.create_workspace(name.strip(), activate=True)
            self._refresh_workspace_combo()

    def add_files_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Select Video Clips", self.core.config.last_open_dir)
        if paths:
            self._stage_and_probe(paths)

    def add_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Clip Folder", self.core.config.last_open_dir)
        if folder:
            self._stage_and_probe([folder])

    def _stage_and_probe(self, paths: Sequence[str]) -> None:
        staged = self.core.store.stage_files(paths, actor="gui")
        to_probe = [c.current_path for c in staged if not c.missing and not c.resolution]
        if to_probe:
            prober = self.core.prober

            def _probe_job(cancel: threading.Event) -> list[MediaProbeResult]:
                out: list[MediaProbeResult] = []
                for p in to_probe:
                    if cancel.is_set():
                        break
                    out.append(prober.probe_media(p, generate_thumbnail=False))
                return out

            self.statusBar().showMessage(f"Scanning media info for {plural(len(to_probe), 'clip')}…")
            self.task_runner.submit("probe", _probe_job)

    def remove_selected_clips(self) -> None:
        ids = self._selected_clip_ids()
        if ids:
            self.core.store.remove_clips(ids, actor="gui")

    def _on_inspector_edits(self, clip_ids: list[str], edit: ClipEdit) -> None:
        try:
            self.core.store.edit_clips({cid: edit for cid in clip_ids}, actor="gui")
        except Exception as exc:
            QMessageBox.warning(self, "Invalid Metadata", humanize_error(exc))

    def _on_tmdb_enrich_requested(self, title: str, year: int | None) -> None:
        def _job(cancel: threading.Event) -> object:
            hits = self.core.tmdb.search_movies(title, year=year)
            if cancel.is_set() or not hits:
                return None
            return self.core.tmdb.get_movie_with_cast(hits[0].tmdb_id, hits[0].media_type)

        self.task_runner.submit("tmdb_movie", _job)

    def _on_task_finished(self, lane: str, result: object) -> None:
        if lane == "probe" and isinstance(result, list):
            self.core.store.apply_probe_results(result)
        elif lane == "tmdb_movie" and result is not None:
            ids = self._selected_clip_ids()
            clips = [c for cid in ids if (c := self.core.store.get_clip(cid)) is not None]
            patches = self.core.enrichment.propose_movie_edit(clips, result)  # type: ignore[arg-type]
            if patches:
                self.core.store.edit_clips(patches, actor="gui", summary=f"TMDB enrich: {result.title}")  # type: ignore[attr-defined]
            self.inspector.set_cast_suggestions(result.female_cast)  # type: ignore[attr-defined]
        elif lane == "update_check" and isinstance(result, UpdateCheckResult):
            self._bg_update_check_active = False
            self._sync_update_indicator(result)

    def _on_task_failed(self, lane: str, error: str) -> None:
        if lane == "update_check" and self._bg_update_check_active:
            self._bg_update_check_active = False
            logger.debug("Background update check failed: %s", error)
            return
        if lane in ("update_check", "update_download"):
            return
        self.statusBar().showMessage(format_lane_error(lane, error), 5000)

    def _maybe_start_background_update_check(self) -> None:
        if isinstance(self.core.updater.transport, NullUpdateTransport):
            return
        if not should_auto_check(self.core.config):
            return
        self._bg_update_check_active = True

        def _check_job(_cancel: threading.Event) -> UpdateCheckResult:
            res = self.core.updater.check_for_updates(self.core.config, respect_skip=True)
            self.core.settings_store.save(self.core.config)
            return res

        self.task_runner.submit("update_check", _check_job)

    def _sync_update_indicator(self, result: UpdateCheckResult) -> None:
        if result.update_available:
            self._available_update = result
            self.update_status_btn.setText(f"Update available: v{result.latest_version}")
            self.update_status_btn.setToolTip(f"Click to review v{result.latest_version} release notes and install")
            self.update_status_btn.setVisible(True)
        else:
            self._available_update = None
            self.update_status_btn.setVisible(False)

    def _on_version_skipped(self, version: str) -> None:
        if self._available_update is not None and self._available_update.latest_version == version:
            self._available_update = None
        self.update_status_btn.setVisible(False)

    def open_about_dialog(self) -> None:
        AboutDialog(self, on_check_updates=lambda: self.open_update_dialog(use_cached=False)).exec()

    def open_update_dialog(self, *, use_cached: bool = False) -> None:
        initial = self._available_update if use_cached else None
        dlg = UpdateDialog(
            self.core,
            self.task_runner,
            initial_result=initial,
            on_prepared_update=self.apply_prepared_update,
            on_version_skipped=self._on_version_skipped,
            parent=self,
        )
        dlg.exec()

    def apply_prepared_update(self, prepared: PreparedUpdate) -> bool:
        """Guard unsaved edits and active tasks before launching the verified update and exiting."""
        if self.task_runner.is_busy(exclude=("update_check", "update_download")):
            QMessageBox.information(
                self,
                "Background Tasks Running",
                "Please wait for active media scans or TMDB lookups to finish before installing the update.",
            )
            return False

        if self.inspector.has_unsaved_edits():
            choice = QMessageBox.question(
                self,
                "Unsaved Inspector Edits",
                "You have unsaved edits in the Clip Inspector. Save changes before restarting to install the update?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if choice == QMessageBox.StandardButton.Cancel:
                return False
            if choice == QMessageBox.StandardButton.Save:
                self.inspector.commit_edits()
                if self.inspector.has_unsaved_edits():
                    return False

        self.core.config.skipped_update_version = ""
        self.core.settings_store.save(self.core.config)
        try:
            self.core.updater.launch_prepared_update(prepared)
        except Exception as exc:
            QMessageBox.warning(self, "Update Failed", humanize_error(exc))
            return False

        self.update_status_btn.setVisible(False)
        self.close()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.quit()
        return True

    def open_dry_run_dialog(self) -> None:
        plan = self.core.store.plan_rename(check_disk=True)
        dlg = DryRunDialog(plan, self)
        if dlg.exec():
            res = self.core.store.execute_rename(plan, actor="gui")
            msg = (
                f"Renamed {plural(res.renamed, 'clip')}."
                if res.skipped == 0
                else f"Renamed {plural(res.renamed, 'clip')} ({res.skipped} skipped)."
            )
            if res.errors:
                msg += "\n\nErrors:\n" + "\n".join(res.errors[:10])
            QMessageBox.information(self, "Rename Complete", msg)

    def undo_last(self) -> None:
        try:
            self.core.store.undo()
        except Exception as exc:
            self.statusBar().showMessage(str(exc), 3000)

    def redo_last(self) -> None:
        try:
            self.core.store.redo()
        except Exception as exc:
            self.statusBar().showMessage(str(exc), 3000)

    def open_library_dialog(self) -> None:
        dlg = LibraryDialog(self.core, self)
        dlg.stageClipsRequested.connect(lambda ids: self.core.store.stage_clip_ids(ids, actor="gui"))
        dlg.exec()

    def open_history_dialog(self) -> None:
        HistoryDialog(self.core, self).exec()

    def open_relink_dialog(self) -> None:
        missing = [c for c in self.core.store.ordered_clips() if c.missing]
        if not missing:
            QMessageBox.information(self, "Relink Missing Clips", "All clips in this workspace are present on disk.")
            return
        RelinkDialog(self.core, missing, self).exec()

    def open_template_dialog(self) -> None:
        TemplateDialog(self.core, self).exec()

    def open_tmdb_token_dialog(self) -> None:
        TmdbTokenDialog(self.core, self).exec()

    def open_mcp_setup_dialog(self) -> None:
        McpSetupDialog(self.core, self).exec()

    def open_export_dialog(self) -> None:
        selected = self._selected_clip_ids()
        ExportExchangeDialog(
            self.core,
            default_scope="selection" if selected else "all",
            selected_clip_ids=selected,
            parent=self,
        ).exec()

    def open_import_dialog(self) -> None:
        ImportExchangeDialog(self.core, on_imported=self._refresh_workspace_combo, parent=self).exec()

    def open_backup_dialog(self) -> None:
        BackupDialog(self.core, self).exec()

    def open_restore_dialog(self) -> None:
        RestoreBackupDialog(self.core, on_restored=self._on_backup_restored, parent=self).exec()

    def _on_backup_restored(self) -> None:
        self._refresh_workspace_combo()
        theme: Literal["dark", "light"] = "dark" if self.core.config.theme == "dark" else "light"
        self.theme_act.setText("Switch to Dark Mode" if theme == "light" else "Switch to Light Mode")
        app = QApplication.instance()
        if isinstance(app, QApplication):
            ThemeManager().apply(app, theme)

    def toggle_theme(self) -> None:
        next_theme: Literal["dark", "light"] = "dark" if self.core.config.theme == "light" else "light"
        self.core.config.theme = next_theme
        self.theme_act.setText("Switch to Dark Mode" if next_theme == "light" else "Switch to Light Mode")
        app = QApplication.instance()
        if isinstance(app, QApplication):
            ThemeManager().apply(app, next_theme)
        self.core.settings_store.save(self.core.config)

    def show_with_saved_state(self) -> None:
        """Show the window maximized by default or restored per saved AppConfig."""
        if self.core.config.window_maximized:
            self.showMaximized()
        else:
            self.show()

    def shutdown(self) -> None:
        if self.isVisible():
            self.core.config.window_maximized = self.isMaximized()
            ng = self.normalGeometry()
            if ng.width() >= 640 and ng.height() >= 480:
                self.core.config.window_geometry = [ng.x(), ng.y(), ng.width(), ng.height()]
        self._sync_timer.stop()
        self._search_timer.stop()
        self._unsub_store()
        self.table_model.detach()
        self.task_runner.shutdown(timeout_ms=3000)
        self.core.settings_store.save(self.core.config)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.shutdown()
        super().closeEvent(event)

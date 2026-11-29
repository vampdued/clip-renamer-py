"""Slim MainWindow shell (~250L) using QTableView + ClipTableModel + 1s PRAGMA data_version refresh (zero blockSignals)."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Literal

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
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

from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.core.media import MediaProbeResult
from clip_renamer.core.workspace import StoreChangeEvent
from clip_renamer.design_system import DSButton, DSSearchInput, ThemeManager, get_icon
from clip_renamer.domain.clip import ClipEdit
from clip_renamer.ui.dialogs import (
    AboutDialog,
    DryRunDialog,
    HistoryDialog,
    LibraryDialog,
    McpSetupDialog,
    RelinkDialog,
    TemplateDialog,
    TmdbTokenDialog,
)
from clip_renamer.ui.models import CLIP_ID_ROLE, ClipFilterSortProxyModel, ClipTableModel, MediaBadgeDelegate
from clip_renamer.ui.panels import ClipInspectorPanel
from clip_renamer.ui.task_runner import TaskRunner
from clip_renamer.version import APP_NAME, APP_VERSION


class MainWindow(QMainWindow):
    """Thin PySide6 shell delegating all state to WorkspaceStore and all async work to TaskRunner."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.resize(1380, 840)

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

        self._build_menus()
        self._build_ui()
        self._refresh_workspace_combo()
        self._sync_timer.start()

    def _build_menus(self) -> None:
        mb = self.menuBar()

        file_m = mb.addMenu("&File")
        add_act = QAction("Add Clips...", self)
        add_act.setShortcut(QKeySequence("Ctrl+O"))
        add_act.triggered.connect(self.add_files_dialog)
        file_m.addAction(add_act)

        add_dir_act = QAction("Add Folder...", self)
        add_dir_act.triggered.connect(self.add_folder_dialog)
        file_m.addAction(add_dir_act)

        file_m.addSeparator()
        new_ws = QAction("New Workspace...", self)
        new_ws.triggered.connect(self.create_workspace_dialog)
        file_m.addAction(new_ws)

        relink_act = QAction("Relink Missing Clips...", self)
        relink_act.triggered.connect(self.open_relink_dialog)
        file_m.addAction(relink_act)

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
        lib_act = QAction("Clip & Cast Library...", self)
        lib_act.triggered.connect(self.open_library_dialog)
        tools_m.addAction(lib_act)

        hist_act = QAction("Command Journal / History...", self)
        hist_act.triggered.connect(self.open_history_dialog)
        tools_m.addAction(hist_act)

        tpl_act = QAction("Naming Template...", self)
        tpl_act.triggered.connect(self.open_template_dialog)
        tools_m.addAction(tpl_act)

        tmdb_act = QAction("TMDB Credentials...", self)
        tmdb_act.triggered.connect(self.open_tmdb_token_dialog)
        tools_m.addAction(tmdb_act)

        mcp_act = QAction("Local AI / MCP Setup...", self)
        mcp_act.triggered.connect(self.open_mcp_setup_dialog)
        tools_m.addAction(mcp_act)

        view_m = mb.addMenu("&View")
        theme_act = QAction("Toggle Studio Light / Dark", self)
        theme_act.triggered.connect(self.toggle_theme)
        view_m.addAction(theme_act)

        help_m = mb.addMenu("&Help")
        about_act = QAction("About", self)
        about_act.triggered.connect(lambda: AboutDialog(self).exec())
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

        self.ws_combo = QComboBox()
        self.ws_combo.currentIndexChanged.connect(self._on_workspace_selected)
        self.add_btn = DSButton("Add Clips", variant="primary", icon_name="file_plus", callback=self.add_files_dialog)
        self.remove_btn = DSButton("Remove", variant="danger", icon_name="trash", callback=self.remove_selected_clips)
        self.remove_btn.setEnabled(False)
        self.search_edit = DSSearchInput("Filter clips... (Ctrl+F)")
        self.search_edit.setObjectName("CommandBarSearch")
        self.search_edit.searchChanged.connect(lambda _t: self._search_timer.start())
        self.search_edit.textCleared.connect(self._apply_search_filter)

        self.count_pill = QLabel("0 clips")
        self.count_pill.setObjectName("SelectionCountPill")

        self.rename_btn = DSButton(
            "Plan && Rename", variant="primary", icon_name="rename", callback=self.open_dry_run_dialog
        )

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
        self.table_view.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.verticalHeader().setDefaultSectionSize(34)
        self.table_view.setItemDelegate(MediaBadgeDelegate(self.table_view))

        header = self.table_view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        col_widths = {0: 200, 1: 140, 2: 64, 3: 86, 4: 84, 5: 84, 6: 150, 7: 110}
        for col, width in col_widths.items():
            self.table_view.setColumnWidth(col, width)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(True)

        self.table_view.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.left_stack.addWidget(self.table_view)

        self.proxy_model.modelReset.connect(self._sync_empty_state)
        self.proxy_model.rowsInserted.connect(self._sync_empty_state)
        self.proxy_model.rowsRemoved.connect(self._sync_empty_state)

        self.inspector = ClipInspectorPanel(self)
        self.inspector.editsApplied.connect(self._on_inspector_edits)
        self.inspector.tmdbEnrichRequested.connect(self._on_tmdb_enrich_requested)

        splitter.addWidget(self.left_stack)
        splitter.addWidget(self.inspector)
        splitter.setSizes([960, 380])
        root.addWidget(splitter, 1)

        self._sync_empty_state()
        self._update_counts()

    def _build_empty_state(self) -> QWidget:
        canvas = QWidget()
        canvas.setObjectName("EmptyStateCanvas")
        lay = QVBoxLayout(canvas)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("DropZoneCard")
        card_lay = QVBoxLayout(card)
        card_lay.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        card_lay.setSpacing(10)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(get_icon("plus_circle", size=36).pixmap(36, 36))
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Drop video clips or folders here, or click Add Clips")
        title.setObjectName("DropZoneTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        sub = QLabel("MP4, MKV, MOV, AVI, WEBM, M4V, TS")
        sub.setObjectName("DropZoneSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cta = DSButton("Add Clips", variant="primary", icon_name="file_plus", callback=self.add_files_dialog)

        card_lay.addWidget(icon_lbl)
        card_lay.addWidget(title)
        card_lay.addWidget(sub)
        card_lay.addWidget(cta, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(card)
        return canvas

    def _sync_empty_state(self) -> None:
        has_rows = len(self.core.store.clip_ids) > 0
        self.left_stack.setCurrentIndex(1 if has_rows else 0)
        self.rename_btn.setEnabled(has_rows)

    def _update_counts(self) -> None:
        total = len(self.core.store.clip_ids)
        sel = len(self._selected_clip_ids())
        self.remove_btn.setEnabled(sel > 0)
        if sel > 0:
            self.count_pill.setText(f"{sel} of {total} selected")
        else:
            self.count_pill.setText(f"{total} clip" if total == 1 else f"{total} clips")
        self.statusBar().showMessage(f"Workspace: {self.core.store.workspace.name}  ·  {total} clip(s)")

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
        self._sync_empty_state()
        self._on_selection_changed()

    def _apply_search_filter(self) -> None:
        self.proxy_model.set_search_query(self.search_edit.text())

    def _poll_external_changes(self) -> None:
        if self.core.store.sync_external_changes():
            self._refresh_workspace_combo()
            self.statusBar().showMessage("Synced external CLI/MCP changes", 3000)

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

            self.task_runner.submit("probe", _probe_job)

    def remove_selected_clips(self) -> None:
        ids = self._selected_clip_ids()
        if ids:
            self.core.store.remove_clips(ids, actor="gui")

    def _on_inspector_edits(self, clip_ids: list[str], edit: ClipEdit) -> None:
        try:
            self.core.store.edit_clips({cid: edit for cid in clip_ids}, actor="gui")
        except Exception as exc:
            QMessageBox.warning(self, "Validation Error", str(exc))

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

    def _on_task_failed(self, lane: str, error: str) -> None:
        self.statusBar().showMessage(f"{lane} failed: {error}", 5000)

    def open_dry_run_dialog(self) -> None:
        plan = self.core.store.plan_rename(check_disk=True)
        dlg = DryRunDialog(plan, self)
        if dlg.exec():
            res = self.core.store.execute_rename(plan, actor="gui")
            msg = f"Renamed {res.renamed} clip(s), skipped {res.skipped}."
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
            QMessageBox.information(self, "Relink", "No missing clips in the active workspace.")
            return
        RelinkDialog(self.core, missing, self).exec()

    def open_template_dialog(self) -> None:
        TemplateDialog(self.core, self).exec()

    def open_tmdb_token_dialog(self) -> None:
        TmdbTokenDialog(self.core, self).exec()

    def open_mcp_setup_dialog(self) -> None:
        McpSetupDialog(self.core, self).exec()

    def toggle_theme(self) -> None:
        next_theme: Literal["dark", "light"] = "dark" if self.core.config.theme == "light" else "light"
        self.core.config.theme = next_theme
        app = QApplication.instance()
        if isinstance(app, QApplication):
            ThemeManager().apply(app, next_theme)
        self.core.settings_store.save(self.core.config)

    def shutdown(self) -> None:
        self._sync_timer.stop()
        self._search_timer.stop()
        self._unsub_store()
        self.table_model.detach()
        self.task_runner.shutdown(timeout_ms=3000)
        self.core.settings_store.save(self.core.config)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.shutdown()
        super().closeEvent(event)

"""Unified 2-tab LibraryDialog (Clips Browser + Cast & TMDB Codebook) with single-line elided tables & full CRUD."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.core.enrichment import PersonCandidate
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import (
    DSButton,
    DSDialog,
    DSFrame,
    DSLineEdit,
    DSSearchInput,
    SpatialTokens,
    active_tokens,
    get_monospace_font,
)
from clip_renamer.domain.clip import Actress, Clip
from clip_renamer.ui.copy_format import humanize_error, plural
from clip_renamer.ui.dialogs.exchange_dialogs import ExportExchangeDialog, ImportExchangeDialog

_CLIPS_FETCH_LIMIT = 500
_CAST_FETCH_LIMIT = 500


class _ElideMiddleDelegate(QStyledItemDelegate):
    """Middle-elides filenames inside single-line table cells so extensions remain readable."""

    def initStyleOption(self, option: QStyleOptionViewItem, index) -> None:
        super().initStyleOption(option, index)
        option.textElideMode = Qt.TextElideMode.ElideMiddle


class _NumericSortItem(QTableWidgetItem):
    """Table item that sorts numerically while rendering clean text (empty strings last)."""

    def __init__(self, text: str, sort_value: int | None) -> None:
        super().__init__(text)
        self._sort_value = sort_value

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, _NumericSortItem):
            a = self._sort_value if self._sort_value is not None else -1
            b = other._sort_value if other._sort_value is not None else -1
            return a < b
        return super().__lt__(other)


def _configure_table(table: QTableWidget) -> None:
    table.setObjectName("LibraryTable")
    vh = table.verticalHeader()
    vh.setVisible(False)
    vh.setDefaultSectionSize(SpatialTokens().ROW_HEIGHT)
    hh = table.horizontalHeader()
    hh.setHighlightSections(False)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.setSortingEnabled(True)


class TmdbMatchPickerDialog(DSDialog):
    """Modal candidate picker so TMDB person imports can be reviewed across all cast genders."""

    def __init__(self, query: str, candidates: list[PersonCandidate], parent: QWidget | None = None) -> None:
        super().__init__(
            title="Select TMDB Match",
            subtitle=f"{plural(len(candidates), 'result')} matching \u201c{query}\u201d",
            icon_name="import",
            parent=parent,
        )
        self.candidates = candidates
        self.selected_candidate: PersonCandidate | None = None
        self.set_preferred_size(700, 420)

        self.table = QTableWidget(len(candidates), 4)
        self.table.setHorizontalHeaderLabels(["Name", "TMDB ID", "Known For", "Match"])
        _configure_table(self.table)
        self.table.setSortingEnabled(False)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 210)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 96)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 76)

        for r, cand in enumerate(candidates):
            name_item = QTableWidgetItem(cand.name)
            name_item.setToolTip(cand.name)
            id_item = QTableWidgetItem(str(cand.tmdb_id))
            id_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            known_item = QTableWidgetItem(cand.known_for or "\u2014")
            known_item.setToolTip(cand.known_for)
            score_item = QTableWidgetItem(f"{round(cand.score * 100)}%")
            score_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            for c, item in enumerate((name_item, id_item, known_item, score_item)):
                self.table.setItem(r, c, item)

        self.table.selectRow(0)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._accept_selected())
        self.content_layout.addWidget(self.table, 1)

        self.add_action_button("Cancel", variant="default", callback=self.reject)
        self.import_btn = DSButton(
            "Import Selected", variant="primary", icon_name="import", callback=self._accept_selected
        )
        self.footer_layout.addWidget(self.import_btn)

    def _accept_selected(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self.candidates):
            self.selected_candidate = self.candidates[row]
            self.accept()


class LibraryDialog(DSDialog):
    """Master library dialog: Tab 0 = Clips (live search & stage), Tab 1 = Cast & TMDB."""

    stageClipsRequested = Signal(list)  # list[str] clip_ids

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Clip & Cast Library",
            subtitle="Browse saved clips or manage cast members and TMDB codes",
            icon_name="database",
            parent=parent,
        )
        self.core = core
        self.set_preferred_size(1080, 680)
        self._clip_rows_by_id: dict[str, Clip] = {}
        self._clips_total: int = 0
        self._clips_shown: int = 0
        self._cast_by_code: dict[str, Actress] = {}
        self._cast_total: int = 0
        self._cast_shown: int = 0
        self._editing_code: str | None = None
        self._clip_search_timer = QTimer(self)
        self._clip_search_timer.setSingleShot(True)
        self._clip_search_timer.setInterval(120)
        self._clip_search_timer.timeout.connect(self._refresh_clips)

        self._build_ui()
        self._refresh_clips()
        self._refresh_cast()
        self._update_footer_status()

    def _build_ui(self) -> None:
        self.tabs = QTabWidget()
        self.tabs.setObjectName("LibraryTabs")
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setMinimumHeight(460)
        self.tabs.addTab(self._build_clips_tab(), "Clips")
        self.tabs.addTab(self._build_cast_tab(), "Cast && TMDB")
        self.tabs.currentChanged.connect(lambda _idx: self._update_footer_status())
        self.content_layout.addWidget(self.tabs, 1)

        self.footer_status = QLabel("")
        self.footer_status.setProperty("status", "muted")
        self.footer_layout.insertWidget(0, self.footer_status)

        close_btn = self.add_action_button("Close", callback=self.accept)
        close_btn.setAccessibleName("Close library dialog")

    def _build_clips_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(10)

        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        top = QHBoxLayout()
        top.setSpacing(8)
        self.clip_search = DSSearchInput("Filter saved clips by filename, movie, cast, scene, or ID\u2026")
        self.clip_search.setObjectName("LibrarySearch")
        self.clip_search.setFixedHeight(ctrl_h)
        self.clip_search.textChanged.connect(lambda _txt: self._clip_search_timer.start())
        self.clip_search.returnPressed.connect(self._refresh_clips)
        self.stage_btn = DSButton(
            "Add Selected to Workspace", variant="primary", icon_name="stage", callback=self._stage_selected
        )
        self.stage_btn.setFixedHeight(ctrl_h)
        self.stage_btn.setEnabled(False)
        self.export_clips_btn = DSButton(
            "Export", variant="default", icon_name="save", callback=self._open_export_clips
        )
        self.export_clips_btn.setFixedHeight(ctrl_h)
        self.import_clips_btn = DSButton(
            "Import", variant="default", icon_name="import", callback=self._open_import_clips
        )
        self.import_clips_btn.setFixedHeight(ctrl_h)
        top.addWidget(self.clip_search, 1)
        top.addWidget(self.export_clips_btn)
        top.addWidget(self.import_clips_btn)
        top.addWidget(self.stage_btn)
        lay.addLayout(top)

        self.clips_table = QTableWidget(0, 6)
        self.clips_table.setHorizontalHeaderLabels(
            ["Filename", "Movie / Series", "Year", "Cast", "Scene Tag", "Clip ID"]
        )
        _configure_table(self.clips_table)
        self.clips_table.setItemDelegateForColumn(0, _ElideMiddleDelegate(self.clips_table))
        hdr = self.clips_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.clips_table.setColumnWidth(1, 136)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.clips_table.setColumnWidth(2, 56)
        self.clips_table.setColumnWidth(3, 140)
        self.clips_table.setColumnWidth(4, 118)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.clips_table.setColumnWidth(5, 112)

        self.clips_table.itemSelectionChanged.connect(self._on_clip_selection_changed)
        self.clips_table.cellDoubleClicked.connect(lambda _r, _c: self._stage_selected())
        lay.addWidget(self.clips_table, 1)
        return w

    def _build_cast_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(10)

        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        top = QHBoxLayout()
        top.setSpacing(8)
        self.cast_search = DSSearchInput("Filter cast or TMDB name\u2026")
        self.cast_search.setObjectName("LibrarySearch")
        self.cast_search.setFixedHeight(ctrl_h)
        self.cast_search.textChanged.connect(self._refresh_cast)

        self.new_cast_btn = DSButton(
            "New Cast", variant="default", icon_name="add", callback=self._open_new_cast_editor
        )
        self.new_cast_btn.setFixedHeight(ctrl_h)

        self.edit_cast_btn = DSButton("Edit", variant="default", icon_name="edit", callback=self._open_edit_cast_editor)
        self.edit_cast_btn.setFixedHeight(ctrl_h)
        self.edit_cast_btn.setEnabled(False)

        self.delete_cast_btn = DSButton(
            "Delete", variant="danger", icon_name="delete", callback=self._delete_selected_cast
        )
        self.delete_cast_btn.setFixedHeight(ctrl_h)
        self.delete_cast_btn.setEnabled(False)

        self.tmdb_btn = DSButton(
            "Import from TMDB", variant="primary", icon_name="import", callback=self._import_from_tmdb
        )
        self.tmdb_btn.setFixedHeight(ctrl_h)

        self.export_cast_btn = DSButton("Export", variant="default", icon_name="save", callback=self._open_export_cast)
        self.export_cast_btn.setFixedHeight(ctrl_h)

        self.import_cast_btn = DSButton(
            "Import", variant="default", icon_name="import", callback=self._open_import_cast
        )
        self.import_cast_btn.setFixedHeight(ctrl_h)

        top.addWidget(self.cast_search, 1)
        top.addWidget(self.new_cast_btn)
        top.addWidget(self.edit_cast_btn)
        top.addWidget(self.delete_cast_btn)
        top.addWidget(self.export_cast_btn)
        top.addWidget(self.import_cast_btn)
        top.addWidget(self.tmdb_btn)
        lay.addLayout(top)

        self.cast_editor_card = DSFrame(radius=float(SpatialTokens.RADIUS_MD))
        self.cast_editor_card.setObjectName("LibraryEditorCard")
        ed_lay = QHBoxLayout(self.cast_editor_card)
        ed_lay.setContentsMargins(10, 8, 10, 8)
        ed_lay.setSpacing(8)

        self.new_name = DSLineEdit()
        self.new_name.setFixedHeight(ctrl_h)
        self.new_name.setPlaceholderText("Canonical Name")
        self.new_code = DSLineEdit()
        self.new_code.setFixedHeight(ctrl_h)
        self.new_code.setPlaceholderText("Code (e.g. HN42)")
        self.new_code.setMinimumWidth(140)
        self.new_aliases = DSLineEdit()
        self.new_aliases.setFixedHeight(ctrl_h)
        self.new_aliases.setPlaceholderText("Aliases (comma-separated)")

        self.save_cast_btn = DSButton(
            "Save Cast Member", variant="primary", icon_name="save", callback=self._save_actress
        )
        self.save_cast_btn.setFixedHeight(ctrl_h)
        self.cancel_cast_btn = DSButton("Cancel", variant="ghost", callback=self._close_cast_editor)
        self.cancel_cast_btn.setFixedHeight(ctrl_h)

        ed_lay.addWidget(self.new_name, 2)
        ed_lay.addWidget(self.new_code, 1)
        ed_lay.addWidget(self.new_aliases, 2)
        ed_lay.addWidget(self.save_cast_btn)
        ed_lay.addWidget(self.cancel_cast_btn)
        self.cast_editor_card.setVisible(False)
        lay.addWidget(self.cast_editor_card)

        self.cast_table = QTableWidget(0, 4)
        self.cast_table.setHorizontalHeaderLabels(["Canonical Name", "Code", "TMDB ID", "Aliases"])
        _configure_table(self.cast_table)
        hdr = self.cast_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.cast_table.setColumnWidth(0, 210)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.cast_table.setColumnWidth(1, 130)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.cast_table.setColumnWidth(2, 92)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

        self.cast_table.itemSelectionChanged.connect(self._on_cast_selection_changed)
        self.cast_table.cellDoubleClicked.connect(lambda _r, _c: self._open_edit_cast_editor())
        lay.addWidget(self.cast_table, 1)
        return w

    def _selected_clip_ids(self) -> list[str]:
        rows = sorted({idx.row() for idx in self.clips_table.selectedIndexes()})
        ids: list[str] = []
        for r in rows:
            item = self.clips_table.item(r, 0)
            if item is not None:
                cid = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(cid, str) and cid:
                    ids.append(cid)
        return ids

    def _selected_cast_codes(self) -> list[str]:
        rows = sorted({idx.row() for idx in self.cast_table.selectedIndexes()})
        codes: list[str] = []
        for r in rows:
            item = self.cast_table.item(r, 0)
            if item is not None:
                code = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(code, str) and code:
                    codes.append(code)
        return codes

    def _update_footer_status(self) -> None:
        if self.tabs.currentIndex() == 0:
            sel = len(self._selected_clip_ids())
            base = f"Showing {self._clips_shown} of {plural(self._clips_total, 'clip')}"
            self.footer_status.setText(f"{base} \u00b7 {sel} selected" if sel else base)
        else:
            sel = len(self._selected_cast_codes())
            base = f"Showing {self._cast_shown} of {plural(self._cast_total, 'cast member')}"
            self.footer_status.setText(f"{base} \u00b7 {sel} selected" if sel else base)

    def _on_clip_selection_changed(self) -> None:
        n = len(self._selected_clip_ids())
        self.stage_btn.setEnabled(n > 0)
        self.stage_btn.setText(f"Add {plural(n, 'Clip')} to Workspace" if n > 0 else "Add Selected to Workspace")
        self._update_footer_status()

    def _on_cast_selection_changed(self) -> None:
        codes = self._selected_cast_codes()
        self.edit_cast_btn.setEnabled(len(codes) == 1)
        self.delete_cast_btn.setEnabled(len(codes) > 0)
        self._update_footer_status()

    def _refresh_clips(self) -> None:
        self._clip_search_timer.stop()
        clips, total = self.core.clip_repo.search(self.clip_search.text(), limit=_CLIPS_FETCH_LIMIT, offset=0)
        self._clip_rows_by_id = {c.clip_id: c for c in clips}
        self._clips_shown = len(clips)
        self._clips_total = total

        tokens = active_tokens()
        mono_font = get_monospace_font(pixel_size=12)
        muted_brush = QBrush(QColor(tokens.TEXT_MUTED))

        was_sorting = self.clips_table.isSortingEnabled()
        self.clips_table.setSortingEnabled(False)
        self.clips_table.setRowCount(len(clips))
        for r, clip in enumerate(clips):
            cast_text = ", ".join(clip.cast)
            file_item = QTableWidgetItem(clip.filename)
            file_item.setData(Qt.ItemDataRole.UserRole, clip.clip_id)
            file_item.setToolTip(clip.current_path or clip.filename)

            movie_item = QTableWidgetItem(clip.movie_title)
            movie_item.setToolTip(clip.movie_title)

            year_item = _NumericSortItem(str(clip.year or ""), clip.year)
            year_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            cast_item = QTableWidgetItem(cast_text)
            cast_item.setToolTip(cast_text)

            scene_item = QTableWidgetItem(clip.scene_tag)
            scene_item.setToolTip(clip.scene_tag)

            id_item = QTableWidgetItem(clip.clip_id)
            id_item.setFont(mono_font)
            id_item.setForeground(muted_brush)
            id_item.setToolTip(clip.clip_id)

            for c, item in enumerate((file_item, movie_item, year_item, cast_item, scene_item, id_item)):
                self.clips_table.setItem(r, c, item)

        self.clips_table.setSortingEnabled(was_sorting)
        self._on_clip_selection_changed()

    def _stage_selected(self) -> None:
        ids = self._selected_clip_ids()
        if ids:
            self.stageClipsRequested.emit(ids)
            self.accept()

    def _refresh_cast(self) -> None:
        q = self.cast_search.text().strip()
        all_items = self.core.catalog.list_all()
        self._cast_total = len(all_items)
        items = self.core.catalog.search(q, limit=_CAST_FETCH_LIMIT) if q else all_items[:_CAST_FETCH_LIMIT]
        self._cast_by_code = {a.code: a for a in items}
        self._cast_shown = len(items)

        mono_font = get_monospace_font(pixel_size=12)

        was_sorting = self.cast_table.isSortingEnabled()
        self.cast_table.setSortingEnabled(False)
        self.cast_table.setRowCount(len(items))
        for r, a in enumerate(items):
            aliases_text = ", ".join(a.aliases)

            name_item = QTableWidgetItem(a.canonical_name)
            name_item.setData(Qt.ItemDataRole.UserRole, a.code)
            name_item.setToolTip(a.canonical_name)

            code_item = QTableWidgetItem(a.code)
            code_item.setFont(mono_font)
            code_item.setToolTip(a.code)

            tmdb_item = _NumericSortItem(str(a.tmdb_id or ""), a.tmdb_id)
            tmdb_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            aliases_item = QTableWidgetItem(aliases_text)
            aliases_item.setToolTip(aliases_text)

            for c, item in enumerate((name_item, code_item, tmdb_item, aliases_item)):
                self.cast_table.setItem(r, c, item)

        self.cast_table.setSortingEnabled(was_sorting)
        self._on_cast_selection_changed()

    def _open_new_cast_editor(self) -> None:
        self._editing_code = None
        self.new_name.clear()
        self.new_code.clear()
        self.new_aliases.clear()
        self.new_code.setEnabled(True)
        self.save_cast_btn.setText("Add Cast Member")
        self.cast_editor_card.setVisible(True)
        self.new_name.setFocus()

    def _open_edit_cast_editor(self) -> None:
        codes = self._selected_cast_codes()
        if len(codes) != 1:
            return
        actress = self._cast_by_code.get(codes[0]) or self.core.catalog.get_by_code(codes[0])
        if actress is None:
            return
        self._editing_code = actress.code
        self.new_name.setText(actress.canonical_name)
        self.new_code.setText(actress.code)
        self.new_code.setEnabled(False)
        self.new_aliases.setText(", ".join(actress.aliases))
        self.save_cast_btn.setText("Update Cast Member")
        self.cast_editor_card.setVisible(True)
        self.new_name.setFocus()

    def _close_cast_editor(self) -> None:
        self._editing_code = None
        self.cast_editor_card.setVisible(False)
        self.new_code.setEnabled(True)

    def _save_actress(self) -> None:
        name = self.new_name.text().strip()
        code = (self._editing_code or self.new_code.text()).strip()
        if not name or not code:
            QMessageBox.warning(self, "Missing Fields", "Canonical Name and Code are required.")
            return
        aliases = tuple(x.strip() for x in self.new_aliases.text().split(",") if x.strip())
        existing = self.core.catalog.get_by_code(code)
        try:
            self.core.catalog.upsert(
                Actress(
                    id=existing.id if existing else None,
                    canonical_name=name,
                    code=code,
                    tmdb_id=existing.tmdb_id if existing else None,
                    profile_path=existing.profile_path if existing else "",
                    known_for=existing.known_for if existing else "",
                    popularity=existing.popularity if existing else 0.0,
                    aliases=aliases,
                )
            )
        except Exception as exc:
            QMessageBox.warning(self, "Invalid Cast Member", humanize_error(exc))
            return
        self._close_cast_editor()
        self._refresh_cast()

    def _delete_selected_cast(self) -> None:
        codes = self._selected_cast_codes()
        if not codes:
            return
        names = [self._cast_by_code[c].canonical_name if c in self._cast_by_code else c for c in codes]
        preview = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        ans = QMessageBox.question(
            self,
            "Delete Cast Member",
            f"Remove {plural(len(codes), 'cast member')} from the library?\n\n{preview}",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        for code in codes:
            self.core.catalog.delete(code)
            if self._editing_code == code:
                self._close_cast_editor()
        self._refresh_cast()

    def _import_from_tmdb(self) -> None:
        q = self.cast_search.text().strip()
        if not q:
            QMessageBox.information(self, "TMDB Search", "Enter a cast member name in the search box first.")
            return
        try:
            hits = self.core.tmdb.search_person(q, female_only=False)
        except Exception as exc:
            QMessageBox.warning(self, "TMDB Error", humanize_error(exc))
            return
        if not hits:
            QMessageBox.information(self, "TMDB Search", f"No matches found for '{q}'.")
            return

        picker = TmdbMatchPickerDialog(q, hits, self)
        if not picker.exec() or picker.selected_candidate is None:
            return
        top = picker.selected_candidate
        code = f"TMDB{top.tmdb_id}"
        existing = self.core.catalog.get_by_code(code)
        self.core.catalog.upsert(
            Actress(
                id=existing.id if existing else None,
                canonical_name=top.name,
                code=code,
                tmdb_id=top.tmdb_id,
                profile_path=top.profile_path,
                known_for=top.known_for,
                popularity=top.popularity,
                aliases=existing.aliases if existing else (),
            )
        )
        self._refresh_cast()
        QMessageBox.information(self, "Imported", f"Imported {top.name} ({code}) from TMDB.")

    def _open_export_clips(self) -> None:
        selected = self._selected_clip_ids()
        dlg = ExportExchangeDialog(
            self.core,
            default_sections=("clips",),
            default_scope="selection" if selected else "all",
            selected_clip_ids=selected,
            parent=self,
        )
        dlg.exec()

    def _open_import_clips(self) -> None:
        dlg = ImportExchangeDialog(
            self.core,
            default_sections=("clips",),
            on_imported=self._refresh_clips,
            parent=self,
        )
        dlg.exec()

    def _open_export_cast(self) -> None:
        dlg = ExportExchangeDialog(
            self.core,
            default_sections=("actresses",),
            parent=self,
        )
        dlg.exec()

    def _open_import_cast(self) -> None:
        dlg = ImportExchangeDialog(
            self.core,
            default_sections=("actresses",),
            on_imported=self._refresh_cast,
            parent=self,
        )
        dlg.exec()

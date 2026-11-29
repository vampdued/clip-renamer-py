"""Unified 2-tab LibraryDialog (Clips FTS5 Browser + Cast & TMDB Codebook), replacing 4 overlapping dialogs."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import DSButton
from clip_renamer.domain.clip import Actress, Clip


def _configure_table(table: QTableWidget) -> None:
    vh = table.verticalHeader()
    vh.setVisible(False)
    vh.setDefaultSectionSize(32)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setShowGrid(False)


class LibraryDialog(QDialog):
    """Master library dialog: Tab 0 = Clips (FTS5 search & stage), Tab 1 = Cast && TMDB."""

    stageClipsRequested = Signal(list)  # list[str] clip_ids

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self.setWindowTitle("Clip & Cast Library")
        self.resize(980, 620)
        self._clip_rows: list[Clip] = []
        self._actress_rows: list[Actress] = []
        self._build_ui()
        self._refresh_clips()
        self._refresh_cast()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_clips_tab(), "Clips")
        self.tabs.addTab(self._build_cast_tab(), "Cast && TMDB")
        root.addWidget(self.tabs)

    def _build_clips_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.clip_search = QLineEdit()
        self.clip_search.setPlaceholderText("FTS5 search by movie, filename, scene, cast, or Clip ID...")
        self.clip_search.returnPressed.connect(self._refresh_clips)
        search_btn = DSButton("Search", variant="default", icon_name="search", callback=self._refresh_clips)
        stage_btn = DSButton(
            "Stage Selected in Workspace", variant="primary", icon_name="stage", callback=self._stage_selected
        )
        top.addWidget(self.clip_search, 1)
        top.addWidget(search_btn)
        top.addWidget(stage_btn)
        lay.addLayout(top)

        self.clips_table = QTableWidget(0, 6)
        self.clips_table.setHorizontalHeaderLabels(["Clip ID", "Filename", "Movie", "Year", "Cast", "Scene"])
        _configure_table(self.clips_table)
        hdr = self.clips_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.clips_table.setColumnWidth(0, 130)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.clips_table.setColumnWidth(2, 140)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.clips_table.setColumnWidth(3, 64)
        self.clips_table.setColumnWidth(4, 160)
        self.clips_table.setColumnWidth(5, 110)
        lay.addWidget(self.clips_table, 1)

        self.clips_status = QLabel("")
        self.clips_status.setProperty("status", "muted")
        lay.addWidget(self.clips_status)
        return w

    def _build_cast_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.cast_search = QLineEdit()
        self.cast_search.setPlaceholderText("Search codebook or TMDB person...")
        self.cast_search.textChanged.connect(self._refresh_cast)
        tmdb_btn = DSButton(
            "Search && Import from TMDB", variant="primary", icon_name="import", callback=self._import_from_tmdb
        )
        top.addWidget(self.cast_search, 1)
        top.addWidget(tmdb_btn)
        lay.addLayout(top)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("Canonical Name")
        self.new_code = QLineEdit()
        self.new_code.setPlaceholderText("Code (e.g. HN42)")
        self.new_code.setMinimumWidth(145)
        self.new_aliases = QLineEdit()
        self.new_aliases.setPlaceholderText("Aliases (comma-separated)")
        add_btn = DSButton("Save Actress", variant="default", icon_name="save", callback=self._save_actress)
        add_row.addWidget(self.new_name, 2)
        add_row.addWidget(self.new_code, 1)
        add_row.addWidget(self.new_aliases, 2)
        add_row.addWidget(add_btn)
        lay.addLayout(add_row)

        self.cast_table = QTableWidget(0, 4)
        self.cast_table.setHorizontalHeaderLabels(["Code", "Canonical Name", "TMDB ID", "Aliases"])
        _configure_table(self.cast_table)
        hdr = self.cast_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.cast_table.setColumnWidth(0, 120)
        self.cast_table.setColumnWidth(1, 180)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.cast_table.setColumnWidth(2, 90)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.cast_table, 1)
        return w

    def _refresh_clips(self) -> None:
        clips, total = self.core.clip_repo.search(self.clip_search.text(), limit=300, offset=0)
        self._clip_rows = clips
        self.clips_table.setRowCount(len(clips))
        for r, clip in enumerate(clips):
            vals = [
                clip.clip_id,
                clip.filename,
                clip.movie_title,
                str(clip.year or ""),
                ", ".join(clip.cast),
                clip.scene_tag,
            ]
            for c, txt in enumerate(vals):
                self.clips_table.setItem(r, c, QTableWidgetItem(txt))
        self.clips_status.setText(f"Showing {len(clips)} of {total} clip records")

    def _stage_selected(self) -> None:
        rows = sorted({idx.row() for idx in self.clips_table.selectedIndexes()})
        ids = [self._clip_rows[r].clip_id for r in rows if 0 <= r < len(self._clip_rows)]
        if ids:
            self.stageClipsRequested.emit(ids)
            self.accept()

    def _refresh_cast(self) -> None:
        q = self.cast_search.text().strip()
        items = self.core.catalog.search(q, limit=200) if q else self.core.catalog.list_all()[:200]
        self._actress_rows = items
        self.cast_table.setRowCount(len(items))
        for r, a in enumerate(items):
            vals = [a.code, a.canonical_name, str(a.tmdb_id or ""), ", ".join(a.aliases)]
            for c, txt in enumerate(vals):
                self.cast_table.setItem(r, c, QTableWidgetItem(txt))

    def _save_actress(self) -> None:
        name = self.new_name.text().strip()
        code = self.new_code.text().strip()
        if not name or not code:
            QMessageBox.warning(self, "Missing Fields", "Canonical Name and Code are required.")
            return
        aliases = tuple(x.strip() for x in self.new_aliases.text().split(",") if x.strip())
        self.core.catalog.upsert(Actress(id=None, canonical_name=name, code=code, aliases=aliases))
        self.new_name.clear()
        self.new_code.clear()
        self.new_aliases.clear()
        self._refresh_cast()

    def _import_from_tmdb(self) -> None:
        q = self.cast_search.text().strip()
        if not q:
            QMessageBox.information(self, "TMDB Search", "Enter a performer name in the search box first.")
            return
        try:
            hits = self.core.tmdb.search_person(q, female_only=True)
        except Exception as exc:
            QMessageBox.warning(self, "TMDB Error", str(exc))
            return
        if not hits:
            QMessageBox.information(self, "TMDB Search", f"No matches found for '{q}'.")
            return
        top = hits[0]
        code = f"TMDB{top.tmdb_id}"
        self.core.catalog.upsert(
            Actress(
                id=None,
                canonical_name=top.name,
                code=code,
                tmdb_id=top.tmdb_id,
                profile_path=top.profile_path,
                known_for=top.known_for,
                popularity=top.popularity,
            )
        )
        self._refresh_cast()
        QMessageBox.information(self, "Imported", f"Imported {top.name} ({code}) from TMDB.")

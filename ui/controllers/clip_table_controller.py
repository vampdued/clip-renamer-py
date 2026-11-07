"""ui.controllers.clip_table_controller — Presentation controller for DSTableWidget."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import QObject, QPoint, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QMessageBox,
    QStyle,
    QTableWidgetItem,
    QTableWidgetSelectionRange,
)

from design_system import DSTableWidget
from design_system.font_config import get_monospace_font, get_ui_font
from design_system.tokens import SpatialTokens
from rename_engine import RenameEngine, VideoFile
from ui.inspector_panel import FIELD_ATTRS
from ui.widgets.modern_widgets import BadgeItemDelegate, MonospaceItemDelegate


class ClipTableController(QObject):
    """Presentation controller encapsulating DSTableWidget row lifecycle, selection, and cell state."""

    COL_ORIGINAL = 0
    COL_MOVIE = 1
    COL_YEAR = 2
    COL_RESOLUTION = 3
    COL_SOURCE = 4
    COL_MEDIA_FORMAT = 5
    COL_HEROINES = 6
    COL_SCENE = 7
    COL_DURATION = 8
    COL_NEW_NAME = 9
    TOTAL_COLUMNS = 10

    # (column_index, config_key, display_label, is_locked)
    # Only Original is locked as an immutable anchor; New Name can be toggled per workflow layout need.
    COLUMNS_SPEC = [
        (COL_ORIGINAL, "original", "Original", True),
        (COL_MOVIE, "movie", "Movie/Series", False),
        (COL_YEAR, "year", "Year", False),
        (COL_RESOLUTION, "resolution", "Resolution", False),
        (COL_SOURCE, "source", "Source", False),
        (COL_MEDIA_FORMAT, "format", "Format", False),
        (COL_HEROINES, "heroines", "Heroines", False),
        (COL_SCENE, "scene", "Scene", False),
        (COL_DURATION, "duration", "Duration", False),
        (COL_NEW_NAME, "new_name", "New Name", False),
    ]

    # Longest value each compact metadata column must show without eliding.
    # The header label counts too: a column narrower than its own header
    # elides the header itself ("Resolution" -> "Res", "Duration" clipped).
    # These are the common worst cases for each column's bounded vocabulary
    # (4-digit years, 5-char resolutions, short source/format tokens,
    # h:mm:ss durations); a rarer longer value still elides, as long text
    # does everywhere else in the table.
    _FIXED_CONTENT_MAXIMA = {
        COL_YEAR: ("8888",),
        COL_RESOLUTION: ("1080p", "2160p"),
        COL_SOURCE: ("WEB-DL", "Blu-ray", "BDREMUX"),
        COL_MEDIA_FORMAT: ("HDR10+", "SDR"),
        COL_DURATION: ("00:03:21",),
    }

    # Signals for parent window and inspector coordination
    selection_changed = Signal(list)  # List[VideoFile]
    clip_updated = Signal(int, object)  # (row: int, video: VideoFile)
    clips_mutated = Signal(list)  # List[VideoFile]
    clips_removed = Signal(list)  # List[str] (removed filepaths)
    # A cell edit passed validation and was written onto its clip.
    cell_edit_committed = Signal(int, str, object, object)  # (row, field, old_value, new_value)
    # Emitted before rows disappear, so listeners can capture undo data.
    clips_about_to_remove = Signal(list)  # List[VideoFile]
    item_play_requested = Signal(int)  # row index
    item_inspect_requested = Signal(int)  # row index
    item_open_folder_requested = Signal(int)  # row index
    column_visibility_changed = Signal(list)  # List[str] (visible column keys)
    add_files_requested = Signal()  # user asked to add files (drop zone / empty state)

    def __init__(
        self,
        table: DSTableWidget,
        rename_engine: RenameEngine,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.table = table
        self.rename_engine = rename_engine
        self.video_files: List[VideoFile] = []
        self._import_order: List[VideoFile] = []
        self._sort_column: Optional[int] = None
        self._sort_order: int = 0  # 0: Default Import Order, 1: Ascending, 2: Descending
        self._template_pattern: Optional[str] = None
        self._include_media_format: bool = True
        self._use_standard_res: bool = True
        # Phase 4 live rescan: normpath'd clip paths whose remote change was
        # deferred because the user has staged (unsaved) edits on them.
        # Path-keyed (not row-keyed) so sorting/removal can't misattribute it.
        self._stale_paths: Set[str] = set()

        self._setup_table()
        self._connect_signals()

    def _setup_table(self) -> None:
        self.table.set_columns(
            [
                "Original",
                "Movie/Series",
                "Year",
                "Res",
                "Source",
                "Format",
                "Heroines",
                "Scene",
                "Duration",
                "New Name",
            ],
            center_columns=[
                self.COL_RESOLUTION,
                self.COL_MEDIA_FORMAT,
            ],
            right_columns=[
                self.COL_YEAR,
                self.COL_DURATION,
            ],
        )
        self.table.editable_columns = {
            self.COL_MOVIE,
            self.COL_YEAR,
            self.COL_SOURCE,
            self.COL_HEROINES,
            self.COL_SCENE,
        }

        # Header interactive sizing and sorting
        header = self.table.horizontalHeader()
        header.setFixedHeight(32)
        header.setMinimumSectionSize(50)
        for col in range(self.TOTAL_COLUMNS):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._on_header_clicked)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_header_context_menu)

        # Initial auto-fit column widths and clean empty-state scrollbar policy
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.auto_fit_columns()

        # Install rich media delegates (they read live design_system tokens)
        self.table.setItemDelegateForColumn(
            self.COL_RESOLUTION,
            BadgeItemDelegate(self.table, "resolution"),
        )
        self.table.setItemDelegateForColumn(
            self.COL_MEDIA_FORMAT,
            BadgeItemDelegate(self.table, "format"),
        )
        self.table.setItemDelegateForColumn(
            self.COL_DURATION,
            MonospaceItemDelegate(self.table),
        )

    def _connect_signals(self) -> None:
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.cellChanged.connect(self.on_cell_changed)
        self.table.itemPlayRequested.connect(self._on_play_requested)
        self.table.itemInspectRequested.connect(self._on_inspect_requested)
        self.table.itemOpenFolderRequested.connect(self._on_open_folder_requested)
        self.table.itemsRemoveRequested.connect(lambda rows: self.remove_selected_clips())
        self.table.itemsCopyRequested.connect(self.copy_selection_to_clipboard)
        self.table.selectSameFolderRequested.connect(self.select_clips_by_directory)
        self.table.selectSameMovieRequested.connect(self.select_clips_by_movie)
        self.table.addFilesRequested.connect(self.add_files_requested.emit)

    def set_options(
        self,
        template_pattern: Optional[str] = None,
        include_media_format: bool = True,
        use_standard_res: bool = True,
    ) -> None:
        """Updates formatting options used for live previews."""
        self._template_pattern = template_pattern
        self._include_media_format = include_media_format
        self._use_standard_res = use_standard_res

    def row_count(self) -> int:
        return self.table.rowCount()

    def selected_count(self) -> int:
        return len(self.get_selected_row_indices())

    def get_selected_row_indices(self) -> List[int]:
        if hasattr(self.table, "selected_row_indices"):
            return self.table.selected_row_indices()
        model = self.table.selectionModel()
        if not model:
            return []
        return [idx.row() for idx in model.selectedRows()]

    def get_video_by_filepath(self, filepath: str) -> Optional[VideoFile]:
        norm = os.path.normpath(filepath)
        for v in self.video_files:
            if os.path.normpath(v.filepath) == norm:
                return v
        return None

    # -------------------------------------------------------------------------
    # Public presentation interface (the window's only way into the table)
    # -------------------------------------------------------------------------

    # Which table column mirrors each editable clip field.
    EDIT_FIELD_COLUMNS = {
        "movie": COL_MOVIE,
        "year": COL_YEAR,
        "source": COL_SOURCE,
        "heroines": COL_HEROINES,
        "scene_tag": COL_SCENE,
    }

    @property
    def clips(self) -> List[VideoFile]:
        """The live clip list, in current table order. Read-only access: never
        mutate or rebind — call controller methods to change it."""
        return self.video_files

    @property
    def viewport(self):
        """The table's viewport widget (for overlays and event filters)."""
        return self.table.viewport()

    def video_for_row(self, row: int) -> Optional[VideoFile]:
        """The clip shown at a table row, or None when the row is out of range."""
        if not isinstance(row, int):
            return None
        if 0 <= row < len(self.video_files):
            return self.video_files[row]
        return None

    # Backwards-compatible alias (tests and older call sites).
    get_video_for_row = video_for_row

    def selected_videos(self) -> List[VideoFile]:
        """The clips behind the current table selection, in row order."""
        indices = self.get_selected_row_indices()
        return [self.video_files[r] for r in indices if 0 <= r < len(self.video_files)]

    # Backwards-compatible alias (tests and older call sites).
    get_selected_videos = selected_videos

    def current_row(self) -> int:
        """The table's current (focused) row, or -1 when there is none."""
        return self.table.currentRow()

    def has_selection(self) -> bool:
        return self.selected_count() > 0

    def min_column_widths(self) -> Dict[int, int]:
        """Narrowest width each compact metadata column may take without eliding.

        Measured from the fonts actually in use — 13px body for text
        columns, 13px monospace for Duration (its delegate paints mono),
        12px semibold for header labels — plus the QSS cell padding
        (``QTableWidget::item``: 0px SPACE_2), 4px slack, and the chrome
        the text rect actually loses: the default item delegate reserves
        ``PM_FocusFrameHMargin`` per side, headers reserve
        ``PM_HeaderMargin`` per side, and the frame costs
        ``PM_DefaultFrameWidth``. The metrics are read from the live
        style, so the result adapts to Fusion (VM) and windowsvista (his
        laptop). The design fonts are used directly (not the widget's
        font) so the result is the same whenever it runs, even before
        the theme is applied.

        Found 2026-11-06 (eyeball): the old hardcoded widths (Year 50,
        Res/Source/Format/Duration 60/70/60/60) left ~0-6px slack under
        Inter and broke outright on anything wider — the Duration header
        clipped to "Duratior", 7-char durations elided, "HDR10+" elided,
        and the "Resolution" header elided to "Res".

        Corrected 2026-11-07 (smoke test): the 2026-11-06 pad counted
        only the QSS padding + 4px slack and missed the ~9px of
        delegate/header/frame chrome above, so real values still elided
        at the computed minima — "2022" rendered as "...", "00:03:21"
        as "00...21", "BDREMUX" as "BD...UX". The samples are worst
        case now ("8888", 8-char duration, 6-char source) so the
        minima cover real data, not just the examples first measured.
        """
        body_fm = QFontMetrics(get_ui_font(13))
        header_fm = QFontMetrics(get_ui_font(12, bold=True))
        mono_fm = QFontMetrics(get_monospace_font(13))
        style = self.table.style()
        pad = (
            2 * SpatialTokens.SPACE_2
            + 4  # QSS cell padding + slack
            + 2 * style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, self.table)
            + 2 * style.pixelMetric(QStyle.PM_HeaderMargin, None, self.table)
            + style.pixelMetric(QStyle.PM_DefaultFrameWidth, None, self.table)
        )
        labels = {col: label for col, _key, label, _locked in self.COLUMNS_SPEC}
        minima: Dict[int, int] = {}
        for col, samples in self._FIXED_CONTENT_MAXIMA.items():
            fm = mono_fm if col == self.COL_DURATION else body_fm
            widest = header_fm.horizontalAdvance(labels[col])
            for sample in samples:
                widest = max(widest, fm.horizontalAdvance(sample))
            minima[col] = widest + pad
        return minima

    def column_widths(self) -> List[int]:
        if self.table.columnCount() == 0:
            return []
        # Never persist a fixed column narrower than its content: a drag
        # below the minimum is a live choice, but saving it would restore
        # the broken state on every later launch.
        minima = self.min_column_widths()
        return [max(self.table.columnWidth(c), minima.get(c, 0)) for c in range(self.table.columnCount())]

    def set_column_widths(self, widths) -> None:
        """Restores persisted column widths (same guards as the settings restore).

        Widths below a fixed column's content minimum are clamped up: a
        width saved by an older build (or a drag) that cannot show its own
        content is stale, not a preference. This is what heals the narrow
        columns from before this fix on the next launch.
        """
        if not isinstance(widths, list) or len(widths) != self.table.columnCount():
            return
        minima = self.min_column_widths()
        for i, w in enumerate(widths):
            if isinstance(w, int) and w > 10:
                self.table.setColumnWidth(i, max(w, minima.get(i, 0)))

    def auto_fit_columns(self, viewport_width: Optional[int] = None) -> None:
        """Proportionally distributes column widths to fit the viewport width without horizontal overflow."""
        vw = viewport_width or self.table.viewport().width()
        if vw <= 50:
            vw = self.table.width() or 800

        # Compact fixed-width metadata columns: measured from the fonts in
        # use (see min_column_widths), never the old hardcoded 50/60/70
        # constants that left ~0px slack and elided common values.
        fixed_widths = self.min_column_widths()
        # Proportional weights for content columns
        flex_weights = {
            self.COL_ORIGINAL: 0.28,
            self.COL_MOVIE: 0.22,
            self.COL_HEROINES: 0.18,
            self.COL_SCENE: 0.14,
            self.COL_NEW_NAME: 0.18,
        }
        min_flex = {
            self.COL_ORIGINAL: 100,
            self.COL_MOVIE: 90,
            self.COL_HEROINES: 80,
            self.COL_SCENE: 60,
            self.COL_NEW_NAME: 90,
        }

        visible_fixed = {c: w for c, w in fixed_widths.items() if not self.table.isColumnHidden(c)}
        visible_flex = [c for c in flex_weights if not self.table.isColumnHidden(c)]
        fixed_total = sum(visible_fixed.values())
        weight_total = sum(flex_weights[c] for c in visible_flex) or 1.0

        avail_for_flex = max(sum(min_flex[c] for c in visible_flex), vw - fixed_total - 2)

        for col, width in visible_fixed.items():
            self.table.setColumnWidth(col, width)

        for col in visible_flex:
            w = max(min_flex[col], int(avail_for_flex * (flex_weights[col] / weight_total)))
            self.table.setColumnWidth(col, w)

    def refresh_row(self, row: int) -> None:
        """Repopulates a row's cells from its clip (programmatic; no edit signals)."""
        video = self.video_for_row(row)
        if video is None:
            return
        self.table.blockSignals(True)
        try:
            self._populate_row(row, video)
        finally:
            self.table.blockSignals(False)

    @staticmethod
    def _field_display_value(name: str, video: VideoFile) -> str:
        attr = FIELD_ATTRS[name]
        value = getattr(video, attr, "")
        if isinstance(value, (list, tuple)):
            return ", ".join(str(v) for v in value)
        return "" if value is None else str(value)

    @staticmethod
    def _field_model_value(name: str, video: VideoFile) -> Any:
        """A mapped field's current value in domain form (cast stays a list)."""
        attr = FIELD_ATTRS[name]
        value = getattr(video, attr, "")
        return list(value) if isinstance(value, (list, tuple)) else value

    def set_field_cells(self, row: int, video: VideoFile, fields) -> None:
        """Mirrors the given edit fields from a clip onto its table row.

        Blocks edit signals internally: callers never touch the widget.
        """
        self.table.blockSignals(True)
        try:
            for name in fields:
                column = self.EDIT_FIELD_COLUMNS.get(name)
                if column is None:
                    continue
                item = self.table.item(row, column)
                if item is not None:
                    item.setText(self._field_display_value(name, video))
        finally:
            self.table.blockSignals(False)

    def sync_video_from_row(self, row: int) -> Optional[VideoFile]:
        """Reads a row's editable cells back onto its clip and returns it.

        The table is the staging area for edits, so planning reads through it —
        otherwise a hand-edited cell would be previewed but not renamed.
        """
        video = self.video_for_row(row)
        if video is None:
            return None
        video._table_row = row
        movie_item = self.table.item(row, self.COL_MOVIE)
        year_item = self.table.item(row, self.COL_YEAR)
        source_item = self.table.item(row, self.COL_SOURCE)
        heroines_item = self.table.item(row, self.COL_HEROINES)
        scene_item = self.table.item(row, self.COL_SCENE)
        if movie_item is not None:
            video.movie_name = movie_item.text()
        if year_item is not None:
            video.year = year_item.text()
        if source_item is not None:
            video.source = source_item.text()
            if source_item.text() != video.source:
                blocked = self.table.blockSignals(True)
                source_item.setText(video.source)
                self.table.blockSignals(blocked)
        if heroines_item is not None:
            video.heroines = [h.strip() for h in heroines_item.text().split(",") if h.strip()]
        if scene_item is not None:
            video.scene_tag = scene_item.text()
        return video

    def row_for_path(self, filepath: str) -> Optional[int]:
        """Table row of the clip referencing ``filepath`` (normpath-compared)."""
        norm = os.path.normpath(filepath)
        for row, video in enumerate(self.video_files):
            if os.path.normpath(video.filepath) == norm:
                return row
        return None

    def relocate_video(self, old_path: str, new_path: str) -> Optional[int]:
        """Swaps a clip's path reference after an external rename (Phase 4).

        Uses ``VideoFile.retarget`` — the single path mutator the engine's
        execute_plan also uses (PR #3) — so the two path-swap call sites can
        never drift again; the row backref is a presentation coordinate, so
        the controller stamps it itself. Repaints the row BEFORE any
        re-probe, because the old path no longer exists on disk (retarget
        recomputes ``missing`` from the NEW path, which exists). Returns
        the row, or None when no clip references ``old_path``.
        """
        row = self.row_for_path(old_path)
        if row is None:
            return None
        video = self.video_files[row]
        video.retarget(os.path.normpath(new_path))
        video._table_row = row
        self.refresh_row(row)
        return row

    # ------------------------------------------------------------------
    # Stale-row badges (Phase 4 live-rescan conflict rule)
    # ------------------------------------------------------------------
    # When a remote event touches a row the user has staged (unsaved) edits
    # on, the rescan must not stomp them: the row gets a "stale" badge and
    # the window offers one-click reload instead.

    #: Translucent amber wash: readable on both light and dark themes.
    STALE_ROW_WASH = QColor(245, 158, 11, 70)

    def mark_row_stale(self, row: int, stale: bool = True) -> None:
        """Badges (or unbadges) a row as stale. Never touches clip data."""
        video = self.video_for_row(row)
        if video is None:
            return
        norm = os.path.normpath(video.filepath)
        if stale:
            self._stale_paths.add(norm)
        else:
            self._stale_paths.discard(norm)
        self._paint_stale_row(row)

    def is_row_stale(self, row: int) -> bool:
        """Whether the row's clip carries an unresolved remote change."""
        video = self.video_for_row(row)
        return video is not None and os.path.normpath(video.filepath) in self._stale_paths

    def _paint_stale_row(self, row: int) -> None:
        """Applies or clears the stale badge paint on one row's items."""
        stale = self.is_row_stale(row)
        brush = QBrush(self.STALE_ROW_WASH) if stale else QBrush()
        tip = (
            "Stale: the Clip Record moved on after this project was saved - "
            "your saved edits were kept. Click \u2018Refresh from records\u2019 "
            "in the status bar to hydrate this row."
            if stale
            else ""
        )
        for col in range(self.table.columnCount()):
            item = self.table.item(row, col)
            if item is None:
                continue
            item.setBackground(brush)
            item.setToolTip(tip)

    def refresh_heroine_completer_widgets(self, heroine_names, heroine_data) -> None:
        """Pushes the latest Codebook into the heroine cell completer widgets."""
        from ui.widgets.completer_edit import CommaSeparatedCompleterLineEdit

        for row in range(self.table.rowCount()):
            heroine_cell = self.table.cellWidget(row, self.COL_HEROINES)
            if isinstance(heroine_cell, CommaSeparatedCompleterLineEdit):
                heroine_cell.autocomplete_list = heroine_names
                heroine_cell.heroine_data = heroine_data

    def _populate_row(self, row: int, video: VideoFile) -> None:
        """Sets or updates cell widgets and flags for a given row and video."""

        def set_or_update(
            col: int,
            text: str,
            editable: bool = False,
            align_center: bool = False,
            align_right: bool = False,
            data_role_val: Optional[Any] = None,
        ) -> None:
            item = self.table.item(row, col)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(row, col, item)
            item.setText(str(text) if text is not None else "")
            if align_center:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            elif align_right:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
            if editable:
                flags |= Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
            if data_role_val is not None:
                item.setData(Qt.ItemDataRole.UserRole, data_role_val)

        set_or_update(self.COL_ORIGINAL, video.filename, data_role_val=video.filepath)
        set_or_update(self.COL_MOVIE, video.movie_name, editable=True)
        set_or_update(self.COL_YEAR, video.year, editable=True, align_right=True)
        set_or_update(
            self.COL_RESOLUTION,
            video.media_info.get("resolution", "…"),
            editable=False,
            align_center=True,
        )
        set_or_update(self.COL_SOURCE, video.source, editable=True)
        set_or_update(
            self.COL_MEDIA_FORMAT,
            video.media_info.get("media_format", "…"),
            editable=False,
            align_center=True,
        )
        set_or_update(
            self.COL_HEROINES,
            ", ".join(video.heroines),
            editable=True,
        )
        set_or_update(self.COL_SCENE, video.scene_tag, editable=True)
        set_or_update(
            self.COL_DURATION,
            video.media_info.get("duration", "…"),
            editable=False,
            align_right=True,
        )
        set_or_update(self.COL_NEW_NAME, video.new_filename)

    def add_video(self, video: VideoFile) -> int:
        """Appends a VideoFile to the internal list and creates a table row."""
        row = self.table.rowCount()
        video._table_row = row
        self.video_files.append(video)
        self._import_order.append(video)

        self.table.blockSignals(True)
        self.table.insertRow(row)
        self._populate_row(row, video)
        self.table.blockSignals(False)

        if not video.new_filename:
            self.update_preview_for_video(video)

        self.clips_mutated.emit(self.video_files)
        return row

    def add_videos(self, videos: List[VideoFile]) -> None:
        """Appends multiple VideoFiles."""
        for v in videos:
            self.add_video(v)

    def insert_video(self, video: VideoFile, index: int) -> int:
        """Inserts a clip at a specific row (undo of a removal).

        The index is clamped; later clips are not displaced beyond it. Emits
        no edit signals — callers mirror their own state.
        """
        index = max(0, min(int(index), len(self.video_files)))
        self.table.blockSignals(True)
        try:
            self.table.insertRow(index)
            self.video_files.insert(index, video)
            self._import_order.insert(min(index, len(self._import_order)), video)
            for idx, v in enumerate(self.video_files):
                v._table_row = idx
            self._populate_row(index, video)
        finally:
            self.table.blockSignals(False)

        if not video.new_filename:
            self.update_preview_for_video(video)
        self.clips_mutated.emit(self.video_files)
        return index

    def remove_video(self, video: VideoFile) -> bool:
        """Removes one specific clip by identity (undo of an add)."""
        if video not in self.video_files:
            return False
        row = self.video_files.index(video)

        self.table.blockSignals(True)
        try:
            self.video_files.remove(video)
            if video in self._import_order:
                self._import_order.remove(video)
            self.table.removeRow(row)
            for idx, v in enumerate(self.video_files):
                v._table_row = idx
        finally:
            self.table.blockSignals(False)

        self.clips_removed.emit([video.filepath])
        self.clips_mutated.emit(self.video_files)
        return True

    def select_all(self) -> None:
        self.table.selectAll()

    def select_none(self) -> None:
        self.table.clearSelection()

    def invert_selection(self) -> None:
        model = self.table.selectionModel()
        if not model:
            return
        total = self.table.rowCount()
        cols = self.table.columnCount()
        for row in range(total):
            is_sel = model.isRowSelected(row, self.table.rootIndex())
            self.table.setRangeSelected(
                QTableWidgetSelectionRange(row, 0, row, cols - 1),
                not is_sel,
            )

    def select_row(self, row: int) -> None:
        if 0 <= row < self.table.rowCount():
            self.table.selectRow(row)

    def remove_selected_clips(self) -> List[str]:
        """Removes all currently selected rows from table and internal state.
        Returns list of removed filepaths for probe queue cancellation."""
        selected_rows = sorted(self.get_selected_row_indices(), reverse=True)
        if not selected_rows:
            return []

        doomed = [self.video_files[r] for r in selected_rows if 0 <= r < len(self.video_files)]
        if doomed:
            # Listeners capture undo data before the rows vanish.
            self.clips_about_to_remove.emit(doomed)

        removed_paths: List[str] = []
        self.table.blockSignals(True)
        for row in selected_rows:
            if 0 <= row < len(self.video_files):
                v = self.video_files[row]
                removed_paths.append(v.filepath)
                if v in self._import_order:
                    self._import_order.remove(v)
                del self.video_files[row]
            self.table.removeRow(row)

        # Refresh row indices on remaining videos
        for idx, video in enumerate(self.video_files):
            video._table_row = idx

        self.table.blockSignals(False)
        self.clips_removed.emit(removed_paths)
        self.clips_mutated.emit(self.video_files)
        self._on_table_selection_changed()
        for path in removed_paths:
            self._stale_paths.discard(os.path.normpath(path))
        return removed_paths

    def clear(self) -> List[str]:
        """Clears all rows from the table and returns all removed filepaths."""
        if self.video_files:
            # Listeners capture undo data before the rows vanish.
            self.clips_about_to_remove.emit(list(self.video_files))
        all_paths = [v.filepath for v in self.video_files]
        self.video_files.clear()
        self._import_order.clear()
        self._stale_paths.clear()
        self._sort_column = None
        self._sort_order = 0
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(False)
        self.table.setRowCount(0)
        self.clips_removed.emit(all_paths)
        self.clips_mutated.emit(self.video_files)
        self._on_table_selection_changed()
        return all_paths

    def filter_by_text(self, text: str) -> None:
        """Filters table rows based on case-insensitive substring match."""
        query = text.strip().lower()
        for row in range(self.table.rowCount()):
            if not query:
                self.table.setRowHidden(row, False)
                continue
            video = self.get_video_for_row(row)
            if not video:
                continue
            match_any = (
                query in video.filename.lower()
                or query in video.movie_name.lower()
                or query in video.year.lower()
                or query in video.source.lower()
                or any(query in h.lower() for h in video.heroines)
                or query in video.scene_tag.lower()
                or query in video.new_filename.lower()
            )
            self.table.setRowHidden(row, not match_any)

    def copy_selection_to_clipboard(self, rows: Optional[List[int]] = None, mode: str = "row") -> str:
        """Formats row contents and copies to clipboard.
        mode can be 'row' (tab-separated columns), 'name' (filenames), or 'path' (filepaths).
        """
        target_rows = rows if rows is not None else self.get_selected_row_indices()
        if not target_rows:
            return ""

        lines: List[str] = []
        for r in sorted(target_rows):
            video = self.get_video_for_row(r)
            if not video:
                continue
            if mode == "name":
                lines.append(video.new_filename or video.filename)
            elif mode == "path":
                lines.append(video.filepath)
            else:
                row_vals = [
                    self.table.item(r, col).text() if self.table.item(r, col) else ""
                    for col in range(self.TOTAL_COLUMNS)
                ]
                lines.append("\t".join(row_vals))

        text = "\n".join(lines)
        QApplication.clipboard().setText(text)
        return text

    def update_probe_result(
        self,
        payload: Dict[str, Any],
        use_standard_res: bool = True,
    ) -> None:
        """Updates video metadata and corresponding table row from probe result."""
        filepath = payload.get("filepath", "")
        norm = os.path.normpath(filepath)

        for row, video in enumerate(self.video_files):
            if os.path.normpath(video.filepath) == norm:
                media_info = payload.get("media_info", {})
                thumb = payload.get("thumbnail_path")
                video.media_info.update(media_info)
                if thumb:
                    video.thumbnail_path = thumb

                # Update table row
                self.table.blockSignals(True)
                if media_info.get("resolution"):
                    video.media_info["resolution"] = media_info["resolution"]
                    res_item = self.table.item(row, self.COL_RESOLUTION)
                    if res_item:
                        res_item.setText(media_info["resolution"])

                if "duration" in media_info:
                    dur_item = self.table.item(row, self.COL_DURATION)
                    if dur_item:
                        dur_item.setText(str(media_info.get("duration", "Unknown")))

                if "media_format" in media_info:
                    fmt_item = self.table.item(row, self.COL_MEDIA_FORMAT)
                    if fmt_item:
                        fmt_item.setText(media_info.get("media_format", "UNK"))

                self.table.blockSignals(False)
                self.update_preview_for_video(video)
                self.clip_updated.emit(row, video)
                break

    def update_preview_for_video(
        self,
        video: VideoFile,
        template_pattern: Optional[str] = None,
        include_media_format: Optional[bool] = None,
    ) -> str:
        """Regenerates live preview filename for a single video."""
        pattern = template_pattern if template_pattern is not None else self._template_pattern
        inc_fmt = include_media_format if include_media_format is not None else self._include_media_format

        heroine_codes = self.rename_engine.match_heroines(video.heroines)
        new_name = self.rename_engine.format_filename(
            movie=video.movie_name,
            year=video.year,
            resolution=video.media_info.get("resolution", ""),
            source=video.source,
            heroine_codes=heroine_codes,
            scene_tag=video.scene_tag,
            ext=video.ext,
            media_format=video.media_info.get("media_format", ""),
            include_media_format=inc_fmt,
            template_pattern=pattern,
            clip_id=self.rename_engine.resolve_clip_id(video),
        )
        video.new_filename = new_name

        if 0 <= video._table_row < self.table.rowCount():
            self.table.blockSignals(True)
            item = self.table.item(video._table_row, self.COL_NEW_NAME)
            if item:
                item.setText(new_name)
            self.table.blockSignals(False)

        return new_name

    def refresh_all_previews(
        self,
        template_pattern: Optional[str] = None,
        include_media_format: Optional[bool] = None,
    ) -> None:
        """Regenerates preview filenames for all videos in the table."""
        pattern = template_pattern if template_pattern is not None else self._template_pattern
        inc_fmt = include_media_format if include_media_format is not None else self._include_media_format

        self.table.blockSignals(True)
        for video in self.video_files:
            heroine_codes = self.rename_engine.match_heroines(video.heroines)
            new_name = self.rename_engine.format_filename(
                movie=video.movie_name,
                year=video.year,
                resolution=video.media_info.get("resolution", ""),
                source=video.source,
                heroine_codes=heroine_codes,
                scene_tag=video.scene_tag,
                ext=video.ext,
                media_format=video.media_info.get("media_format", ""),
                include_media_format=inc_fmt,
                template_pattern=pattern,
                clip_id=self.rename_engine.resolve_clip_id(video),
            )
            video.new_filename = new_name
            if 0 <= video._table_row < self.table.rowCount():
                item = self.table.item(video._table_row, self.COL_NEW_NAME)
                if item:
                    item.setText(new_name)
        self.table.blockSignals(False)

    def apply_renamed_operations(self, operations: List[Dict[str, Any]]) -> None:
        """Mirrors batch execution results into the table.

        Rows are resolved from each operation's destination path — the plan no
        longer carries row indices, so the controller (which owns row order)
        maps results back to rows itself.
        """
        self.table.blockSignals(True)
        try:
            for op in operations:
                if op.get("status") != "renamed":
                    continue
                video = self.get_video_by_filepath(op.get("dst", ""))
                if video is None:
                    continue
                row = self.video_files.index(video)
                if not 0 <= row < self.table.rowCount():
                    continue
                new_name = op.get("new_name", "")
                dst = op.get("dst", "")
                orig_item = self.table.item(row, self.COL_ORIGINAL)
                if orig_item:
                    orig_item.setText(new_name)
                    orig_item.setData(Qt.ItemDataRole.UserRole, dst)
                new_item = self.table.item(row, self.COL_NEW_NAME)
                if new_item:
                    new_item.setText("")
        finally:
            self.table.blockSignals(False)

    @Slot(int, int)
    def on_cell_changed(self, row: int, column: int) -> None:
        """The single handler for the table's cellChanged signal.

        Validates the edit, writes it onto the clip, regenerates the preview,
        and notifies listeners — the only place row/cell edits enter the model.
        """
        video = self.get_video_for_row(row)
        if not video:
            return

        item = self.table.item(row, column)
        if not item:
            return
        new_value = item.text()

        changed = False
        field: Optional[str] = None
        old_value: Any = None

        if column == self.COL_MOVIE and video.movie_name != new_value:
            field, old_value = "movie", video.movie_name
            video.movie_name = new_value
            changed = True
        elif column == self.COL_YEAR and video.year != new_value:
            if re.match(r"^(19[5-9]\d|20\d{2})?$", new_value) or not new_value:
                field, old_value = "year", video.year
                video.year = new_value
                changed = True
            else:
                QMessageBox.warning(
                    self.table,
                    "Invalid Year",
                    "Year must be 1950-2099 or empty.",
                )
                self.table.blockSignals(True)
                item.setText(video.year)
                self.table.blockSignals(False)
        elif column == self.COL_SOURCE:
            field, old_value = "source", video.source
            # VideoFile.source canonicalises ("webdl" -> "WEB-DL"); mirror the token
            # the clip now carries back into the cell.
            video.source = new_value
            changed = video.source != old_value
            if item.text() != video.source:
                blocked = self.table.blockSignals(True)
                item.setText(video.source)
                self.table.blockSignals(blocked)
        elif column == self.COL_HEROINES:
            new_heroines = [h.strip() for h in new_value.split(",") if h.strip()]
            if video.heroines != new_heroines:
                field, old_value = "heroines", list(video.heroines)
                video.heroines = new_heroines
                changed = True
        elif column == self.COL_SCENE and video.scene_tag != new_value:
            field, old_value = "scene_tag", video.scene_tag
            video.scene_tag = new_value
            changed = True

        if changed:
            self.update_preview_for_video(video)
            if field is not None:
                # Domain values (heroines as a list), the raw material for undo.
                self.cell_edit_committed.emit(row, field, old_value, self._field_model_value(field, video))
            self.clip_updated.emit(row, video)
            self.clips_mutated.emit(self.video_files)

    @Slot()
    def _on_table_selection_changed(self) -> None:
        selected_videos = self.get_selected_videos()
        self.selection_changed.emit(selected_videos)

    @Slot(int)
    def _on_play_requested(self, row: int) -> None:
        self.item_play_requested.emit(row)

    @Slot(int)
    def _on_inspect_requested(self, row: int) -> None:
        self.item_inspect_requested.emit(row)

    @Slot(int)
    def _on_open_folder_requested(self, row: int) -> None:
        self.item_open_folder_requested.emit(row)

    # -------------------------------------------------------------------------
    # Contextual Cluster Selection
    # -------------------------------------------------------------------------

    @Slot(int)
    def select_clips_by_directory(self, target_row: int) -> None:
        """Selects all clips located in the same directory as the target row."""
        anchor_video = self.get_video_for_row(target_row)
        if not anchor_video or not anchor_video.filepath:
            return

        target_dir = os.path.dirname(os.path.normpath(anchor_video.filepath)).lower()
        self.table.clearSelection()

        cols = self.table.columnCount()
        for row, video in enumerate(self.video_files):
            if not video.filepath:
                continue
            video_dir = os.path.dirname(os.path.normpath(video.filepath)).lower()
            if video_dir == target_dir:
                self.table.setRangeSelected(
                    QTableWidgetSelectionRange(row, 0, row, cols - 1),
                    True,
                )
        self._on_table_selection_changed()

    @Slot(int)
    def select_clips_by_movie(self, target_row: int) -> None:
        """Selects all clips with the same movie name as the target row."""
        anchor_video = self.get_video_for_row(target_row)
        if not anchor_video or not anchor_video.movie_name:
            return

        target_movie = anchor_video.movie_name.strip().lower()
        self.table.clearSelection()

        cols = self.table.columnCount()
        for row, video in enumerate(self.video_files):
            if (video.movie_name or "").strip().lower() == target_movie:
                self.table.setRangeSelected(
                    QTableWidgetSelectionRange(row, 0, row, cols - 1),
                    True,
                )
        self._on_table_selection_changed()

    # -------------------------------------------------------------------------
    # Semantic Typed Sorting
    # -------------------------------------------------------------------------

    @Slot(int)
    def _on_header_clicked(self, logical_index: int) -> None:
        """Cycles sorting through: Ascending (1) -> Descending (2) -> Default Import Order (0)."""
        if self._sort_column == logical_index:
            self._sort_order = (self._sort_order + 1) % 3
        else:
            self._sort_column = logical_index
            self._sort_order = 1
        self.apply_sorting()

    def sort_state(self) -> "tuple[Optional[int], int]":
        """The current sorting state as (column, order 0|1|2)."""
        return self._sort_column, self._sort_order

    def set_sort_state(self, column: Optional[int], order: int) -> None:
        """Applies a persisted sorting state (project view restore)."""
        if not isinstance(column, int) or isinstance(column, bool) or not 0 <= column < self.TOTAL_COLUMNS:
            self._sort_column = None
            self._sort_order = 0
        else:
            self._sort_column = column
            self._sort_order = int(order) % 3 if isinstance(order, int) and not isinstance(order, bool) else 1
        self.apply_sorting()

    def apply_sorting(self) -> None:
        """Applies current sort order and column to video_files and updates table rows."""
        header = self.table.horizontalHeader()
        selected_paths = {v.filepath for v in self.get_selected_videos()}

        if self._sort_order == 0 or self._sort_column is None:
            # Revert to original import order — in place, so no consumer can
            # hold a stale reference to the previous list object.
            self.video_files[:] = self._import_order
            header.setSortIndicatorShown(False)
        else:
            ascending = self._sort_order == 1
            col = self._sort_column
            key_func = self._get_sort_key_for_column(col)
            self.video_files.sort(key=key_func, reverse=not ascending)
            header.setSortIndicatorShown(True)
            header.setSortIndicator(
                col,
                Qt.SortOrder.AscendingOrder if ascending else Qt.SortOrder.DescendingOrder,
            )

        self.sync_all_rows(preserve_selection_paths=selected_paths)
        self.clips_mutated.emit(self.video_files)

    def sync_all_rows(self, preserve_selection_paths: Optional[set] = None) -> None:
        """Synchronizes QTableWidget row contents with the order of the clip list."""
        self.table.blockSignals(True)
        try:
            cols = self.table.columnCount()
            for row, video in enumerate(self.video_files):
                video._table_row = row
                self._populate_row(row, video)
                # _populate_row reuses existing items, so a sort would leave
                # the stale wash painted on the wrong row: repaint by path.
                self._paint_stale_row(row)

            if preserve_selection_paths is not None:
                self.table.clearSelection()
                for row, video in enumerate(self.video_files):
                    if video.filepath in preserve_selection_paths:
                        self.table.setRangeSelected(
                            QTableWidgetSelectionRange(row, 0, row, cols - 1),
                            True,
                        )
        finally:
            self.table.blockSignals(False)
        self._on_table_selection_changed()

    @staticmethod
    def _natural_key(text: str) -> list:
        if not text:
            return []
        return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", str(text))]

    @staticmethod
    def _resolution_key(res: str) -> int:
        if not res or res == "…":
            return 0
        clean = str(res).lower().strip()
        if "4k" in clean or "uhd" in clean:
            return 2160
        m = re.search(r"(\d+)", clean)
        return int(m.group(1)) if m else 0

    @staticmethod
    def _duration_key(video: VideoFile) -> float:
        dur_sec = video.media_info.get("duration_seconds")
        if isinstance(dur_sec, (int, float)) and dur_sec > 0:
            return float(dur_sec)
        dur_str = str(video.media_info.get("duration", "")).strip()
        if not dur_str or dur_str == "…":
            return 0.0
        parts = dur_str.split(":")
        try:
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            elif len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
            elif len(parts) == 1:
                return float(parts[0])
        except ValueError:
            pass
        return 0.0

    @staticmethod
    def _year_key(video: VideoFile) -> int:
        if not video.year:
            return 0
        try:
            return int(video.year)
        except ValueError:
            return 0

    def _get_sort_key_for_column(self, col: int):
        if col == self.COL_ORIGINAL:
            return lambda v: self._natural_key(v.filename)
        elif col == self.COL_MOVIE:
            return lambda v: self._natural_key(v.movie_name)
        elif col == self.COL_YEAR:
            return lambda v: self._year_key(v)
        elif col == self.COL_RESOLUTION:
            return lambda v: self._resolution_key(v.media_info.get("resolution", ""))
        elif col == self.COL_SOURCE:
            return lambda v: (v.source or "").lower()
        elif col == self.COL_MEDIA_FORMAT:
            return lambda v: (v.media_info.get("media_format", "")).lower()
        elif col == self.COL_HEROINES:
            return lambda v: self._natural_key(", ".join(v.heroines))
        elif col == self.COL_SCENE:
            return lambda v: self._natural_key(v.scene_tag)
        elif col == self.COL_DURATION:
            return lambda v: self._duration_key(v)
        elif col == self.COL_NEW_NAME:
            return lambda v: self._natural_key(v.new_filename or "")
        return lambda v: 0

    # -------------------------------------------------------------------------
    # Column Visibility & Customization
    # -------------------------------------------------------------------------

    @Slot(QPoint)
    def _show_header_context_menu(self, pos: QPoint) -> None:
        """Renders custom context menu for toggling column visibility."""
        menu = self.create_column_menu()
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def populate_column_menu(self, menu) -> None:
        """Populates an existing menu with column visibility toggle actions."""
        menu.clear()
        for col_id, _key, label, locked in self.COLUMNS_SPEC:
            if locked:
                action = menu.addAction(f"{label} (Locked)")
                action.setCheckable(True)
                action.setChecked(True)
                action.setEnabled(False)
            else:
                action = menu.addAction(label)
                action.setCheckable(True)
                is_visible = not self.table.isColumnHidden(col_id)
                action.setChecked(is_visible)
                action.triggered.connect(lambda checked=False, c=col_id: self.set_column_visible(c, checked))

        menu.addSeparator()
        reset_action = menu.addAction("Reset Column Visibility")
        reset_action.triggered.connect(self.reset_column_visibility)

    def create_column_menu(self, parent=None):
        """Builds the column-visibility menu (shared by header context menu, View menu, and tests)."""
        from design_system import DSMenu

        menu = DSMenu(parent or self.table)
        self.populate_column_menu(menu)
        return menu

    def _build_column_menu(self, parent=None):
        """Backwards-compatible alias for create_column_menu."""
        return self.create_column_menu(parent)

    def set_column_visible(self, col: int, visible: bool) -> None:
        """Shows or hides a column (unless locked)."""
        for col_id, _key, _label, locked in self.COLUMNS_SPEC:
            if col_id == col and locked:
                self.table.setColumnHidden(col, False)
                return

        self.table.setColumnHidden(col, not visible)
        self.column_visibility_changed.emit(self.get_visible_columns())

    def get_visible_columns(self) -> List[str]:
        """Returns list of column keys currently visible."""
        visible = []
        for col_id, key, _label, _locked in self.COLUMNS_SPEC:
            if not self.table.isColumnHidden(col_id):
                visible.append(key)
        return visible

    def set_visible_columns(self, visible_keys: List[str]) -> None:
        """Sets visible columns by their string keys."""
        key_set = set(visible_keys)
        for col_id, key, _label, locked in self.COLUMNS_SPEC:
            if locked:
                self.table.setColumnHidden(col_id, False)
            else:
                self.table.setColumnHidden(col_id, key not in key_set)
        self.column_visibility_changed.emit(self.get_visible_columns())

    def reset_column_visibility(self) -> None:
        """Makes all columns visible."""
        for col_id, _key, _label, _locked in self.COLUMNS_SPEC:
            self.table.setColumnHidden(col_id, False)
        self.column_visibility_changed.emit(self.get_visible_columns())

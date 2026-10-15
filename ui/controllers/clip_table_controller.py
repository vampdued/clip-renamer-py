"""ui.controllers.clip_table_controller — Presentation controller for DSTableWidget."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QMessageBox,
    QTableWidgetItem,
    QTableWidgetSelectionRange,
)

from design_system import DSTableWidget
from rename_engine import RenameEngine, VideoFile
from ui.theme.modern_themes import ThemeManager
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

    # Signals for parent window and inspector coordination
    selection_changed = Signal(list)  # List[VideoFile]
    clip_updated = Signal(int, object)  # (row: int, video: VideoFile)
    clips_mutated = Signal(list)  # List[VideoFile]
    clips_removed = Signal(list)  # List[str] (removed filepaths)
    item_play_requested = Signal(str)  # filepath
    item_inspect_requested = Signal(str)  # filepath
    item_open_folder_requested = Signal(str)  # filepath

    def __init__(
        self,
        table: DSTableWidget,
        rename_engine: RenameEngine,
        theme_manager: ThemeManager,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.table = table
        self.rename_engine = rename_engine
        self.theme_manager = theme_manager
        self.video_files: List[VideoFile] = []
        self._template_pattern: Optional[str] = None
        self._include_media_format: bool = True
        self._use_standard_res: bool = True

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
                self.COL_YEAR,
                self.COL_RESOLUTION,
                self.COL_MEDIA_FORMAT,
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

        # Header interactive sizing
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(55)
        for col in range(self.TOTAL_COLUMNS):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)

        # Default clean column widths
        default_widths = {
            self.COL_ORIGINAL: 200,
            self.COL_MOVIE: 160,
            self.COL_YEAR: 65,
            self.COL_RESOLUTION: 85,
            self.COL_SOURCE: 95,
            self.COL_MEDIA_FORMAT: 80,
            self.COL_HEROINES: 140,
            self.COL_SCENE: 110,
            self.COL_DURATION: 85,
            self.COL_NEW_NAME: 220,
        }
        for col, width in default_widths.items():
            self.table.setColumnWidth(col, width)

        # Install rich media delegates
        self.table.setItemDelegateForColumn(
            self.COL_RESOLUTION,
            BadgeItemDelegate(self.table, self.theme_manager, "resolution"),
        )
        self.table.setItemDelegateForColumn(
            self.COL_MEDIA_FORMAT,
            BadgeItemDelegate(self.table, self.theme_manager, "format"),
        )
        self.table.setItemDelegateForColumn(
            self.COL_DURATION,
            MonospaceItemDelegate(self.table),
        )

    def _connect_signals(self) -> None:
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.cellChanged.connect(self._on_cell_changed)
        self.table.itemPlayRequested.connect(self._on_play_requested)
        self.table.itemInspectRequested.connect(self._on_inspect_requested)
        self.table.itemOpenFolderRequested.connect(self._on_open_folder_requested)
        self.table.itemsRemoveRequested.connect(lambda rows: self.remove_selected_clips())
        self.table.itemsCopyRequested.connect(self.copy_selection_to_clipboard)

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

    def get_video_for_row(self, row: int) -> Optional[VideoFile]:
        if 0 <= row < len(self.video_files):
            return self.video_files[row]
        return None

    def get_video_by_filepath(self, filepath: str) -> Optional[VideoFile]:
        norm = os.path.normpath(filepath)
        for v in self.video_files:
            if os.path.normpath(v.filepath) == norm:
                return v
        return None

    def get_selected_videos(self) -> List[VideoFile]:
        indices = self.get_selected_row_indices()
        return [self.video_files[r] for r in indices if 0 <= r < len(self.video_files)]

    def get_all_videos(self) -> List[VideoFile]:
        return list(self.video_files)

    def add_video(self, video: VideoFile) -> int:
        """Appends a VideoFile to the internal list and creates a table row."""
        row = self.table.rowCount()
        video._table_row = row
        self.video_files.append(video)

        self.table.blockSignals(True)
        self.table.insertRow(row)

        def create_item(
            text: str,
            editable: bool = False,
            align_center: bool = False,
            data_role_val: Optional[Any] = None,
        ) -> QTableWidgetItem:
            item = QTableWidgetItem(str(text) if text is not None else "")
            if align_center:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
            if editable:
                flags |= Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
            if data_role_val:
                item.setData(Qt.ItemDataRole.UserRole, data_role_val)
            return item

        self.table.setItem(
            row,
            self.COL_ORIGINAL,
            create_item(video.filename, data_role_val=video.filepath),
        )
        self.table.setItem(row, self.COL_MOVIE, create_item(video.movie_name, editable=True))
        self.table.setItem(
            row,
            self.COL_YEAR,
            create_item(video.year, editable=True, align_center=True),
        )
        self.table.setItem(
            row,
            self.COL_RESOLUTION,
            create_item(
                video.media_info.get("resolution", "…"),
                editable=False,
                align_center=True,
            ),
        )
        self.table.setItem(row, self.COL_SOURCE, create_item(video.source, editable=True))
        self.table.setItem(
            row,
            self.COL_MEDIA_FORMAT,
            create_item(
                video.media_info.get("media_format", "…"),
                editable=False,
                align_center=True,
            ),
        )
        self.table.setItem(
            row,
            self.COL_HEROINES,
            create_item(", ".join(video.heroines), editable=True),
        )
        self.table.setItem(row, self.COL_SCENE, create_item(video.scene_tag, editable=True))
        self.table.setItem(
            row,
            self.COL_DURATION,
            create_item(
                video.media_info.get("duration", "…"),
                editable=False,
                align_center=True,
            ),
        )
        self.table.setItem(row, self.COL_NEW_NAME, create_item(video.new_filename))
        self.table.blockSignals(False)

        if not video.new_filename:
            self.update_preview_for_video(video)

        self.clips_mutated.emit(self.video_files)
        return row

    def add_videos(self, videos: List[VideoFile]) -> None:
        """Appends multiple VideoFiles."""
        for v in videos:
            self.add_video(v)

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

        removed_paths: List[str] = []
        self.table.blockSignals(True)
        for row in selected_rows:
            if 0 <= row < len(self.video_files):
                removed_paths.append(self.video_files[row].filepath)
                del self.video_files[row]
            self.table.removeRow(row)

        # Refresh row indices on remaining videos
        for idx, video in enumerate(self.video_files):
            video._table_row = idx

        self.table.blockSignals(False)
        self.clips_removed.emit(removed_paths)
        self.clips_mutated.emit(self.video_files)
        self._on_table_selection_changed()
        return removed_paths

    def clear(self) -> List[str]:
        """Clears all rows from the table and returns all removed filepaths."""
        all_paths = [v.filepath for v in self.video_files]
        self.video_files.clear()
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
            )
            video.new_filename = new_name
            if 0 <= video._table_row < self.table.rowCount():
                item = self.table.item(video._table_row, self.COL_NEW_NAME)
                if item:
                    item.setText(new_name)
        self.table.blockSignals(False)

    def on_batch_renamed(self, operations: List[Dict[str, Any]]) -> None:
        """Updates original and new name columns following batch execution."""
        self.table.blockSignals(True)
        for op in operations:
            row = op.get("row")
            if row is not None and 0 <= row < self.table.rowCount():
                if op.get("status") == "renamed":
                    new_name = op.get("new_name", "")
                    dst = op.get("dst", "")
                    orig_item = self.table.item(row, self.COL_ORIGINAL)
                    if orig_item:
                        orig_item.setText(new_name)
                        orig_item.setData(Qt.ItemDataRole.UserRole, dst)
                    new_item = self.table.item(row, self.COL_NEW_NAME)
                    if new_item:
                        new_item.setText("")
        self.table.blockSignals(False)

    @Slot(int, int)
    def _on_cell_changed(self, row: int, column: int) -> None:
        video = self.get_video_for_row(row)
        if not video:
            return

        item = self.table.item(row, column)
        if not item:
            return
        new_value = item.text()

        changed = False
        if column == self.COL_MOVIE and video.movie_name != new_value:
            video.movie_name = new_value
            changed = True
        elif column == self.COL_YEAR and video.year != new_value:
            if re.match(r"^(19[5-9]\d|20\d{2})?$", new_value) or not new_value:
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
        elif column == self.COL_SOURCE and video.source != new_value:
            video.source = new_value
            changed = True
        elif column == self.COL_HEROINES:
            new_heroines = [h.strip() for h in new_value.split(",") if h.strip()]
            if video.heroines != new_heroines:
                video.heroines = new_heroines
                changed = True
        elif column == self.COL_SCENE and video.scene_tag != new_value:
            video.scene_tag = new_value
            changed = True

        if changed:
            self.update_preview_for_video(video)
            self.clip_updated.emit(row, video)
            self.clips_mutated.emit(self.video_files)

    @Slot()
    def _on_table_selection_changed(self) -> None:
        selected_videos = self.get_selected_videos()
        self.selection_changed.emit(selected_videos)

    @Slot(int)
    def _on_play_requested(self, row: int) -> None:
        video = self.get_video_for_row(row)
        if video:
            self.item_play_requested.emit(video.filepath)

    @Slot(int)
    def _on_inspect_requested(self, row: int) -> None:
        video = self.get_video_for_row(row)
        if video:
            self.item_inspect_requested.emit(video.filepath)

    @Slot(int)
    def _on_open_folder_requested(self, row: int) -> None:
        video = self.get_video_for_row(row)
        if video:
            self.item_open_folder_requested.emit(video.filepath)

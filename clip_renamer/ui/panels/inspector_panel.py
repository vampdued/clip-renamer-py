"""Stateless ClipInspectorPanel bound to immutable Clip snapshots (zero state mirroring)."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.design_system import (
    DSButton,
    DSFrame,
    DSLineEdit,
    DSToolButton,
    SpatialTokens,
)
from clip_renamer.domain.clip import UNSET, Clip, ClipEdit, PreviewEntry
from clip_renamer.domain.source_tags import platform_menu_tags, standard_menu_tags
from clip_renamer.ui.copy_format import format_duration, format_file_size, format_plan_status


def _field_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("InspectorFieldLabel")
    return lbl


class _ElideLabel(QLabel):
    """Single-line label that middle-elides text cleanly whenever width changes."""

    def __init__(
        self, text: str = "", *, mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._full_text = text
        self._mode = mode
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._apply_elide()

    def setText(self, text: str) -> None:
        self._full_text = text
        self._apply_elide()

    def full_text(self) -> str:
        return self._full_text

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        avail = max(40, self.width()) if self.width() > 0 else 280
        elided = self.fontMetrics().elidedText(self._full_text, self._mode, avail)
        super().setText(elided)


class ClipInspectorPanel(QFrame):
    """Right-hand inspector panel supporting single and bulk editing with live preview & media details."""

    editsApplied = Signal(object, object)  # (list[str] clip_ids, ClipEdit)
    tmdbEnrichRequested = Signal(str, object)  # (movie_title, year | None)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ClipInspectorPanel")
        self.setMinimumWidth(340)
        self.setMaximumWidth(420)
        self._bound_clips: list[Clip] = []
        self._initial_field_snapshot: tuple[str, str, str, str, str, str] = ("", "", "", "", "", "")
        self._build_ui()

    def _build_ui(self) -> None:
        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Docked 32 px Inspector Header aligned with table QHeaderView::section
        self.header_bar = QFrame()
        self.header_bar.setObjectName("InspectorHeader")
        self.header_bar.setFixedHeight(ctrl_h)
        hb = QHBoxLayout(self.header_bar)
        hb.setContentsMargins(16, 0, 16, 0)
        hb.setSpacing(8)
        bar_title = QLabel("Clip Inspector")
        bar_title.setObjectName("InspectorTitle")
        hb.addWidget(bar_title)
        hb.addStretch(1)
        self.clip_id_label = QLabel("")
        self.clip_id_label.setObjectName("ClipIdBadge")
        self.clip_id_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.clip_id_label.setToolTip("Durable Clip ID")
        self.clip_id_label.setVisible(False)
        hb.addWidget(self.clip_id_label)
        outer.addWidget(self.header_bar)

        scroll = QScrollArea()
        scroll.setObjectName("InspectorScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)

        self.header_label = _ElideLabel("No clip selected")
        self.header_label.setObjectName("InspectorHeader")
        root.addWidget(self.header_label)

        self.bulk_hint_label = QLabel("")
        self.bulk_hint_label.setObjectName("InspectorSubtle")
        self.bulk_hint_label.setWordWrap(True)
        self.bulk_hint_label.setVisible(False)
        root.addWidget(self.bulk_hint_label)

        # Movie + TMDB enrich button
        root.addWidget(_field_label("MOVIE / SERIES"))
        movie_row = QHBoxLayout()
        movie_row.setSpacing(6)
        self.movie_edit = DSLineEdit()
        self.movie_edit.setFixedHeight(ctrl_h)
        self.movie_edit.setAccessibleName("Movie or series title")
        self.tmdb_btn = DSButton("Match", variant="default", icon_name="search", callback=self._on_tmdb_clicked)
        self.tmdb_btn.setFixedHeight(ctrl_h)
        self.tmdb_btn.setEnabled(False)
        self.tmdb_btn.setToolTip("Select a clip to search TMDB")
        self.tmdb_btn.setAccessibleName("Search movie and cast on TMDB")
        movie_row.addWidget(self.movie_edit, 1)
        movie_row.addWidget(self.tmdb_btn)
        root.addLayout(movie_row)

        # Year row
        root.addWidget(_field_label("YEAR"))
        self.year_edit = DSLineEdit()
        self.year_edit.setFixedHeight(ctrl_h)
        self.year_edit.setAccessibleName("Release year")
        root.addWidget(self.year_edit)

        # Separate Platform and Standard fields side-by-side
        ps_cols = QHBoxLayout()
        ps_cols.setSpacing(8)

        plat_col = QVBoxLayout()
        plat_col.setSpacing(4)
        plat_col.addWidget(_field_label("PLATFORM"))
        plat_row = QHBoxLayout()
        plat_row.setSpacing(4)
        self.platform_edit = DSLineEdit()
        self.platform_edit.setFixedHeight(ctrl_h)
        self.platform_edit.setAccessibleName("Platform tag")
        self.platform_menu_btn = DSToolButton("chevron_down", icon_size=14)
        self.platform_menu_btn.setObjectName("InspectorMenuBtn")
        self.platform_menu_btn.setFixedSize(ctrl_h, ctrl_h)
        self.platform_menu_btn.setToolTip("Pick a platform (e.g. YT, JHS, NF, AMZN)")
        self.platform_menu_btn.setAccessibleName("Choose canonical platform tag")
        self.platform_menu_btn.setPopupMode(DSToolButton.ToolButtonPopupMode.InstantPopup)
        self.platform_menu_btn.setMenu(self._build_platform_menu())
        plat_row.addWidget(self.platform_edit, 1)
        plat_row.addWidget(self.platform_menu_btn)
        plat_col.addLayout(plat_row)

        std_col = QVBoxLayout()
        std_col.setSpacing(4)
        std_col.addWidget(_field_label("STANDARD"))
        std_row = QHBoxLayout()
        std_row.setSpacing(4)
        self.standard_edit = DSLineEdit()
        self.standard_edit.setFixedHeight(ctrl_h)
        self.standard_edit.setAccessibleName("Release standard tag")
        self.standard_menu_btn = DSToolButton("chevron_down", icon_size=14)
        self.standard_menu_btn.setObjectName("InspectorMenuBtn")
        self.standard_menu_btn.setFixedSize(ctrl_h, ctrl_h)
        self.standard_menu_btn.setToolTip("Pick a release standard (e.g. WEB-DL, BluRay)")
        self.standard_menu_btn.setAccessibleName("Choose canonical release standard")
        self.standard_menu_btn.setPopupMode(DSToolButton.ToolButtonPopupMode.InstantPopup)
        self.standard_menu_btn.setMenu(self._build_standard_menu())
        std_row.addWidget(self.standard_edit, 1)
        std_row.addWidget(self.standard_menu_btn)
        std_col.addLayout(std_row)

        ps_cols.addLayout(plat_col, 1)
        ps_cols.addLayout(std_col, 1)
        root.addLayout(ps_cols)

        # Cast & Quick-Add Chips container
        root.addWidget(_field_label("CAST"))
        self.cast_edit = DSLineEdit()
        self.cast_edit.setFixedHeight(ctrl_h)
        self.cast_edit.setAccessibleName("Cast codes or names")
        root.addWidget(self.cast_edit)

        self.cast_chips_row = QHBoxLayout()
        self.cast_chips_row.setSpacing(6)
        root.addLayout(self.cast_chips_row)

        # Scene tag
        root.addWidget(_field_label("SCENE TAG"))
        self.scene_edit = DSLineEdit()
        self.scene_edit.setFixedHeight(ctrl_h)
        self.scene_edit.setAccessibleName("Scene tag")
        root.addWidget(self.scene_edit)

        # Live Preview Card with inline Copy button
        root.addWidget(_field_label("FILENAME PREVIEW"))
        preview_card = DSFrame(radius=8.0)
        preview_card.setObjectName("FilenamePreviewCard")
        preview_lay = QHBoxLayout(preview_card)
        preview_lay.setContentsMargins(12, 10, 10, 10)
        preview_lay.setSpacing(8)

        self.preview_label = QLabel("—")
        self.preview_label.setObjectName("PreviewText")
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.copy_preview_btn = DSButton(
            "Copy", variant="ghost", size="sm", icon_name="copy", callback=self._copy_preview
        )
        self.copy_preview_btn.setToolTip("Copy filename preview")
        self.copy_preview_btn.setAccessibleName("Copy output filename preview")
        self.copy_preview_btn.setEnabled(False)

        preview_lay.addWidget(self.preview_label, 1)
        preview_lay.addWidget(self.copy_preview_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addWidget(preview_card)

        self.apply_btn = DSButton("Save Changes", variant="primary", icon_name="check", callback=self._on_apply)
        self.apply_btn.setFixedHeight(ctrl_h)
        self.apply_btn.setAccessibleName("Apply inspector metadata changes")
        self.apply_btn.setToolTip("Save metadata changes to selected clips")
        self.apply_btn.setEnabled(False)
        root.addWidget(self.apply_btn)

        # File & Media Details Card (fills sidebar cleanly with specs, status, and quick actions)
        self.media_card = DSFrame(radius=8.0)
        self.media_card.setObjectName("InspectorMediaCard")
        media_lay = QVBoxLayout(self.media_card)
        media_lay.setContentsMargins(12, 10, 12, 10)
        media_lay.setSpacing(8)

        media_hdr = QHBoxLayout()
        media_hdr.setSpacing(8)
        self.media_card_title = _field_label("FILE & MEDIA")
        self.status_pill = QLabel("")
        self.status_pill.setObjectName("InspectorStatusPill")
        self.status_pill.setVisible(False)
        media_hdr.addWidget(self.media_card_title)
        media_hdr.addStretch(1)
        media_hdr.addWidget(self.status_pill)
        media_lay.addLayout(media_hdr)

        specs_grid = QGridLayout()
        specs_grid.setContentsMargins(0, 0, 0, 0)
        specs_grid.setHorizontalSpacing(12)
        specs_grid.setVerticalSpacing(5)
        specs_grid.setColumnStretch(1, 1)

        self._spec_keys: list[QLabel] = []
        self.specs_val = QLabel("—")
        self.duration_val = QLabel("—")
        self.size_val = QLabel("—")
        self.folder_val = _ElideLabel("—", mode=Qt.TextElideMode.ElideMiddle)
        for row_idx, (label_txt, val_lbl) in enumerate(
            (
                ("Format", self.specs_val),
                ("Duration", self.duration_val),
                ("Size", self.size_val),
                ("Folder", self.folder_val),
            )
        ):
            key_lbl = QLabel(label_txt)
            key_lbl.setObjectName("InspectorSpecKey")
            val_lbl.setObjectName("InspectorSpecVal")
            if isinstance(val_lbl, QLabel) and not isinstance(val_lbl, _ElideLabel):
                val_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            specs_grid.addWidget(key_lbl, row_idx, 0)
            specs_grid.addWidget(val_lbl, row_idx, 1)
            self._spec_keys.append(key_lbl)
        media_lay.addLayout(specs_grid)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)
        self.play_btn = DSButton(
            "Play Clip", variant="default", size="sm", icon_name="preview", callback=self._on_play_clip
        )
        self.play_btn.setFixedHeight(28)
        self.play_btn.setToolTip("Open clip in default media player")
        self.play_btn.setAccessibleName("Play selected clip")
        self.open_folder_btn = DSButton(
            "Open Folder", variant="default", size="sm", icon_name="folder", callback=self._on_open_folder
        )
        self.open_folder_btn.setFixedHeight(28)
        self.open_folder_btn.setToolTip("Reveal clip folder in file manager")
        self.open_folder_btn.setAccessibleName("Open containing folder")
        actions_row.addWidget(self.play_btn, 1)
        actions_row.addWidget(self.open_folder_btn, 1)
        media_lay.addLayout(actions_row)

        root.addWidget(self.media_card)
        root.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.bind([])

    def _build_tag_menu(self, builtins: Sequence[str], extras: Sequence[str], target_edit: QLineEdit) -> QMenu:
        menu = QMenu(self)
        for tag in builtins:
            act = menu.addAction(tag)
            act.triggered.connect(lambda _checked=False, t=tag: target_edit.setText(t))
        if extras:
            menu.addSeparator()
            for tag in extras:
                act = menu.addAction(tag)
                act.triggered.connect(lambda _checked=False, t=tag: target_edit.setText(t))
        return menu

    def _build_platform_menu(self) -> QMenu:
        builtins, extras = platform_menu_tags()
        return self._build_tag_menu(builtins, extras, self.platform_edit)

    def _build_standard_menu(self) -> QMenu:
        builtins, extras = standard_menu_tags()
        return self._build_tag_menu(builtins, extras, self.standard_edit)

    def _copy_preview(self) -> None:
        txt = self.preview_label.text().strip()
        if txt and txt != "—":
            QApplication.clipboard().setText(txt)
            self.copy_preview_btn.setText("Copied!")
            QTimer.singleShot(1500, lambda: self.copy_preview_btn.setText("Copy"))

    def _set_status_pill(self, text: str, variant: str = "") -> None:
        if not text:
            self.status_pill.setVisible(False)
            return
        self.status_pill.setText(text)
        self.status_pill.setProperty("status", variant)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)
        self.status_pill.setVisible(True)

    def _set_spec_labels(self, keys: tuple[str, str, str, str], values: tuple[str, str, str, str]) -> None:
        val_widgets = (self.specs_val, self.duration_val, self.size_val, self.folder_val)
        for k_lbl, k_txt, v_lbl, v_txt in zip(self._spec_keys, keys, val_widgets, values, strict=True):
            k_lbl.setText(k_txt)
            v_lbl.setText(v_txt)

    def _on_play_clip(self) -> None:
        if len(self._bound_clips) != 1:
            return
        clip = self._bound_clips[0]
        if os.path.isfile(clip.current_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(clip.current_path))

    def _on_open_folder(self) -> None:
        if not self._bound_clips:
            return
        clip = self._bound_clips[0]
        norm = os.path.normpath(clip.current_path)
        folder = os.path.dirname(norm)
        if sys.platform == "win32" and os.path.isfile(norm):
            subprocess.Popen(["explorer", f"/select,{norm}"])
            return
        if os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def bind(self, clips: Sequence[Clip], preview: PreviewEntry | None = None) -> None:
        self._bound_clips = list(clips)
        if not self._bound_clips:
            self.header_label.setText("No clip selected")
            self.header_label.setToolTip("")
            self.clip_id_label.setVisible(False)
            self.bulk_hint_label.setText("Select a clip to inspect or edit its details.")
            self.bulk_hint_label.setVisible(True)
            for edit in (
                self.movie_edit,
                self.year_edit,
                self.platform_edit,
                self.standard_edit,
                self.cast_edit,
                self.scene_edit,
            ):
                edit.clear()
                edit.setPlaceholderText("")
                edit.setEnabled(False)
            self.platform_menu_btn.setEnabled(False)
            self.standard_menu_btn.setEnabled(False)
            self.preview_label.setText("—")
            self.copy_preview_btn.setEnabled(False)
            self.apply_btn.setEnabled(False)
            self.tmdb_btn.setEnabled(False)
            self.tmdb_btn.setToolTip("Select a clip to search TMDB")

            self.media_card_title.setText("QUICK SHORTCUTS")
            self._set_status_pill("")
            self._set_spec_labels(
                ("Add", "Filter", "Edit", "History"),
                (
                    "Ctrl+O · Drop files/folders",
                    "Ctrl+F · Search any field",
                    "Double-click any table cell",
                    "Tools → History",
                ),
            )
            self.folder_val.setToolTip("")
            self.play_btn.setEnabled(False)
            self.open_folder_btn.setEnabled(False)
            self._initial_field_snapshot = self._current_field_values()
            return

        for edit in (
            self.movie_edit,
            self.year_edit,
            self.platform_edit,
            self.standard_edit,
            self.cast_edit,
            self.scene_edit,
        ):
            edit.setEnabled(True)
        self.platform_menu_btn.setEnabled(True)
        self.standard_menu_btn.setEnabled(True)
        self.apply_btn.setEnabled(True)
        self.tmdb_btn.setEnabled(True)
        self.tmdb_btn.setToolTip("Search TMDB for title, year, and cast")

        if len(self._bound_clips) == 1:
            c = self._bound_clips[0]
            self.header_label.setText(c.filename)
            self.header_label.setToolTip(c.current_path or c.filename)
            self.clip_id_label.setText(c.clip_id)
            self.clip_id_label.setVisible(True)
            self.bulk_hint_label.setVisible(False)
            self.movie_edit.setPlaceholderText("Movie / Series title")
            self.year_edit.setPlaceholderText("Year")
            self.platform_edit.setPlaceholderText("YT, JHS, NF...")
            self.standard_edit.setPlaceholderText("WEB-DL, BluRay...")
            self.cast_edit.setPlaceholderText("Type a name or code (e.g. Alia Bhatt, HN7)")
            self.scene_edit.setPlaceholderText("Song / Scene label")
            self.movie_edit.setText(c.movie_title)
            self.year_edit.setText(str(c.year) if c.year is not None else "")
            self.platform_edit.setText(c.platform)
            self.standard_edit.setText(c.standard)
            self.cast_edit.setText(", ".join(c.cast))
            self.scene_edit.setText(c.scene_tag)
            proposed = preview.proposed_name if preview else "—"
            self.preview_label.setText(proposed)
            self.copy_preview_btn.setEnabled(bool(preview and preview.proposed_name))

            self.media_card_title.setText("FILE & MEDIA")
            if c.missing:
                self._set_status_pill("Missing", "danger")
            elif preview is not None:
                st = preview.status
                pill_var = (
                    "ready"
                    if st == "will-rename"
                    else ("danger" if st in ("exists", "duplicate-name", "path-too-long") else "muted")
                )
                self._set_status_pill(format_plan_status(st), pill_var)
            else:
                self._set_status_pill("")

            spec_parts = [p for p in (c.resolution, c.media_format) if p]
            spec_txt = " · ".join(spec_parts) if spec_parts else "Pending media scan"
            dur_txt = format_duration(c.duration_sec)
            size_txt = "Missing on disk" if c.missing else format_file_size(c.size_bytes)
            folder = os.path.dirname(os.path.normpath(c.current_path)) if c.current_path else "—"
            self._set_spec_labels(
                ("Format", "Duration", "Size", "Folder"),
                (spec_txt, dur_txt, size_txt, folder),
            )
            self.folder_val.setToolTip(c.current_path)
            has_file = os.path.isfile(c.current_path)
            self.play_btn.setEnabled(has_file and not c.missing)
            self.open_folder_btn.setEnabled(bool(folder and os.path.isdir(folder)))
            self._initial_field_snapshot = self._current_field_values()
            return

        self.header_label.setText(f"{len(self._bound_clips)} clips selected (Bulk Edit)")
        self.header_label.setToolTip("")
        self.clip_id_label.setVisible(False)
        self.bulk_hint_label.setText("Leave fields blank to keep each clip\u2019s current value.")
        self.bulk_hint_label.setVisible(True)

        def _shared(values: list[str]) -> tuple[str, str]:
            uniq = set(values)
            return (next(iter(uniq)), "") if len(uniq) == 1 else ("", "Mixed")

        for widget, vals in (
            (self.movie_edit, [c.movie_title for c in self._bound_clips]),
            (self.year_edit, [str(c.year or "") for c in self._bound_clips]),
            (self.platform_edit, [c.platform for c in self._bound_clips]),
            (self.standard_edit, [c.standard for c in self._bound_clips]),
            (self.cast_edit, [", ".join(c.cast) for c in self._bound_clips]),
            (self.scene_edit, [c.scene_tag for c in self._bound_clips]),
        ):
            val, ph = _shared(vals)
            widget.setText(val)
            widget.setPlaceholderText(ph)
        self.preview_label.setText(f"Preview unavailable while bulk-editing {len(self._bound_clips)} clips")
        self.copy_preview_btn.setEnabled(False)

        self.media_card_title.setText("SELECTION SUMMARY")
        self._set_status_pill(f"{len(self._bound_clips)} clips", "ready")
        res_set = sorted(
            {p for c in self._bound_clips if (p := " ".join(x for x in (c.resolution, c.media_format) if x))}
        )
        total_dur = sum(c.duration_sec for c in self._bound_clips if c.duration_sec is not None)
        has_dur = any(c.duration_sec is not None for c in self._bound_clips)
        total_bytes = sum(c.size_bytes for c in self._bound_clips if c.size_bytes is not None)
        has_bytes = any(c.size_bytes is not None for c in self._bound_clips)
        folders = {os.path.dirname(os.path.normpath(c.current_path)) for c in self._bound_clips if c.current_path}
        folder_summary = next(iter(folders)) if len(folders) == 1 else f"{len(folders)} folders"
        self._set_spec_labels(
            ("Formats", "Total Dur.", "Total Size", "Folders"),
            (
                ", ".join(res_set[:3]) + ("…" if len(res_set) > 3 else "") if res_set else "—",
                format_duration(total_dur) if has_dur else "—",
                format_file_size(total_bytes) if has_bytes else "—",
                folder_summary,
            ),
        )
        self.folder_val.setToolTip(next(iter(folders)) if len(folders) == 1 else "")
        self.play_btn.setEnabled(False)
        self.open_folder_btn.setEnabled(len(folders) == 1 and os.path.isdir(next(iter(folders))))
        self._initial_field_snapshot = self._current_field_values()

    def _current_field_values(self) -> tuple[str, str, str, str, str, str]:
        return (
            self.movie_edit.text().strip(),
            self.year_edit.text().strip(),
            self.platform_edit.text().strip(),
            self.standard_edit.text().strip(),
            self.cast_edit.text().strip(),
            self.scene_edit.text().strip(),
        )

    def has_unsaved_edits(self) -> bool:
        """Return True if bound clip fields differ from the snapshot loaded into the Inspector."""
        return bool(self._bound_clips) and self._current_field_values() != self._initial_field_snapshot

    def commit_edits(self) -> None:
        """Commit currently entered inspector edits."""
        self._on_apply()

    def set_cast_suggestions(self, female_cast: Sequence[dict[str, object]]) -> None:
        """Render Quick-Add Cast Chips for a TMDB-matched movie."""
        while self.cast_chips_row.count():
            item = self.cast_chips_row.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        for member in list(female_cast)[:6]:
            name = str(member.get("name") or "").strip()
            if not name:
                continue
            chip = DSButton(name, size="sm")
            chip.setObjectName("CastQuickChip")
            chip.setProperty("class", "cast-chip")
            chip.clicked.connect(lambda _c=False, n=name: self._toggle_cast_member(n))
            self.cast_chips_row.addWidget(chip)

    def _toggle_cast_member(self, name: str) -> None:
        current = [x.strip() for x in self.cast_edit.text().split(",") if x.strip()]
        if name in current:
            current.remove(name)
        else:
            current.append(name)
        self.cast_edit.setText(", ".join(current))

    def _on_tmdb_clicked(self) -> None:
        title = self.movie_edit.text().strip()
        year_txt = self.year_edit.text().strip()
        year = int(year_txt) if year_txt.isdigit() else None
        if title:
            self.tmdbEnrichRequested.emit(title, year)

    def _on_apply(self) -> None:
        if not self._bound_clips:
            return
        bulk = len(self._bound_clips) > 1
        movie = self.movie_edit.text().strip()
        year_txt = self.year_edit.text().strip()
        platform = self.platform_edit.text().strip()
        standard = self.standard_edit.text().strip()
        cast_txt = self.cast_edit.text().strip()
        scene = self.scene_edit.text().strip()

        year_val: object = UNSET
        if year_txt:
            year_val = int(year_txt) if year_txt.isdigit() else -1  # let Clip.__post_init__ raise structured error
        elif not bulk:
            year_val = None

        edit = ClipEdit(
            movie_title=UNSET if (bulk and not movie) else movie,
            year=year_val,  # type: ignore[arg-type]
            platform=UNSET if (bulk and not platform) else platform,
            standard=UNSET if (bulk and not standard) else standard,
            cast=UNSET if (bulk and not cast_txt) else tuple(c.strip() for c in cast_txt.split(",") if c.strip()),
            scene_tag=UNSET if (bulk and not scene) else scene,
        )
        self.editsApplied.emit([c.clip_id for c in self._bound_clips], edit)

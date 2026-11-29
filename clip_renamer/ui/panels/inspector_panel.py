"""Stateless ClipInspectorPanel bound to immutable Clip snapshots (zero state mirroring)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.design_system import DSButton, get_icon
from clip_renamer.domain.clip import UNSET, Clip, ClipEdit, PreviewEntry
from clip_renamer.domain.source_tags import menu_groups


def _field_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("InspectorFieldLabel")
    return lbl


class ClipInspectorPanel(QFrame):
    """Right-hand inspector panel supporting single and bulk editing with live preview."""

    editsApplied = Signal(object, object)  # (list[str] clip_ids, ClipEdit)
    tmdbEnrichRequested = Signal(str, object)  # (movie_title, year | None)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ClipInspectorPanel")
        self.setMinimumWidth(340)
        self.setMaximumWidth(420)
        self._bound_clips: list[Clip] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.header_label = QLabel("No clip selected")
        self.header_label.setObjectName("InspectorHeader")
        self.header_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.header_label.setWordWrap(True)
        root.addWidget(self.header_label)

        self.clip_id_label = QLabel("")
        self.clip_id_label.setObjectName("ClipIdBadge")
        self.clip_id_label.setVisible(False)
        root.addWidget(self.clip_id_label, 0, Qt.AlignmentFlag.AlignLeft)

        self.bulk_hint_label = QLabel("")
        self.bulk_hint_label.setObjectName("InspectorSubtle")
        self.bulk_hint_label.setVisible(False)
        root.addWidget(self.bulk_hint_label)

        # Movie + TMDB enrich button
        root.addWidget(_field_label("MOVIE / SERIES"))
        movie_row = QHBoxLayout()
        movie_row.setSpacing(6)
        self.movie_edit = QLineEdit()
        self.movie_edit.setPlaceholderText("Movie / Series title")
        self.tmdb_btn = DSButton("TMDB", variant="default", icon_name="search", callback=self._on_tmdb_clicked)
        self.tmdb_btn.setToolTip("Look up movie & cast on TMDB")
        movie_row.addWidget(self.movie_edit, 1)
        movie_row.addWidget(self.tmdb_btn)
        root.addLayout(movie_row)

        # Split Year & Source columns with aligned uppercase labels
        ys_cols = QHBoxLayout()
        ys_cols.setSpacing(8)

        year_col = QVBoxLayout()
        year_col.setSpacing(4)
        year_col.addWidget(_field_label("YEAR"))
        self.year_edit = QLineEdit()
        self.year_edit.setPlaceholderText("Year")
        year_col.addWidget(self.year_edit)

        source_col = QVBoxLayout()
        source_col.setSpacing(4)
        source_col.addWidget(_field_label("SOURCE"))
        source_row = QHBoxLayout()
        source_row.setSpacing(4)
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("WEB-DL, JHS, BluRay...")
        self.source_menu_btn = QToolButton()
        self.source_menu_btn.setObjectName("InspectorMenuBtn")
        self.source_menu_btn.setFixedSize(32, 32)
        self.source_menu_btn.setIcon(get_icon("chevron_down", size=14))
        self.source_menu_btn.setToolTip("Choose canonical source tag")
        self.source_menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.source_menu_btn.setMenu(self._build_source_menu())
        source_row.addWidget(self.source_edit, 1)
        source_row.addWidget(self.source_menu_btn)
        source_col.addLayout(source_row)

        ys_cols.addLayout(year_col, 1)
        ys_cols.addLayout(source_col, 2)
        root.addLayout(ys_cols)

        # Cast & Quick-Add Chips container
        root.addWidget(_field_label("CAST"))
        self.cast_edit = QLineEdit()
        self.cast_edit.setPlaceholderText("HN7, TMDB53975...")
        root.addWidget(self.cast_edit)

        self.cast_chips_row = QHBoxLayout()
        self.cast_chips_row.setSpacing(6)
        root.addLayout(self.cast_chips_row)

        # Scene tag
        root.addWidget(_field_label("SCENE TAG"))
        self.scene_edit = QLineEdit()
        self.scene_edit.setPlaceholderText("Song / Scene label")
        root.addWidget(self.scene_edit)

        # Live Preview Card with inline Copy button
        root.addWidget(_field_label("OUTPUT PREVIEW"))
        preview_card = QFrame()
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
        self.copy_preview_btn.setToolTip("Copy proposed filename")
        self.copy_preview_btn.setEnabled(False)

        preview_lay.addWidget(self.preview_label, 1)
        preview_lay.addWidget(self.copy_preview_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addWidget(preview_card)

        self.apply_btn = DSButton("Apply Changes", variant="primary", icon_name="check", callback=self._on_apply)
        self.apply_btn.setEnabled(False)
        root.addWidget(self.apply_btn)
        root.addStretch(1)

    def _build_source_menu(self) -> QMenu:
        menu = QMenu(self)
        for group_name, tags in menu_groups():
            sub = menu.addMenu(group_name)
            for tag in tags:
                act = sub.addAction(tag)
                act.triggered.connect(lambda _checked=False, t=tag: self.source_edit.setText(t))
        return menu

    def _copy_preview(self) -> None:
        txt = self.preview_label.text().strip()
        if txt and txt != "—":
            QApplication.clipboard().setText(txt)

    def bind(self, clips: Sequence[Clip], preview: PreviewEntry | None = None) -> None:
        """Bind 0, 1, or N immutable Clips to the form (shows shared values, flags mixed ones)."""
        self._bound_clips = list(clips)
        if not self._bound_clips:
            self.header_label.setText("No clip selected")
            self.clip_id_label.setVisible(False)
            self.bulk_hint_label.setVisible(False)
            for edit in (self.movie_edit, self.year_edit, self.source_edit, self.cast_edit, self.scene_edit):
                edit.clear()
                edit.setPlaceholderText("")
            self.preview_label.setText("—")
            self.copy_preview_btn.setEnabled(False)
            self.apply_btn.setEnabled(False)
            return

        self.apply_btn.setEnabled(True)
        if len(self._bound_clips) == 1:
            c = self._bound_clips[0]
            self.header_label.setText(c.filename)
            parts = [c.clip_id]
            if c.resolution:
                parts.append(c.resolution)
            if c.media_format:
                parts.append(c.media_format)
            self.clip_id_label.setText(" · ".join(parts))
            self.clip_id_label.setVisible(True)
            self.bulk_hint_label.setVisible(False)
            self.movie_edit.setText(c.movie_title)
            self.year_edit.setText(str(c.year) if c.year is not None else "")
            self.source_edit.setText(c.source)
            self.cast_edit.setText(", ".join(c.cast))
            self.scene_edit.setText(c.scene_tag)
            proposed = preview.proposed_name if preview else "—"
            self.preview_label.setText(proposed)
            self.copy_preview_btn.setEnabled(bool(preview and preview.proposed_name))
            return

        self.header_label.setText(f"{len(self._bound_clips)} clips selected (Bulk Edit)")
        self.clip_id_label.setVisible(False)
        self.bulk_hint_label.setText("Blank fields keep each clip's existing value")
        self.bulk_hint_label.setVisible(True)

        def _shared(values: list[str]) -> tuple[str, str]:
            uniq = set(values)
            return (next(iter(uniq)), "") if len(uniq) == 1 else ("", "Mixed")

        for widget, vals in (
            (self.movie_edit, [c.movie_title for c in self._bound_clips]),
            (self.year_edit, [str(c.year or "") for c in self._bound_clips]),
            (self.source_edit, [c.source for c in self._bound_clips]),
            (self.cast_edit, [", ".join(c.cast) for c in self._bound_clips]),
            (self.scene_edit, [c.scene_tag for c in self._bound_clips]),
        ):
            val, ph = _shared(vals)
            widget.setText(val)
            widget.setPlaceholderText(ph)
        self.preview_label.setText(f"{len(self._bound_clips)} clips staged")
        self.copy_preview_btn.setEnabled(False)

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
            chip = QPushButton(name)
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
        source = self.source_edit.text().strip()
        cast_txt = self.cast_edit.text().strip()
        scene = self.scene_edit.text().strip()

        edit = ClipEdit(
            movie_title=UNSET if (bulk and not movie) else movie,
            year=UNSET if (bulk and not year_txt) else (int(year_txt) if year_txt.isdigit() else None),
            source=UNSET if (bulk and not source) else source,
            cast=UNSET if (bulk and not cast_txt) else tuple(x.strip() for x in cast_txt.split(",") if x.strip()),
            scene_tag=UNSET if (bulk and not scene) else scene,
        )
        if not edit.is_empty():
            self.editsApplied.emit([c.clip_id for c in self._bound_clips], edit)

"""ui.inspector_panel — Right sidebar inspector panel for single and bulk video clip editing.

Encapsulates:
- Video thumbnail preview & click-to-play trigger
- Technical metadata pills (Resolution, Format/HDR, Duration)
- Form inputs (Movie, Year, Source, Heroines autocomplete, Scene Tag)
- Syntax-highlighted live filename preview card
- Fast clipboard copy with micro-animation
- Single vs. Bulk editing mode state management
"""

from __future__ import annotations

import html
import re
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QSize, Signal, Slot, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from design_system import DSButton, DSLineEdit
from ui.widgets.modern_widgets import ResponsiveThumbnailLabel
from ui.widgets.tmdb_widgets import CastChipsBar, TmdbHeroineEdit, TmdbMoviePopup


def highlight_filename_syntax(filename: str, is_dark: bool = False) -> str:
    """Format a proposed filename into color-coded, word-wrapping HTML markup."""
    if not filename:
        return '<span style="color: palette(mid); font-style: italic;">No preview available</span>'

    c_year = "#94a3b8" if is_dark else "#475569"
    c_spec = "#f59e0b" if is_dark else "#b45309"
    c_heroine = "#c084fc" if is_dark else "#7c3aed"
    c_ext = "#64748b" if is_dark else "#94a3b8"
    c_badge_bg = "rgba(245, 158, 11, 0.14)" if is_dark else "rgba(180, 83, 9, 0.10)"

    escaped = html.escape(filename)

    # 1. Bracketed technical specs: [2160p HDR WEB-DL]
    escaped = re.sub(
        r'\[(.*?)\]',
        rf'<span style="background-color: {c_badge_bg}; color: {c_spec}; font-weight: 600; padding: 1px 5px; border-radius: 4px;">[\1]</span>',
        escaped,
    )

    # 2. Year tags: (2024) or .2024.
    escaped = re.sub(r'\((\d{4})\)', rf'(<span style="color: {c_year}; font-weight: 600;">\1</span>)', escaped)
    escaped = re.sub(r'\.(\d{4})\.', rf'.<span style="color: {c_year}; font-weight: 600;">\1</span>.', escaped)

    # 3. TMDB and heroine tags: TMDB12345 or code identifiers
    escaped = re.sub(
        r'(TMDB\d+)', rf'<span style="color: {c_heroine}; font-weight: 600;">\1</span>', escaped, flags=re.IGNORECASE
    )

    # 4. Extension: .mp4, .mkv
    escaped = re.sub(r'(\.[a-zA-Z0-9]{3,4})$', rf'<span style="color: {c_ext};">\1</span>', escaped)

    # 5. Insert zero-width break opportunities (&#8203;) after delimiters outside HTML tags
    parts = re.split(r'(<[^>]+>)', escaped)
    for i in range(len(parts)):
        if not parts[i].startswith('<'):
            parts[i] = re.sub(r'([.\-_\]\)])', r'\1&#8203;', parts[i])

            def break_long(m):
                chk = m.group(0)
                return '&#8203;'.join(chk[j : j + 12] for j in range(0, len(chk), 12))

            parts[i] = re.sub(r'[a-zA-Z0-9]{14,}', break_long, parts[i])
    escaped = ''.join(parts)

    return (
        f'<div style="font-family: Consolas, monospace; font-size: 8.5pt; '
        f'line-height: 1.45; word-break: break-all; overflow-wrap: anywhere; '
        f'word-wrap: break-word;">{escaped}</div>'
    )


class ClipInspectorPanel(QWidget):
    """Deep presenter widget for the right sidebar clip metadata inspector and live preview."""

    closeRequested = Signal()
    applyRequested = Signal()
    copyPreviewRequested = Signal(str)
    sceneFromOriginalRequested = Signal()
    playThumbnailRequested = Signal()
    personChosen = Signal(dict)
    movieSearchRequested = Signal(str)
    movieTmdbLinkRequested = Signal(str)
    castChipClicked = Signal(str)

    def __init__(
        self,
        icon_manager,
        heroine_names: Optional[List[str]] = None,
        heroine_data: Optional[Dict[str, Any]] = None,
        tmdb_cache=None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarWidget")
        self.setMinimumWidth(320)
        self.icon_manager = icon_manager
        self.current_theme = "light"
        self._raw_preview_text = ""
        self._movie_tmdb_url = ""

        self._build_ui(heroine_names or [], heroine_data or {}, tmdb_cache)

        self.movie_popup = TmdbMoviePopup(self)
        self.movie_popup.movie_chosen.connect(self._on_movie_chosen)

    def _build_ui(
        self,
        heroine_names: List[str],
        heroine_data: Dict[str, Any],
        tmdb_cache,
    ) -> None:
        sidebar_layout = QVBoxLayout(self)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(6)

        # 1. Inspector Header bar with title and close button
        inspector_header = QFrame()
        inspector_header.setObjectName("InspectorHeader")
        header_hlayout = QHBoxLayout(inspector_header)
        header_hlayout.setContentsMargins(8, 4, 8, 4)
        header_hlayout.setSpacing(6)

        inspector_title = QLabel("CLIP INSPECTOR")
        inspector_title.setObjectName("InspectorTitle")
        header_hlayout.addWidget(inspector_title)
        header_hlayout.addStretch(1)

        self.sidebar_close_btn = QPushButton()
        self.sidebar_close_btn.setObjectName("InspectorCloseBtn")
        self.sidebar_close_btn.setToolTip("Close Inspector (Ctrl+B)")
        self.sidebar_close_btn.setFixedSize(22, 22)
        if self.icon_manager:
            self.sidebar_close_btn.setIcon(self.icon_manager.get_icon("close"))
        self.sidebar_close_btn.setIconSize(QSize(13, 13))
        self.sidebar_close_btn.clicked.connect(self.closeRequested.emit)
        header_hlayout.addWidget(self.sidebar_close_btn)

        sidebar_layout.addWidget(inspector_header)

        # 2. Pinned Thumbnail Preview & Media Info at top of sidebar
        preview_box = QFrame()
        preview_box.setObjectName("ThumbnailBox")
        preview_box_layout = QVBoxLayout(preview_box)
        preview_box_layout.setContentsMargins(8, 8, 8, 8)
        preview_box_layout.setSpacing(6)

        self.thumbnail_label = ResponsiveThumbnailLabel()
        self.thumbnail_label.clicked.connect(self.playThumbnailRequested.emit)
        preview_box_layout.addWidget(self.thumbnail_label, 0)

        def make_pill(tag_text: str, val_label: QLabel) -> QFrame:
            pill = QFrame()
            pill.setProperty("class", "meta-pill")
            p_layout = QHBoxLayout(pill)
            p_layout.setContentsMargins(6, 2, 6, 2)
            p_layout.setSpacing(4)
            tag = QLabel(tag_text)
            tag.setStyleSheet("color: palette(mid); font-weight: bold; font-size: 8pt;")
            val_label.setStyleSheet("font-weight: bold; font-size: 8.5pt;")
            p_layout.addWidget(tag)
            p_layout.addWidget(val_label)
            return pill

        self.resolution_label = QLabel("N/A")
        self.media_format_label = QLabel("N/A")
        self.duration_label = QLabel("N/A")

        meta_info_layout = QHBoxLayout()
        meta_info_layout.setSpacing(6)
        meta_info_layout.addStretch(1)
        meta_info_layout.addWidget(make_pill("RES", self.resolution_label))
        meta_info_layout.addWidget(make_pill("FMT", self.media_format_label))
        meta_info_layout.addWidget(make_pill("DUR", self.duration_label))
        meta_info_layout.addStretch(1)

        preview_box_layout.addLayout(meta_info_layout)
        sidebar_layout.addWidget(preview_box)

        # 3. Form Scroll Area (Zero horizontal scrollbars)
        self.inspector_scroll = QScrollArea()
        self.inspector_scroll.setWidgetResizable(True)
        self.inspector_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.inspector_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inspector_scroll.setObjectName("InspectorScrollArea")

        unified_form_widget = QWidget()
        unified_form_layout = QFormLayout(unified_form_widget)
        unified_form_layout.setContentsMargins(6, 8, 6, 8)
        unified_form_layout.setSpacing(8)

        movie_layout = QHBoxLayout()
        movie_layout.setSpacing(4)
        self.movie_edit = DSLineEdit(placeholder="Movie or series title…", clearable=True)
        self.movie_edit.returnPressed.connect(self._on_movie_search_clicked)
        movie_layout.addWidget(self.movie_edit, 1)

        self.tmdb_movie_search_btn = QPushButton()
        self.tmdb_movie_search_btn.setObjectName("TmdbMovieSearchBtn")
        self.tmdb_movie_search_btn.setToolTip("Search TMDB for canonical title, year & cast (Enter)")
        self.tmdb_movie_search_btn.setFixedSize(26, 26)
        if self.icon_manager:
            self.tmdb_movie_search_btn.setIcon(self.icon_manager.get_icon("search"))
        self.tmdb_movie_search_btn.clicked.connect(self._on_movie_search_clicked)
        movie_layout.addWidget(self.tmdb_movie_search_btn)

        self.tmdb_movie_link_btn = QPushButton()
        self.tmdb_movie_link_btn.setObjectName("TmdbMovieLinkBtn")
        self.tmdb_movie_link_btn.setToolTip("Open official movie page on TMDB")
        self.tmdb_movie_link_btn.setFixedSize(26, 26)
        if self.icon_manager:
            self.tmdb_movie_link_btn.setIcon(self.icon_manager.get_icon("external_link"))
        self.tmdb_movie_link_btn.setVisible(False)
        self.tmdb_movie_link_btn.clicked.connect(self._on_movie_link_clicked)
        movie_layout.addWidget(self.tmdb_movie_link_btn)

        unified_form_layout.addRow("Movie/Series:", movie_layout)

        yr_src_layout = QHBoxLayout()
        yr_src_layout.setSpacing(6)
        self.year_edit = DSLineEdit(placeholder="YYYY")
        self.year_edit.setFixedWidth(64)
        yr_src_layout.addWidget(self.year_edit)
        src_lbl = QLabel("Source:")
        src_lbl.setStyleSheet("color: palette(mid); font-weight: bold;")
        yr_src_layout.addSpacing(4)
        yr_src_layout.addWidget(src_lbl)
        self.source_edit = DSLineEdit(placeholder="e.g. WEB-DL")
        yr_src_layout.addWidget(self.source_edit, 1)
        unified_form_layout.addRow("Year:", yr_src_layout)

        self.heroines_edit = TmdbHeroineEdit(heroine_names, heroine_data, tmdb_cache, self)
        self.heroines_edit.person_chosen.connect(self.personChosen.emit)
        self.heroines_edit.textChanged.connect(self._on_heroines_text_changed)
        unified_form_layout.addRow("Heroines:", self.heroines_edit)

        self.cast_chips_bar = CastChipsBar(self)
        self.cast_chips_bar.actress_toggled.connect(self.toggle_heroine)
        unified_form_layout.addRow("", self.cast_chips_bar)

        scene_tag_layout = QHBoxLayout()
        scene_tag_layout.setSpacing(6)
        self.scene_tag_edit = DSLineEdit(placeholder="e.g. Song, Climax…", clearable=True)
        scene_tag_layout.addWidget(self.scene_tag_edit, 1)

        self.use_original_filename_as_scene_btn = DSButton("From Filename", variant="default", size="sm")
        self.use_original_filename_as_scene_btn.setToolTip("Set scene tag from original video filename")
        self.use_original_filename_as_scene_btn.clicked.connect(self.sceneFromOriginalRequested.emit)
        scene_tag_layout.addWidget(self.use_original_filename_as_scene_btn)

        self.bulk_use_original_for_scene_checkbox = QCheckBox("From Filename for all")
        self.bulk_use_original_for_scene_checkbox.setVisible(False)
        scene_tag_layout.addWidget(self.bulk_use_original_for_scene_checkbox)

        unified_form_layout.addRow("Scene Tag:", scene_tag_layout)

        # 4. Styled Preview Card with Quick Copy & Word-Wrap
        preview_card = QFrame()
        preview_card.setObjectName("PreviewCard")
        preview_card_layout = QVBoxLayout(preview_card)
        preview_card_layout.setContentsMargins(10, 8, 10, 8)
        preview_card_layout.setSpacing(6)

        preview_header = QHBoxLayout()
        preview_title = QLabel("NEW FILENAME PREVIEW")
        preview_title.setStyleSheet("font-weight: 700; font-size: 7.5pt; letter-spacing: 0.5px; color: palette(mid);")
        preview_header.addWidget(preview_title)
        preview_header.addStretch(1)

        self.copy_preview_btn = DSButton("Copy", variant="ghost", size="sm", icon_name="copy")
        self.copy_preview_btn.setObjectName("CopyPreviewBtn")
        self.copy_preview_btn.setToolTip("Copy new filename to clipboard")
        self.copy_preview_btn.clicked.connect(self.copy_preview_to_clipboard)
        preview_header.addWidget(self.copy_preview_btn)

        preview_card_layout.addLayout(preview_header)

        self.preview_label = QLabel()
        self.preview_label.setObjectName("PreviewText")
        self.preview_label.setWordWrap(True)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.MinimumExpanding)
        self.preview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        preview_card_layout.addWidget(self.preview_label)

        unified_form_layout.addRow(preview_card)

        # 5. Action Commit Button
        self.action_btn = DSButton("Update Selected Clip", variant="commit", size="md", icon_name="check")
        self.action_btn.clicked.connect(self.applyRequested.emit)
        unified_form_layout.addRow(self.action_btn)

        self.inspector_scroll.setWidget(unified_form_widget)
        sidebar_layout.addWidget(self.inspector_scroll, 1)

        # Compatibility container for tests expecting sidebar_tabs
        self.sidebar_tabs = QTabWidget()
        self.sidebar_tabs.setObjectName("SidebarTabs")
        self.sidebar_tabs.addTab(QWidget(), "Single Edit")
        self.sidebar_tabs.addTab(QWidget(), "Bulk Edit")
        self.sidebar_tabs.hide()

        # Backward compatibility aliases
        self.update_btn = self.action_btn
        self.bulk_apply_btn = self.action_btn
        self.bulk_movie_edit = self.movie_edit
        self.bulk_year_edit = self.year_edit
        self.bulk_source_edit = self.source_edit
        self.bulk_heroines_edit = self.heroines_edit
        self.bulk_scene_edit = self.scene_tag_edit

    # ------------------------------------------------------------- Preview ---
    def set_raw_preview(self, filename: str) -> None:
        """Set preview text and format with syntax highlighting."""
        self._raw_preview_text = filename
        is_dark = self.current_theme == "dark"
        self.preview_label.setText(highlight_filename_syntax(filename, is_dark))

    def clear_preview(self) -> None:
        self._raw_preview_text = ""
        self.preview_label.clear()

    @Slot()
    def copy_preview_to_clipboard(self) -> None:
        """Copy formatted filename to clipboard, stripping zero-width breaks."""
        text = self._raw_preview_text
        if not text:
            text = self.preview_label.text().strip()
            text = re.sub(r'<[^>]+>', '', text).strip()
        if text and text != "N/A" and "No preview" not in text:
            text = text.replace('\u200b', '').replace('&#8203;', '')
            QApplication.clipboard().setText(text)
            self.copy_preview_btn.setText("Copied!")
            if self.icon_manager:
                self.copy_preview_btn.setIcon(self.icon_manager.get_icon("check"))
            QTimer.singleShot(1500, self._reset_copy_btn)
            self.copyPreviewRequested.emit(text)

    def _reset_copy_btn(self) -> None:
        self.copy_preview_btn.setText("Copy")
        if self.icon_manager:
            self.copy_preview_btn.setIcon(self.icon_manager.get_icon("copy"))

    # -------------------------------------------------------- Mode Control ---
    def set_single_edit_mode(self) -> None:
        """Configure inspector for single-item editing."""
        self.action_btn.setText("Update Selected Clip")
        self.action_btn.setProperty("variant", "commit")
        self.action_btn.style().unpolish(self.action_btn)
        self.action_btn.style().polish(self.action_btn)
        self.use_original_filename_as_scene_btn.show()
        self.bulk_use_original_for_scene_checkbox.hide()
        self.sidebar_tabs.setCurrentIndex(0)

    def set_bulk_edit_mode(self, count: int) -> None:
        """Configure inspector for multi-item bulk editing."""
        self.action_btn.setText(f" Apply to All {count} Selected Clips")
        self.action_btn.setProperty("variant", "primary")
        self.action_btn.style().unpolish(self.action_btn)
        self.action_btn.style().polish(self.action_btn)
        self.use_original_filename_as_scene_btn.hide()
        self.bulk_use_original_for_scene_checkbox.show()
        self.sidebar_tabs.setCurrentIndex(1)

    # ------------------------------------------------ TMDB Movie & Cast Bridge ---
    @Slot()
    def _on_movie_search_clicked(self) -> None:
        query = self.movie_edit.text().strip()
        if query:
            self.movieSearchRequested.emit(query)

    @Slot()
    def _on_movie_link_clicked(self) -> None:
        if self._movie_tmdb_url:
            self.movieTmdbLinkRequested.emit(self._movie_tmdb_url)

    @Slot(str)
    def _on_heroines_text_changed(self, text: str) -> None:
        if hasattr(self, "cast_chips_bar"):
            self.cast_chips_bar.update_active_heroines(text)

    @Slot(str)
    def toggle_heroine(self, actress_name: str) -> None:
        current = [h.strip() for h in self.heroines_edit.text().split(",") if h.strip()]
        match_idx = -1
        for idx, h in enumerate(current):
            if h.lower() == actress_name.lower():
                match_idx = idx
                break
        if match_idx >= 0:
            current.pop(match_idx)
        else:
            current.append(actress_name)
        self.heroines_edit.setText(", ".join(current))
        self.applyRequested.emit()
        self.castChipClicked.emit(actress_name)

    def set_movie_link(self, url: Optional[str]) -> None:
        self._movie_tmdb_url = url or ""
        self.tmdb_movie_link_btn.setVisible(bool(self._movie_tmdb_url))

    def set_movie_cast(self, cast: List[Dict[str, Any]]) -> None:
        self.cast_chips_bar.set_cast(cast, active_text=self.heroines_edit.text())

    def clear_movie_cast(self) -> None:
        self.cast_chips_bar.clear_cast()
        self.set_movie_link(None)

    def show_movie_candidates(self, candidates: List[Dict[str, Any]]) -> None:
        self.movie_popup.show_candidates(candidates, self.movie_edit)

    @Slot(dict)
    def _on_movie_chosen(self, movie_data: Dict[str, Any]) -> None:
        title = movie_data.get("title", "")
        year = movie_data.get("year", "")
        url = movie_data.get("url", "")
        if title:
            self.movie_edit.setText(title)
        if year:
            self.year_edit.setText(year)
        self.set_movie_link(url)
        self.applyRequested.emit()

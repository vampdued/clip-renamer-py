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
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set

from PySide6.QtCore import Qt, QSize, Signal, Slot, QTimer
from PySide6.QtGui import QCursor, QPixmap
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
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from design_system import DSButton, DSLineEdit, DSMenu, active_tokens
from design_system.icons import get_icon, register_icon_target
from source_tags import menu_groups, normalize_source
from ui.widgets.modern_widgets import ResponsiveThumbnailLabel
from ui.widgets.tmdb_widgets import CastChipsBar
from ui.widgets.cast_chips_input import CastChipsInput
from ui.dialogs.spotlight_palette import SpotlightSearchPalette


def highlight_filename_syntax(filename: str) -> str:
    """Format a proposed filename into color-coded, word-wrapping HTML markup (AGENTS-DESIGN.md Section 8)."""
    if not filename:
        return '<span style="color: palette(mid); font-style: italic;">No preview available</span>'

    tokens = active_tokens()
    c_text = tokens.TEXT_PRIMARY
    c_text2 = tokens.TEXT_SECONDARY
    c_text3 = tokens.TEXT_MUTED
    c_clip_id = tokens.ACCENT_TEXT

    escaped = html.escape(filename)

    # 1. Clip ID (cr_xxxxxxxxxx) in accent_text (only element in blue per AGENTS-DESIGN.md Section 5 & 8)
    escaped = re.sub(
        r'(cr_[a-km-z0-9]{10})',
        rf'<span style="color: {c_clip_id}; font-weight: 600;">\1</span>',
        escaped,
        flags=re.IGNORECASE,
    )

    # 2. Year tags: (2024) or .2024. in text2
    escaped = re.sub(r'\((\d{4})\)', rf'(<span style="color: {c_text2}; font-weight: 500;">\1</span>)', escaped)
    escaped = re.sub(r'\.(\d{4})\.', rf'.<span style="color: {c_text2}; font-weight: 500;">\1</span>.', escaped)

    # 3. Bracketed technical specs: [2160p HDR WEB-DL] in text2
    escaped = re.sub(
        r'\[(.*?)\]',
        rf'[<span style="color: {c_text2}; font-weight: 500;">\1</span>]',
        escaped,
    )

    # 4. Extension: .mp4, .mkv in text3
    escaped = re.sub(r'(\.[a-zA-Z0-9]{3,4})$', rf'<span style="color: {c_text3};">\1</span>', escaped)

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
        f'<div style="font-family: \'JetBrains Mono\', Consolas, monospace; font-size: 13px; '
        f'color: {c_text}; line-height: 1.45; word-break: break-all; overflow-wrap: anywhere; '
        f'word-wrap: break-word;">{escaped}</div>'
    )


# A menu-bearing QToolButton paints a native indicator box (light, unthemed, and
# doubled against any arrow we ask for), so the Source picker supplies its own
# chevron and hides the indicator.
class _SourceMenuButton(QToolButton):
    """Chevron-only menu button that re-tints itself on theme switches."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("SourceMenuBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)
        self.setArrowType(Qt.ArrowType.NoArrow)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.setIconSize(QSize(14, 14))
        self.setFixedSize(24, 24)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setObjectName("InspectorMenuBtn")
        register_icon_target(self)
        self.refresh_vector_icon()

    def refresh_vector_icon(self) -> None:
        self.setIcon(get_icon("chevron_down", size=14))


# The single source of truth for the form <-> clip mapping. Both directions
# (bind reads a clip, apply writes one) walk this table, so adding a field means
# touching exactly one place instead of the three that used to drift apart.
FIELD_ATTRS: Dict[str, str] = {
    "movie": "movie_name",
    "year": "year",
    "source": "source",
    "cast": "cast",
    "scene_tag": "scene_tag",
}


@dataclass
class ClipEdit:
    """A set of clip field values, detached from both the form and the clip."""

    movie: str = ""
    year: str = ""
    source: str = ""
    scene_tag: str = ""
    cast: List[str] = field(default_factory=list)

    @classmethod
    def from_clip(cls, clip: Any) -> "ClipEdit":
        """Read a clip's own values into an edit."""
        return cls(
            movie=str(getattr(clip, "movie_name", "") or ""),
            year=str(getattr(clip, "year", "") or ""),
            source=str(getattr(clip, "source", "") or ""),
            scene_tag=str(getattr(clip, "scene_tag", "") or ""),
            cast=list(getattr(clip, "cast", []) or []),
        )

    def has_values(self) -> bool:
        return bool(self.movie or self.year or self.source or self.scene_tag or self.cast)

    def apply_to(
        self,
        clip: Any,
        *,
        only_non_empty: bool = False,
        use_original_scene: bool = False,
    ) -> Set[str]:
        """Write this edit onto a clip and return the set of fields that changed.

        ``only_non_empty`` is the bulk rule: blank fields keep each clip's own
        value. ``use_original_scene`` overrides ``scene_tag`` with the clip's own
        original basename, mirroring the bulk "From Filename for all" toggle.
        """
        changed: Set[str] = set()
        for name, attr in FIELD_ATTRS.items():
            if name == "scene_tag" and use_original_scene:
                new_value: Any = str(getattr(clip, "original_basename_no_ext", "") or "")
            else:
                new_value = getattr(self, name)
                if only_non_empty and not new_value:
                    continue
            if getattr(clip, attr, None) != new_value:
                setattr(clip, attr, new_value)
                changed.add(name)
        return changed


def display_value(name: str, clip: Any) -> str:
    """The value of one mapped field as it appears in a table cell."""
    value = getattr(clip, FIELD_ATTRS[name], "")
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return "" if value is None else str(value)


class ClipInspectorPanel(QWidget):
    """Deep presenter widget for the right sidebar clip metadata inspector and live preview."""

    closeRequested = Signal()
    editsApplied = Signal()
    formChanged = Signal()
    copyPreviewRequested = Signal(str)
    playThumbnailRequested = Signal()
    personChosen = Signal(dict)
    movieSearchRequested = Signal(str)
    movieTmdbLinkRequested = Signal(str)
    movieChosen = Signal(dict)

    def __init__(
        self,
        heroine_names: Optional[List[str]] = None,
        heroine_data: Optional[Dict[str, Any]] = None,
        tmdb_cache=None,
        parent: Optional[QWidget] = None,
        tmdb_client=None,
        settings_store: Optional[Any] = None,
        show_header: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarWidget")
        self.setMinimumWidth(320)
        self.current_theme = "light"
        self._raw_preview_text = ""
        self._movie_tmdb_url = ""
        self._tmdb_cache = tmdb_cache
        self._tmdb_client = tmdb_client
        self._settings_store = settings_store
        self._heroine_names: List[str] = list(heroine_names or [])
        self._heroine_data: Dict[str, Any] = dict(heroine_data or {})
        self._clips: List[Any] = []
        self._focus_clip: Optional[Any] = None
        self.mode = "empty"
        self._movie_palette: Optional[SpotlightSearchPalette] = None

        self._build_ui(self._heroine_names, self._heroine_data, tmdb_cache, show_header=show_header)

    def _build_ui(
        self,
        heroine_names: List[str],
        heroine_data: Dict[str, Any],
        tmdb_cache,
        show_header: bool = False,
    ) -> None:
        sidebar_layout = QVBoxLayout(self)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(6)

        # 1. Inspector Header bar with title and close button (height matches table header)
        self.inspector_header = QFrame()
        self.inspector_header.setObjectName("InspectorHeader")
        self.inspector_header.setFixedHeight(32)
        header_hlayout = QHBoxLayout(self.inspector_header)
        header_hlayout.setContentsMargins(10, 0, 8, 0)
        header_hlayout.setSpacing(6)
        header_hlayout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        inspector_title = QLabel("Clip inspector")
        inspector_title.setObjectName("InspectorTitle")
        header_hlayout.addWidget(inspector_title)
        header_hlayout.addStretch(1)

        self.sidebar_close_btn = QPushButton(self.inspector_header)
        self.sidebar_close_btn.setAccessibleName("Close clip inspector")
        self.sidebar_close_btn.setObjectName("InspectorCloseBtn")
        self.sidebar_close_btn.setToolTip("Collapse Inspector (Ctrl+B)")
        self.sidebar_close_btn.clicked.connect(self.closeRequested.emit)
        self.sidebar_close_btn.setVisible(False)

        self.inspector_header.setVisible(show_header)
        sidebar_layout.addWidget(self.inspector_header)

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
            # Tight inner margins: the three pills' sizeHints totalled
            # ~290px against a ~288px row at a 320px panel, so any wider
            # font (or narrower drawer) squeezed the last pill and clipped
            # its value ("DUR 1:05:5:"). 2px here buys 12px across the row.
            p_layout.setContentsMargins(2, 1, 2, 1)
            p_layout.setSpacing(4)
            tag = QLabel(tag_text)
            tag.setProperty("class", "meta-pill-tag")
            val_label.setProperty("class", "meta-pill-value")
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

        preview_container = QWidget()
        preview_container_layout = QVBoxLayout(preview_container)
        preview_container_layout.setContentsMargins(8, 8, 8, 0)
        preview_container_layout.setSpacing(0)
        preview_container_layout.addWidget(preview_box)
        sidebar_layout.addWidget(preview_container)

        # 3. Form Scroll Area (Zero horizontal scrollbars)
        self.inspector_scroll = QScrollArea()
        self.inspector_scroll.setWidgetResizable(True)
        self.inspector_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.inspector_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inspector_scroll.setObjectName("InspectorScrollArea")

        unified_form_widget = QWidget()
        unified_form_layout = QFormLayout(unified_form_widget)
        unified_form_layout.setContentsMargins(8, 8, 8, 8)
        unified_form_layout.setSpacing(8)

        movie_layout = QHBoxLayout()
        movie_layout.setSpacing(4)
        self.movie_edit = DSLineEdit(placeholder="Movie or series title…", clearable=True)
        self.movie_edit.setAccessibleName("Movie or series title")
        self.movie_edit.returnPressed.connect(self._on_movie_search_clicked)
        movie_layout.addWidget(self.movie_edit, 1)

        self.tmdb_movie_search_btn = DSButton(variant="ghost", size="sm", icon_name="search")
        self.tmdb_movie_search_btn.setObjectName("TmdbMovieSearchBtn")
        self.tmdb_movie_search_btn.setToolTip("Search TMDB for title, year, and cast (Enter)")
        self.tmdb_movie_search_btn.setAccessibleName("Search TMDB for movie")
        self.tmdb_movie_search_btn.setFixedSize(26, 26)
        self.tmdb_movie_search_btn.clicked.connect(self._on_movie_search_clicked)
        movie_layout.addWidget(self.tmdb_movie_search_btn)

        self.tmdb_movie_link_btn = DSButton(variant="ghost", size="sm", icon_name="external_link")
        self.tmdb_movie_link_btn.setObjectName("TmdbMovieLinkBtn")
        self.tmdb_movie_link_btn.setToolTip("Open official movie page on TMDB")
        self.tmdb_movie_link_btn.setFixedSize(26, 26)
        self.tmdb_movie_link_btn.setVisible(False)
        self.tmdb_movie_link_btn.clicked.connect(self._on_movie_link_clicked)
        movie_layout.addWidget(self.tmdb_movie_link_btn)

        unified_form_layout.addRow("Movie/Series:", movie_layout)

        yr_src_layout = QHBoxLayout()
        yr_src_layout.setSpacing(6)
        self.year_edit = DSLineEdit(placeholder="YYYY")
        self.year_edit.setAccessibleName("Release year")
        self.year_edit.setFixedWidth(64)
        yr_src_layout.addWidget(self.year_edit)
        src_lbl = QLabel("Source:")
        src_lbl.setProperty("class", "field-label")
        yr_src_layout.addSpacing(4)
        yr_src_layout.addWidget(src_lbl)
        self.source_edit = DSLineEdit(placeholder="WEB-DL, JHS…")
        self.source_edit.setAccessibleName("Release source")
        yr_src_layout.addWidget(self.source_edit, 1)

        # Source pick-list: the vocabulary lives in source_tags; picking only fills
        # the field, so Apply stays the single place that mutates clips.
        self.source_menu = DSMenu(parent=self)
        self.source_menu.aboutToShow.connect(self._rebuild_source_menu)
        self.source_menu_btn = _SourceMenuButton()
        self.source_menu_btn.setToolTip("Pick a source tag")
        self.source_menu_btn.setMenu(self.source_menu)
        yr_src_layout.addWidget(self.source_menu_btn)
        unified_form_layout.addRow("Year:", yr_src_layout)

        heroines_layout = QHBoxLayout()
        heroines_layout.setSpacing(6)
        self.cast_input = CastChipsInput(
            heroine_names=heroine_names,
            heroine_data=heroine_data,
            tmdb_cache=tmdb_cache,
            parent=self,
            tmdb_client=self._tmdb_client,
        )
        self.cast_input.browseRequested.connect(self._on_browse_heroines_clicked)
        self.cast_input.textChanged.connect(self._on_heroines_text_changed)
        self.cast_edit = self.cast_input  # Backwards compatibility alias
        heroines_layout.addWidget(self.cast_input, 1)

        self.browse_heroines_btn = DSButton(variant="ghost", size="sm", icon_name="search")
        self.browse_heroines_btn.setFixedSize(26, 26)
        self.browse_heroines_btn.setToolTip("Browse cast directory (Ctrl+Shift+K)")
        self.browse_heroines_btn.setAccessibleName("Browse cast directory")
        self.browse_heroines_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.browse_heroines_btn.clicked.connect(self._on_browse_heroines_clicked)
        heroines_layout.addWidget(self.browse_heroines_btn, 0, Qt.AlignmentFlag.AlignTop)

        unified_form_layout.addRow("Cast:", heroines_layout)

        self.cast_chips_bar = CastChipsBar(self)
        self.cast_chips_bar.actress_toggled.connect(self.toggle_heroine)
        unified_form_layout.addRow("", self.cast_chips_bar)

        scene_tag_layout = QHBoxLayout()
        scene_tag_layout.setSpacing(6)
        self.scene_tag_edit = DSLineEdit(placeholder="Song, Climax…", clearable=True)
        scene_tag_layout.addWidget(self.scene_tag_edit, 1)

        self.use_original_filename_as_scene_btn = DSButton(
            "Use filename", variant="default", size="sm", icon_name="file_text"
        )
        self.use_original_filename_as_scene_btn.setToolTip("Set scene tag from original video filename")
        self.use_original_filename_as_scene_btn.clicked.connect(self._on_scene_from_original)
        scene_tag_layout.addWidget(self.use_original_filename_as_scene_btn)

        self.bulk_use_original_for_scene_checkbox = QCheckBox("Use filename for all")
        self.bulk_use_original_for_scene_checkbox.setVisible(False)
        self.bulk_use_original_for_scene_checkbox.stateChanged.connect(self._on_bulk_scene_toggled)
        scene_tag_layout.addWidget(self.bulk_use_original_for_scene_checkbox)

        unified_form_layout.addRow("Scene Tag:", scene_tag_layout)

        # 4. Styled Preview Card with Quick Copy & Word-Wrap
        preview_card = QFrame()
        preview_card.setObjectName("PreviewCard")
        preview_card_layout = QVBoxLayout(preview_card)
        preview_card_layout.setContentsMargins(8, 8, 8, 8)
        preview_card_layout.setSpacing(6)

        preview_header = QHBoxLayout()
        preview_title = QLabel("Filename preview")
        preview_title.setObjectName("PreviewCardTitle")
        preview_header.addWidget(preview_title)
        preview_header.addStretch(1)

        self.copy_preview_btn = DSButton("Copy", variant="default", size="sm", icon_name="copy")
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

        self.preview_scope_hint = QLabel(
            "Preview shows the first selected clip — blank fields keep each clip's own values."
        )
        self.preview_scope_hint.setObjectName("PreviewScopeHint")
        self.preview_scope_hint.setWordWrap(True)
        self.preview_scope_hint.setVisible(False)
        preview_card_layout.addWidget(self.preview_scope_hint)

        unified_form_layout.addRow(preview_card)

        # 5. Action Commit Button (Secondary per AGENTS-DESIGN.md)
        self.action_btn = DSButton("Update clip", variant="default", size="md", icon_name="check")
        self.action_btn.clicked.connect(self.editsApplied.emit)
        unified_form_layout.addRow(self.action_btn)

        # Leftover height collects at the bottom so content rows keep natural sizes
        form_spacer = QWidget()
        form_spacer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        unified_form_layout.addRow(form_spacer)

        # Form row labels share the muted field-label treatment
        for row in range(unified_form_layout.rowCount()):
            label_item = unified_form_layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if label_item is not None and label_item.widget() is not None:
                label_item.widget().setProperty("class", "field-label")

        self.inspector_scroll.setWidget(unified_form_widget)
        sidebar_layout.addWidget(self.inspector_scroll, 1)

        # Every field edit flows out as one "the form changed" signal. The window
        # owns the naming policy that turns a form state into a preview filename,
        # so the panel never needs to know how filenames are assembled.
        for name, editor in self._editors().items():
            if name != "cast":
                editor.textChanged.connect(self._emit_form_changed)

    # ----------------------------------------------------------- Clip Binding ---
    def _editors(self) -> Dict[str, Any]:
        return {
            "movie": self.movie_edit,
            "year": self.year_edit,
            "source": self.source_edit,
            "cast": self.cast_edit,
            "scene_tag": self.scene_tag_edit,
        }

    @property
    def is_bulk(self) -> bool:
        return self.mode == "bulk"

    @property
    def focus_clip(self) -> Optional[Any]:
        """The clip the form is currently showing (the first of the selection)."""
        return self._focus_clip

    @property
    def bound_clips(self) -> List[Any]:
        """Every clip the panel is currently bound to (read-only view)."""
        return list(self._clips)

    @property
    def use_original_scene(self) -> bool:
        return self.bulk_use_original_for_scene_checkbox.isChecked()

    @property
    def raw_preview_text(self) -> str:
        return self._raw_preview_text

    def bind(self, clips: Sequence[Any]) -> None:
        """Show a selection: one clip → single form, many → bulk form, none → empty.

        The panel decides the mode, populates the shared/mixed fields, renders the
        focused clip's metadata and cast, and finally announces the change so the
        window can rebuild the live preview.
        """
        self._clips = [clip for clip in clips if clip is not None]
        self._focus_clip = self._clips[0] if self._clips else None
        if not self._clips:
            self.mode = "empty"
        elif len(self._clips) == 1:
            self.mode = "single"
        else:
            self.mode = "bulk"

        self._apply_mode_chrome()
        self._populate_form()
        self._render_clip_metadata()
        self._sync_movie_bridge()
        self._emit_form_changed()

    def collect(self) -> ClipEdit:
        """The values currently typed into the form, with no fallbacks applied."""
        return ClipEdit(
            movie=self.movie_edit.text().strip(),
            year=self.year_edit.text().strip(),
            source=self.source_edit.text().strip(),
            scene_tag=self.scene_tag_edit.text().strip(),
            cast=self.cast_input.cast(),
        )

    def get_focused_field_name(self) -> Optional[str]:
        """Return the name of the input field currently focused, or None."""
        focus_widget = QApplication.focusWidget()
        field_map = {
            getattr(self, "movie_edit", None): "movie",
            getattr(self, "year_edit", None): "year",
            getattr(self, "scene_tag_edit", None): "scene",
            getattr(self, "source_edit", None): "source",
        }
        for widget, name in field_map.items():
            if widget is not None:
                if widget.hasFocus() or (
                    focus_widget is not None and (widget is focus_widget or widget.isAncestorOf(focus_widget))
                ):
                    return name
        cast_input = getattr(self, "cast_input", None)
        if cast_input is not None:
            if cast_input.hasFocus() or (
                focus_widget is not None and (cast_input is focus_widget or cast_input.isAncestorOf(focus_widget))
            ):
                return "cast"
        return None

    def is_editing_clip(self, clip: Any) -> bool:
        """Return True if clip is currently bound in the inspector and an input field has focus."""
        if not getattr(self, "_clips", None):
            return False
        clip_id = getattr(clip, "clip_id", None)
        clip_path = getattr(clip, "path", None)
        matches = False
        for bound in self._clips:
            if clip_id and getattr(bound, "clip_id", None) == clip_id:
                matches = True
                break
            if clip_path and getattr(bound, "path", None) == clip_path:
                matches = True
                break
        if not matches:
            return False
        return self.get_focused_field_name() is not None

    def effective_edit(self) -> ClipEdit:
        """The edit that will actually land on the focused clip.

        In bulk mode blank fields keep each clip's own value, so the preview must
        show the focused clip with the pending overrides applied — never the
        engine fallbacks that a blank field would otherwise trigger.
        """
        edit = self.collect()
        clip = self._focus_clip
        if clip is None or not self.is_bulk:
            return edit
        own = ClipEdit.from_clip(clip)
        if self.use_original_scene:
            scene = str(getattr(clip, "original_basename_no_ext", "") or "")
        else:
            scene = edit.scene_tag or own.scene_tag
        return ClipEdit(
            movie=edit.movie or own.movie,
            year=edit.year or own.year,
            source=edit.source or own.source,
            scene_tag=scene,
            cast=edit.cast or own.cast,
        )

    # ---------------------------------------------------------- Source pick-list ---
    def _rebuild_source_menu(self) -> None:
        """Fill the Source pick-list for the current field text and selection.

        Rebuilt on every open rather than cached: a bulk edit or a rename can change
        which tags are 'In this project' between two clicks.
        """
        self.source_menu.clear()
        current = normalize_source(self.source_edit.text())
        selection_tags = [getattr(clip, "source", "") for clip in self._clips]
        for label, tags in menu_groups(selection_tags):
            group = self.source_menu.addMenu(label)
            for tag in tags:
                action = group.addAction(tag)
                action.setCheckable(True)
                action.setChecked(tag == current)
                action.triggered.connect(lambda checked=False, value=tag: self._pick_source(value))

    def _pick_source(self, tag: str) -> None:
        """Put a picked tag in the field — same path as typing, so Apply still commits."""
        self.source_edit.setText(tag)
        self.source_edit.setFocus()

    def _apply_mode_chrome(self) -> None:
        empty = self.mode == "empty"
        for editor in self._editors().values():
            editor.setEnabled(not empty)
        self.source_menu_btn.setEnabled(not empty)

        if empty:
            self.action_btn.setEnabled(False)
            self.action_btn.setText("Update clip")
            self.action_btn.set_variant("default")
            self.use_original_filename_as_scene_btn.setEnabled(False)
            self.use_original_filename_as_scene_btn.setVisible(True)
            self.bulk_use_original_for_scene_checkbox.setVisible(False)
            self.set_preview_scope_hint(False)
            self.clear_movie_cast()
            return

        self.action_btn.setEnabled(True)
        if self.mode == "single":
            self.use_original_filename_as_scene_btn.setVisible(True)
            self.use_original_filename_as_scene_btn.setEnabled(True)
            self.bulk_use_original_for_scene_checkbox.setVisible(False)
            self.action_btn.setText("Update clip")
            self.action_btn.set_variant("default")
            self.action_btn.set_vector_icon("check")
            self.set_preview_scope_hint(False)
        else:
            self.use_original_filename_as_scene_btn.setVisible(False)
            self.bulk_use_original_for_scene_checkbox.setVisible(True)
            self.action_btn.setText(f"Apply to {len(self._clips)} clips")
            self.action_btn.set_variant("default")
            self.action_btn.set_vector_icon("pencil")
            self.set_preview_scope_hint(True)
            self.scene_tag_edit.setEnabled(not self.use_original_scene)

    def _populate_form(self) -> None:
        editors = self._editors()
        for editor in editors.values():
            editor.blockSignals(True)
        try:
            if self.mode == "empty":
                for editor in editors.values():
                    editor.clear()
            elif self.mode == "single":
                self._fill_single(self._clips[0])
            else:
                self._fill_bulk(self._clips)
        finally:
            for editor in editors.values():
                editor.blockSignals(False)

    def _fill_single(self, clip: Any) -> None:
        own = ClipEdit.from_clip(clip)
        self._set_field("movie", own.movie, "Movie or series title…")
        self._set_field("year", own.year, "YYYY")
        self._set_field("source", own.source, "WEB-DL, JHS…")
        self.cast_input.set_cast(own.cast)
        self._set_field("scene_tag", own.scene_tag, "Song, Climax…")

    def _fill_bulk(self, clips: Sequence[Any]) -> None:
        shared = {name: self._shared_value([self._field_text(name, clip) for clip in clips]) for name in FIELD_ATTRS}
        self._set_field(
            "movie",
            shared["movie"],
            "Movie or series title…" if shared["movie"] else "(Mixed — leave blank to keep)",
        )
        self._set_field("year", shared["year"], "YYYY" if shared["year"] else "Mixed")
        self._set_field("source", shared["source"], "WEB-DL, JHS…" if shared["source"] else "Mixed")
        if shared["cast"]:
            self.cast_input.set_cast([h.strip() for h in shared["cast"].split(",") if h.strip()])
        else:
            self.cast_input.set_mixed(True)
        self.scene_tag_edit.clear()
        if shared["scene_tag"]:
            self.scene_tag_edit.setText(shared["scene_tag"])
            self.scene_tag_edit.setCursorPosition(0)
        self.scene_tag_edit.setPlaceholderText("(Leave blank to keep existing)")

    @staticmethod
    def _field_text(name: str, clip: Any) -> str:
        value = getattr(clip, FIELD_ATTRS[name], "")
        if isinstance(value, (list, tuple)):
            return ", ".join(str(v) for v in value)
        return "" if value is None else str(value)

    @staticmethod
    def _shared_value(values: Sequence[str]) -> Optional[str]:
        """The common value, but only when every clip actually has one."""
        present = [value for value in values if value]
        if present and len(present) == len(values) and len(set(present)) == 1:
            return present[0]
        return None

    def _set_field(self, name: str, value: Optional[str], placeholder: str) -> None:
        editor = self._editors()[name]
        if value:
            editor.setText(value)
            # Show the start of a long value, not the tail: setText leaves
            # the cursor at the end and the field scrolls to it, so a long
            # title rendered as its last words ("eason 2 S01E03 ...").
            editor.setCursorPosition(0)
        else:
            editor.clear()
        editor.setPlaceholderText(placeholder)

    def _render_clip_metadata(self) -> None:
        clip = self._focus_clip
        if clip is None:
            self.resolution_label.setText("N/A")
            self.media_format_label.setText("N/A")
            self.duration_label.setText("N/A")
            self.thumbnail_label.set_empty_message("Select a video to preview")
            return
        info = getattr(clip, "media_info", {}) or {}
        self.resolution_label.setText(str(info.get("resolution", "Unknown")))
        self.media_format_label.setText(str(info.get("media_format", "UNK")))
        self.duration_label.setText(str(info.get("duration", "Unknown")))
        thumbnail = getattr(clip, "thumbnail_path", None)
        if thumbnail and os.path.exists(thumbnail):
            self.thumbnail_label.set_pixmap(QPixmap(thumbnail))
        else:
            self.thumbnail_label.set_empty_message("No preview available")

    def _sync_movie_bridge(self) -> None:
        """Mirror the form's movie title onto the cache-backed cast chips and link."""
        movie = self.movie_edit.text().strip()
        year = self.year_edit.text().strip()
        cached = None
        if self._tmdb_cache is not None:
            try:
                clip_tid = getattr(self._focus_clip, "tmdb_movie_id", None)
                if clip_tid:
                    cached = self._tmdb_cache.find_movie_by_id(int(clip_tid))
                if not cached and movie:
                    cached = self._tmdb_cache.find_movie_by_title(movie, year=year or None)
            except Exception:
                cached = None
        if cached:
            self.set_movie_cast(cached.get("cast", []))
            tmdb_id = cached.get("id") or cached.get("tmdb_id")
            media_type = cached.get("media_type", "movie")
            url = cached.get("url") or (f"https://www.themoviedb.org/{media_type}/{tmdb_id}" if tmdb_id else "")
            self.set_movie_link(url)
        else:
            self.clear_movie_cast()

    def refresh_theme(self, theme_name: str) -> None:
        """Adopt a new theme and re-render the token-coloured preview HTML."""
        self.current_theme = theme_name
        self.preview_label.style().unpolish(self.preview_label)
        self.preview_label.style().polish(self.preview_label)
        self.sidebar_close_btn.setIcon(get_icon("panel_right_close", size=16))
        if hasattr(self, "browse_heroines_btn"):
            self.browse_heroines_btn.setIcon(get_icon("search", size=14))
        if hasattr(self, "cast_input") and hasattr(self.cast_input, "refresh_theme"):
            self.cast_input.refresh_theme(theme_name)
        if hasattr(self, "cast_chips_bar"):
            self.cast_chips_bar.refresh_theme()
        if self._raw_preview_text:
            self.set_raw_preview(self._raw_preview_text)

    @Slot()
    def _emit_form_changed(self) -> None:
        self.formChanged.emit()

    def clear(self) -> None:
        """Reset panel to empty state (conforms to SideDrawerPresenter protocol)."""
        self.bind([])

    def set_header_visible(self, visible: bool) -> None:
        """Toggle visibility of the internal inspector header bar."""
        if hasattr(self, "inspector_header"):
            self.inspector_header.setVisible(visible)

    # ------------------------------------------------------------- Preview ---
    def set_raw_preview(self, filename: str) -> None:
        """Set preview text and format with syntax highlighting."""
        self._raw_preview_text = filename
        self.preview_label.setText(highlight_filename_syntax(filename))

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
            self.copy_preview_btn.setText("Copied")
            self.copy_preview_btn.set_vector_icon("check")
            QTimer.singleShot(1500, self._reset_copy_btn)
            self.copyPreviewRequested.emit(text)

    def _reset_copy_btn(self) -> None:
        self.copy_preview_btn.setText("Copy")
        self.copy_preview_btn.set_vector_icon("copy")

    # -------------------------------------------------------- Mode Control ---
    def set_preview_scope_hint(self, visible: bool) -> None:
        """Shows the bulk-mode clarification under the filename preview."""
        self.preview_scope_hint.setVisible(bool(visible))

    # ------------------------------------------------ TMDB Movie & Cast Bridge ---
    @Slot()
    def _on_movie_search_clicked(self) -> None:
        query = self.movie_edit.text().strip()
        self.movie_palette.open_for_query(query=query)
        self.movie_palette.exec()

    @Slot()
    def _on_movie_link_clicked(self) -> None:
        if self._movie_tmdb_url:
            self.movieTmdbLinkRequested.emit(self._movie_tmdb_url)

    @Slot(str)
    def _on_heroines_text_changed(self, text: str) -> None:
        if hasattr(self, "cast_chips_bar"):
            self.cast_chips_bar.update_active_heroines(text)
        self._emit_form_changed()

    @Slot()
    def _on_scene_from_original(self) -> None:
        """Set the scene tag from the focused clip's own filename."""
        clip = self._focus_clip
        if clip is None:
            return
        self.scene_tag_edit.setText(str(getattr(clip, "original_basename_no_ext", "") or ""))
        self.scene_tag_edit.setCursorPosition(0)

    @Slot(int)
    def _on_bulk_scene_toggled(self, state: int) -> None:
        checked = state == Qt.CheckState.Checked.value
        self.scene_tag_edit.setEnabled(not checked)
        self.scene_tag_edit.setPlaceholderText(
            "Using original filename for scene" if checked else "(Leave blank to keep existing)"
        )
        self._emit_form_changed()

    @Slot(str)
    def toggle_heroine(self, actress_name: str) -> None:
        self.cast_input.toggle_heroine(actress_name)
        self.editsApplied.emit()

    def set_movie_link(self, url: Optional[str]) -> None:
        self._movie_tmdb_url = url or ""
        self.tmdb_movie_link_btn.setVisible(bool(self._movie_tmdb_url))

    def set_movie_identity(self, title: str, year: str) -> None:
        """Fill the movie/year fields without announcing a form change.

        Used when a matched TMDB movie is pushed in, where the caller applies the
        values to every selected clip itself.
        """
        for editor, value in ((self.movie_edit, title), (self.year_edit, year)):
            if not value:
                continue
            editor.blockSignals(True)
            try:
                editor.setText(value)
            finally:
                editor.blockSignals(False)

    def set_heroine_data(self, heroine_data: Dict[str, Any], heroine_names: List[str]) -> None:
        """Point the heroine autocomplete and palette at a refreshed codebook."""
        self._heroine_data = dict(heroine_data or {})
        self._heroine_names = list(heroine_names or sorted(self._heroine_data.keys()))
        self.cast_input.set_heroine_data(heroine_data, heroine_names)
        if self._movie_palette:
            self._movie_palette.set_heroine_data(heroine_data, heroine_names)

    def focus_movie_field(self) -> None:
        self.movie_edit.setFocus()

    def set_movie_cast(self, cast: List[Dict[str, Any]]) -> None:
        self.cast_chips_bar.set_cast(cast, active_text=self.cast_input.text())

    def clear_movie_cast(self) -> None:
        self.cast_chips_bar.clear_cast()
        self.set_movie_link(None)

    @property
    def movie_palette(self) -> SpotlightSearchPalette:
        if self._movie_palette is None:
            parent_window = self.window() if self.window() else self
            store = self._settings_store or getattr(parent_window, "settings_store", None)
            self._movie_palette = SpotlightSearchPalette(
                parent=parent_window,
                tmdb_client=self._tmdb_client,
                tmdb_cache=self._tmdb_cache,
                settings_store=store,
                heroine_data=self._heroine_data,
                heroine_names=self._heroine_names,
            )
            self._movie_palette.movieChosen.connect(self._on_movie_chosen)
            self._movie_palette.heroinesChosen.connect(self._on_heroines_chosen)
        return self._movie_palette

    @Slot(list)
    def _on_heroines_chosen(self, heroines: List[str]) -> None:
        self.cast_input.set_cast(heroines)
        self.editsApplied.emit()

    @Slot()
    def _on_browse_heroines_clicked(self) -> None:
        active = self.cast_input.cast()
        palette = self.movie_palette
        palette.open_for_actresses(active_heroines=active)
        palette.exec()

    @property
    def movie_popup(self) -> SpotlightSearchPalette:
        return self.movie_palette

    def show_movie_candidates(self, candidates: List[Dict[str, Any]]) -> None:
        query = self.movie_edit.text().strip()
        palette = self.movie_palette
        palette.open_for_query(query=query, candidates=candidates)
        palette.exec()

    @Slot(dict)
    def _on_movie_chosen(self, movie_data: Dict[str, Any]) -> None:
        title = movie_data.get("title", "")
        year = movie_data.get("year", "")
        url = movie_data.get("url", "")
        if title:
            self.movie_edit.setText(title)
            self.movie_edit.setCursorPosition(0)
        if year:
            self.year_edit.setText(year)
            self.year_edit.setCursorPosition(0)
        self.set_movie_link(url)
        self.editsApplied.emit()
        self.movieChosen.emit(movie_data)

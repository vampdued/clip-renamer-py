"""spotlight_palette.py — Two-Tier Spotlight Search Command Palette (Ctrl+K)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QRect,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from data_directory import get_data_directory
from design_system import (
    DSButton,
    DSDialog,
    DSSearchInput,
    active_tokens,
    get_icon,
)
from settings_store import DEFAULT_MOVIE_SEARCH_MODE, VALID_MOVIE_SEARCH_MODES

logger = logging.getLogger(__name__)

_DEBOUNCE_MS = 350


class _SearchSignals(QObject):
    """Signals for background media search queries."""

    results = Signal(int, list)  # (seq, candidates)
    error = Signal(int, str)  # (seq, error_message)


class _SearchJob(QRunnable):
    """Executes a candidate-only read-only search on a background thread."""

    def __init__(self, signals: _SearchSignals, seq: int, client: Any, query: str):
        super().__init__()
        self._signals = signals
        self._seq = seq
        self._client = client
        self._query = query

    def run(self) -> None:
        try:
            candidates = self._client.search_media(self._query)
            self._signals.results.emit(self._seq, candidates or [])
        except Exception as err:
            logger.debug("Spotlight search query failed for %r: %s", self._query, err)
            self._signals.error.emit(self._seq, str(err))


class _PosterSignals(QObject):
    """Signals for background poster artwork downloads."""

    loaded = Signal(int, str)  # (tmdb_id, local_path)


class _PosterDownloadJob(QRunnable):
    """Downloads poster artwork to disk off the GUI thread."""

    def __init__(
        self,
        signals: _PosterSignals,
        client: Any,
        poster_path: str,
        tmdb_id: int,
        target_dir: str,
    ):
        super().__init__()
        self._signals = signals
        self._client = client
        self._poster_path = poster_path
        self._tmdb_id = tmdb_id
        self._target_dir = target_dir

    def run(self) -> None:
        try:
            path = self._client.download_photo(self._poster_path, photo_dir=self._target_dir, tmdb_id=self._tmdb_id)
            if path:
                self._signals.loaded.emit(self._tmdb_id, path)
        except Exception as err:
            logger.debug("Poster download failed for tmdb_id %s: %s", self._tmdb_id, err)


class CandidateCardDelegate(QStyledItemDelegate):
    """Renders candidate items with 44×66 poster thumbnails, title, badges, and accents."""

    def __init__(self, parent: SpotlightSearchPalette):
        super().__init__(parent)
        self._palette = parent

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(360, 74)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        tokens = active_tokens()
        rect = option.rect
        data = index.data(Qt.ItemDataRole.UserRole) or {}

        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        # 1. Background Fill
        if is_selected:
            painter.fillRect(rect, QColor(tokens.SELECTION_BG))
            # 3px accent bar on left edge
            accent_bar = QRect(rect.left(), rect.top(), 3, rect.height())
            painter.fillRect(accent_bar, QColor(tokens.ACCENT_PRIMARY))
        elif is_hovered:
            painter.fillRect(rect, QColor(tokens.BG_SUBTLE))

        # Bottom subtle separator line
        painter.setPen(QColor(tokens.BORDER_SUBTLE))
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())

        # 2. Poster Thumbnail (44×66, 4px corner radius)
        thumb_w, thumb_h = 44, 66
        thumb_x = rect.left() + 10
        thumb_y = rect.top() + 4
        thumb_rect = QRect(thumb_x, thumb_y, thumb_w, thumb_h)

        tmdb_id = data.get("id") or data.get("tmdb_id")
        pix = self._palette.get_poster_pixmap(int(tmdb_id)) if tmdb_id else None

        path = QPainterPath()
        path.addRoundedRect(thumb_rect, 4, 4)
        painter.save()
        painter.setClipPath(path)

        if pix and not pix.isNull():
            scaled = pix.scaled(
                thumb_w,
                thumb_h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            # Center-crop
            crop_x = max(0, (scaled.width() - thumb_w) // 2)
            crop_y = max(0, (scaled.height() - thumb_h) // 2)
            painter.drawPixmap(thumb_x, thumb_y, scaled, crop_x, crop_y, thumb_w, thumb_h)
        else:
            painter.fillRect(thumb_rect, QColor(tokens.BG_SUBTLE))
            icon = get_icon("film")
            if not icon.isNull():
                icon_rect = QRect(thumb_x + 10, thumb_y + 21, 24, 24)
                icon.paint(painter, icon_rect)

        painter.restore()

        # Border around thumbnail
        painter.setPen(QColor(tokens.BORDER_SUBTLE))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(thumb_rect, 4, 4)

        # 3. Text and Metadata
        content_x = thumb_x + thumb_w + 12
        available_w = rect.right() - content_x - 10

        # Title
        title = str(data.get("title", "")).strip() or "Untitled"
        title_font = QFont(option.font)
        title_font.setPointSize(9)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(tokens.TEXT_PRIMARY))

        fm = QFontMetrics(title_font)
        elided_title = fm.elidedText(title, Qt.TextElideMode.ElideRight, available_w)
        painter.drawText(content_x, rect.top() + 20, elided_title)

        # Badges row: Year pill + Media Type tag
        badge_y = rect.top() + 32
        curr_x = content_x

        year = str(data.get("year", "")).strip()
        if year:
            year_text = f" {year} "
            badge_font = QFont(option.font)
            badge_font.setPointSize(8)
            painter.setFont(badge_font)
            bfm = QFontMetrics(badge_font)
            bw = bfm.horizontalAdvance(year_text) + 8
            bh = 18
            bp_rect = QRect(curr_x, badge_y, bw, bh)

            painter.setBrush(QColor(tokens.BADGE_MUTED_BG))
            painter.setPen(QColor(tokens.BADGE_MUTED_BORDER))
            painter.drawRoundedRect(bp_rect, 4, 4)

            painter.setPen(QColor(tokens.BADGE_MUTED_FG))
            painter.drawText(bp_rect, Qt.AlignmentFlag.AlignCenter, year_text.strip())
            curr_x += bw + 6

        m_type = str(data.get("media_type") or "movie").upper()
        if m_type:
            type_text = f" {m_type} "
            badge_font = QFont(option.font)
            badge_font.setPointSize(8)
            painter.setFont(badge_font)
            bfm = QFontMetrics(badge_font)
            bw = bfm.horizontalAdvance(type_text) + 8
            bh = 18
            bp_rect = QRect(curr_x, badge_y, bw, bh)

            painter.setBrush(QColor(tokens.BADGE_1080_BG))
            painter.setPen(QColor(tokens.BADGE_1080_BORDER))
            painter.drawRoundedRect(bp_rect, 4, 4)

            painter.setPen(QColor(tokens.BADGE_1080_FG))
            painter.drawText(bp_rect, Qt.AlignmentFlag.AlignCenter, type_text.strip())
            curr_x += bw + 6

        # Cached pill badge
        if data.get("is_cached"):
            c_text = " CACHED "
            badge_font = QFont(option.font)
            badge_font.setPointSize(8)
            badge_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(badge_font)
            bfm = QFontMetrics(badge_font)
            bw = bfm.horizontalAdvance(c_text) + 8
            bh = 18
            cp_rect = QRect(curr_x, badge_y, bw, bh)

            painter.setBrush(QColor(tokens.BADGE_720_BG))
            painter.setPen(QColor(tokens.BADGE_720_BORDER))
            painter.drawRoundedRect(cp_rect, 4, 4)

            painter.setPen(QColor(tokens.BADGE_720_FG))
            painter.drawText(cp_rect, Qt.AlignmentFlag.AlignCenter, c_text.strip())
            curr_x += bw + 6

        # Overview snippet / secondary metadata
        overview = str(data.get("overview", "")).strip().replace("\n", " ")
        if overview:
            sub_font = QFont(option.font)
            sub_font.setPointSize(8)
            painter.setFont(sub_font)
            painter.setPen(QColor(tokens.TEXT_MUTED))
            sfm = QFontMetrics(sub_font)
            elided_overview = sfm.elidedText(overview, Qt.TextElideMode.ElideRight, available_w)
            painter.drawText(content_x, rect.top() + 64, elided_overview)

        painter.restore()


class SpotlightSearchPalette(DSDialog):
    """Two-tier command palette modal (880×560) for instant visual TMDB disambiguation."""

    movieChosen = Signal(dict)
    searchModeChanged = Signal(str)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        tmdb_client: Optional[Any] = None,
        tmdb_cache: Optional[Any] = None,
        settings_store: Optional[Any] = None,
    ):
        # Pass empty title to suppress default DSDialog title label and divider line
        super().__init__(title="", parent=parent)
        self.setObjectName("SpotlightSearchPalette")
        self.setWindowTitle("Spotlight Search")
        self.set_preferred_size(880, 560)

        self._client = tmdb_client
        self._cache = tmdb_cache
        self._settings_store = settings_store

        initial_mode = DEFAULT_MOVIE_SEARCH_MODE
        if self._settings_store is not None:
            val = getattr(self._settings_store, "get", lambda k, d: d)("movie_search_mode", DEFAULT_MOVIE_SEARCH_MODE)
            if val in VALID_MOVIE_SEARCH_MODES:
                initial_mode = val
        self._search_mode = initial_mode

        self._seq = 0
        self._current_url = ""
        self._pixmap_cache: Dict[int, QPixmap] = {}
        self._pending_posters: set[int] = set()

        # Threading signals
        self._search_signals = _SearchSignals()
        self._search_signals.results.connect(self._on_search_results)
        self._search_signals.error.connect(self._on_search_error)

        self._poster_signals = _PosterSignals()
        self._poster_signals.loaded.connect(self._on_poster_loaded)

        # Debounce timer
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(_DEBOUNCE_MS)
        self._debounce.timeout.connect(self._run_debounced_search)

        self._build_palette_ui()

    def _build_palette_ui(self) -> None:
        """Constructs the flush header HUD, two-tier split body, and action footer."""
        # Clear default DSDialog content and footer placeholders to eliminate empty space on top
        while self.root_layout.count():
            item = self.root_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        # Reset root layout to flush edges
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.root_layout.setSpacing(0)

        # 1. Top Header HUD
        header_widget = QWidget()
        header_widget.setObjectName("SpotlightHeader")
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(14, 12, 14, 12)
        header_layout.setSpacing(10)

        self.search_input = DSSearchInput(placeholder="Search TMDB movies, series, or enter title… (Esc to close)")
        # Override DSSearchInput default 420px max width for edge-to-edge command HUD
        self.search_input.setMaximumWidth(16777215)
        self.search_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search_input.textChanged.connect(self._on_text_changed)
        self.search_input.installEventFilter(self)
        header_layout.addWidget(self.search_input, 1)

        # Segmented mode pills in HUD
        mode_container = QWidget()
        mode_container.setObjectName("SearchModeSegment")
        mode_layout = QHBoxLayout(mode_container)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        mode_layout.setSpacing(4)

        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)

        self._btn_hybrid = DSButton("Hybrid", variant="ghost", size="sm")
        self._btn_hybrid.setCheckable(True)
        self._btn_hybrid.setToolTip("Hybrid Search (Alt+1) — Local cache + live TMDB")
        self._btn_hybrid.clicked.connect(lambda: self.set_search_mode("hybrid"))
        mode_layout.addWidget(self._btn_hybrid)
        self._mode_group.addButton(self._btn_hybrid)

        self._btn_cache = DSButton("Cache", variant="ghost", size="sm")
        self._btn_cache.setCheckable(True)
        self._btn_cache.setToolTip("Cache Only (Alt+2) — Offline, instant local SQLite")
        self._btn_cache.clicked.connect(lambda: self.set_search_mode("cache_only"))
        mode_layout.addWidget(self._btn_cache)
        self._mode_group.addButton(self._btn_cache)

        self._btn_live = DSButton("Live", variant="ghost", size="sm")
        self._btn_live.setCheckable(True)
        self._btn_live.setToolTip("Live Only (Alt+3) — Direct TMDB, bypass cache")
        self._btn_live.clicked.connect(lambda: self.set_search_mode("live_only"))
        mode_layout.addWidget(self._btn_live)
        self._mode_group.addButton(self._btn_live)

        self.set_search_mode(self._search_mode, persist=False, retrigger=False)
        header_layout.addWidget(mode_container)

        self.status_label = QLabel("")
        self.status_label.setProperty("class", "field-label")
        self.status_label.setStyleSheet("color: palette(mid); font-size: 8.5pt;")
        header_layout.addWidget(self.status_label)

        self.root_layout.addWidget(header_widget)

        # Header hairline divider
        h_divider = QFrame()
        h_divider.setObjectName("DSDialogDivider")
        h_divider.setFixedHeight(1)
        self.root_layout.addWidget(h_divider)

        # 2. Two-Tier Split Body
        body_widget = QWidget()
        body_layout = QHBoxLayout(body_widget)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        # Left Tier: Candidate List (360px)
        self.candidate_list = QListWidget()
        self.candidate_list.setFixedWidth(360)
        self.candidate_list.setFrameShape(QFrame.Shape.NoFrame)
        self.candidate_list.setUniformItemSizes(True)
        self.candidate_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.candidate_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._card_delegate = CandidateCardDelegate(self)
        self.candidate_list.setItemDelegate(self._card_delegate)
        self.candidate_list.currentRowChanged.connect(self._on_candidate_row_changed)
        self.candidate_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        body_layout.addWidget(self.candidate_list)

        # Vertical hairline divider
        v_divider = QFrame()
        v_divider.setObjectName("DSDialogDivider")
        v_divider.setFixedWidth(1)
        body_layout.addWidget(v_divider)

        # Right Tier: Details Inspector (520px)
        preview_container = QWidget()
        preview_layout = QVBoxLayout(preview_container)
        preview_layout.setContentsMargins(20, 18, 20, 16)
        preview_layout.setSpacing(14)

        # Header card row: Poster well + Title metadata
        header_row = QHBoxLayout()
        header_row.setSpacing(16)

        # Poster well
        self.poster_card = QFrame()
        self.poster_card.setObjectName("DSCard")
        self.poster_card.setFixedSize(144, 214)
        poster_card_layout = QVBoxLayout(self.poster_card)
        poster_card_layout.setContentsMargins(2, 2, 2, 2)
        poster_card_layout.setSpacing(0)

        self.preview_poster_lbl = QLabel(self.poster_card)
        self.preview_poster_lbl.setFixedSize(140, 210)
        self.preview_poster_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_poster_lbl.setPixmap(self._create_placeholder_pixmap(140, 210))
        poster_card_layout.addWidget(self.preview_poster_lbl)
        header_row.addWidget(self.poster_card)

        # Title / year / badges column
        meta_col = QVBoxLayout()
        meta_col.setSpacing(6)
        meta_col.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.preview_title_lbl = QLabel("No movie selected")
        self.preview_title_lbl.setStyleSheet("font-weight: 700; font-size: 13pt;")
        self.preview_title_lbl.setWordWrap(True)
        meta_col.addWidget(self.preview_title_lbl)

        self.preview_sub_lbl = QLabel("")
        self.preview_sub_lbl.setStyleSheet("font-size: 9pt; color: palette(mid);")
        meta_col.addWidget(self.preview_sub_lbl)

        # Badges layout
        self.preview_badges_layout = QHBoxLayout()
        self.preview_badges_layout.setSpacing(6)
        self.preview_year_badge = QLabel("")
        self.preview_year_badge.setProperty("class", "metadata-pill")
        self.preview_type_badge = QLabel("")
        self.preview_type_badge.setProperty("class", "metadata-pill")
        self.preview_badges_layout.addWidget(self.preview_year_badge)
        self.preview_badges_layout.addWidget(self.preview_type_badge)
        self.preview_badges_layout.addStretch(1)
        meta_col.addLayout(self.preview_badges_layout)

        meta_col.addStretch(1)
        header_row.addLayout(meta_col, 1)
        preview_layout.addLayout(header_row)

        # Plot Overview Section
        overview_header = QLabel("OVERVIEW")
        overview_header.setStyleSheet("font-weight: 700; font-size: 8pt; color: palette(mid); letter-spacing: 0.5px;")
        preview_layout.addWidget(overview_header)

        overview_scroll = QScrollArea()
        overview_scroll.setWidgetResizable(True)
        overview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        overview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        overview_content = QWidget()
        overview_content_layout = QVBoxLayout(overview_content)
        overview_content_layout.setContentsMargins(0, 0, 0, 0)
        overview_content_layout.setSpacing(0)

        self.preview_overview_lbl = QLabel("Type a title to search TMDB movies and series.")
        self.preview_overview_lbl.setWordWrap(True)
        self.preview_overview_lbl.setStyleSheet("font-size: 9pt; line-height: 1.4;")
        overview_content_layout.addWidget(self.preview_overview_lbl)
        overview_content_layout.addStretch(1)

        overview_scroll.setWidget(overview_content)
        preview_layout.addWidget(overview_scroll, 1)

        body_layout.addWidget(preview_container, 1)
        self.root_layout.addWidget(body_widget, 1)

        # 3. Bottom Footer Bar
        f_divider = QFrame()
        f_divider.setObjectName("DSDialogDivider")
        f_divider.setFixedHeight(1)
        self.root_layout.addWidget(f_divider)

        footer_widget = QWidget()
        footer_widget.setObjectName("SpotlightFooter")
        footer_layout = QHBoxLayout(footer_widget)
        footer_layout.setContentsMargins(16, 10, 16, 10)
        footer_layout.setSpacing(10)

        # Keyboard shortcuts legend
        legend_layout = QHBoxLayout()
        legend_layout.setSpacing(12)
        for shortcut, desc in [("↑↓", "Navigate"), ("↵", "Select"), ("Alt+1/2/3", "Mode"), ("Esc", "Close")]:
            pill = QLabel(f"<b>{shortcut}</b> {desc}")
            pill.setStyleSheet("color: palette(mid); font-size: 8pt;")
            legend_layout.addWidget(pill)
        footer_layout.addLayout(legend_layout)

        footer_layout.addStretch(1)

        # External TMDB browser link
        self.tmdb_btn = DSButton("Open on TMDB", variant="ghost", size="sm", icon_name="globe")
        self.tmdb_btn.clicked.connect(self._open_in_browser)
        self.tmdb_btn.setEnabled(False)
        footer_layout.addWidget(self.tmdb_btn)

        self.cancel_btn = DSButton("Cancel", variant="default", size="sm")
        self.cancel_btn.clicked.connect(self.reject)
        footer_layout.addWidget(self.cancel_btn)

        self.select_btn = DSButton("Select Movie", variant="primary", size="sm")
        self.select_btn.clicked.connect(self._on_commit_selection)
        self.select_btn.setEnabled(False)
        footer_layout.addWidget(self.select_btn)

        self.root_layout.addWidget(footer_widget)

    # --------------------------------------------------------------------------
    # Search & Candidate Lifecycle
    # --------------------------------------------------------------------------

    @property
    def search_mode(self) -> str:
        return self._search_mode

    def set_search_mode(self, mode: str, persist: bool = True, retrigger: bool = True) -> None:
        if mode not in VALID_MOVIE_SEARCH_MODES:
            return
        self._search_mode = mode

        btn_map = {
            "hybrid": self._btn_hybrid,
            "cache_only": self._btn_cache,
            "live_only": self._btn_live,
        }
        for m, btn in btn_map.items():
            btn.blockSignals(True)
            btn.setChecked(m == mode)
            btn.blockSignals(False)

        if persist and self._settings_store is not None:
            try:
                self._settings_store.update(movie_search_mode=mode, auto_save=True)
            except Exception as err:
                logger.debug("Failed saving movie_search_mode setting: %s", err)

        self.searchModeChanged.emit(mode)

        if retrigger:
            query = self.search_input.text().strip()
            if len(query) >= 2:
                self._run_search_for_mode(query, immediate_live=True)
            elif not query:
                self.set_candidates([])
                self.status_label.setText("")

    def open_for_query(
        self,
        query: str = "",
        candidates: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Pre-populates the query text and candidates, highlighting text for instant editing."""
        self.search_input.blockSignals(True)
        self.search_input.setText(query)
        self.search_input.selectAll()
        self.search_input.blockSignals(False)

        if candidates is not None:
            self.set_candidates(candidates)
            count = len(candidates)
            self.status_label.setText(f"{count} result{'s' if count != 1 else ''}" if count else "No results")
        elif query.strip():
            self._run_search_for_mode(query.strip(), immediate_live=True)
        else:
            self.set_candidates([])
            self.status_label.setText("")

    def _run_search_for_mode(self, query: str, immediate_live: bool = False) -> None:
        self._debounce.stop()
        if self._search_mode == "cache_only":
            cached = self._client.search_cached_movies(query) if self._client else []
            for c in cached:
                c["is_cached"] = True
            self.set_candidates(cached)
            count = len(cached)
            self.status_label.setText(
                f"{count} cached result{'s' if count != 1 else ''}" if count else "No cached results"
            )
        elif self._search_mode == "live_only":
            has_tok = self._client.has_token() if (self._client and hasattr(self._client, "has_token")) else False
            if self._client is None or not has_tok:
                cached = self._client.search_cached_movies(query) if self._client else []
                for c in cached:
                    c["is_cached"] = True
                self.set_candidates(cached)
                self.status_label.setText("⚠️ Offline (Cache Fallback)")
                return
            self.status_label.setText("Searching live…")
            if immediate_live:
                self._trigger_search(query)
            else:
                self._debounce.start()
        else:  # hybrid
            cached = self._client.search_cached_movies(query) if self._client else []
            if cached:
                for c in cached:
                    c["is_cached"] = True
                self.set_candidates(cached)
                self.status_label.setText(f"{len(cached)} cached • Searching live…")
            else:
                self.status_label.setText("Searching live…")
            if immediate_live:
                self._trigger_search(query)
            else:
                self._debounce.start()

    def set_candidates(self, candidates: List[Dict[str, Any]]) -> None:
        """Populates candidate list cards and queues background poster downloads."""
        self.candidate_list.clear()
        poster_dir = get_data_directory().file("tmdb_posters")
        for item_data in candidates:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, item_data)
            self.candidate_list.addItem(item)

            tmdb_id = item_data.get("id") or item_data.get("tmdb_id")
            poster_path = item_data.get("poster_path")
            if tmdb_id and tmdb_id not in self._pixmap_cache:
                local_file = poster_dir / f"tmdb_{tmdb_id}.jpg"
                if local_file.exists() and local_file.stat().st_size > 0:
                    try:
                        pix = QPixmap(str(local_file))
                        if not pix.isNull():
                            self._pixmap_cache[int(tmdb_id)] = pix
                    except Exception:
                        pass
                elif self._search_mode != "cache_only" and poster_path:
                    self._queue_poster_download(int(tmdb_id), str(poster_path))

        if self.candidate_list.count() > 0:
            self.candidate_list.setCurrentRow(0)
            self.select_btn.setEnabled(True)
        else:
            self.select_btn.setEnabled(False)
            self._update_preview(None)

    def selected_movie(self) -> Optional[Dict[str, Any]]:
        """Returns the dictionary payload of the currently selected candidate card."""
        item = self.candidate_list.currentItem()
        if item is not None:
            return item.data(Qt.ItemDataRole.UserRole)
        return None

    def _on_text_changed(self, text: str) -> None:
        trimmed = text.strip()
        if len(trimmed) >= 2:
            self._run_search_for_mode(trimmed, immediate_live=False)
        else:
            self._debounce.stop()
            self.set_candidates([])
            self.status_label.setText("")

    def _run_debounced_search(self) -> None:
        query = self.search_input.text().strip()
        if len(query) >= 2 and self._search_mode != "cache_only":
            self._trigger_search(query)

    def _trigger_search(self, query: str) -> None:
        if self._client is None:
            self.status_label.setText("Offline")
            return
        self._seq += 1
        self.status_label.setText("Searching live…" if self._search_mode == "live_only" else "Searching…")
        job = _SearchJob(self._search_signals, self._seq, self._client, query)
        QThreadPool.globalInstance().start(job)

    @Slot(int, list)
    def _on_search_results(self, seq: int, candidates: List[Dict[str, Any]]) -> None:
        if seq != self._seq:
            return  # Discard stale result

        if self._search_mode == "live_only":
            self.set_candidates(candidates)
            count = len(candidates)
            self.status_label.setText(f"{count} result{'s' if count != 1 else ''}" if count else "No results")
            return

        # Hybrid: Merge cached results at the top, followed by live TMDB network results (deduped by id)
        query = self.search_input.text().strip()
        cached = self._client.search_cached_movies(query) if self._client else []
        seen_ids = set()
        merged: List[Dict[str, Any]] = []

        for item in cached:
            item_copy = dict(item)
            item_copy["is_cached"] = True
            tid = item_copy.get("id") or item_copy.get("tmdb_id")
            if tid:
                seen_ids.add(int(tid))
            merged.append(item_copy)

        for item in candidates:
            item_copy = dict(item)
            tid = item_copy.get("id") or item_copy.get("tmdb_id")
            if tid and int(tid) in seen_ids:
                continue
            if tid:
                seen_ids.add(int(tid))
            merged.append(item_copy)

        self.set_candidates(merged)
        count = len(merged)
        self.status_label.setText(f"{count} result{'s' if count != 1 else ''}" if count else "No results")

    @Slot(int, str)
    def _on_search_error(self, seq: int, error_msg: str) -> None:
        if seq != self._seq:
            return
        query = self.search_input.text().strip()
        cached = self._client.search_cached_movies(query) if self._client else []
        if cached:
            for c in cached:
                c["is_cached"] = True
            self.set_candidates(cached)
            self.status_label.setText("⚠️ Offline (Cache Fallback)")
        else:
            self.status_label.setText("⚠️ Offline (0 cached)")

    # --------------------------------------------------------------------------
    # Preview & Poster Cache
    # --------------------------------------------------------------------------

    def get_poster_pixmap(self, tmdb_id: int) -> Optional[QPixmap]:
        """Returns cached pixmap for a TMDB ID, checking memory cache then disk."""
        tid = int(tmdb_id)
        if tid in self._pixmap_cache:
            return self._pixmap_cache[tid]
        poster_dir = get_data_directory().file("tmdb_posters")
        local_file = poster_dir / f"tmdb_{tid}.jpg"
        if local_file.exists() and local_file.stat().st_size > 0:
            try:
                pix = QPixmap(str(local_file))
                if not pix.isNull():
                    self._pixmap_cache[tid] = pix
                    return pix
            except Exception as err:
                logger.debug("Failed loading cached poster pixmap for %s: %s", tid, err)
        return None

    def _queue_poster_download(self, tmdb_id: int, poster_path: str) -> None:
        if self._search_mode == "cache_only":
            return
        tid = int(tmdb_id)
        if tid in self._pending_posters or self._client is None:
            return
        self._pending_posters.add(tid)
        poster_dir = get_data_directory().file("tmdb_posters")
        poster_dir.mkdir(parents=True, exist_ok=True)
        job = _PosterDownloadJob(
            self._poster_signals,
            self._client,
            poster_path,
            tid,
            str(poster_dir),
        )
        QThreadPool.globalInstance().start(job)

    @Slot(int, str)
    def _on_poster_loaded(self, tmdb_id: int, path: str) -> None:
        tid = int(tmdb_id)
        self._pending_posters.discard(tid)
        try:
            pix = QPixmap(path)
            if not pix.isNull():
                self._pixmap_cache[tid] = pix
                # Trigger list repaint
                self.candidate_list.viewport().update()

                # If currently previewing this movie, update preview well
                selected = self.selected_movie()
                sel_id = (selected.get("id") or selected.get("tmdb_id")) if selected else None
                if sel_id is not None and int(sel_id) == tid:
                    self._update_preview_poster(pix)
        except Exception as err:
            logger.debug("Failed constructing pixmap from %s: %s", path, err)

    def _create_placeholder_pixmap(self, width: int, height: int) -> QPixmap:
        pix = QPixmap(width, height)
        tokens = active_tokens()
        pix.fill(QColor(tokens.BG_SUBTLE))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        icon = get_icon("film")
        if not icon.isNull():
            icon_size = min(width, height) // 3
            rect = QRect((width - icon_size) // 2, (height - icon_size) // 2, icon_size, icon_size)
            icon.paint(painter, rect)
        painter.end()
        return pix

    def _update_preview_poster(self, pix: Optional[QPixmap]) -> None:
        if pix and not pix.isNull():
            w, h = 140, 210
            scaled = pix.scaled(
                w,
                h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            target = QPixmap(w, h)
            target.fill(Qt.GlobalColor.transparent)
            painter = QPainter(target)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(0, 0, w, h, 6, 6)
            painter.setClipPath(path)
            crop_x = max(0, (scaled.width() - w) // 2)
            crop_y = max(0, (scaled.height() - h) // 2)
            painter.drawPixmap(0, 0, scaled, crop_x, crop_y, w, h)
            painter.end()
            self.preview_poster_lbl.setPixmap(target)
        else:
            self.preview_poster_lbl.setPixmap(self._create_placeholder_pixmap(140, 210))

    def _on_candidate_row_changed(self, row: int) -> None:
        if row < 0:
            self._update_preview(None)
            self.select_btn.setEnabled(False)
            self.tmdb_btn.setEnabled(False)
        else:
            data = self.selected_movie()
            self._update_preview(data)
            self.select_btn.setEnabled(data is not None)
            self.tmdb_btn.setEnabled(bool(data and data.get("url")))

    def _update_preview(self, data: Optional[Dict[str, Any]]) -> None:
        if not data:
            self.preview_title_lbl.setText("No movie selected")
            self.preview_sub_lbl.setText("")
            self.preview_year_badge.setText("")
            self.preview_year_badge.setVisible(False)
            self.preview_type_badge.setText("")
            self.preview_type_badge.setVisible(False)
            self.preview_overview_lbl.setText("Type a title to search TMDB movies and series.")
            self._update_preview_poster(None)
            self._current_url = ""
            return

        title = str(data.get("title", "")).strip() or "Untitled"
        year = str(data.get("year", "")).strip()
        m_type = str(data.get("media_type") or "movie").upper()
        overview = str(data.get("overview", "")).strip() or "No overview available for this title."
        tmdb_id = data.get("id") or data.get("tmdb_id")

        self.preview_title_lbl.setText(title)
        self.preview_sub_lbl.setText(f"TMDB ID: {tmdb_id}" if tmdb_id else "")

        if year:
            self.preview_year_badge.setText(year)
            self.preview_year_badge.setVisible(True)
        else:
            self.preview_year_badge.setVisible(False)

        if m_type:
            self.preview_type_badge.setText(m_type)
            self.preview_type_badge.setVisible(True)
        else:
            self.preview_type_badge.setVisible(False)

        self.preview_overview_lbl.setText(overview)
        self._current_url = str(data.get("url", ""))

        pix = self.get_poster_pixmap(int(tmdb_id)) if tmdb_id else None
        self._update_preview_poster(pix)

    # --------------------------------------------------------------------------
    # Selection & Keyboard Navigation
    # --------------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched == self.search_input and event.type() == QEvent.Type.KeyPress:
            key_event: QKeyEvent = event
            key = key_event.key()
            modifiers = key_event.modifiers()
            if modifiers & Qt.KeyboardModifier.AltModifier:
                if key == Qt.Key.Key_1:
                    self.set_search_mode("hybrid")
                    return True
                elif key == Qt.Key.Key_2:
                    self.set_search_mode("cache_only")
                    return True
                elif key == Qt.Key.Key_3:
                    self.set_search_mode("live_only")
                    return True
            if key == Qt.Key.Key_Up:
                cur = self.candidate_list.currentRow()
                if cur > 0:
                    self.candidate_list.setCurrentRow(cur - 1)
                return True
            elif key == Qt.Key.Key_Down:
                cur = self.candidate_list.currentRow()
                if cur < self.candidate_list.count() - 1:
                    self.candidate_list.setCurrentRow(cur + 1)
                return True
            elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                self.candidate_list.keyPressEvent(key_event)
                return True
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._on_commit_selection()
                return True
            elif key == Qt.Key.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            if event.key() == Qt.Key.Key_1:
                self.set_search_mode("hybrid")
                return
            elif event.key() == Qt.Key.Key_2:
                self.set_search_mode("cache_only")
                return
            elif event.key() == Qt.Key.Key_3:
                self.set_search_mode("live_only")
                return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key() == Qt.Key.Key_O:
            self._open_in_browser()
            return
        super().keyPressEvent(event)

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        self._on_commit_selection()

    def _on_commit_selection(self) -> None:
        selected = self.selected_movie()
        if selected:
            # Phase 1: Synchronous save to SQLite cache on selection confirmation
            if self._client:
                try:
                    to_save = dict(selected)
                    if "id" not in to_save and "tmdb_id" in to_save:
                        to_save["id"] = to_save["tmdb_id"]
                    if "id" in to_save and to_save["id"] is not None:
                        self._client.save_movie(to_save)
                except Exception as err:
                    logger.debug("Failed Phase 1 save_movie on selection: %s", err)
            self.movieChosen.emit(selected)
            self.accept()

    def _open_in_browser(self) -> None:
        if self._current_url:
            QDesktopServices.openUrl(QUrl(self._current_url))

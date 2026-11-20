"""actress_manager_dialog.py — Redesigned Rich Actress & Identity Hub.

Provides a unified, visual management experience:
  - Master-detail split layout with spreadsheet table and detail inspector drawer.
  - Portrait photo thumbnails with rounded avatars and smooth caching.
  - Single-click Favorite pinning and tagging taxonomy with filter pills.
  - Detail drawer with high-res portrait, biography, calculated age/birthday, tags, and 1-click TMDB link.
  - Background async TMDB batch enrichment engine.
  - Two-tier staging: changes are highlighted in the UI and committed atomically only on 'Save Changes'.
"""

from __future__ import annotations

import copy
import datetime
import logging
import os
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPixmap, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import tmdb
from control_plane import ControlPlaneError, NotFoundError, op_codebook_add, op_codebook_delete, op_codebook_edit
from dispatcher import dispatch, gui_context
from ui.dialogs.tmdb_import_dialog import TmdbImportDialog
from ui.tmdb_worker import TmdbEnrichmentWorker
from design_system import DSButton, clamp_dialog_to_screen
from design_system.components.input import DSSearchInput
from design_system.icons import get_icon
from design_system.tokens import active_tokens, SpatialTokens

logger = logging.getLogger(__name__)


def _create_avatar_icon(name: str, width: int = 32, height: int = 42) -> QIcon:
    """Create a crisp initials placeholder icon (or a silhouette when there are none)."""
    tokens = active_tokens()
    pix = QPixmap(width, height)
    pix.fill(QColor(tokens.BG_INSET))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    initials = "".join([part[0].upper() for part in name.split() if part])[:2]
    if not initials:
        glyph = get_icon("user", color_override=tokens.TEXT_MUTED, size=20)
        glyph.paint(painter, QRect((width - 20) // 2, (height - 20) // 2, 20, 20))
        painter.end()
        return QIcon(pix)

    painter.setPen(QColor(tokens.TEXT_SECONDARY))
    font = QFont()
    font.setPixelSize(12)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, initials)
    painter.end()
    return QIcon(pix)


def _load_portrait_icon(
    data: Dict[str, Any],
    tmdb_cache=None,
    width: int = 36,
    height: int = 46,
    tmdb_client=None,
    name: str = "",
) -> QIcon:
    """Attempt to load a local portrait or thumbnail for the actress table."""
    tid = data.get("tmdb_id")
    local_photo = data.get("local_photo")

    candidates = []
    if local_photo and os.path.exists(local_photo):
        candidates.append(local_photo)
    if tid:
        # Prefer pre-scaled thumbnails for the table: they decode faster and keep
        # the open/filter path cheap even with cold file caches.
        thumb_dir = tmdb_client.thumbnail_dir() if tmdb_client else tmdb.thumbnail_dir()
        photo_dir = tmdb_client.photo_dir if tmdb_client else tmdb.default_photo_dir()
        candidates.append(os.path.join(thumb_dir, f"tmdb_{tid}.jpg"))
        candidates.append(os.path.join(photo_dir, f"tmdb_{tid}.jpg"))

    if not candidates and tmdb_cache and tid:
        try:
            cached_rec = tmdb_cache.find_by_id(int(tid))
            if cached_rec and cached_rec.get("local_photo"):
                if os.path.exists(cached_rec["local_photo"]):
                    candidates.append(cached_rec["local_photo"])
        except Exception:
            pass

    for path in candidates:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            pix = QPixmap(path)
            if not pix.isNull():
                scaled = pix.scaled(
                    width,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                rect_x = max(0, (scaled.width() - width) // 2)
                rect_y = max(0, (scaled.height() - height) // 2)
                cropped = scaled.copy(rect_x, rect_y, width, height)

                target = QPixmap(width, height)
                target.fill(Qt.GlobalColor.transparent)
                p = QPainter(target)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                path_obj = QPainterPath()
                path_obj.addRoundedRect(0, 0, width, height, SpatialTokens.RADIUS_MD, SpatialTokens.RADIUS_MD)
                p.setClipPath(path_obj)
                p.drawPixmap(0, 0, cropped)
                p.end()
                return QIcon(target)

    return _create_avatar_icon(name or data.get("name", ""), width, height)


def _load_large_portrait_pixmap(
    data: Dict[str, Any], tmdb_cache=None, width: int = 160, height: int = 220, tmdb_client=None
) -> QPixmap:
    """Load high-res portrait for the detail drawer with rounded corners."""
    tid = data.get("tmdb_id")
    local_photo = data.get("local_photo")

    candidates = []
    if local_photo and os.path.exists(local_photo):
        candidates.append(local_photo)
    if tid:
        photo_dir = tmdb_client.photo_dir if tmdb_client else tmdb.default_photo_dir()
        candidates.append(os.path.join(photo_dir, f"tmdb_{tid}.jpg"))

    if not candidates and tmdb_cache and tid:
        try:
            cached_rec = tmdb_cache.find_by_id(int(tid))
            if cached_rec and cached_rec.get("local_photo") and os.path.exists(cached_rec["local_photo"]):
                candidates.append(cached_rec["local_photo"])
        except Exception:
            pass

    for path in candidates:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            pix = QPixmap(path)
            if not pix.isNull():
                scaled = pix.scaled(
                    width,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                rect_x = max(0, (scaled.width() - width) // 2)
                rect_y = max(0, (scaled.height() - height) // 2)
                cropped = scaled.copy(rect_x, rect_y, width, height)

                target = QPixmap(width, height)
                target.fill(Qt.GlobalColor.transparent)
                p = QPainter(target)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                path_obj = QPainterPath()
                path_obj.addRoundedRect(0, 0, width, height, 8, 8)
                p.setClipPath(path_obj)
                p.drawPixmap(0, 0, cropped)
                p.end()
                return target

    # Placeholder: silhouette plus caption, never bare text in an empty frame.
    tokens = active_tokens()
    pix = QPixmap(width, height)
    pix.fill(QColor(tokens.BG_INSET))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    glyph_px = 48
    glyph = get_icon("user", color_override=tokens.TEXT_MUTED, size=glyph_px)
    glyph.paint(p, QRect((width - glyph_px) // 2, height // 2 - glyph_px - 8, glyph_px, glyph_px))
    p.setPen(QColor(tokens.TEXT_MUTED))
    font = QFont()
    font.setPixelSize(12)
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRect(0, height // 2 + 8, width, 20), Qt.AlignmentFlag.AlignCenter, "No Portrait")
    p.end()
    return pix


def _calculate_age(birthday_str: Optional[str]) -> str:
    """Format birthday and age string (e.g. '1986-01-05 (40 yrs)')."""
    if not birthday_str:
        return ""
    try:
        bday = datetime.date.fromisoformat(birthday_str.strip())
        today = datetime.date.today()
        age = today.year - bday.year - ((today.month, today.day) < (bday.month, bday.day))
        return f"{birthday_str} ({age} yrs)"
    except Exception:
        return birthday_str


# -------------------------------------------------- Sub-Dialogs ---


class ManualAddActressDialog(QDialog):
    """Clean dialog for adding an actress manually (offline / non-TMDB)."""

    def __init__(
        self,
        suggested_code: str,
        existing_names: List[str],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Add cast member")
        self.setFixedWidth(400)
        self.existing_names = [n.casefold() for n in existing_names]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Full name (e.g. Scarlett Johansson)")
        form_layout.addRow("Name:", self.name_edit)

        self.code_edit = QLineEdit()
        self.code_edit.setText(suggested_code)
        self.code_edit.setPlaceholderText("Performer code (e.g. HN45)")
        form_layout.addRow("Code:", self.code_edit)

        self.aliases_edit = QLineEdit()
        self.aliases_edit.setPlaceholderText("Optional: comma-separated aliases")
        form_layout.addRow("Aliases:", self.aliases_edit)

        layout.addLayout(form_layout)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        footer.addWidget(DSButton("Cancel", callback=self.reject))
        footer.addWidget(
            DSButton("Add cast member", variant="primary", icon_name="plus", callback=self._validate_and_accept)
        )
        layout.addLayout(footer)

    def _validate_and_accept(self) -> None:
        name = self.name_edit.text().strip()
        code = self.code_edit.text().strip().upper()
        if not name:
            QMessageBox.warning(self, "Validation Error", "Name is required.")
            self.name_edit.setFocus()
            return
        if not code:
            QMessageBox.warning(self, "Validation Error", "Code is required.")
            self.code_edit.setFocus()
            return
        if name.casefold() in self.existing_names:
            QMessageBox.warning(self, "Duplicate name", f"'{name}' is already in the cast directory.")
            self.name_edit.setFocus()
            return

        self.accept()

    def get_data(self) -> Dict[str, Any]:
        aliases = [a.strip() for a in self.aliases_edit.text().split(",") if a.strip()]
        return {
            "name": self.name_edit.text().strip(),
            "code": self.code_edit.text().strip().upper(),
            "aliases": aliases,
        }


class EditAliasesDialog(QDialog):
    """Dialog for editing an actress's code and aliases."""

    def __init__(
        self,
        name: str,
        current_code: str,
        current_aliases: List[str],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Edit cast member — {name}")
        self.setFixedWidth(440)
        self.actress_name = name

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)

        name_display = QLabel(name)
        name_font = name_display.font()
        name_font.setBold(True)
        name_display.setFont(name_font)
        form_layout.addRow("Name:", name_display)

        self.code_edit = QLineEdit()
        self.code_edit.setText(current_code)
        form_layout.addRow("Code:", self.code_edit)

        self.aliases_edit = QLineEdit()
        self.aliases_edit.setText(", ".join(current_aliases))
        self.aliases_edit.setPlaceholderText("Comma-separated aliases")
        form_layout.addRow("Aliases:", self.aliases_edit)

        layout.addLayout(form_layout)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        footer.addWidget(DSButton("Cancel", callback=self.reject))
        footer.addWidget(DSButton("Save", variant="primary", icon_name="check", callback=self._validate_and_accept))
        layout.addLayout(footer)

    def _validate_and_accept(self) -> None:
        code = self.code_edit.text().strip().upper()
        if not code:
            QMessageBox.warning(self, "Validation Error", "Code cannot be empty.")
            self.code_edit.setFocus()
            return
        self.accept()

    def get_data(self) -> Dict[str, Any]:
        aliases = [a.strip() for a in self.aliases_edit.text().split(",") if a.strip()]
        return {
            "code": self.code_edit.text().strip().upper(),
            "aliases": aliases,
        }


# -------------------------------------------------- Manage Actresses Dialog ---


class ManageActressesDialog(QDialog):
    """Central management window for viewing, adding, editing, and deleting actresses."""

    def __init__(
        self,
        heroine_data: Dict[str, Dict[str, Any]],
        parent: Optional[QWidget] = None,
        tmdb_cache: Any = None,
        actress_repo: Any = None,
        embedded: bool = False,
        *,
        plane: Any,
        instance_id: Optional[str] = None,
    ):
        super().__init__(parent)
        self.embedded = embedded
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        else:
            self.setWindowTitle("Cast directory")
            self.setMinimumSize(860, 500)
            self.resize(1060, 680)

        self.tmdb_cache = tmdb_cache
        self.actress_repo = actress_repo or (getattr(parent, "actress_repo", None) if parent else None)
        self.tmdb_client = getattr(parent, "tmdb_client", None) or tmdb.get_default_client()
        # The plane is required: Save routes through plane ops only. There
        # is no repository-direct save path anymore.
        self.plane = plane
        self.instance_id = instance_id

        # Staging: Deep copy working data so Cancel discards everything safely
        self._original_data = copy.deepcopy(heroine_data or {})
        self.heroine_data: Dict[str, Dict[str, Any]] = copy.deepcopy(heroine_data or {})
        self._staged_new: Set[str] = set()

        # Filters state
        self.active_filter_tag: Optional[str] = None
        self.filter_only_favorites: bool = False
        self.selected_actress_name: Optional[str] = None

        # Deferred portrait pipeline: opening/filtering never decodes photos
        # synchronously — cached icons apply instantly, the rest stream in.
        self._icon_cache: Dict[str, QIcon] = {}
        self._pending_icons: List[Any] = []
        self._populate_generation = 0
        self._drawer_pix_cache: Dict[Any, QPixmap] = {}

        self._build_ui()
        self.populate_table()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not getattr(self, "embedded", False) and not getattr(self, "_clamped_once", False):
            self._clamped_once = True
            clamp_dialog_to_screen(self, target_size=QSize(1060, 680))

    def _build_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        if getattr(self, "embedded", False):
            main_layout.setContentsMargins(0, 0, 0, 0)
        else:
            main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # 1. Top Bar: Search, Quick Filter Pills, and Count Badge
        top_bar = QHBoxLayout()
        top_bar.setSpacing(10)

        self.filter_edit = DSSearchInput()
        self.filter_edit.setObjectName("PillSearch")
        self.filter_edit.setPlaceholderText("Filter by name, code, alias, or tag…")
        self.filter_edit.textChanged.connect(self.filter_rows)
        top_bar.addWidget(self.filter_edit, 1)

        # Filter Pills container
        self.pills_layout = QHBoxLayout()
        self.pills_layout.setSpacing(6)

        self.pill_all = QPushButton("All")
        self.pill_all.setCheckable(True)
        self.pill_all.setProperty("class", "filter-pill")
        self.pill_all.setChecked(True)
        self.pill_all.clicked.connect(lambda: self._set_filter_tag(None, favorites_only=False))
        self.pills_layout.addWidget(self.pill_all)

        self.pill_fav = QPushButton("Favorites")
        self.pill_fav.setCheckable(True)
        self.pill_fav.setProperty("class", "filter-pill")
        self.pill_fav.setProperty("goldText", "true")
        self.pill_fav.setIcon(get_icon("star", color_override=active_tokens().ACCENT_WARNING))
        self.pill_fav.clicked.connect(lambda: self._set_filter_tag(None, favorites_only=True))
        self.pills_layout.addWidget(self.pill_fav)

        top_bar.addLayout(self.pills_layout)

        self.count_badge = QLabel("0 cast members")
        self.count_badge.setObjectName("SelectionCountPill")
        top_bar.addWidget(self.count_badge)

        main_layout.addLayout(top_bar)

        # 2. Master-Detail Splitter
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        main_layout.addWidget(self.splitter, 1)

        # Left: Table Container
        table_container = QWidget()
        table_layout = QVBoxLayout(table_container)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.setSpacing(6)

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["Photo", "Name", "Code", "Aliases", "Tags", "Status"])
        self.table.setIconSize(QSize(36, 46))
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(50)
        self.table.verticalHeader().setVisible(False)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 56)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)

        self.table.itemDoubleClicked.connect(self.edit_selected_actress)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        table_layout.addWidget(self.table)
        self.splitter.addWidget(table_container)

        # Right: Detail Inspector Drawer
        self.drawer_widget = self._build_detail_drawer()
        self.splitter.addWidget(self.drawer_widget)
        self.splitter.setSizes([680, 360])

        # 3. Action Toolbar
        action_bar = QHBoxLayout()
        action_bar.setSpacing(8)

        # Creation actions (secondary per AGENTS-DESIGN.md: only Save Changes is blue)
        self.add_tmdb_btn = DSButton(
            "Add from TMDB…",
            icon_name="sparkles",
            callback=self.open_tmdb_import_dialog,
        )
        action_bar.addWidget(self.add_tmdb_btn)

        self.add_manual_btn = DSButton("Add manually…", icon_name="plus", callback=self.add_manually)
        action_bar.addWidget(self.add_manual_btn)

        # Batch TMDB enrichment
        self.enrich_tmdb_btn = DSButton(
            "Update from TMDB…", icon_name="refresh", callback=self.run_batch_tmdb_enrichment
        )
        self.enrich_tmdb_btn.setToolTip("Backfill photos, bios, birthdays, and popularity from TMDB")
        action_bar.addWidget(self.enrich_tmdb_btn)

        # Separator between creation and contextual row actions
        sep = QFrame()
        sep.setProperty("class", "v-divider")
        sep.setFixedWidth(1)
        action_bar.addWidget(sep)

        self.edit_btn = DSButton("Edit aliases…", icon_name="pencil", callback=self.edit_selected_actress)
        self.edit_btn.setEnabled(False)
        action_bar.addWidget(self.edit_btn)

        self.delete_btn = DSButton(
            "Delete selected",
            variant="danger",
            icon_name="trash",
            callback=self.delete_selected_actresses,
        )
        self.delete_btn.setEnabled(False)
        action_bar.addWidget(self.delete_btn)

        action_bar.addStretch(1)
        main_layout.addLayout(action_bar)

        # 4. Footer Dialog Buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.status_msg_label = QLabel("")
        footer.addWidget(self.status_msg_label)

        footer.addStretch(1)

        self.cancel_btn = DSButton("Cancel", callback=self.reject)
        footer.addWidget(self.cancel_btn)

        self.save_btn = DSButton("Save changes", variant="commit", icon_name="check", callback=self.accept)
        footer.addWidget(self.save_btn)

        main_layout.addLayout(footer)

    def _build_detail_drawer(self) -> QWidget:
        """Constructs the master-detail inspector drawer widget."""
        drawer = QFrame()
        drawer.setObjectName("DetailDrawer")
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(14, 8, 10, 8)
        layout.setSpacing(10)

        # Top Photo & Primary Identity Header
        header_layout = QHBoxLayout()
        header_layout.setSpacing(12)

        self.drawer_photo_label = QLabel()
        self.drawer_photo_label.setObjectName("DrawerPhoto")
        self.drawer_photo_label.setFixedSize(130, 180)
        self.drawer_photo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(self.drawer_photo_label)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(6)

        self.drawer_name_label = QLabel("Select a cast member")
        self.drawer_name_label.setObjectName("DrawerName")
        self.drawer_name_label.setWordWrap(True)
        info_layout.addWidget(self.drawer_name_label)

        self.drawer_code_badge = QLabel("")
        self.drawer_code_badge.setProperty("class", "badge-pill badge-info")
        self.drawer_code_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drawer_code_badge.setMaximumWidth(120)
        self.drawer_code_badge.setFixedHeight(22)
        info_layout.addWidget(self.drawer_code_badge)

        self.drawer_fav_btn = DSButton(
            "Mark favorite", variant="ghost", size="sm", icon_name="star", callback=self._toggle_current_favorite
        )
        self.drawer_fav_btn.setCheckable(True)
        info_layout.addWidget(self.drawer_fav_btn)

        self.drawer_link_btn = DSButton(
            "Link with TMDB…", size="sm", icon_name="link", callback=self._link_current_with_tmdb
        )
        info_layout.addWidget(self.drawer_link_btn)

        info_layout.addStretch(1)
        header_layout.addLayout(info_layout)
        layout.addLayout(header_layout)

        # Tags Section
        tags_header_layout = QHBoxLayout()
        tags_label = QLabel("Tags")
        tags_label.setProperty("class", "field-label")
        tags_header_layout.addWidget(tags_label)
        tags_header_layout.addStretch(1)
        self.drawer_add_tag_btn = DSButton("Add tag", size="sm", icon_name="tag", callback=self._prompt_add_tag)
        tags_header_layout.addWidget(self.drawer_add_tag_btn)
        layout.addLayout(tags_header_layout)

        self.drawer_tags_label = QLabel("No tags")
        self.drawer_tags_label.setObjectName("DrawerTags")
        self.drawer_tags_label.setWordWrap(True)
        layout.addWidget(self.drawer_tags_label)

        # Metadata Details (Birthday, Place, Popularity)
        self.drawer_meta_label = QLabel("")
        self.drawer_meta_label.setObjectName("DrawerMeta")
        self.drawer_meta_label.setWordWrap(True)
        layout.addWidget(self.drawer_meta_label)

        # Scrollable Biography
        bio_label = QLabel("Biography")
        bio_label.setProperty("class", "field-label")
        layout.addWidget(bio_label)
        self.drawer_bio_text = QTextEdit()
        self.drawer_bio_text.setObjectName("DrawerBio")
        self.drawer_bio_text.setReadOnly(True)
        self.drawer_bio_text.setPlaceholderText("No biography available.")
        layout.addWidget(self.drawer_bio_text, 1)

        scroll = QScrollArea()
        scroll.setObjectName("DetailDrawerScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(drawer)
        return scroll

    def _set_filter_tag(self, tag: Optional[str], favorites_only: bool = False) -> None:
        """Sets active filter pill and refreshes table."""
        self.active_filter_tag = tag
        self.filter_only_favorites = favorites_only

        self.pill_all.setChecked(not favorites_only and tag is None)
        self.pill_fav.setChecked(favorites_only)

        for btn in getattr(self, "_dynamic_tag_pills", []):
            btn.setChecked(btn.text() == tag)

        self.populate_table()

    def _update_filter_pills(self) -> None:
        """Re-scans unique tags across all heroines and populates pill buttons."""
        if not hasattr(self, "_dynamic_tag_pills"):
            self._dynamic_tag_pills = []

        for btn in self._dynamic_tag_pills:
            self.pills_layout.removeWidget(btn)
            btn.deleteLater()
        self._dynamic_tag_pills.clear()

        # Extract unique tags
        unique_tags = set()
        for data in self.heroine_data.values():
            for t in data.get("tags") or []:
                if t and str(t).strip():
                    unique_tags.add(str(t).strip())

        for tag in sorted(unique_tags)[:6]:  # Limit top 6 tags in pill bar
            pill = QPushButton(tag)
            pill.setProperty("class", "filter-pill")
            pill.setCheckable(True)
            pill.setChecked(self.active_filter_tag == tag)
            pill.clicked.connect(lambda checked, t=tag: self._set_filter_tag(t if checked else None, False))
            self.pills_layout.addWidget(pill)
            self._dynamic_tag_pills.append(pill)

    def _on_table_selection_changed(self) -> None:
        """Dynamically enable/disable row actions, update count, and populate detail drawer."""
        selected_rows = (
            sorted(list(set(index.row() for index in self.table.selectionModel().selectedRows())))
            if self.table.selectionModel()
            else []
        )
        sel_count = len(selected_rows)
        total_count = self.table.rowCount()

        self.edit_btn.setEnabled(sel_count == 1)
        self.delete_btn.setEnabled(sel_count > 0)

        if sel_count > 0:
            self.count_badge.setText(f"{sel_count} of {total_count} selected")
            row = selected_rows[0]
            name_item = self.table.item(row, 1)
            if name_item:
                self.selected_actress_name = name_item.text()
                self._populate_drawer_for_actress(self.selected_actress_name)
        else:
            self.count_badge.setText(f"{total_count} cast members")
            self.selected_actress_name = None
            self._clear_drawer()

    def _clear_drawer(self) -> None:
        """Clears inspector drawer when no row is selected."""
        self.drawer_photo_label.setPixmap(QPixmap())
        self.drawer_name_label.setText("Select a cast member")
        if hasattr(self, "drawer_code_badge"):
            self.drawer_code_badge.setVisible(False)
        self.drawer_code_badge.setText("")
        self.drawer_code_badge.setVisible(False)
        self.drawer_fav_btn.setChecked(False)
        self._refresh_fav_button()
        self.drawer_fav_btn.setEnabled(False)
        self.drawer_link_btn.setEnabled(False)
        self.drawer_add_tag_btn.setEnabled(False)
        self.drawer_tags_label.setText("")
        self.drawer_meta_label.setText("")
        self.drawer_bio_text.clear()

    def _refresh_fav_button(self) -> None:
        """Sync the drawer favorite toggle (text + gold star) with its checked state."""
        tokens = active_tokens()
        checked = self.drawer_fav_btn.isChecked()
        self.drawer_fav_btn.setText("Favorited" if checked else "Mark favorite")
        self.drawer_fav_btn.set_vector_icon("star", color_override=tokens.ACCENT_WARNING if checked else None)

    def _populate_drawer_for_actress(self, name: str) -> None:
        """Fills inspector drawer with complete metadata for the selected actress."""
        data = self.heroine_data.get(name)
        if not data:
            self._clear_drawer()
            return

        self.drawer_fav_btn.setEnabled(True)
        self.drawer_link_btn.setEnabled(True)
        self.drawer_add_tag_btn.setEnabled(True)

        self.drawer_name_label.setText(name)
        code = data.get("code", "")
        self.drawer_code_badge.setVisible(bool(code))
        self.drawer_code_badge.setText(code)

        is_fav = bool(data.get("is_favorite", False))
        self.drawer_fav_btn.setChecked(is_fav)
        self._refresh_fav_button()

        # High-res Portrait (cached per actress; invalidated when photo metadata changes)
        cache_key = (name, data.get("local_photo"), data.get("tmdb_id"))
        pix = self._drawer_pix_cache.get(cache_key)
        if pix is None:
            if len(self._drawer_pix_cache) > 256:
                self._drawer_pix_cache.clear()
            pix = _load_large_portrait_pixmap(
                data, self.tmdb_cache, width=130, height=180, tmdb_client=self.tmdb_client
            )
            self._drawer_pix_cache[cache_key] = pix
        self.drawer_photo_label.setPixmap(pix)

        # Tags
        tags = data.get("tags") or []
        if tags:
            self.drawer_tags_label.setText("  ".join(f"[{t}]" for t in tags))
        else:
            self.drawer_tags_label.setText("No tags assigned (use Add Tag)")

        # TMDB Metadata
        meta_lines = []
        birthday = data.get("birthday")
        if birthday:
            meta_lines.append(f"<b>Born:</b> {_calculate_age(birthday)}")
        place = data.get("place_of_birth")
        if place:
            meta_lines.append(f"<b>Place:</b> {place}")
        popularity = data.get("popularity")
        if popularity:
            meta_lines.append(f"<b>Popularity:</b> {popularity:.1f}")
        tid = data.get("tmdb_id")
        if tid:
            meta_lines.append(f"<b>TMDB ID:</b> #{tid}")

        self.drawer_meta_label.setText("<br>".join(meta_lines) if meta_lines else "<i>No TMDB bio data yet.</i>")
        self.drawer_bio_text.setPlainText(data.get("biography") or "")

    def _toggle_current_favorite(self) -> None:
        """Toggles favorite status of the currently selected actress in the drawer."""
        if not self.selected_actress_name:
            return
        name = self.selected_actress_name
        data = self.heroine_data.get(name)
        if not data:
            return

        new_fav = not bool(data.get("is_favorite", False))
        data["is_favorite"] = new_fav
        self._populate_drawer_for_actress(name)
        self.populate_table()

    def _prompt_add_tag(self) -> None:
        """Prompts user to add a tag to the selected actress."""
        if not self.selected_actress_name:
            return
        name = self.selected_actress_name
        data = self.heroine_data.get(name)
        if not data:
            return

        tag, ok = QInputDialog.getText(self, f"Add Tag — {name}", "Tag name (e.g. Tollywood, Bollywood, Lead):")
        if ok and tag.strip():
            clean_tag = tag.strip()
            tags = list(data.get("tags") or [])
            if clean_tag not in tags:
                tags.append(clean_tag)
                data["tags"] = tags
                self._populate_drawer_for_actress(name)
                self._update_filter_pills()
                self.populate_table()

    def _link_current_with_tmdb(self) -> None:
        """Opens TMDB import pre-filled with the current actress name."""
        if not self.selected_actress_name:
            return
        self.open_tmdb_import_dialog()

    def get_next_hn_code(self) -> str:
        """Find the next sequential HN<num> code."""
        max_num = 0
        for data in self.heroine_data.values():
            code = data.get("code", "")
            if code.startswith("HN"):
                try:
                    num = int(code[2:])
                    max_num = max(max_num, num)
                except ValueError:
                    continue
        return f"HN{max_num + 1}"

    def refresh_from_repo(self) -> bool:
        """Reload the working set from the repository (e.g. after an external mutation).

        Only safe when the user has no staged edits — returns False and leaves
        everything untouched when the working set differs from the original, so
        an external change can never stomp in-progress work.
        """
        if self.actress_repo is None:
            return False
        if self.heroine_data != self._original_data:
            return False
        fresh = self.actress_repo.as_codebook_dict()
        self._original_data = copy.deepcopy(fresh)
        self.heroine_data = copy.deepcopy(fresh)
        self._staged_new.clear()
        self.populate_table()
        return True

    def populate_table(self) -> None:
        """Populate the table with heroine entries matching search and pill filters."""
        previous_selected = self.selected_actress_name
        tokens = active_tokens()
        pending_icons: List[Any] = []
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        filter_text = self.filter_edit.text().strip().lower()

        sorted_names = sorted(
            self.heroine_data.keys(),
            key=lambda s: (not bool(self.heroine_data[s].get("is_favorite", False)), s.casefold()),
        )

        for name in sorted_names:
            data = self.heroine_data[name]
            code = data.get("code", "")
            raw_aliases = data.get("aliases", [])
            if isinstance(raw_aliases, str):
                raw_aliases = [raw_aliases]
            aliases_str = ", ".join(str(a) for a in raw_aliases if a)
            tags = data.get("tags") or []
            tags_str = ", ".join(tags)
            is_fav = bool(data.get("is_favorite", False))

            # 1. Favorites filter
            if self.filter_only_favorites and not is_fav:
                continue

            # 2. Tag pill filter
            if self.active_filter_tag and self.active_filter_tag not in tags:
                continue

            # 3. Text search filter
            if filter_text:
                haystack = f"{name} {code} {aliases_str} {tags_str}".lower()
                if filter_text not in haystack:
                    continue

            row = self.table.rowCount()
            self.table.insertRow(row)

            # Col 0: Photo Icon (cached; uncached portraits stream in via _process_icon_batch)
            photo_item = QTableWidgetItem()
            photo_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            photo_item.setFlags(photo_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            cache_key = self._portrait_cache_key(name, data)
            cached_icon = self._icon_cache.get(cache_key)
            if cached_icon is not None:
                photo_item.setIcon(cached_icon)
            else:
                photo_item.setIcon(_create_avatar_icon(name, 36, 46))
                pending_icons.append((row, cache_key, data, name))
            self.table.setItem(row, 0, photo_item)

            # Col 1: Name (Kept exact for backwards compatibility with tests)
            name_item = QTableWidgetItem(name)
            name_font = name_item.font()
            name_font.setBold(True)
            name_item.setFont(name_font)
            if is_fav:
                name_item.setForeground(QColor(tokens.ACCENT_WARNING))
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 1, name_item)

            # Col 2: Code
            code_item = QTableWidgetItem(code)
            code_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            code_item.setFlags(code_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 2, code_item)

            # Col 3: Aliases
            aliases_item = QTableWidgetItem(aliases_str)
            aliases_item.setToolTip(aliases_str)
            aliases_item.setFlags(aliases_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 3, aliases_item)

            # Col 4: Tags
            tags_item = QTableWidgetItem(tags_str)
            tags_item.setToolTip(tags_str)
            tags_item.setFlags(tags_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 4, tags_item)

            # Col 5: Status / Favorite
            is_staged = name in self._staged_new
            tid = data.get("tmdb_id")
            status_icon = None
            if is_staged:
                status_str = "Staged (New)"
                color = QColor(tokens.ACCENT_COMMIT)
            elif is_fav:
                status_str = "Favorite"
                color = QColor(tokens.ACCENT_WARNING)
                status_icon = get_icon("star_filled", color_override=tokens.ACCENT_WARNING, size=14)
            elif tid:
                status_str = f"TMDB #{tid}"
                color = QColor(tokens.ACCENT_PRIMARY)
            else:
                status_str = "Manual"
                color = QColor(tokens.TEXT_MUTED)

            status_item = QTableWidgetItem(status_str)
            if status_icon is not None:
                status_item.setIcon(status_icon)
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setFlags(status_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            status_item.setForeground(color)
            self.table.setItem(row, 5, status_item)

        # Defer portrait decoding: rows render instantly with cached/placeholder
        # icons; real photos stream in a few per event-loop tick and are cached.
        self._populate_generation += 1
        self._pending_icons = pending_icons
        if pending_icons:
            generation = self._populate_generation
            QTimer.singleShot(0, lambda: self._process_icon_batch(generation))

        total = len(self.heroine_data)
        staged_count = len(self._staged_new)
        showing = self.table.rowCount()
        if staged_count > 0:
            self.count_badge.setText(f"Showing {showing} of {total} ({staged_count} newly added)")
        else:
            self.count_badge.setText(
                f"{showing} cast members" if showing == total else f"Showing {showing} of {total} cast"
            )

        self._update_filter_pills()
        self.table.blockSignals(False)

        # Restore selection if the previously selected actress is still in view
        if previous_selected:
            found = False
            for r in range(self.table.rowCount()):
                item = self.table.item(r, 1)
                if item and item.text() == previous_selected:
                    self.table.selectRow(r)
                    found = True
                    break
            if not found:
                self.selected_actress_name = None

        self._on_table_selection_changed()

    @staticmethod
    def _portrait_cache_key(name: str, data: Dict[str, Any]) -> str:
        """Identity key for cached portrait icons (changes when photo metadata changes)."""
        return f"{name}|{data.get('local_photo') or ''}|{data.get('tmdb_id') or ''}"

    def _process_icon_batch(self, generation: int) -> None:
        """Load the next batch of portrait icons off the critical path."""
        if generation != self._populate_generation:
            return
        try:
            table = self.table
        except RuntimeError:
            return  # dialog torn down with work still pending
        batch = self._pending_icons[:8]
        self._pending_icons = self._pending_icons[8:]
        for row, cache_key, data, name in batch:
            icon = self._icon_cache.get(cache_key)
            if icon is None:
                # F-077: same cap/eviction as _drawer_pix_cache — the icon
                # cache is appended on every populate_table and would
                # otherwise grow without bound across filter/open cycles.
                if len(self._icon_cache) > 256:
                    self._icon_cache.clear()
                icon = _load_portrait_icon(
                    data,
                    tmdb_cache=self.tmdb_cache,
                    tmdb_client=self.tmdb_client,
                    name=name,
                )
                self._icon_cache[cache_key] = icon
            item = table.item(row, 0)
            if item is not None:
                item.setIcon(icon)
        if self._pending_icons and generation == self._populate_generation:
            QTimer.singleShot(0, lambda: self._process_icon_batch(generation))

    def done(self, result: int) -> None:
        """Cancel any pending portrait work once the dialog is closing."""
        self._populate_generation += 1
        self._pending_icons = []
        super().done(result)

    def _set_status_msg(self, text: str) -> None:
        """Show a success message in the hub footer."""
        self.status_msg_label.setText(text)
        self.status_msg_label.setProperty("status", "success")
        self.status_msg_label.style().unpolish(self.status_msg_label)
        self.status_msg_label.style().polish(self.status_msg_label)

    def filter_rows(self) -> None:
        self.populate_table()

    def _apply_enrichment_update(self, model) -> None:
        """Sync one TMDB enrichment result into the in-memory working set.

        The enriched model carries in-memory-only keys (``revision``,
        ``biography``, ``imdb_id``, ``birthday``, ...) that the detail drawer
        reads from ``heroine_data`` — they are never stripped. They are
        mirrored into ``_original_data`` too: enrichment is not user-staged
        editing, so it must not trip the dirty check in
        :meth:`refresh_from_repo` (a permanently-True dirty check made every
        remote codebook refresh toast "kept your edits" and nagged on close).
        """
        name = model.canonical_name
        if name in self.heroine_data:
            self.heroine_data[name].update(model.to_dict())
            self._original_data.setdefault(name, {}).update(model.to_dict())

    def run_batch_tmdb_enrichment(self) -> None:
        """Spawns background worker to backfill photos, bios, and birthdays from TMDB."""
        if not self.tmdb_client.has_token():
            QMessageBox.warning(
                self, "TMDB Access Required", "Please configure a TMDB Read Token or Worker URL in Settings first."
            )
            return

        # Prepare progress modal dialog
        prog_dialog = QDialog(self)
        prog_dialog.setWindowTitle("Updating cast details from TMDB")
        prog_dialog.setFixedWidth(440)
        prog_layout = QVBoxLayout(prog_dialog)
        prog_layout.setContentsMargins(20, 18, 20, 18)
        prog_layout.setSpacing(10)

        label = QLabel("Scanning actresses with TMDB profiles...")
        label.setWordWrap(True)
        label.setProperty("class", "hint-label")
        prog_layout.addWidget(label)

        pbar = QProgressBar()
        pbar.setRange(0, 100)
        prog_layout.addWidget(pbar)

        cancel_row = QHBoxLayout()
        cancel_row.addStretch(1)
        cancel_btn = DSButton("Cancel")
        cancel_row.addWidget(cancel_btn)
        prog_layout.addLayout(cancel_row)

        # Worker initialization
        worker = TmdbEnrichmentWorker(
            actress_repo=self.actress_repo,
            tmdb_client=self.tmdb_client,
            only_missing=True,
            parent=self,
            plane=self.plane,
        )

        def _on_progress(current: int, total: int, name: str):
            pbar.setMaximum(total)
            pbar.setValue(current)
            label.setText(f"Enriching ({current}/{total}): <b>{name}</b>...")

        def _on_updated(model):
            # Sync to local in-memory staging dict
            self._apply_enrichment_update(model)

        def _on_finished(success: int, errors: int):
            prog_dialog.accept()
            self.populate_table()
            self._set_status_msg(f"Enriched {success} actress(es) from TMDB.")
            QMessageBox.information(
                self,
                "Enrichment Complete",
                f"Successfully enriched {success} actresses from TMDB.\n({errors} skipped or failed)",
            )

        cancel_btn.clicked.connect(worker.cancel)
        worker.progress.connect(_on_progress)
        worker.actress_updated.connect(_on_updated)
        worker.finished_summary.connect(_on_finished)

        worker.start()
        prog_dialog.exec()

    def open_tmdb_import_dialog(self) -> None:
        """Open the TMDB Search & Import modal dialog."""
        dlg = TmdbImportDialog(
            parent=self,
            tmdb_cache=self.tmdb_cache,
            existing_heroines=self.heroine_data,
            tmdb_client=self.tmdb_client,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        imported = dlg.imported_actresses
        if not imported:
            return

        added_count = 0
        updated_count = 0

        for item in imported:
            name = item["name"]
            tid = item.get("tmdb_id")

            existing_key = None
            for key, data in self.heroine_data.items():
                if key.casefold() == name.casefold():
                    existing_key = key
                    break
                try:
                    if tid is not None and int(data.get("tmdb_id", 0)) == int(tid):
                        existing_key = key
                        break
                except (ValueError, TypeError):
                    pass

            target_key = existing_key or name
            old_entry = self.heroine_data.get(target_key, {})

            merged_aliases = list(old_entry.get("aliases") or [])
            for alias in item.get("aliases") or []:
                if alias and alias.casefold() != target_key.casefold():
                    if not any(alias.casefold() == a.casefold() for a in merged_aliases):
                        merged_aliases.append(alias)

            entry = copy.deepcopy(old_entry)
            entry.update(
                {
                    "code": item.get("code") or f"TMDB{tid}",
                    "tmdb_id": tid,
                    "aliases": merged_aliases,
                }
            )
            for opt_field in (
                "profile_path",
                "local_photo",
                "known_for",
                "biography",
                "birthday",
                "place_of_birth",
                "popularity",
            ):
                if item.get(opt_field):
                    entry[opt_field] = item[opt_field]

            if target_key not in self.heroine_data:
                self._staged_new.add(target_key)
                added_count += 1
            else:
                updated_count += 1

            self.heroine_data[target_key] = entry

        self.populate_table()
        msg_parts = []
        if added_count:
            msg_parts.append(f"{added_count} added")
        if updated_count:
            msg_parts.append(f"{updated_count} updated")
        summary_str = f"Imported from TMDB: {', '.join(msg_parts)}."
        self._set_status_msg(summary_str)

    def add_manually(self) -> None:
        suggested_code = self.get_next_hn_code()
        dlg = ManualAddActressDialog(
            suggested_code=suggested_code,
            existing_names=list(self.heroine_data.keys()),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        data = dlg.get_data()
        name = data["name"]
        entry = {
            "code": data["code"],
            "aliases": data["aliases"],
        }
        self.heroine_data[name] = entry
        self._staged_new.add(name)
        self.populate_table()
        self._set_status_msg(f"Manually added '{name}'.")

    def edit_selected_actress(self) -> None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            QMessageBox.information(self, "Edit Actress", "Please select an actress row to edit.")
            return

        row = selected_rows[0].row()
        name_item = self.table.item(row, 1)
        if not name_item:
            return
        name = name_item.text()
        current_data = self.heroine_data.get(name, {})
        current_code = current_data.get("code", "")
        current_aliases = current_data.get("aliases", [])
        if isinstance(current_aliases, str):
            current_aliases = [current_aliases]

        dlg = EditAliasesDialog(
            name=name,
            current_code=current_code,
            current_aliases=current_aliases,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        updated = dlg.get_data()
        self.heroine_data[name]["code"] = updated["code"]
        self.heroine_data[name]["aliases"] = updated["aliases"]
        self.populate_table()
        if self.selected_actress_name == name:
            self._populate_drawer_for_actress(name)
        self._set_status_msg(f"Updated '{name}'.")

    def delete_selected_actresses(self) -> None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            return

        names_to_delete = []
        for index in selected_rows:
            item = self.table.item(index.row(), 1)
            if item:
                names_to_delete.append(item.text())

        count = len(names_to_delete)
        if count == 1:
            msg = f"Are you sure you want to delete '{names_to_delete[0]}'?"
        else:
            msg = f"Are you sure you want to delete {count} selected actresses?"

        reply = QMessageBox.question(
            self,
            "Confirm Delete",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        for name in names_to_delete:
            self.heroine_data.pop(name, None)
            self._staged_new.discard(name)

        self.populate_table()
        self._set_status_msg(f"Deleted {count} actress(es).")

    def reject(self) -> None:
        """Prompt if uncommitted changes exist before closing."""
        if self.heroine_data != self._original_data:
            reply = QMessageBox.question(
                self,
                "Discard Changes?",
                "You have uncommitted actress changes. Are you sure you want to discard them?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        super().reject()

    def accept(self) -> None:
        """Commit staged changes to the actress database, then accept."""
        if self.heroine_data == self._original_data:
            super().accept()
            return

        answer = QMessageBox.question(
            self,
            "Save Changes?",
            "Save all added, updated, and deleted actresses to the database?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        errors = self._save_via_plane()
        if errors:
            QMessageBox.warning(
                self,
                "Save Changes",
                "Some actress changes could not be saved:\n"
                + "\n".join(errors)
                + "\n\nFix the entries or cancel to discard.",
            )
            return

        super().accept()

    def _save_via_plane(self) -> List[str]:
        """Commit staged changes through control-plane ops (Phase 1b).

        Merge rules, decided by the recorded Q2 plane-concept staging
        decision: the delete set is judged against the open-time snapshot
        (remote adds that landed after opening are never touched; a delete
        whose target already vanished is already achieved, not an error),
        and updates write only the fields that changed against the
        snapshot — so a concurrent edit to a field this dialog never
        touched survives, while a contested field keeps the dialog's value
        (explicit Save wins). Updates resolve the CURRENT repo entry and
        spend its revision; an entry deleted remotely since opening is
        re-added with the dialog's carried fields. Fields the dialog never
        carries (biography, birthday, local photo, popularity) are never
        written here, so a stale snapshot value can no longer clobber a
        remote enrichment — a deliberate improvement over the old
        upsert-all save. Returns a list of per-entry error strings; empty
        means everything saved.
        """
        plane = self.plane
        repo = plane.actress_repo
        errors: List[str] = []

        for old_name in set(self._original_data.keys()) - set(self.heroine_data.keys()):
            try:
                dispatch(
                    plane,
                    op_codebook_delete,
                    ctx=gui_context(self.instance_id),
                    _op_id="codebook_delete",
                    name=old_name,
                    confirmed=True,
                    instance_id=self.instance_id,
                )
            except NotFoundError:
                pass  # Already gone: the delete's goal state already holds.
            except ControlPlaneError as exc:
                errors.append(f"Delete '{old_name}': {exc}")

        for name, data in self.heroine_data.items():
            if name not in self._original_data:
                try:
                    dispatch(
                        plane,
                        op_codebook_add,
                        ctx=gui_context(self.instance_id),
                        _op_id="codebook_add",
                        name=name,
                        code=data.get("code") or "",
                        aliases=list(data.get("aliases") or []),
                        tmdb_id=data.get("tmdb_id"),
                        profile_path=data.get("profile_path"),
                        tags=list(data.get("tags") or []),
                        is_favorite=bool(data.get("is_favorite", False)),
                        confirmed=True,
                        instance_id=self.instance_id,
                    )
                except ControlPlaneError as exc:
                    errors.append(f"Add '{name}': {exc}")
                continue
            snap = self._original_data[name]
            fields: Dict[str, Any] = {}
            if (data.get("code") or "") != (snap.get("code") or ""):
                fields["code"] = data.get("code")
            if list(data.get("aliases") or []) != list(snap.get("aliases") or []):
                fields["aliases"] = list(data.get("aliases") or [])
            # tmdb_id/profile_path are never cleared by this dialog's UI;
            # a None here would mean a corrupted staged dict, and the op
            # would refuse it — skip rather than fail the whole save on a
            # field the dialog cannot clear.
            if data.get("tmdb_id") is not None and data.get("tmdb_id") != snap.get("tmdb_id"):
                fields["tmdb_id"] = data.get("tmdb_id")
            if data.get("profile_path") is not None and data.get("profile_path") != snap.get("profile_path"):
                fields["profile_path"] = data.get("profile_path")
            if list(data.get("tags") or []) != list(snap.get("tags") or []):
                fields["tags"] = list(data.get("tags") or [])
            if bool(data.get("is_favorite", False)) != bool(snap.get("is_favorite", False)):
                fields["is_favorite"] = bool(data.get("is_favorite", False))
            if not fields:
                continue
            current = repo.get_by_name(name)
            if current is None and data.get("tmdb_id"):
                current = repo.get_by_tmdb_id(int(data.get("tmdb_id")))
            if current is None:
                try:
                    dispatch(
                        plane,
                        op_codebook_add,
                        ctx=gui_context(self.instance_id),
                        _op_id="codebook_add",
                        name=name,
                        code=data.get("code") or "",
                        aliases=list(data.get("aliases") or []),
                        tmdb_id=data.get("tmdb_id"),
                        profile_path=data.get("profile_path"),
                        tags=list(data.get("tags") or []),
                        is_favorite=bool(data.get("is_favorite", False)),
                        confirmed=True,
                        instance_id=self.instance_id,
                    )
                except ControlPlaneError as exc:
                    errors.append(f"Re-add '{name}': {exc}")
                continue
            try:
                dispatch(
                    plane,
                    op_codebook_edit,
                    ctx=gui_context(self.instance_id),
                    _op_id="codebook_edit",
                    entry_id=current.id,
                    expected_revision=current.revision,
                    fields=fields,
                    confirmed=True,
                    instance_id=self.instance_id,
                )
            except ControlPlaneError as exc:
                errors.append(f"Update '{name}': {exc}")
        return errors

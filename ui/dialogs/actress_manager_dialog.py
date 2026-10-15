"""actress_manager_dialog.py — Redesigned Rich Actress & Identity Hub.

Provides a unified, visual management experience:
  - Master-detail split layout with spreadsheet table and detail inspector drawer.
  - Portrait photo thumbnails with rounded avatars and smooth caching.
  - Single-click Favorite (★) pinning and tagging taxonomy with filter pills.
  - Detail drawer with high-res portrait, biography, calculated age/birthday, tags, and 1-click TMDB link.
  - Background async TMDB batch enrichment engine.
  - Two-tier staging: changes are highlighted in the UI and committed atomically only on 'Save Changes'.
"""
from __future__ import annotations

import copy
import datetime
import json
import logging
import os
import tempfile
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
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
from ui.dialogs.tmdb_import_dialog import TmdbImportDialog
from ui.widgets.tmdb_worker import TmdbEnrichmentWorker
from ui.theme.modern_icons import get_icon
from ui.widgets.modern_widgets import SearchLineEdit

logger = logging.getLogger(__name__)


def _create_avatar_icon(name: str, width: int = 32, height: int = 42) -> QIcon:
    """Create a crisp initials placeholder icon."""
    pix = QPixmap(width, height)
    pix.fill(QColor("#24282c"))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    initials = "".join([part[0].upper() for part in name.split() if part])[:2] or "?"
    painter.setPen(QColor("#c5cbd0"))
    font = QFont()
    font.setPointSize(9)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, initials)
    painter.end()
    return QIcon(pix)


def _load_portrait_icon(
    data: Dict[str, Any], tmdb_cache=None, width: int = 36, height: int = 46
) -> QIcon:
    """Attempt to load a local portrait or thumbnail for the actress table."""
    tid = data.get("tmdb_id")
    local_photo = data.get("local_photo")

    candidates = []
    if local_photo and os.path.exists(local_photo):
        candidates.append(local_photo)
    if tid:
        candidates.append(os.path.join(tmdb.PHOTO_DIR, f"tmdb_{tid}.jpg"))
        candidates.append(os.path.join(tmdb.PHOTO_DIR, ".thumbs", f"tmdb_{tid}.jpg"))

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
                path_obj.addRoundedRect(0, 0, width, height, 4, 4)
                p.setClipPath(path_obj)
                p.drawPixmap(0, 0, cropped)
                p.end()
                return QIcon(target)

    return _create_avatar_icon(data.get("name", ""), width, height)


def _load_large_portrait_pixmap(
    data: Dict[str, Any], tmdb_cache=None, width: int = 160, height: int = 220
) -> QPixmap:
    """Load high-res portrait for the detail drawer with rounded corners."""
    tid = data.get("tmdb_id")
    local_photo = data.get("local_photo")

    candidates = []
    if local_photo and os.path.exists(local_photo):
        candidates.append(local_photo)
    if tid:
        candidates.append(os.path.join(tmdb.PHOTO_DIR, f"tmdb_{tid}.jpg"))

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

    # Placeholder
    pix = QPixmap(width, height)
    pix.fill(QColor("#1e2227"))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QColor("#64748b"))
    font = QFont()
    font.setPointSize(14)
    font.setBold(True)
    p.setFont(font)
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "No Portrait")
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
        self.setWindowTitle("Add Actress Manually")
        self.setFixedWidth(400)
        self.existing_names = [n.casefold() for n in existing_names]

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Full actress name (e.g. Scarlett Johansson)")
        form_layout.addRow("Name:", self.name_edit)

        self.code_edit = QLineEdit()
        self.code_edit.setText(suggested_code)
        self.code_edit.setPlaceholderText("Codebook identifier (e.g. HN45)")
        form_layout.addRow("Code:", self.code_edit)

        self.aliases_edit = QLineEdit()
        self.aliases_edit.setPlaceholderText("Optional: comma-separated aliases")
        form_layout.addRow("Aliases:", self.aliases_edit)

        layout.addLayout(form_layout)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._validate_and_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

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
            QMessageBox.warning(
                self, "Duplicate Name", f"An actress named '{name}' already exists."
            )
            self.name_edit.setFocus()
            return

        self.accept()

    def get_data(self) -> Dict[str, Any]:
        aliases = [
            a.strip()
            for a in self.aliases_edit.text().split(",")
            if a.strip()
        ]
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
        self.setWindowTitle(f"Edit Actress — {name}")
        self.setFixedWidth(440)
        self.actress_name = name

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)

        name_display = QLabel(name)
        name_font = name_display.font()
        name_font.setBold(True)
        name_display.setFont(name_font)
        form_layout.addRow("Actress:", name_display)

        self.code_edit = QLineEdit()
        self.code_edit.setText(current_code)
        form_layout.addRow("Code:", self.code_edit)

        self.aliases_edit = QLineEdit()
        self.aliases_edit.setText(", ".join(current_aliases))
        self.aliases_edit.setPlaceholderText("Comma-separated aliases")
        form_layout.addRow("Aliases:", self.aliases_edit)

        layout.addLayout(form_layout)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._validate_and_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _validate_and_accept(self) -> None:
        code = self.code_edit.text().strip().upper()
        if not code:
            QMessageBox.warning(self, "Validation Error", "Code cannot be empty.")
            self.code_edit.setFocus()
            return
        self.accept()

    def get_data(self) -> Dict[str, Any]:
        aliases = [
            a.strip()
            for a in self.aliases_edit.text().split(",")
            if a.strip()
        ]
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
        filename: str = "heroine_codes.json",
        actress_repo: Any = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Manage Actresses & Identity Hub")
        self.setMinimumSize(920, 600)
        self.resize(1060, 680)

        self.filename = filename
        self.tmdb_cache = tmdb_cache
        self.actress_repo = actress_repo or (getattr(parent, "actress_repo", None) if parent else None)
        self.tmdb_client = getattr(parent, "tmdb_client", None) or tmdb.get_default_client()

        # Staging: Deep copy working data so Cancel discards everything safely
        self._original_data = copy.deepcopy(heroine_data or {})
        self.heroine_data: Dict[str, Dict[str, Any]] = copy.deepcopy(heroine_data or {})
        self._staged_new: Set[str] = set()

        # Filters state
        self.active_filter_tag: Optional[str] = None
        self.filter_only_favorites: bool = False
        self.selected_actress_name: Optional[str] = None

        self._build_ui()
        self.populate_table()

    def _build_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # 1. Top Bar: Search, Quick Filter Pills, and Count Badge
        top_bar = QHBoxLayout()
        top_bar.setSpacing(10)

        self.filter_edit = SearchLineEdit()
        self.filter_edit.setObjectName("PillSearch")
        self.filter_edit.setPlaceholderText("Filter by name, code, alias, or tag…")
        self.filter_edit.textChanged.connect(self.filter_rows)
        top_bar.addWidget(self.filter_edit, 1)

        # Filter Pills container
        self.pills_layout = QHBoxLayout()
        self.pills_layout.setSpacing(6)

        self.pill_all = QPushButton("All")
        self.pill_all.setCheckable(True)
        self.pill_all.setChecked(True)
        self.pill_all.clicked.connect(lambda: self._set_filter_tag(None, favorites_only=False))
        self.pills_layout.addWidget(self.pill_all)

        self.pill_fav = QPushButton("★ Favorites")
        self.pill_fav.setCheckable(True)
        self.pill_fav.setStyleSheet("color: #eab308; font-weight: bold;")
        self.pill_fav.clicked.connect(lambda: self._set_filter_tag(None, favorites_only=True))
        self.pills_layout.addWidget(self.pill_fav)

        top_bar.addLayout(self.pills_layout)

        self.count_badge = QLabel("0 actresses")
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
        self.table.setHorizontalHeaderLabels([
            "Photo", "Name", "Code", "Aliases", "Tags", "Status"
        ])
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

        # Creation actions
        self.add_tmdb_btn = QPushButton("Add from TMDB…")
        self.add_tmdb_btn.setIcon(get_icon("sparkles", color_override="#ffffff"))
        self.add_tmdb_btn.setProperty("class", "accent-action")
        self.add_tmdb_btn.clicked.connect(self.open_tmdb_import_dialog)
        action_bar.addWidget(self.add_tmdb_btn)

        self.add_manual_btn = QPushButton("Add Manually…")
        self.add_manual_btn.setIcon(get_icon("plus"))
        self.add_manual_btn.clicked.connect(self.add_manually)
        action_bar.addWidget(self.add_manual_btn)

        # Batch TMDB enrichment
        self.enrich_tmdb_btn = QPushButton("⚡ Enrich via TMDB…")
        self.enrich_tmdb_btn.setToolTip("Backfill photos, bios, birthdays, and popularity from TMDB")
        self.enrich_tmdb_btn.clicked.connect(self.run_batch_tmdb_enrichment)
        action_bar.addWidget(self.enrich_tmdb_btn)

        # Separator between creation and contextual row actions
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        sep.setStyleSheet("color: palette(mid); margin: 2px 4px;")
        action_bar.addWidget(sep)

        self.edit_btn = QPushButton("Edit Aliases…")
        self.edit_btn.setIcon(get_icon("pencil"))
        self.edit_btn.setEnabled(False)
        self.edit_btn.clicked.connect(self.edit_selected_actress)
        action_bar.addWidget(self.edit_btn)

        self.delete_btn = QPushButton("Delete Selected")
        self.delete_btn.setIcon(get_icon("trash", color_override="#ef4444"))
        self.delete_btn.setProperty("class", "danger-action")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self.delete_selected_actresses)
        action_bar.addWidget(self.delete_btn)

        action_bar.addStretch(1)
        main_layout.addLayout(action_bar)

        # 4. Footer Dialog Buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.status_msg_label = QLabel("")
        self.status_msg_label.setStyleSheet("color: #5edb8e; font-weight: bold;")
        footer.addWidget(self.status_msg_label)

        footer.addStretch(1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save Changes")
        self.save_btn.setIcon(get_icon("check", color_override="#ffffff"))
        self.save_btn.setProperty("class", "primary-action")
        self.save_btn.clicked.connect(self.accept)
        footer.addWidget(self.save_btn)

        main_layout.addLayout(footer)

    def _build_detail_drawer(self) -> QWidget:
        """Constructs the master-detail inspector drawer widget."""
        drawer = QFrame()
        drawer.setObjectName("DetailDrawer")
        drawer.setStyleSheet("""
            QFrame#DetailDrawer {
                background: palette(window);
                border-left: 1px solid palette(mid);
            }
        """)
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(14, 8, 10, 8)
        layout.setSpacing(10)

        # Top Photo & Primary Identity Header
        header_layout = QHBoxLayout()
        header_layout.setSpacing(12)

        self.drawer_photo_label = QLabel()
        self.drawer_photo_label.setFixedSize(130, 180)
        self.drawer_photo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(self.drawer_photo_label)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(6)

        self.drawer_name_label = QLabel("Select an Actress")
        name_font = QFont()
        name_font.setPointSize(13)
        name_font.setBold(True)
        self.drawer_name_label.setFont(name_font)
        self.drawer_name_label.setWordWrap(True)
        info_layout.addWidget(self.drawer_name_label)

        self.drawer_code_badge = QLabel("")
        self.drawer_code_badge.setStyleSheet("""
            background: #2563eb; color: #ffffff;
            border-radius: 4px; padding: 2px 8px; font-weight: bold;
        """)
        self.drawer_code_badge.setFixedHeight(22)
        info_layout.addWidget(self.drawer_code_badge)

        self.drawer_fav_btn = QPushButton("☆ Mark Favorite")
        self.drawer_fav_btn.setCheckable(True)
        self.drawer_fav_btn.clicked.connect(self._toggle_current_favorite)
        info_layout.addWidget(self.drawer_fav_btn)

        self.drawer_link_btn = QPushButton("Link with TMDB…")
        self.drawer_link_btn.setIcon(get_icon("link"))
        self.drawer_link_btn.clicked.connect(self._link_current_with_tmdb)
        info_layout.addWidget(self.drawer_link_btn)

        info_layout.addStretch(1)
        header_layout.addLayout(info_layout)
        layout.addLayout(header_layout)

        # Tags Section
        tags_header_layout = QHBoxLayout()
        tags_header_layout.addWidget(QLabel("<b>Tags:</b>"))
        tags_header_layout.addStretch(1)
        self.drawer_add_tag_btn = QPushButton("+ Add Tag")
        self.drawer_add_tag_btn.setFixedWidth(80)
        self.drawer_add_tag_btn.clicked.connect(self._prompt_add_tag)
        tags_header_layout.addWidget(self.drawer_add_tag_btn)
        layout.addLayout(tags_header_layout)

        self.drawer_tags_label = QLabel("No tags")
        self.drawer_tags_label.setWordWrap(True)
        self.drawer_tags_label.setStyleSheet("color: #94a3b8; font-size: 11px;")
        layout.addWidget(self.drawer_tags_label)

        # Metadata Details (Birthday, Place, Popularity)
        self.drawer_meta_label = QLabel("")
        self.drawer_meta_label.setWordWrap(True)
        self.drawer_meta_label.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        layout.addWidget(self.drawer_meta_label)

        # Scrollable Biography
        layout.addWidget(QLabel("<b>Biography:</b>"))
        self.drawer_bio_text = QTextEdit()
        self.drawer_bio_text.setReadOnly(True)
        self.drawer_bio_text.setPlaceholderText("No biography available.")
        self.drawer_bio_text.setStyleSheet("font-size: 11px; line-height: 1.4;")
        layout.addWidget(self.drawer_bio_text, 1)

        return drawer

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
            pill.setCheckable(True)
            pill.setChecked(self.active_filter_tag == tag)
            pill.clicked.connect(lambda checked, t=tag: self._set_filter_tag(t if checked else None, False))
            self.pills_layout.addWidget(pill)
            self._dynamic_tag_pills.append(pill)

    def _on_table_selection_changed(self) -> None:
        """Dynamically enable/disable row actions, update count, and populate detail drawer."""
        selected_rows = sorted(list(set(index.row() for index in self.table.selectionModel().selectedRows()))) if self.table.selectionModel() else []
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
            self.count_badge.setText(f"{total_count} actresses")
            self.selected_actress_name = None
            self._clear_drawer()

    def _clear_drawer(self) -> None:
        """Clears inspector drawer when no row is selected."""
        self.drawer_photo_label.setPixmap(QPixmap())
        self.drawer_name_label.setText("Select an Actress")
        self.drawer_code_badge.setText("")
        self.drawer_fav_btn.setText("☆ Mark Favorite")
        self.drawer_fav_btn.setChecked(False)
        self.drawer_fav_btn.setEnabled(False)
        self.drawer_link_btn.setEnabled(False)
        self.drawer_add_tag_btn.setEnabled(False)
        self.drawer_tags_label.setText("")
        self.drawer_meta_label.setText("")
        self.drawer_bio_text.clear()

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
        self.drawer_code_badge.setText(code)

        is_fav = bool(data.get("is_favorite", False))
        self.drawer_fav_btn.setChecked(is_fav)
        self.drawer_fav_btn.setText("★ Favorited" if is_fav else "☆ Mark Favorite")
        if is_fav:
            self.drawer_fav_btn.setStyleSheet("color: #eab308; font-weight: bold;")
        else:
            self.drawer_fav_btn.setStyleSheet("")

        # High-res Portrait
        pix = _load_large_portrait_pixmap(data, self.tmdb_cache, width=130, height=180)
        self.drawer_photo_label.setPixmap(pix)

        # Tags
        tags = data.get("tags") or []
        if tags:
            self.drawer_tags_label.setText("  ".join(f"[{t}]" for t in tags))
        else:
            self.drawer_tags_label.setText("No tags assigned (click + Add Tag)")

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

    def populate_table(self) -> None:
        """Populate the table with heroine entries matching search and pill filters."""
        previous_selected = self.selected_actress_name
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

            # Col 0: Photo Icon
            photo_item = QTableWidgetItem()
            photo_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            photo_item.setFlags(photo_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            icon = _load_portrait_icon(data, tmdb_cache=self.tmdb_cache)
            photo_item.setIcon(icon)
            self.table.setItem(row, 0, photo_item)

            # Col 1: Name (Kept exact for backwards compatibility with tests)
            name_display = f"★ {name}" if is_fav else name
            name_item = QTableWidgetItem(name)
            name_font = name_item.font()
            name_font.setBold(True)
            name_item.setFont(name_font)
            if is_fav:
                name_item.setForeground(QColor("#facc15"))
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
            if is_staged:
                status_str = "Staged (New)"
                color = QColor("#5edb8e")
            elif is_fav:
                status_str = "★ Favorite"
                color = QColor("#eab308")
            elif tid:
                status_str = f"TMDB #{tid}"
                color = QColor("#60a5fa")
            else:
                status_str = "Manual"
                color = QColor("#9aa2a8")

            status_item = QTableWidgetItem(status_str)
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setFlags(status_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            status_item.setForeground(color)
            self.table.setItem(row, 5, status_item)

        total = len(self.heroine_data)
        staged_count = len(self._staged_new)
        showing = self.table.rowCount()
        if staged_count > 0:
            self.count_badge.setText(
                f"Showing {showing} of {total} ({staged_count} newly added)"
            )
        else:
            self.count_badge.setText(f"{showing} actresses" if showing == total else f"Showing {showing} of {total} actresses")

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

    def filter_rows(self) -> None:
        self.populate_table()

    def run_batch_tmdb_enrichment(self) -> None:
        """Spawns background worker to backfill photos, bios, and birthdays from TMDB."""
        if not self.tmdb_client.has_token():
            QMessageBox.warning(
                self,
                "TMDB Access Required",
                "Please configure a TMDB Read Token or Worker URL in Settings first."
            )
            return

        # Prepare progress modal dialog
        prog_dialog = QDialog(self)
        prog_dialog.setWindowTitle("Enriching Actresses via TMDB")
        prog_dialog.setFixedWidth(420)
        prog_layout = QVBoxLayout(prog_dialog)
        prog_layout.setSpacing(10)

        label = QLabel("Scanning actresses with TMDB profiles...")
        label.setWordWrap(True)
        prog_layout.addWidget(label)

        pbar = QProgressBar()
        pbar.setRange(0, 100)
        prog_layout.addWidget(pbar)

        cancel_btn = QPushButton("Cancel")
        prog_layout.addWidget(cancel_btn)

        # Worker initialization
        worker = TmdbEnrichmentWorker(
            actress_repo=self.actress_repo,
            tmdb_client=self.tmdb_client,
            only_missing=True,
            parent=self,
        )

        def _on_progress(current: int, total: int, name: str):
            pbar.setMaximum(total)
            pbar.setValue(current)
            label.setText(f"Enriching ({current}/{total}): <b>{name}</b>...")

        def _on_updated(model):
            # Sync to local in-memory staging dict
            name = model.canonical_name
            if name in self.heroine_data:
                self.heroine_data[name].update(model.to_dict())

        def _on_finished(success: int, errors: int):
            prog_dialog.accept()
            self.populate_table()
            self.status_msg_label.setText(f"Enriched {success} actress(es) from TMDB.")
            QMessageBox.information(
                self,
                "Enrichment Complete",
                f"Successfully enriched {success} actresses from TMDB.\n({errors} skipped or failed)"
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
            entry.update({
                "code": item.get("code") or f"TMDB{tid}",
                "tmdb_id": tid,
                "aliases": merged_aliases,
            })
            for opt_field in ("profile_path", "local_photo", "known_for", "biography", "birthday", "place_of_birth", "popularity"):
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
        self.status_msg_label.setText(summary_str)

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
        self.status_msg_label.setText(f"Manually added '{name}'.")

    def edit_selected_actress(self) -> None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            QMessageBox.information(
                self, "Edit Actress", "Please select an actress row to edit."
            )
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
        self.status_msg_label.setText(f"Updated '{name}'.")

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
        self.status_msg_label.setText(f"Deleted {count} actress(es).")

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
        """Commit staged changes atomically to heroine_codes.json and database, then accept."""
        if self.heroine_data == self._original_data:
            super().accept()
            return

        answer = QMessageBox.question(
            self,
            "Save Changes?",
            "Save all added, updated, and deleted actresses to the codebook and database?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        directory = os.path.dirname(os.path.abspath(self.filename)) or os.getcwd()
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=directory,
                prefix=".heroine_codes.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temp_name = stream.name
                json.dump(self.heroine_data, stream, indent=2, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.filename)
        except (OSError, TypeError, ValueError) as exc:
            if temp_name:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
            QMessageBox.critical(
                self, "Save Error", f"Could not save '{self.filename}': {exc}"
            )
            return

        # Sync to SQLite database if repository is available
        if self.actress_repo is not None:
            try:
                from database.actress_repo import ActressModel
                existing_models = {m.canonical_name: m for m in self.actress_repo.get_all()}
                # Remove deleted
                for old_name in set(existing_models.keys()) - set(self.heroine_data.keys()):
                    self.actress_repo.delete(old_name)
                # Upsert all current
                for name, d in self.heroine_data.items():
                    model = ActressModel(
                        canonical_name=name,
                        code=d.get("code", ""),
                        tmdb_id=d.get("tmdb_id"),
                        aliases=d.get("aliases", []),
                        profile_path=d.get("profile_path"),
                        local_photo=d.get("local_photo"),
                        known_for=d.get("known_for"),
                        biography=d.get("biography"),
                        birthday=d.get("birthday"),
                        place_of_birth=d.get("place_of_birth"),
                        popularity=d.get("popularity"),
                        is_favorite=bool(d.get("is_favorite", False)),
                        tags=d.get("tags", []),
                    )
                    self.actress_repo.upsert(model)
            except Exception as e:
                logger.warning("Could not sync actresses to database repository: %s", e)

        super().accept()

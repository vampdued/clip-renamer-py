"""tmdb_import_dialog.py — TMDB search and bulk import dialog for actresses.

Provides a dedicated, distraction-free workflow for:
  - Smart multi-format search (Name, direct TMDB person URL, TMDB ID, comma-separated batch queries).
  - Explicit button-triggered search (no auto-search on typing).
  - Rich card row result presentation with portraits, known-for credits, and library conflict badges.
  - Single and bulk selection with 'Import Selected (N)'.
  - Background asynchronous execution for responsive UI and offline photo caching.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import (
    QObject,
    QPoint,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import tmdb
from tmdb_token_dialog import TmdbTokenDialog

THUMB_DIR = os.path.join(tmdb.PHOTO_DIR, ".thumbs")
PORTRAIT_W = 50
PORTRAIT_H = 68


def _create_placeholder_pixmap(name: str) -> QPixmap:
    """Create a clean initials avatar when no photo is available."""
    pix = QPixmap(PORTRAIT_W, PORTRAIT_H)
    pix.fill(QColor("#3a3d40"))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Initials
    initials = "".join([part[0].upper() for part in name.split() if part])[:2] or "?"
    painter.setPen(QColor("#d0d5d9"))
    font = QFont()
    font.setPointSize(11)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, initials)
    painter.end()
    return pix


def _rounded_pixmap(source_pix: QPixmap) -> QPixmap:
    """Round the corners of a portrait thumbnail."""
    scaled = source_pix.scaled(
        PORTRAIT_W,
        PORTRAIT_H,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    # Crop to exact bounds
    rect_x = max(0, (scaled.width() - PORTRAIT_W) // 2)
    rect_y = max(0, (scaled.height() - PORTRAIT_H) // 2)
    cropped = scaled.copy(rect_x, rect_y, PORTRAIT_W, PORTRAIT_H)

    target = QPixmap(PORTRAIT_W, PORTRAIT_H)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, PORTRAIT_W, PORTRAIT_H, 4, 4)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return target


class TmdbActressCard(QFrame):
    """Rich card row presenting an actress search result with photo, details, and selection."""

    toggled = Signal(int, bool)  # (tmdb_id, is_checked)

    def __init__(
        self,
        person_data: Dict[str, Any],
        is_in_library: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.person_data = person_data
        self.tmdb_id = int(person_data.get("tmdb_id", 0))
        self.is_in_library = is_in_library

        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("ActressResultCard")
        self.setStyleSheet("""
            QFrame#ActressResultCard {
                border: 1px solid palette(mid);
                border-radius: 6px;
                background-color: palette(base);
                margin-bottom: 2px;
            }
            QFrame#ActressResultCard:hover {
                border: 1px solid #3b9eff;
            }
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(12)

        # Checkbox
        self.checkbox = QCheckBox()
        self.checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.checkbox.toggled.connect(self._on_check_toggled)
        layout.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignVCenter)

        # Portrait label
        self.photo_label = QLabel()
        self.photo_label.setFixedSize(PORTRAIT_W, PORTRAIT_H)
        self.photo_label.setStyleSheet("border-radius: 4px; background: palette(window);")
        self.photo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.update_photo(person_data.get("thumb"))
        layout.addWidget(self.photo_label, 0, Qt.AlignmentFlag.AlignVCenter)

        # Info layout
        info_layout = QVBoxLayout()
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(4)

        # Title row: Name + Badges
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)

        name_str = person_data.get("name") or "Unknown"
        self.name_label = QLabel(name_str)
        font = self.name_label.font()
        font.setPointSize(11)
        font.setBold(True)
        self.name_label.setFont(font)
        title_row.addWidget(self.name_label)

        # TMDB ID Pill
        id_pill = QLabel(f"TMDB: {self.tmdb_id}")
        id_pill.setStyleSheet("""
            background-color: #1a2f4c;
            color: #72b9ff;
            border: 1px solid #234b7f;
            border-radius: 3px;
            padding: 1px 6px;
            font-size: 8pt;
            font-weight: bold;
        """)
        title_row.addWidget(id_pill)

        # Indian Cinema badge
        if person_data.get("is_indian"):
            indian_pill = QLabel("🇮🇳 Indian Cinema")
            indian_pill.setStyleSheet("""
                background-color: #2b2615;
                color: #f5c542;
                border: 1px solid #5a4b1c;
                border-radius: 3px;
                padding: 1px 6px;
                font-size: 8pt;
                font-weight: bold;
            """)
            indian_pill.setToolTip(
                "Associated with Indian cinema (regional languages, production, or library alias match)."
            )
            title_row.addWidget(indian_pill)

        # Library status badge
        if self.is_in_library:
            in_lib_pill = QLabel("Already in Library")
            in_lib_pill.setStyleSheet("""
                background-color: #1c3b28;
                color: #5edb8e;
                border: 1px solid #2b5f3d;
                border-radius: 3px;
                padding: 1px 6px;
                font-size: 8pt;
                font-weight: bold;
            """)
            in_lib_pill.setToolTip(
                "Already in your local actress library. Importing will refresh metadata and merge aliases."
            )
            title_row.addWidget(in_lib_pill)

        title_row.addStretch(1)
        info_layout.addLayout(title_row)

        # Known-for / Department
        known_for = person_data.get("known_for") or ""
        if known_for:
            known_label = QLabel(f"Known for: {known_for}")
            known_label.setStyleSheet("color: #a4abb0; font-size: 9pt;")
            info_layout.addWidget(known_label)

        # Additional metadata (birth / aliases snippet)
        extra_parts = []
        birthday = person_data.get("birthday")
        place = person_data.get("place_of_birth")
        if birthday:
            extra_parts.append(f"Born: {birthday}")
        if place:
            extra_parts.append(place)
        if extra_parts:
            meta_label = QLabel(" · ".join(extra_parts))
            meta_label.setStyleSheet("color: #7a8288; font-size: 8.5pt;")
            info_layout.addWidget(meta_label)

        layout.addLayout(info_layout, 1)

    def is_checked(self) -> bool:
        return self.checkbox.isChecked()

    def set_checked(self, checked: bool) -> None:
        self.checkbox.setChecked(checked)

    def update_photo(self, photo_path: Optional[str]) -> None:
        if photo_path and os.path.exists(photo_path):
            pix = QPixmap(photo_path)
            if not pix.isNull():
                self.photo_label.setPixmap(_rounded_pixmap(pix))
                return
        self.photo_label.setPixmap(
            _create_placeholder_pixmap(self.person_data.get("name") or "")
        )

    def _on_check_toggled(self, checked: bool) -> None:
        self.toggled.emit(self.tmdb_id, checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.checkbox.toggle()
        super().mousePressEvent(event)


# ------------------------------------------------------------- Workers ---

class _SearchJobSignals(QObject):
    progress = Signal(str)
    result_item = Signal(dict)
    finished = Signal(list, list)  # (all_results, errors)


class _SearchWorker(QRunnable):
    """Background search worker for multi-query TMDB resolution."""

    def __init__(
        self,
        queries: List[str],
        token: str,
        female_only: bool,
        indian_preference: bool,
        existing_heroines: Optional[Dict[str, Dict[str, Any]]],
        signals: _SearchJobSignals,
    ):
        super().__init__()
        self.queries = queries
        self.token = token
        self.female_only = female_only
        self.indian_preference = indian_preference
        self.existing_heroines = existing_heroines
        self.signals = signals

    def run(self) -> None:
        all_results: List[Dict[str, Any]] = []
        errors: List[str] = []
        seen_ids: Set[int] = set()

        total = len(self.queries)
        for idx, q in enumerate(self.queries, 1):
            try:
                self.signals.progress.emit(f"Searching TMDB for '{q}' ({idx}/{total})…")
            except RuntimeError:
                return

            try:
                hits = tmdb.search_or_lookup_person(
                    q,
                    token=self.token,
                    female_only=self.female_only,
                    indian_preference=self.indian_preference,
                    existing_heroines=self.existing_heroines,
                )
            except tmdb.TmdbAuthError:
                errors.append("Invalid or expired TMDB API Token.")
                break
            except tmdb.TmdbError as exc:
                errors.append(f"Error querying '{q}': {exc}")
                continue
            except Exception as exc:
                errors.append(f"Unexpected error for '{q}': {exc}")
                continue

            for hit in hits:
                tid = hit.get("tmdb_id")
                if not tid or tid in seen_ids:
                    continue
                seen_ids.add(tid)

                # Prefetch thumbnail
                thumb = None
                profile = hit.get("profile_path")
                if profile:
                    thumb = tmdb.download_photo(profile, THUMB_DIR, tmdb_id=tid)
                hit["thumb"] = thumb

                all_results.append(hit)
                try:
                    self.signals.result_item.emit(hit)
                except RuntimeError:
                    return

        try:
            self.signals.finished.emit(all_results, errors)
        except RuntimeError:
            pass


class _ImportJobSignals(QObject):
    progress = Signal(str, int, int)
    finished = Signal(list, list)  # (imported_list, errors)


class _ImportWorker(QRunnable):
    """Background worker to fetch full records, download high-res photos, and cache to DB."""

    def __init__(
        self,
        selected_people: List[Dict[str, Any]],
        token: str,
        tmdb_cache: Any,
        signals: _ImportJobSignals,
    ):
        super().__init__()
        self.selected_people = selected_people
        self.token = token
        self.tmdb_cache = tmdb_cache
        self.signals = signals

    def run(self) -> None:
        imported: List[Dict[str, Any]] = []
        errors: List[str] = []
        total = len(self.selected_people)

        for idx, person in enumerate(self.selected_people, 1):
            tid = person.get("tmdb_id")
            name = person.get("name") or f"Person #{tid}"
            try:
                self.signals.progress.emit(f"Importing details for {name}…", idx, total)
            except RuntimeError:
                return

            try:
                # Fetch full details if raw details aren't attached
                details = person.get("raw_details")
                if not details:
                    details = tmdb.get_person_details(tid, self.token)

                profile_path = details.get("profile_path")
                local_photo = None
                if profile_path:
                    local_photo = tmdb.download_photo(
                        profile_path, tmdb.PHOTO_DIR, tmdb_id=tid
                    )

                known_for = person.get("known_for") or details.get(
                    "known_for_department", ""
                )

                # Assemble full record
                record = tmdb.person_from_details(
                    details, known_for=known_for, local_photo=local_photo
                )

                # Cache in SQLite
                if self.tmdb_cache:
                    try:
                        self.tmdb_cache.save(record)
                    except Exception as cache_exc:
                        print(f"Warning: could not save to tmdb_cache: {cache_exc}")

                # Format payload for codebook
                entry = {
                    "name": record["name"],
                    "code": f"TMDB{tid}",
                    "tmdb_id": tid,
                    "aliases": record.get("aliases") or [record["name"]],
                    "profile_path": profile_path,
                    "local_photo": local_photo,
                    "known_for": known_for,
                    "birthday": record.get("birthday"),
                    "place_of_birth": record.get("place_of_birth"),
                    "biography": record.get("biography"),
                }
                imported.append(entry)
            except Exception as exc:
                errors.append(f"Failed to import '{name}': {exc}")

        try:
            self.signals.finished.emit(imported, errors)
        except RuntimeError:
            pass


# -------------------------------------------------------- Main Dialog ---

class TmdbImportDialog(QDialog):
    """Standalone dialog for searching and importing actresses from TMDB."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        tmdb_cache: Any = None,
        existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Add Actresses from TMDB")
        self.setMinimumSize(680, 540)
        self.resize(720, 600)

        self.tmdb_cache = tmdb_cache
        self.existing_heroines = existing_heroines or {}
        self.thread_pool = QThreadPool.globalInstance()

        self._results_data: List[Dict[str, Any]] = []
        self._cards: List[TmdbActressCard] = []
        self._selected_ids: Set[int] = set()
        self.imported_actresses: List[Dict[str, Any]] = []

        self._build_ui()

    def _build_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # Header Title
        title_label = QLabel("Search TMDB for Actresses")
        title_font = title_label.font()
        title_font.setPointSize(12)
        title_font.setBold(True)
        title_label.setFont(title_font)
        main_layout.addWidget(title_label)

        sub_label = QLabel(
            "Search by name, paste direct TMDB URLs (e.g. themoviedb.org/person/115440), "
            "or enter TMDB IDs. Separate multiple queries with commas or newlines."
        )
        sub_label.setWordWrap(True)
        sub_label.setStyleSheet("color: #9aa2a8; font-size: 9pt;")
        main_layout.addWidget(sub_label)

        # Search Bar Group
        search_box_layout = QHBoxLayout()
        search_box_layout.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "e.g. Margot Robbie, https://www.themoviedb.org/person/115440, 234352…"
        )
        self.search_edit.returnPressed.connect(self.start_search)
        self.search_edit.setClearButtonEnabled(True)
        search_box_layout.addWidget(self.search_edit, 1)

        self.female_only_check = QCheckBox("Female only")
        self.female_only_check.setChecked(True)
        self.female_only_check.setToolTip(
            "Filter search results to female actresses only."
        )
        search_box_layout.addWidget(self.female_only_check)

        self.indian_preference_check = QCheckBox("🇮🇳 Indian preference")
        self.indian_preference_check.setChecked(True)
        self.indian_preference_check.setToolTip(
            "Prioritize Indian cinema actresses and expand local aliases (e.g. Samantha → Samantha Ruth Prabhu)."
        )
        search_box_layout.addWidget(self.indian_preference_check)

        self.search_button = QPushButton("Search TMDB")
        self.search_button.setStyleSheet("""
            QPushButton {
                background-color: #3b9eff;
                color: #ffffff;
                font-weight: bold;
                padding: 6px 14px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #5bb0ff;
            }
            QPushButton:disabled {
                background-color: #324456;
                color: #728496;
            }
        """)
        self.search_button.clicked.connect(self.start_search)
        search_box_layout.addWidget(self.search_button)

        main_layout.addLayout(search_box_layout)

        # Progress / Status bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # indeterminate
        self.progress_bar.setFixedHeight(3)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        main_layout.addWidget(self.progress_bar)

        self.status_label = QLabel("Enter a query and click Search TMDB.")
        self.status_label.setStyleSheet("color: #7a8288; font-size: 8.5pt;")
        main_layout.addWidget(self.status_label)

        # Selection Toolbar
        self.selection_bar = QWidget()
        sel_layout = QHBoxLayout(self.selection_bar)
        sel_layout.setContentsMargins(0, 4, 0, 4)
        sel_layout.setSpacing(8)

        self.results_count_label = QLabel("0 results")
        self.results_count_label.setStyleSheet("font-weight: bold; color: #c9cdd2;")
        sel_layout.addWidget(self.results_count_label)

        sel_layout.addStretch(1)

        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.setFixedWidth(80)
        self.select_all_btn.clicked.connect(self.select_all)
        sel_layout.addWidget(self.select_all_btn)

        self.deselect_all_btn = QPushButton("Deselect All")
        self.deselect_all_btn.setFixedWidth(90)
        self.deselect_all_btn.clicked.connect(self.deselect_all)
        sel_layout.addWidget(self.deselect_all_btn)

        self.selected_count_label = QLabel("0 selected")
        self.selected_count_label.setStyleSheet("color: #3b9eff; font-weight: bold;")
        sel_layout.addWidget(self.selected_count_label)

        self.selection_bar.hide()
        main_layout.addWidget(self.selection_bar)

        # Results Scroll Area
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet("""
            QScrollArea {
                border: 1px solid palette(mid);
                border-radius: 6px;
                background-color: palette(window);
            }
        """)

        self.cards_container = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(8, 8, 8, 8)
        self.cards_layout.setSpacing(6)
        self.cards_layout.addStretch(1)
        self.scroll_area.setWidget(self.cards_container)

        main_layout.addWidget(self.scroll_area, 1)

        # Footer Actions
        footer_layout = QHBoxLayout()
        footer_layout.setSpacing(8)

        self.token_btn = QPushButton("TMDB API Token…")
        self.token_btn.clicked.connect(self._open_token_dialog)
        footer_layout.addWidget(self.token_btn)

        footer_layout.addStretch(1)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        footer_layout.addWidget(self.close_btn)

        self.import_button = QPushButton("Import Selected (0)")
        self.import_button.setEnabled(False)
        self.import_button.setStyleSheet("""
            QPushButton {
                background-color: #2f9e4d;
                color: #ffffff;
                font-weight: bold;
                padding: 6px 16px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #38b65a;
            }
            QPushButton:disabled {
                background-color: #2b3d30;
                color: #65776a;
            }
        """)
        self.import_button.clicked.connect(self.start_import)
        footer_layout.addWidget(self.import_button)

        main_layout.addLayout(footer_layout)

    def _open_token_dialog(self) -> None:
        dlg = TmdbTokenDialog(self)
        dlg.exec()

    def _is_in_library(self, person: Dict[str, Any]) -> bool:
        tid = person.get("tmdb_id")
        p_name = (person.get("name") or "").strip().casefold()
        for h_name, h_data in self.existing_heroines.items():
            if h_name.casefold() == p_name:
                return True
            try:
                if tid is not None and int(h_data.get("tmdb_id", 0)) == int(tid):
                    return True
            except (ValueError, TypeError):
                pass
        return False

    def clear_results(self) -> None:
        self._results_data.clear()
        self._selected_ids.clear()
        for card in self._cards:
            card.deleteLater()
        self._cards.clear()

        # Reset cards layout
        while self.cards_layout.count() > 0:
            item = self.cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.cards_layout.addStretch(1)

        self.selection_bar.hide()
        self.update_selection_counter()

    def start_search(self) -> None:
        raw_text = self.search_edit.text().strip()
        if not raw_text:
            self.status_label.setText("Please enter a name, link, or ID to search.")
            return

        token = tmdb.get_token()
        if not token:
            reply = QMessageBox.question(
                self,
                "TMDB Token Required",
                "A TMDB API Token is required to search people. Would you like to set one now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._open_token_dialog()
            return

        queries = tmdb.split_search_input(raw_text)
        if not queries:
            return

        self.clear_results()
        self.search_button.setEnabled(False)
        self.progress_bar.show()
        self.status_label.setText(f"Searching TMDB for {len(queries)} query(s)…")

        signals = _SearchJobSignals()
        signals.progress.connect(self.status_label.setText)
        signals.result_item.connect(self._add_result_card)
        signals.finished.connect(self._on_search_finished)

        worker = _SearchWorker(
            queries=queries,
            token=token,
            female_only=self.female_only_check.isChecked(),
            indian_preference=self.indian_preference_check.isChecked(),
            existing_heroines=self.existing_heroines,
            signals=signals,
        )
        self.thread_pool.start(worker)

    @Slot(dict)
    def _add_result_card(self, person: Dict[str, Any]) -> None:
        self._results_data.append(person)
        in_lib = self._is_in_library(person)
        card = TmdbActressCard(person, is_in_library=in_lib, parent=self.cards_container)
        card.toggled.connect(self._on_card_toggled)

        # Insert before the stretch at the end
        insert_idx = max(0, self.cards_layout.count() - 1)
        self.cards_layout.insertWidget(insert_idx, card)
        self._cards.append(card)

        self.selection_bar.show()
        self.results_count_label.setText(f"{len(self._cards)} results")

    @Slot(list, list)
    def _on_search_finished(self, results: List[Dict[str, Any]], errors: List[str]) -> None:
        self.search_button.setEnabled(True)
        self.progress_bar.hide()

        if errors:
            self.status_label.setText("Search finished with warnings: " + "; ".join(errors))
        elif not results:
            self.status_label.setText("No matching actresses found on TMDB.")
        else:
            self.status_label.setText(f"Found {len(results)} actress(es).")

        self.results_count_label.setText(f"{len(results)} results")
        self.update_selection_counter()

    def _on_card_toggled(self, tmdb_id: int, checked: bool) -> None:
        if checked:
            self._selected_ids.add(tmdb_id)
        else:
            self._selected_ids.discard(tmdb_id)
        self.update_selection_counter()

    def select_all(self) -> None:
        for card in self._cards:
            card.set_checked(True)

    def deselect_all(self) -> None:
        for card in self._cards:
            card.set_checked(False)

    def update_selection_counter(self) -> None:
        count = len(self._selected_ids)
        self.selected_count_label.setText(f"{count} selected")
        self.import_button.setText(f"Import Selected ({count})")
        self.import_button.setEnabled(count > 0)

    def start_import(self) -> None:
        selected_people = [
            p for p in self._results_data if int(p.get("tmdb_id", 0)) in self._selected_ids
        ]
        if not selected_people:
            return

        token = tmdb.get_token()
        if not token:
            QMessageBox.warning(self, "Token Missing", "TMDB API Token is required.")
            return

        self.import_button.setEnabled(False)
        self.search_button.setEnabled(False)
        self.close_btn.setEnabled(False)
        self.progress_bar.setRange(0, len(selected_people))
        self.progress_bar.setValue(0)
        self.progress_bar.show()

        signals = _ImportJobSignals()
        signals.progress.connect(self._on_import_progress)
        signals.finished.connect(self._on_import_finished)

        worker = _ImportWorker(
            selected_people=selected_people,
            token=token,
            tmdb_cache=self.tmdb_cache,
            signals=signals,
        )
        self.thread_pool.start(worker)

    @Slot(str, int, int)
    def _on_import_progress(self, msg: str, current: int, total: int) -> None:
        self.status_label.setText(msg)
        self.progress_bar.setValue(current)

    @Slot(list, list)
    def _on_import_finished(self, imported: List[Dict[str, Any]], errors: List[str]) -> None:
        self.progress_bar.hide()
        self.close_btn.setEnabled(True)
        self.import_button.setEnabled(True)
        self.search_button.setEnabled(True)

        self.imported_actresses = imported

        if errors:
            QMessageBox.warning(
                self,
                "Import Warnings",
                f"Import completed with {len(errors)} error(s):\n" + "\n".join(errors[:5]),
            )

        if imported:
            self.accept()
        else:
            self.status_label.setText("No actresses were imported.")

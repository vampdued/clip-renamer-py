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
    QRunnable,
    Qt,
    QThreadPool,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

import tmdb
from ui.dialogs.tmdb_token_dialog import TmdbTokenDialog
from design_system import DSButton, DSDialog
from design_system.tokens import active_tokens, SpatialTokens

PORTRAIT_W = 50
PORTRAIT_H = 68


def _create_placeholder_pixmap(name: str) -> QPixmap:
    """Create a clean initials avatar when no photo is available."""
    tokens = active_tokens()
    pix = QPixmap(PORTRAIT_W, PORTRAIT_H)
    pix.fill(QColor(tokens.BG_INSET))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Initials
    initials = "".join([part[0].upper() for part in name.split() if part])[:2] or "?"
    painter.setPen(QColor(tokens.TEXT_SECONDARY))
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
    path.addRoundedRect(0, 0, PORTRAIT_W, PORTRAIT_H, SpatialTokens.RADIUS_MD, SpatialTokens.RADIUS_MD)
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

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("ActressResultCard")
        self.setProperty("selected", "false")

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
        self.photo_label.setObjectName("ResultPhoto")
        self.photo_label.setFixedSize(PORTRAIT_W, PORTRAIT_H)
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
        id_pill.setProperty("class", "badge-pill badge-info")
        title_row.addWidget(id_pill)

        # Fuzzy-search badge: the literal name did not match, so the client
        # searched a corrected name/token on the user's behalf.
        if person_data.get("match_kind") == "close":
            close_pill = QLabel("Close match")
            close_pill.setProperty("class", "badge-pill badge-warn")
            close_pill.setToolTip(
                "No exact name match was found; this candidate was recovered by typo-tolerant search."
            )
            title_row.addWidget(close_pill)

        # Indian Cinema badge
        if person_data.get("is_indian"):
            indian_pill = QLabel("Indian Cinema [IN]")
            indian_pill.setProperty("class", "badge-pill badge-warn")
            indian_pill.setToolTip(
                "Associated with Indian cinema (regional languages, production, or library alias match)."
            )
            title_row.addWidget(indian_pill)

        # Library status badge
        if self.is_in_library:
            in_lib_pill = QLabel("Already in Library")
            in_lib_pill.setProperty("class", "badge-pill badge-success")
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
            known_label.setProperty("class", "hint-label")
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
            meta_label.setProperty("class", "hint-label")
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
        self.photo_label.setPixmap(_create_placeholder_pixmap(self.person_data.get("name") or ""))

    def _on_check_toggled(self, checked: bool) -> None:
        self.setProperty("selected", "true" if checked else "false")
        self.style().unpolish(self)
        self.style().polish(self)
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
        token: Optional[str],
        female_only: bool,
        indian_preference: bool,
        existing_heroines: Optional[Dict[str, Dict[str, Any]]],
        signals: _SearchJobSignals,
        tmdb_client=None,
    ):
        super().__init__()
        self.queries = queries
        self.token = token
        self.female_only = female_only
        self.indian_preference = indian_preference
        self.existing_heroines = existing_heroines
        self.signals = signals
        self.tmdb_client = tmdb_client or tmdb.get_default_client()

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
                hits = self.tmdb_client.search_or_lookup(
                    q,
                    token=self.token,
                    female_only=self.female_only,
                    indian_preference=self.indian_preference,
                    existing_heroines=self.existing_heroines,
                )
            except tmdb.TmdbAuthError as exc:
                # Keep the Worker-vs-local distinction from the exception:
                # a Worker's rejected TMDB_TOKEN needs a Cloudflare secret
                # update, not a new local keyring token.
                errors.append(str(exc) or "Invalid or expired TMDB API Token.")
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
                    thumb = self.tmdb_client.download_photo(profile, tmdb_id=tid, is_thumb=True)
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
        token: Optional[str],
        tmdb_cache: Any,
        signals: _ImportJobSignals,
        tmdb_client=None,
    ):
        super().__init__()
        self.selected_people = selected_people
        self.token = token
        self.tmdb_cache = tmdb_cache
        self.signals = signals
        self.tmdb_client = tmdb_client or tmdb.get_default_client()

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
                # Enrich person record & photo via deep TMDB client
                record = self.tmdb_client.enrich_person(
                    tid,
                    known_for=person.get("known_for"),
                    details=person.get("raw_details"),
                    force_refresh=True,
                    strict=True,
                )
                if not record:
                    raise tmdb.TmdbError(f"Could not retrieve details for {name}")

                # Format payload for codebook
                entry = {
                    "name": record["name"],
                    "code": f"TMDB{tid}",
                    "tmdb_id": tid,
                    "aliases": record.get("aliases") or [record["name"]],
                    "profile_path": record.get("profile_path"),
                    "local_photo": record.get("local_photo"),
                    "known_for": record.get("known_for"),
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


class TmdbImportDialog(DSDialog):
    """Standalone dialog for searching and importing actresses from TMDB."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        tmdb_cache: Any = None,
        existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
        tmdb_client=None,
    ):
        super().__init__(
            title="Add Actresses from TMDB",
            subtitle="Search by name, paste TMDB person URLs or IDs, and import portraits with metadata.",
            icon_name="sparkles",
            parent=parent,
        )
        self.set_preferred_size(720, 600)
        self.setMinimumSize(640, 480)

        self.tmdb_cache = tmdb_cache
        self.existing_heroines = existing_heroines or {}
        self.tmdb_client = tmdb_client or tmdb.get_default_client()
        self.thread_pool = QThreadPool.globalInstance()

        self._results_data: List[Dict[str, Any]] = []
        self._cards: List[TmdbActressCard] = []
        self._selected_ids: Set[int] = set()
        self.imported_actresses: List[Dict[str, Any]] = []

        self._build_ui()

    def _build_ui(self) -> None:
        sub_label = QLabel(
            "Search by name, paste direct TMDB URLs (e.g. themoviedb.org/person/115440), "
            "or enter TMDB IDs. Separate multiple queries with commas or newlines."
        )
        sub_label.setWordWrap(True)
        sub_label.setProperty("class", "hint-label")
        self.content_layout.addWidget(sub_label)

        # Search Bar Group
        search_box_layout = QHBoxLayout()
        search_box_layout.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("e.g. Margot Robbie, https://www.themoviedb.org/person/115440, 234352…")
        self.search_edit.returnPressed.connect(self.start_search)
        self.search_edit.setClearButtonEnabled(True)
        search_box_layout.addWidget(self.search_edit, 1)

        self.female_only_check = QCheckBox("Female only")
        self.female_only_check.setChecked(True)
        self.female_only_check.setToolTip(
            "Filter search results to female actresses; unknown-gender candidates appear only "
            "when fewer than three explicit female results are available."
        )
        search_box_layout.addWidget(self.female_only_check)

        self.indian_preference_check = QCheckBox("Indian preference (IN)")
        self.indian_preference_check.setChecked(True)
        self.indian_preference_check.setToolTip(
            "Prioritize Indian cinema actresses and expand local aliases (e.g. Samantha → Samantha Ruth Prabhu)."
        )
        search_box_layout.addWidget(self.indian_preference_check)

        self.search_button = DSButton("Search TMDB", variant="primary", icon_name="search", callback=self.start_search)
        search_box_layout.addWidget(self.search_button)

        self.content_layout.addLayout(search_box_layout)

        # Progress / Status bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # indeterminate
        self.progress_bar.setFixedHeight(3)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        self.content_layout.addWidget(self.progress_bar)

        self.status_label = QLabel("Enter a query and click Search TMDB.")
        self.status_label.setProperty("class", "hint-label")
        self.content_layout.addWidget(self.status_label)

        # Selection Toolbar
        self.selection_bar = QWidget()
        sel_layout = QHBoxLayout(self.selection_bar)
        sel_layout.setContentsMargins(0, 4, 0, 4)
        sel_layout.setSpacing(8)

        self.results_count_label = QLabel("0 results")
        count_font = self.results_count_label.font()
        count_font.setBold(True)
        self.results_count_label.setFont(count_font)
        sel_layout.addWidget(self.results_count_label)

        sel_layout.addStretch(1)

        self.select_all_btn = DSButton("Select All", size="sm", callback=self.select_all)
        sel_layout.addWidget(self.select_all_btn)

        self.deselect_all_btn = DSButton("Deselect All", size="sm", callback=self.deselect_all)
        sel_layout.addWidget(self.deselect_all_btn)

        self.selected_count_label = QLabel("0 selected")
        self.selected_count_label.setProperty("class", "accent-label")
        sel_layout.addWidget(self.selected_count_label)

        self.selection_bar.hide()
        self.content_layout.addWidget(self.selection_bar)

        # Results Scroll Area
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("ResultsScroll")
        self.scroll_area.setWidgetResizable(True)

        self.cards_container = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(8, 8, 8, 8)
        self.cards_layout.setSpacing(6)
        self.cards_layout.addStretch(1)
        self.scroll_area.setWidget(self.cards_container)

        self.content_layout.addWidget(self.scroll_area, 1)

        # Footer Actions
        self.token_btn = DSButton(
            "TMDB API Token…", variant="ghost", icon_name="link", callback=self._open_token_dialog
        )
        self.footer_layout.insertWidget(0, self.token_btn)

        self.close_btn = DSButton("Close", callback=self.reject)
        self.footer_layout.addWidget(self.close_btn)

        self.import_button = DSButton(
            "Import Selected (0)", variant="commit", icon_name="check", callback=self.start_import
        )
        self.import_button.setEnabled(False)
        self.footer_layout.addWidget(self.import_button)

    def _set_status(self, text: str, kind: Optional[str] = None) -> None:
        """Update the status line, applying the shared [status] label styling."""
        self.status_label.setText(text)
        self.status_label.setProperty("status", kind or "")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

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
            self._set_status("Please enter a name, link, or ID to search.", "warn")
            return

        token = self.tmdb_client.get_token()
        if not self.tmdb_client.has_token():
            reply = QMessageBox.question(
                self,
                "TMDB Access Required",
                "A TMDB API Token or Cloudflare Worker URL is required to search people. "
                "Would you like to configure one now?",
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
        self._set_status(f"Searching TMDB for {len(queries)} query(s)…")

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
            tmdb_client=self.tmdb_client,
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
            self._set_status("Search finished with warnings: " + "; ".join(errors), "warn")
        elif not results:
            self._set_status("No matching actresses found on TMDB.", "muted")
        else:
            self._set_status(f"Found {len(results)} actress(es).", "success")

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
        selected_people = [p for p in self._results_data if int(p.get("tmdb_id", 0)) in self._selected_ids]
        if not selected_people:
            return

        token = self.tmdb_client.get_token()
        if not self.tmdb_client.has_token():
            QMessageBox.warning(
                self,
                "TMDB Access Missing",
                "A TMDB API Token or Cloudflare Worker URL is required to import actresses.",
            )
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
            tmdb_client=self.tmdb_client,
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
            self._set_status("No actresses were imported.", "warn")

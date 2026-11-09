"""tmdb_widgets.py — TMDB-powered heroine search field.

``TmdbHeroineEdit`` is a drop-in QLineEdit replacement for the 0.9.0
``CommaSeparatedCompleterLineEdit``. While typing it shows a popup with
photo thumbnails, searching in this order:

  1. the local TMDB cache (instant, offline — actresses the user picked before),
  2. the actress database (names + aliases),
  3. TMDB live search (debounced ~400ms, background thread, needs token).

Enter/click picks the highlighted person: the text segment is replaced
with her name and ``person_chosen`` is emitted with her record so the
app can upsert the actress database and enrich the local cache.
Comma-separated multi-name input keeps working — search applies to the
segment under the cursor.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEvent, Qt, QTimer, Signal, Slot, QRunnable, QThreadPool, QObject, QSize, QPoint
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from design_system.components.flow_layout import DSFlowLayout
from design_system.icons import badge_icon, get_icon
from design_system.tokens import active_tokens

import tmdb

THUMB_PX = 64
_DEBOUNCE_MS = 400
_MAX_RESULTS = 8


class _JobSignals(QObject):
    done = Signal(int, list, bool)  # (seq, results, request_failed)


class _TmdbSearchJob(QRunnable):
    """Background TMDB person search + thumbnail prefetch."""

    def __init__(self, seq: int, query: str, token: Optional[str], signals: _JobSignals, tmdb_client=None):
        super().__init__()
        self._seq = seq
        self._query = query
        self._token = token
        self._signals = signals
        self._client = tmdb_client or tmdb.get_default_client()

    def run(self):  # runs on a worker thread
        results: List[Dict[str, Any]] = []
        request_failed = False
        try:
            # Live typeahead uses a shorter timeout than bulk imports so an
            # unreachable network cannot freeze the popup for 12+ seconds.
            raw = self._client.search_person(self._query, self._token, timeout=5.0)
        except Exception:
            raw = []
            request_failed = True
        for person in (raw or [])[:_MAX_RESULTS]:
            try:
                tid = int(person.get("id"))
            except (TypeError, ValueError):
                continue
            thumb = self._client.download_photo(person.get("profile_path"), tmdb_id=tid, is_thumb=True)
            results.append(
                {
                    "name": person.get("name") or "",
                    "tmdb_id": tid,
                    "gender": person.get("gender", 0),
                    "profile_path": person.get("profile_path"),
                    "thumb": thumb,
                    "known_for": tmdb.known_for_titles(person),
                    "source": "tmdb",
                    "match_score": person.get("_match_score"),
                    "match_kind": person.get("_match_kind"),
                }
            )
        # The widget owns the signal object.  A dialog can close while this
        # request is still running, which deletes that QObject before the
        # thread-pool task gets here.  Treat that as a cancelled request rather
        # than allowing Qt to print "Signal source has been deleted".
        try:
            self._signals.done.emit(self._seq, results, request_failed)
        except RuntimeError:
            pass


def _thumb_pixmap(path: Optional[str]) -> Optional[QPixmap]:
    if not path or not os.path.exists(path):
        return None
    pix = QPixmap(path)
    if pix.isNull():
        return None
    return pix.scaled(
        THUMB_PX,
        THUMB_PX,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


class TmdbHeroineEdit(QLineEdit):
    """Heroine name field with TMDB/cache/codebook photo search popup."""

    person_chosen = Signal(dict)
    search_state = Signal(str)  # searching, results, empty, no-token, error

    def __init__(
        self,
        heroine_names: List[str],
        heroine_data: Dict = None,
        tmdb_cache=None,
        parent=None,
        female_only: bool = True,
        tmdb_client=None,
    ):
        super().__init__(parent)
        self.heroine_names = heroine_names or []
        self.heroine_data = heroine_data or {}
        self.tmdb_cache = tmdb_cache
        self.tmdb_client = tmdb_client or tmdb.get_default_client()
        self.female_only = female_only
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(_DEBOUNCE_MS)
        self._debounce.timeout.connect(self._run_search)

        self._popup = QListWidget()
        self._popup.setWindowFlags(Qt.WindowType.Popup)
        self._popup.setIconSize(QSize(THUMB_PX, THUMB_PX))
        self._popup.setUniformItemSizes(False)
        self._popup.itemClicked.connect(self._on_item_clicked)
        self._popup.hide()

        self._pool = QThreadPool.globalInstance()
        self._signals = _JobSignals(self)
        self._signals.done.connect(self._on_live_results)
        self._seq = 0
        self._active_query = ""
        self._alive = True
        self._prefix = ""
        self._suffix = ""

        self.setPlaceholderText("Type a name — TMDB search with photos…")
        self.textChanged.connect(self._on_text_changed)

    # ------------------------------------------------- segment helpers ---
    def _active_segment(self) -> str:
        """The comma-separated segment under the cursor (what we search)."""
        full = self.text()
        pos = self.cursorPosition()
        start = full.rfind(",", 0, pos)
        if start == -1:
            self._prefix = ""
            seg_start = 0
        else:
            self._prefix = full[: start + 1]
            seg_start = start + 1
        self._suffix = full[pos:]
        return full[seg_start:pos].lstrip()

    # ---------------------------------------------------------- search ---
    def _on_text_changed(self, _text: str):
        self._debounce.stop()
        # Invalidate an already-running worker immediately.  This matters
        # when the local list is empty and its popup is hidden while TMDB is
        # still resolving the query.
        self._seq += 1
        segment = self._active_segment().strip()
        self._active_query = segment
        if len(segment) >= 2:
            self._debounce.start()
        else:
            self._current_items = []
            self._popup.hide()

    def _run_search(self):
        seg = self._active_segment().strip()
        if len(seg) < 2:
            self._popup.hide()
            return
        self._seq += 1
        query_seq = self._seq
        self._active_query = seg
        items = self._local_items(seg)
        self._show_items(items)
        token = self.tmdb_client.get_token()
        if self.tmdb_client.has_token():
            self.search_state.emit("searching")
            # A Worker-only setup has has_token() True but get_token() None;
            # the client resolves credentials/proxy itself, so pass the local
            # token through as-is (possibly None).
            job = _TmdbSearchJob(query_seq, seg, token, self._signals, tmdb_client=self.tmdb_client)
            self._pool.start(job)
        elif not items:
            self.search_state.emit("no-token")
        else:
            self.search_state.emit("results")

    def _local_items(self, seg: str) -> List[Dict[str, Any]]:
        seg_l = seg.lower()
        items: List[Dict[str, Any]] = []
        seen = set()
        # (1) local TMDB cache — instant, offline
        if self.tmdb_cache is not None:
            try:
                cached = self.tmdb_cache.search_prefix(seg, _MAX_RESULTS)
            except Exception:
                cached = []
            for rec in cached:
                seen.add(rec["name"].lower())
                items.append(
                    {
                        "name": rec["name"],
                        "tmdb_id": rec.get("tmdb_id"),
                        "thumb": rec.get("local_photo"),
                        "known_for": rec.get("known_for") or "",
                        "source": "cache",
                        "aliases": rec.get("aliases") or [],
                    }
                )
        # (2) legacy codebook names + aliases
        for full_name, data in (self.heroine_data or {}).items():
            if full_name.lower() in seen:
                continue
            hit = full_name.lower().startswith(seg_l) or any(
                a.lower().startswith(seg_l) for a in data.get("aliases", [])
            )
            if hit:
                seen.add(full_name.lower())
                items.append(
                    {
                        "name": full_name,
                        "tmdb_id": (data.get("tmdb_id") if isinstance(data.get("tmdb_id"), int) else None),
                        "thumb": None,
                        "known_for": data.get("code") or "",
                        "source": "legacy",
                    }
                )
                if len(items) >= _MAX_RESULTS:
                    break

        # Prioritize favorite heroines at top of results
        def _sort_key(it):
            name = it.get("name", "")
            h_data = (self.heroine_data or {}).get(name, {})
            is_fav = bool(h_data.get("is_favorite", False))
            return (not is_fav, name.lower())

        items.sort(key=_sort_key)
        return items

    @Slot(int, list, bool)
    def _on_live_results(self, seq: int, results: List[Dict[str, Any]], request_failed: bool = False):
        if not self._alive or seq != self._seq:
            return  # stale query — ignore
        # A local miss hides the popup, but a current live result should open
        # it.  Compare the field's current segment instead of popup visibility
        # so hidden empty popups do not discard valid live results.
        if not self.isVisible() or self._active_segment().strip() != self._active_query:
            return
        merged = list(self._current_items)
        have = {str(i.get("tmdb_id")) for i in merged if i.get("tmdb_id")}
        explicit_female_count = sum(1 for r in results if r.get("gender") == 1)
        for r in results:
            # TMDB gender: 1 = female, 2 = male, 0/3 = unknown/non-binary.
            # In heroine mode, accept explicit female results always, and
            # unknown-gender results only while the explicit list is sparse.
            if self.female_only:
                gender = r.get("gender")
                if gender not in (1, 0, None):
                    continue
                if gender in (0, None) and explicit_female_count >= 3:
                    continue
            if str(r["tmdb_id"]) in have:
                continue
            # a live hit for a name already shown from cache → skip dupes
            if r["name"].lower() in {i["name"].lower() for i in merged}:
                continue
            merged.append(r)

        # Keep favorites on top, then local/codebook hits, then rank live
        # results by match quality so a typo-recovered candidate stays visible.
        def _sort_key(it):
            name = it.get("name", "")
            h_data = (self.heroine_data or {}).get(name, {})
            is_fav = bool(h_data.get("is_favorite", False))
            is_live = it.get("source") == "tmdb"
            match_score = float(it.get("match_score") or 0.0) if is_live else 0.0
            return (not is_fav, 1 if is_live else 0, -match_score, name.lower())

        merged.sort(key=_sort_key)
        self._show_items(merged[:_MAX_RESULTS])
        if request_failed:
            self.search_state.emit("error")
        else:
            self.search_state.emit("results" if merged else "empty")

    # ----------------------------------------------------------- popup ---
    def _show_items(self, items: List[Dict[str, Any]]):
        self._current_items = items
        self._popup.clear()
        for it in items:
            name = it["name"]
            h_data = (self.heroine_data or {}).get(name, {})
            is_fav = bool(h_data.get("is_favorite", False))

            sub = it.get("known_for") or ""
            tag = {"cache": "local", "legacy": "codebook", "tmdb": "TMDB"}.get(it.get("source"), "")
            if it.get("match_kind") == "close":
                tag = f"{tag} · close match" if tag else "close match"
            if sub or tag:
                label = f"{name}\n{sub + ' · ' if sub else ''}{tag}"
            else:
                label = name
            entry = QListWidgetItem(label)
            thumb = _thumb_pixmap(it.get("thumb"))
            if is_fav:
                tokens = active_tokens()
                if thumb is None:
                    entry.setIcon(get_icon("star_filled", color_override=tokens.ACCENT_WARNING, size=16))
                else:
                    entry.setIcon(
                        badge_icon(
                            thumb,
                            "star_filled",
                            size=THUMB_PX,
                            badge_size=16,
                            color=tokens.ACCENT_WARNING,
                            background=tokens.BG_ELEVATED,
                        )
                    )
            elif thumb is not None:
                entry.setIcon(QIcon(thumb))
            entry.setData(Qt.ItemDataRole.UserRole, it)
            self._popup.addItem(entry)
        if not items:
            self._popup.hide()
            return
        self._popup.setCurrentRow(0)
        point = self.mapToGlobal(self.rect().bottomLeft())
        self._popup.move(point)
        self._popup.setMinimumWidth(max(self.width(), 320))
        self._popup.show()

    def _on_item_clicked(self, entry: QListWidgetItem):
        self._choose(entry.data(Qt.ItemDataRole.UserRole))

    def _choose(self, item: Optional[Dict[str, Any]]):
        if not item:
            return
        self._seq += 1
        self._active_query = ""
        self._popup.hide()
        self._debounce.stop()
        name = item.get("name") or ""
        self.setText(f"{self._prefix}{name}, {self._suffix.lstrip()}")
        self.setCursorPosition(len(self._prefix) + len(name) + 2)
        payload = {
            "name": name,
            "tmdb_id": item.get("tmdb_id"),
            "gender": item.get("gender", 0),
            "profile_path": item.get("profile_path"),
            "known_for": item.get("known_for") or "",
            "aliases": item.get("aliases") or [],
            "source": item.get("source") or "legacy",
        }
        self.person_chosen.emit(payload)

    # -------------------------------------------------------- keyboard ---
    def keyPressEvent(self, event):
        if self._popup.isVisible():
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                row = self._popup.currentRow()
                row += 1 if key == Qt.Key.Key_Down else -1
                self._popup.setCurrentRow(row % max(1, self._popup.count()))
                return
            if key in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Tab):
                cur = self._popup.currentItem()
                if cur is not None:
                    self._choose(cur.data(Qt.ItemDataRole.UserRole))
                    return
            if key == Qt.Key.Key_Escape:
                self._popup.hide()
                return
        else:
            if event.key() == Qt.Key.Key_Down and len(self._active_segment().strip()) >= 2:
                self._run_search()
                return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        self._alive = False
        self._seq += 1
        self._active_query = ""
        self._debounce.stop()
        try:
            self._popup.hide()
        except RuntimeError:
            pass
        super().hideEvent(event)

    def showEvent(self, event):
        self._alive = True
        super().showEvent(event)


class TmdbMoviePopup(QListWidget):
    """Floating popup selector when a TMDB search returns multiple candidate films."""

    movie_chosen = Signal(dict)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Popup)
        self.setIconSize(QSize(36, 50))
        self.setUniformItemSizes(False)
        self.setMinimumWidth(300)
        self.setMaximumHeight(260)
        self.itemClicked.connect(self._on_item_clicked)
        self.hide()

    def show_candidates(self, candidates: List[Dict[str, Any]], target_widget: QWidget) -> None:
        self.clear()
        if not candidates:
            self.hide()
            return

        for item in candidates:
            title = item.get("title", "")
            year = item.get("year", "")
            m_type = item.get("media_type", "movie").upper()
            display_title = f"{title} ({year})" if year else title
            list_item = QListWidgetItem(f"{display_title} • {m_type}")
            list_item.setData(Qt.ItemDataRole.UserRole, item)
            self.addItem(list_item)

        pos = target_widget.mapToGlobal(QPoint(0, target_widget.height()))
        self.move(pos)
        self.setFixedWidth(max(target_widget.width(), 300))
        self.setCurrentRow(0)
        self.show()
        self.setFocus()

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        self.hide()
        if data:
            self.movie_chosen.emit(data)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            cur = self.currentItem()
            if cur:
                self._on_item_clicked(cur)
                return
        elif event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)


class CastChipsBar(QWidget):
    """Quick-Add Cast Chips — pill buttons toggling top-billed cast into ``heroines``."""

    actress_toggled = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cast: List[Dict[str, Any]] = []
        self._chip_buttons: Dict[str, tuple[QPushButton, str]] = {}

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 2, 0, 4)
        main_layout.setSpacing(3)

        self._title_label = QLabel("Quick-add cast:")
        self._title_label.setProperty("class", "field-label")
        main_layout.addWidget(self._title_label)

        self._chips_container = QWidget()
        self._chips_layout = DSFlowLayout(self._chips_container, margin=0, h_spacing=4, v_spacing=4)
        main_layout.addWidget(self._chips_container)

        # Keep the chips row at its natural height inside QFormLayout rows
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setVisible(False)

    def set_cast(self, cast: List[Dict[str, Any]], active_text: str = "") -> None:
        self._cast = cast or []
        self._chip_buttons.clear()

        while self._chips_layout.count() > 0:
            item = self._chips_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()

        if not self._cast:
            self.setVisible(False)
            return

        active_set = {h.strip().lower() for h in active_text.split(",") if h.strip()}

        for person in self._cast:
            if isinstance(person, str):
                name = person.strip()
            elif isinstance(person, dict):
                name = str(person.get("name", "")).strip()
            else:
                continue
            if not name:
                continue
            is_active = name.lower() in active_set
            btn = QPushButton()
            btn.setProperty("class", "cast-chip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(22)
            btn.installEventFilter(self)
            self._update_button_state(btn, name, is_active)
            btn.clicked.connect(lambda checked=False, n=name: self.actress_toggled.emit(n))
            self._chips_layout.addWidget(btn)
            self._chip_buttons[name.lower()] = (btn, name)

        self.setVisible(True)

    def update_active_heroines(self, active_text: str) -> None:
        active_set = {h.strip().lower() for h in (active_text or "").split(",") if h.strip()}
        for lower_name, (btn, original_name) in self._chip_buttons.items():
            is_active = lower_name in active_set
            self._update_button_state(btn, original_name, is_active)

    @property
    def _chips(self) -> Dict[str, QPushButton]:
        return {k: v[0] for k, v in self._chip_buttons.items()}

    def _update_button_state(self, btn: QPushButton, name: str, is_active: bool) -> None:
        """Flips a chip between an idle plus and a check for assigned cast."""
        btn.setProperty("active", "true" if is_active else "false")
        btn.setText(name)
        self._apply_chip_icon(btn, is_active, hovered=False)
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _apply_chip_icon(self, btn: QPushButton, is_active: bool, *, hovered: bool) -> None:
        """Matches the glyph tint to the chip text: text2 at rest, text on hover."""
        tokens = active_tokens()
        colour = tokens.TEXT_PRIMARY if (is_active or hovered) else tokens.TEXT_SECONDARY
        btn.setIcon(get_icon("check" if is_active else "plus", color_override=colour, size=14))
        btn.setIconSize(QSize(14, 14))

    def eventFilter(self, watched, event):
        """Brightens the glyph on hover, mirroring the chip's QSS text colour."""
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            for btn, _name in self._chip_buttons.values():
                if watched is btn:
                    self._apply_chip_icon(
                        btn,
                        btn.property("active") == "true",
                        hovered=event.type() == QEvent.Type.Enter,
                    )
                    break
        return super().eventFilter(watched, event)

    def refresh_theme(self) -> None:
        """Re-tints the chip glyphs; the chip text colour follows the QSS polish."""
        for btn, original_name in self._chip_buttons.values():
            self._update_button_state(btn, original_name, btn.property("active") == "true")

    def clear_cast(self) -> None:
        self.set_cast([])

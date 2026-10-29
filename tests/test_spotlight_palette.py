"""test_spotlight_palette.py — Unit tests for SpotlightSearchPalette."""

from __future__ import annotations

from unittest.mock import MagicMock

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent, QPixmap
from PySide6.QtWidgets import QApplication, QDialog

app = QApplication.instance() or QApplication([])

from ui.dialogs.spotlight_palette import SpotlightSearchPalette


SAMPLE_CANDIDATES = [
    {
        "id": 1072790,
        "title": "Leo",
        "year": "2023",
        "media_type": "movie",
        "overview": "Parthiban is a mild-mannered cafe owner in Thekkady...",
        "poster_path": "/pGZqc0jLg9m5U.jpg",
        "popularity": 45.8,
        "url": "https://www.themoviedb.org/movie/1072790",
    },
    {
        "id": 1075794,
        "title": "Leo",
        "year": "2023",
        "media_type": "movie",
        "overview": "A 74-year-old lizard named Leo and his turtle friend...",
        "poster_path": "/vmFXh0E.jpg",
        "popularity": 32.1,
        "url": "https://www.themoviedb.org/movie/1075794",
    },
]


def test_spotlight_palette_initial_state():
    palette = SpotlightSearchPalette()
    assert palette.windowTitle() == "Spotlight Search"
    assert palette.root_layout.itemAt(0).widget().objectName() == "SpotlightHeader"
    assert palette.candidate_list.count() == 0
    assert not palette.select_btn.isEnabled()
    assert palette.search_input.text() == ""
    assert palette._preferred_size.width() == 880
    assert palette._preferred_size.height() == 560
    assert palette.preview_poster_lbl.parent() == palette.poster_card
    assert palette.preview_poster_lbl.pixmap() is not None


def test_spotlight_palette_open_for_query_with_candidates():
    palette = SpotlightSearchPalette()
    palette.open_for_query("Leo", candidates=SAMPLE_CANDIDATES)

    assert palette.search_input.text() == "Leo"
    assert palette.search_input.hasSelectedText()
    assert palette.candidate_list.count() == 2
    assert palette.candidate_list.currentRow() == 0
    assert palette.status_label.text() == "2 results"
    assert palette.select_btn.isEnabled()

    selected = palette.selected_movie()
    assert selected is not None
    assert selected["id"] == 1072790
    assert palette.preview_title_lbl.text() == "Leo"
    assert palette.preview_year_badge.text() == "2023"
    assert "1072790" in palette.preview_sub_lbl.text()
    assert "Parthiban" in palette.preview_overview_lbl.text()


def test_spotlight_palette_arrow_navigation_via_event_filter():
    palette = SpotlightSearchPalette()
    palette.open_for_query("Leo", candidates=SAMPLE_CANDIDATES)
    assert palette.candidate_list.currentRow() == 0

    # Simulate Key_Down in search_input
    down_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
    palette.eventFilter(palette.search_input, down_event)
    assert palette.candidate_list.currentRow() == 1

    selected = palette.selected_movie()
    assert selected is not None
    assert selected["id"] == 1075794
    assert "lizard" in palette.preview_overview_lbl.text()

    # Simulate Key_Up in search_input
    up_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier)
    palette.eventFilter(palette.search_input, up_event)
    assert palette.candidate_list.currentRow() == 0


def test_spotlight_palette_commit_selection():
    palette = SpotlightSearchPalette()
    palette.open_for_query("Leo", candidates=SAMPLE_CANDIDATES)

    emitted = []
    palette.movieChosen.connect(emitted.append)

    # Click Select Movie button
    palette.select_btn.click()

    assert len(emitted) == 1
    assert emitted[0]["id"] == 1072790
    assert palette.result() == QDialog.DialogCode.Accepted


def test_spotlight_palette_double_click_commit():
    palette = SpotlightSearchPalette()
    palette.open_for_query("Leo", candidates=SAMPLE_CANDIDATES)

    emitted = []
    palette.movieChosen.connect(emitted.append)

    # Double click item 1
    item = palette.candidate_list.item(1)
    palette.candidate_list.setCurrentRow(1)
    palette._on_item_double_clicked(item)

    assert len(emitted) == 1
    assert emitted[0]["id"] == 1075794
    assert palette.result() == QDialog.DialogCode.Accepted


def test_spotlight_palette_poster_cache_update(tmp_path):
    palette = SpotlightSearchPalette()
    palette.open_for_query("Leo", candidates=SAMPLE_CANDIDATES)

    # Create dummy image
    img_path = tmp_path / "test_poster.jpg"
    pix = QPixmap(100, 150)
    pix.fill(Qt.GlobalColor.blue)
    pix.save(str(img_path))

    # Simulate poster loaded signal
    palette._on_poster_loaded(1072790, str(img_path))

    cached = palette.get_poster_pixmap(1072790)
    assert cached is not None
    assert not cached.isNull()
    assert cached.width() == 100
    assert cached.height() == 150


def test_spotlight_palette_merges_cache_at_top():
    mock_client = MagicMock()
    cached_movie = {
        "id": 999999,
        "title": "Leo (Cached Edition)",
        "year": "2023",
        "media_type": "movie",
        "overview": "Cached film",
    }
    mock_client.search_cached_movies.return_value = [cached_movie]
    mock_client.search_media.return_value = SAMPLE_CANDIDATES

    palette = SpotlightSearchPalette(tmdb_client=mock_client)
    palette.open_for_query("Leo")

    # Synchronously cached item is populated immediately
    assert palette.candidate_list.count() == 1
    assert palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)["id"] == 999999
    assert palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)["is_cached"] is True

    # Simulate network results returning
    palette._on_search_results(palette._seq, SAMPLE_CANDIDATES)

    # Merged list: cached is first, followed by live TMDB candidates
    assert palette.candidate_list.count() == 3
    assert palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)["id"] == 999999
    assert palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)["is_cached"] is True
    assert palette.candidate_list.item(1).data(Qt.ItemDataRole.UserRole)["id"] == 1072790
    assert palette.candidate_list.item(2).data(Qt.ItemDataRole.UserRole)["id"] == 1075794


def test_spotlight_palette_search_modes_and_persistence():
    mock_store = MagicMock()
    mock_store.get.return_value = "hybrid"

    palette = SpotlightSearchPalette(settings_store=mock_store)
    assert palette.search_mode == "hybrid"
    assert palette._btn_hybrid.isChecked()
    assert not palette._btn_cache.isChecked()
    assert not palette._btn_live.isChecked()

    emitted_modes = []
    palette.searchModeChanged.connect(emitted_modes.append)

    palette.set_search_mode("cache_only")
    assert palette.search_mode == "cache_only"
    assert palette._btn_cache.isChecked()
    assert not palette._btn_hybrid.isChecked()
    mock_store.update.assert_called_with(movie_search_mode="cache_only", auto_save=True)
    assert emitted_modes == ["cache_only"]

    palette.set_search_mode("live_only")
    assert palette.search_mode == "live_only"
    assert palette._btn_live.isChecked()
    mock_store.update.assert_called_with(movie_search_mode="live_only", auto_save=True)
    assert emitted_modes == ["cache_only", "live_only"]


def test_spotlight_palette_cache_only_mode():
    mock_client = MagicMock()
    cached_movie = {
        "id": 8888,
        "title": "Cached Solo",
        "year": "2021",
        "media_type": "movie",
    }
    mock_client.search_cached_movies.return_value = [cached_movie]

    palette = SpotlightSearchPalette(tmdb_client=mock_client)
    palette.set_search_mode("cache_only", persist=False)
    palette.open_for_query("Solo")

    # Only cached results loaded
    assert palette.candidate_list.count() == 1
    assert palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)["id"] == 8888
    assert "1 cached result" in palette.status_label.text()
    mock_client.search_cached_movies.assert_called_with("Solo")
    # Network search media was never called
    mock_client.search_media.assert_not_called()


def test_spotlight_palette_live_only_mode():
    mock_client = MagicMock()
    mock_client.has_token.return_value = True
    cached_movie = {
        "id": 7777,
        "title": "Stale Cached Title",
        "year": "2020",
        "media_type": "movie",
    }
    mock_client.search_cached_movies.return_value = [cached_movie]

    palette = SpotlightSearchPalette(tmdb_client=mock_client)
    palette.set_search_mode("live_only", persist=False)
    palette.open_for_query("Leo")

    # In live_only, stale cache is bypassed initially
    assert palette.candidate_list.count() == 0
    assert palette.status_label.text() == "Searching live…"

    # Network results arrive
    palette._on_search_results(palette._seq, SAMPLE_CANDIDATES)

    # Only live candidates are shown (no stale cache prepended)
    assert palette.candidate_list.count() == 2
    assert palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)["id"] == 1072790
    assert not palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole).get("is_cached")
    assert palette.candidate_list.item(1).data(Qt.ItemDataRole.UserRole)["id"] == 1075794


def test_spotlight_palette_live_only_offline_fallback():
    mock_client = MagicMock()
    mock_client.has_token.return_value = False
    cached_movie = {
        "id": 6666,
        "title": "Offline Cache",
        "year": "2022",
        "media_type": "movie",
    }
    mock_client.search_cached_movies.return_value = [cached_movie]

    palette = SpotlightSearchPalette(tmdb_client=mock_client)
    palette.set_search_mode("live_only", persist=False)
    palette.open_for_query("Offline")

    # Fallback to local cache triggered with offline badge
    assert palette.candidate_list.count() == 1
    assert palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)["id"] == 6666
    assert "Offline (Cache Fallback)" in palette.status_label.text()


def test_spotlight_palette_hotkeys_switch_modes():
    palette = SpotlightSearchPalette()
    assert palette.search_mode == "hybrid"

    # Alt+2 -> cache_only
    alt_2 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    palette.eventFilter(palette.search_input, alt_2)
    assert palette.search_mode == "cache_only"
    assert palette._btn_cache.isChecked()

    # Alt+3 -> live_only
    alt_3 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_3, Qt.KeyboardModifier.AltModifier)
    palette.eventFilter(palette.search_input, alt_3)
    assert palette.search_mode == "live_only"
    assert palette._btn_live.isChecked()

    # Alt+1 -> hybrid
    alt_1 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_1, Qt.KeyboardModifier.AltModifier)
    palette.eventFilter(palette.search_input, alt_1)
    assert palette.search_mode == "hybrid"
    assert palette._btn_hybrid.isChecked()


def test_spotlight_palette_selection_commits_phase1_save():
    mock_client = MagicMock()
    palette = SpotlightSearchPalette(tmdb_client=mock_client)
    palette.open_for_query("Leo", candidates=SAMPLE_CANDIDATES)

    palette.select_btn.click()

    # Phase 1 synchronous save was called before accept
    mock_client.save_movie.assert_called_once()
    saved = mock_client.save_movie.call_args[0][0]
    assert saved["id"] == 1072790
    assert saved["title"] == "Leo"

"""test_spotlight_palette.py — Unit tests for SpotlightSearchPalette."""

from __future__ import annotations

from unittest.mock import MagicMock

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPixmap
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


SAMPLE_HEROINE_DATA = {
    "Trisha": {
        "code": "TRISHA",
        "aliases": ["Trisha Krishnan"],
        "is_favorite": True,
        "tmdb_id": 54321,
        "tags": ["Tamil", "Telugu"],
    },
    "Samantha Ruth Prabhu": {
        "code": "SAMANTHA",
        "aliases": ["Samantha", "Sam"],
        "is_favorite": True,
        "tmdb_id": 54322,
        "tags": ["Telugu"],
    },
    "Nayanthara": {
        "code": "NAYAN",
        "aliases": ["Lady Superstar"],
        "is_favorite": False,
        "tmdb_id": 54323,
    },
    "Keerthy Suresh": {
        "code": "KEERTHY",
        "aliases": [],
        "is_favorite": False,
    },
}


def test_spotlight_palette_switch_to_actresses_mode():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    assert palette.palette_mode == "movies"
    assert not palette.movie_mode_container.isHidden()
    assert palette._offline_codebook_pill.isHidden()
    assert palette.select_btn.text() == "Select Movie"

    palette.set_palette_mode("actresses")
    assert palette.palette_mode == "actresses"
    assert palette.movie_mode_container.isHidden()
    assert not palette._offline_codebook_pill.isHidden()
    assert palette.select_btn.text() == "Apply Cast (0)"
    assert "Search codebook" in palette.search_input.placeholderText()


def test_spotlight_palette_open_for_actresses_pre_checks():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    palette.open_for_actresses(active_heroines=["Trisha", "Samantha Ruth Prabhu"])

    assert palette.palette_mode == "actresses"
    assert palette._checked_heroines == {"Trisha", "Samantha Ruth Prabhu"}
    assert palette.select_btn.text() == "Apply Cast (2)"
    assert palette.candidate_list.count() == 4

    # Checked heroines are ordered at the top
    first_item = palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)
    assert first_item["canonical_name"] in ("Samantha Ruth Prabhu", "Trisha")


def test_spotlight_palette_space_key_and_click_toggle_checkbox():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    palette.open_for_actresses()
    assert len(palette._checked_heroines) == 0
    assert palette.select_btn.text() == "Apply Cast (0)"

    first_item = palette.candidate_list.item(0)
    first_name = first_item.data(Qt.ItemDataRole.UserRole)["canonical_name"]

    # 1. Clicking on card body (x > 36) selects the item to preview WITHOUT toggling checkmark
    body_click = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(100, 20),
        QPointF(100, 20),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    palette.eventFilter(palette.candidate_list.viewport(), body_click)
    assert first_name not in palette._checked_heroines
    assert palette.select_btn.text() == "Apply Cast (0)"
    assert palette.candidate_list.currentRow() == 0

    # 2. Clicking on checkbox area (x <= 36) toggles checkmark
    cb_click = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(15, 20),
        QPointF(15, 20),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    palette.eventFilter(palette.candidate_list.viewport(), cb_click)
    assert first_name in palette._checked_heroines
    assert palette.select_btn.text() == "Apply Cast (1)"

    # Clicking checkbox again unchecks
    palette.eventFilter(palette.candidate_list.viewport(), cb_click)
    assert first_name not in palette._checked_heroines
    assert palette.select_btn.text() == "Apply Cast (0)"

    # 3. Space key toggles currently selected item
    space_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    palette.keyPressEvent(space_event)
    assert first_name in palette._checked_heroines
    assert palette.select_btn.text() == "Apply Cast (1)"


def test_spotlight_palette_apply_cast_emits_heroines_chosen():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    palette.open_for_actresses(active_heroines=["Trisha"])

    emitted = []
    palette.heroinesChosen.connect(emitted.append)
    palette.select_btn.click()

    assert len(emitted) == 1
    assert emitted[0] == ["Trisha"]


def test_spotlight_palette_custom_heroine_addition():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    palette.open_for_actresses(query="Brand New Heroine")

    assert palette.candidate_list.count() == 1
    item_data = palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)
    assert item_data.get("is_custom") is True
    assert item_data["canonical_name"] == "Brand New Heroine"

    # Clicking checkbox checks the custom heroine
    cb_click = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(15, 20),
        QPointF(15, 20),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    palette.eventFilter(palette.candidate_list.viewport(), cb_click)
    assert "Brand New Heroine" in palette._checked_heroines
    assert palette.select_btn.text() == "Apply Cast (1)"


def test_spotlight_palette_deselect_all_action():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    palette.open_for_actresses(active_heroines=["Trisha", "Nayanthara"])

    assert len(palette._checked_heroines) == 2
    assert palette.select_btn.text() == "Apply Cast (2)"
    assert not palette.deselect_all_btn.isHidden()

    # Click Deselect All button
    palette.deselect_all_btn.click()

    assert len(palette._checked_heroines) == 0
    assert palette.select_btn.text() == "Apply Cast (0)"
    assert palette.deselect_all_btn.isHidden()
    assert "0 checked" in palette.status_label.text()


def test_spotlight_palette_mode_switch_preserves_query_and_selects_all():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    palette.open_for_query("Trisha")
    assert palette.palette_mode == "movies"
    assert palette.search_input.text() == "Trisha"

    # Switch to actresses mode
    palette.set_palette_mode("actresses")
    assert palette.palette_mode == "actresses"
    assert palette.search_input.text() == "Trisha"
    assert palette.search_input.hasSelectedText()
    assert palette.candidate_list.count() == 1
    first_item = palette.candidate_list.item(0).data(Qt.ItemDataRole.UserRole)
    assert first_item["canonical_name"] == "Trisha"

    # Switch back to movies mode
    palette.set_palette_mode("movies")
    assert palette.palette_mode == "movies"
    assert palette.search_input.text() == "Trisha"
    assert palette.search_input.hasSelectedText()


def test_spotlight_palette_hotkeys_switch_palette_modes():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    assert palette.palette_mode == "movies"

    # Ctrl+Shift+K switches to Actresses mode
    ctrl_shift_k = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_K,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    palette.eventFilter(palette.search_input, ctrl_shift_k)
    assert palette.palette_mode == "actresses"

    # Ctrl+K switches back to Movies mode
    ctrl_k = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    palette.eventFilter(palette.search_input, ctrl_k)
    assert palette.palette_mode == "movies"


def test_spotlight_shortcuts_legend_toggle_visibility():
    palette = SpotlightSearchPalette(heroine_data=SAMPLE_HEROINE_DATA)
    assert palette.palette_mode == "movies"
    assert palette._legend_movies_widget.isHidden() is False
    assert palette._legend_actresses_widget.isHidden() is True

    # Switch to actresses mode
    palette.set_palette_mode("actresses")
    assert palette._legend_movies_widget.isHidden() is True
    assert palette._legend_actresses_widget.isHidden() is False

    # Switch back to movies mode
    palette.set_palette_mode("movies")
    assert palette._legend_movies_widget.isHidden() is False
    assert palette._legend_actresses_widget.isHidden() is True

"""test_spotlight_palette.py — Unit tests for SpotlightSearchPalette."""

from __future__ import annotations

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
    assert palette.candidate_list.count() == 0
    assert not palette.select_btn.isEnabled()
    assert palette.search_input.text() == ""
    assert palette._preferred_size.width() == 880
    assert palette._preferred_size.height() == 560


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
    assert "2023" in palette.preview_sub_lbl.text()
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

"""Unit tests for layout redesign: horizontal splitter, right sidebar inspector, tabs, and selection counters."""

import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidgetItem

app = QApplication.instance() or QApplication([])

from rename_app import ClipRenamerApp
from design_system import DSButton, DSSearchInput
from ui import highlight_filename_syntax


@pytest.fixture
def renamer_app(tmp_path):
    # Every artefact lands in a throwaway Data Directory, never the real one.
    from data_directory import DataDirectory

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield window
    window.close()


def test_main_splitter_horizontal_layout(renamer_app):
    assert renamer_app.main_splitter.orientation() == Qt.Orientation.Horizontal
    # Central widget has file table on left and sidebar on right
    assert renamer_app.main_splitter.count() == 2
    assert renamer_app.main_splitter.widget(0) == renamer_app.file_table
    assert renamer_app.main_splitter.widget(1) == renamer_app.sidebar_widget


def test_sidebar_inspector_structure(renamer_app):
    panel = renamer_app.inspector_panel
    assert hasattr(renamer_app, "sidebar_widget")
    # The panel's own mode replaces the retired compatibility tab container.
    assert panel.mode == "empty"
    assert hasattr(panel, "thumbnail_label")
    assert hasattr(panel, "duration_label")


def test_sidebar_toggle(renamer_app):
    assert not renamer_app.sidebar_widget.isHidden()
    assert renamer_app.sidebar_toggle_btn.isChecked()
    assert renamer_app.toggle_sidebar_action.isChecked()
    assert renamer_app.toggle_sidebar_action.shortcut().toString() == "Ctrl+B"

    # Toggle off
    renamer_app.toggle_sidebar()
    assert renamer_app.sidebar_widget.isHidden()
    assert not renamer_app.sidebar_toggle_btn.isChecked()
    assert not renamer_app.toggle_sidebar_action.isChecked()

    # Toggle on
    renamer_app.toggle_sidebar()
    assert not renamer_app.sidebar_widget.isHidden()
    assert renamer_app.sidebar_toggle_btn.isChecked()
    assert renamer_app.toggle_sidebar_action.isChecked()


def test_selection_counter_and_adaptive_tabs(renamer_app):
    from rename_app import VideoFile

    table = renamer_app.file_table
    panel = renamer_app.inspector_panel
    assert renamer_app.selection_count_label.text() == "0 files"

    # Add 3 real clips so the inspector can resolve a selection mode
    for r in range(3):
        video = VideoFile(f"C:/fake/path/Clip{r}.mp4")
        renamer_app._add_video_to_table(video)

    renamer_app.update_selection_counter()
    assert renamer_app.selection_count_label.text() == "3 files"

    # Select 1 row -> single mode
    table.selectRow(0)
    assert panel.mode == "single"
    assert "1 of 3 selected" in renamer_app.selection_count_label.text()

    # Select all rows -> bulk mode
    table.selectAll()
    assert panel.mode == "bulk"
    assert "3 of 3 selected" in renamer_app.selection_count_label.text()

    # Clear selection -> empty mode
    table.clearSelection()
    assert panel.mode == "empty"
    assert renamer_app.selection_count_label.text() == "3 files"


def test_status_bar_unified_actions(renamer_app):
    # Central layout contains command bar and work area (which wraps splitter + activity strip)
    assert renamer_app.centralWidget().layout().count() == 2
    assert renamer_app.centralWidget().layout().itemAt(0).widget() == renamer_app.command_bar
    assert renamer_app.centralWidget().layout().itemAt(1).widget() == renamer_app.work_area
    assert renamer_app.work_area.layout().itemAt(0).widget() == renamer_app.main_splitter
    assert renamer_app.work_area.layout().itemAt(1).widget() == renamer_app.activity_strip

    # Global action buttons are permanently embedded in the status bar
    assert hasattr(renamer_app, "status_actions_widget")
    assert not hasattr(renamer_app, "preview_all_btn")
    assert renamer_app.history_btn.parent() == renamer_app.status_actions_widget
    assert renamer_app.rename_btn.parent() == renamer_app.status_actions_widget


def test_modern_command_bar_and_invert_selection(renamer_app):
    # Verify 3-zone layout elements
    assert renamer_app.command_bar.objectName() == "CommandBar"
    assert hasattr(renamer_app, "select_files_btn")
    assert isinstance(renamer_app.select_files_btn, DSButton)
    assert renamer_app.select_files_btn.property("variant") == "default"
    assert renamer_app.select_files_btn.property("buttonSize") == "sm"

    assert hasattr(renamer_app, "select_btn")
    assert isinstance(renamer_app.select_btn, DSButton)
    assert renamer_app.select_btn.property("variant") == "default"
    assert renamer_app.select_btn.property("buttonSize") == "sm"
    assert hasattr(renamer_app, "select_menu")

    assert hasattr(renamer_app, "remove_files_btn")
    assert isinstance(renamer_app.remove_files_btn, DSButton)
    assert renamer_app.remove_files_btn.property("variant") == "ghost"
    assert renamer_app.remove_files_btn.property("buttonSize") == "sm"

    assert isinstance(renamer_app.search_edit, DSSearchInput)
    assert renamer_app.search_edit.objectName() == "PillSearch"

    assert renamer_app.selection_count_label.objectName() == "SelectionCountPill"

    assert isinstance(renamer_app.sidebar_toggle_btn, DSButton)
    assert renamer_app.sidebar_toggle_btn.isCheckable()
    assert renamer_app.sidebar_toggle_btn.objectName() == "InspectorToggleBtn"

    # Add 2 rows and test invert_selection
    table = renamer_app.file_table
    for r in range(2):
        table.insertRow(r)
        for c in range(table.columnCount()):
            table.setItem(r, c, QTableWidgetItem(f"Row {r} Col {c}"))

    # Select row 0
    table.selectRow(0)
    assert len(table.selectionModel().selectedRows()) == 1
    assert table.selectionModel().selectedRows()[0].row() == 0

    # Invert selection -> row 1 selected, row 0 unselected
    renamer_app.invert_selection()
    assert len(table.selectionModel().selectedRows()) == 1
    assert table.selectionModel().selectedRows()[0].row() == 1


def test_table_delegates_installed(renamer_app):
    from design_system.components.table import DSCurrentRowDelegate
    from ui.widgets.modern_widgets import BadgeItemDelegate, MonospaceItemDelegate

    del_res = renamer_app.file_table.itemDelegateForColumn(renamer_app.COL_RESOLUTION)
    del_fmt = renamer_app.file_table.itemDelegateForColumn(renamer_app.COL_MEDIA_FORMAT)
    del_dur = renamer_app.file_table.itemDelegateForColumn(renamer_app.COL_DURATION)

    # Item 15 wraps each per-column delegate in DSCurrentRowDelegate so
    # the current-row ring has no gaps at those columns.
    assert isinstance(del_res, DSCurrentRowDelegate)
    assert isinstance(del_fmt, DSCurrentRowDelegate)
    assert isinstance(del_dur, DSCurrentRowDelegate)
    assert isinstance(del_res._inner, BadgeItemDelegate)
    assert isinstance(del_fmt._inner, BadgeItemDelegate)
    assert isinstance(del_dur._inner, MonospaceItemDelegate)

    # The table's default delegate is the ring delegate itself.
    assert isinstance(renamer_app.file_table.itemDelegate(), DSCurrentRowDelegate)

    # Test badge color derivation (delegates read live design_system tokens)
    from design_system.tokens import get_tokens

    tokens = get_tokens("dark")
    bg_4k, fg_4k, border_4k = del_res._inner._get_badge_colors("4K", tokens)
    assert bg_4k == tokens.BADGE_4K_BG
    assert fg_4k == tokens.BADGE_4K_FG
    assert border_4k == tokens.BADGE_4K_BORDER

    bg_1080, fg_1080, border_1080 = del_res._inner._get_badge_colors("1080p", tokens)
    assert bg_1080 == tokens.BADGE_1080_BG
    assert border_1080 == tokens.BADGE_1080_BORDER

    bg_hdr, fg_hdr, border_hdr = del_fmt._inner._get_badge_colors("HDR10", tokens)
    assert bg_hdr == tokens.BADGE_HDR_BG
    assert border_hdr == tokens.BADGE_HDR_BORDER


def test_inspector_header_and_clipboard_copy(renamer_app):
    panel = renamer_app.inspector_panel
    assert hasattr(panel, "sidebar_close_btn")
    assert hasattr(panel, "copy_preview_btn")

    # Clicking close button toggles sidebar
    assert not renamer_app.sidebar_widget.isHidden()
    panel.sidebar_close_btn.click()
    assert renamer_app.sidebar_widget.isHidden()
    renamer_app.toggle_sidebar()
    assert not renamer_app.sidebar_widget.isHidden()

    # Test copy preview to clipboard
    panel.set_raw_preview("TestMovie.2024.1080p.WEBDL.HN0.mkv")
    panel.copy_preview_to_clipboard()
    cb_text = QApplication.clipboard().text()
    assert cb_text == "TestMovie.2024.1080p.WEBDL.HN0.mkv"


def test_no_compact_density_and_clean_theme_menu(renamer_app):
    # Verify compact density has been scrapped
    assert not hasattr(renamer_app, "compact_density_action")
    assert not hasattr(renamer_app, "toggle_density")

    # Verify settings dict contains no density key
    renamer_app.save_settings()
    import json

    with open(renamer_app.settings_path, "r") as f:
        settings = json.load(f)
    assert "density" not in settings
    assert settings.get("theme") in ("light", "dark")


def test_empty_drop_zone_overlay(renamer_app):
    from ui.widgets.modern_widgets import EmptyDropZoneOverlay
    from rename_app import VideoFile

    assert hasattr(renamer_app, "empty_drop_zone")
    assert isinstance(renamer_app.empty_drop_zone, EmptyDropZoneOverlay)
    assert renamer_app.empty_drop_zone.parent() == renamer_app.file_table.viewport()

    # Initial state: table is empty, so drop zone is visible (not hidden)
    assert renamer_app.file_table.rowCount() == 0
    assert not renamer_app.empty_drop_zone.isHidden()

    # Add a video to table -> drop zone becomes hidden
    v = VideoFile("C:/fake/path/Sample_Video.mp4")
    renamer_app._add_video_to_table(v)
    assert renamer_app.file_table.rowCount() == 1
    assert renamer_app.empty_drop_zone.isHidden()

    # Select and remove the video -> drop zone becomes unhidden again
    renamer_app.file_table.selectRow(0)
    renamer_app.remove_selected_files()
    assert renamer_app.file_table.rowCount() == 0
    assert not renamer_app.empty_drop_zone.isHidden()


def test_unified_adaptive_inspector(renamer_app):
    from rename_app import VideoFile
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    panel = renamer_app.inspector_panel

    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v1.movie_name = "Nannaku Prematho"
    v1.year = "2016"
    v1.source = "WEB-DL"
    v2 = VideoFile("C:/fake/path/Clip2.mp4")
    v2.movie_name = "Nannaku Prematho"
    v2.year = "2016"
    v2.source = "HDTV"

    renamer_app._add_video_to_table(v1)
    renamer_app._add_video_to_table(v2)

    # 1. Single selection mode
    renamer_app.file_table.selectRow(0)
    renamer_app.on_file_select_table()
    assert panel.mode == "single"
    assert panel.action_btn.text() == "Update Selected Clip"
    assert panel.action_btn.property("variant") == "commit"
    assert panel.bulk_use_original_for_scene_checkbox.isHidden()
    assert not panel.use_original_filename_as_scene_btn.isHidden()

    # 2. Multi-selection bulk mode (2 clips)
    renamer_app.file_table.setRangeSelected(
        QTableWidgetSelectionRange(0, 0, 1, renamer_app.file_table.columnCount() - 1), True
    )
    renamer_app.on_file_select_table()
    assert panel.mode == "bulk"
    assert "Apply to All 2 Selected Clips" in panel.action_btn.text()
    assert panel.action_btn.property("variant") == "primary"
    # Shared movie value is shown
    assert panel.movie_edit.text() == "Nannaku Prematho"
    # Differing source value is cleared with placeholder
    assert panel.source_edit.text() == ""
    assert panel.source_edit.placeholderText() == "Mixed"
    assert not panel.bulk_use_original_for_scene_checkbox.isHidden()
    assert panel.use_original_filename_as_scene_btn.isHidden()


def test_bulk_preview_falls_back_to_first_clip(renamer_app):
    """Blank bulk fields must not leak engine fallbacks (".2016.HN0...") into the preview."""
    from rename_app import VideoFile
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    panel = renamer_app.inspector_panel

    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v1.movie_name = "Nannaku Prematho"
    v1.year = "2016"
    v1.source = "WEB-DL"
    v1.scene_tag = "fight"
    v1.media_info.update({"resolution": "1080p", "media_format": "SDR"})

    v2 = VideoFile("C:/fake/path/Clip2.mp4")
    v2.movie_name = "Theri"
    v2.year = "2016"
    v2.source = "HDTV"
    v2.scene_tag = "dance"
    v2.media_info.update({"resolution": "720p", "media_format": "SDR"})

    renamer_app._add_video_to_table(v1)
    renamer_app._add_video_to_table(v2)

    renamer_app.file_table.setRangeSelected(
        QTableWidgetSelectionRange(0, 0, 1, renamer_app.file_table.columnCount() - 1), True
    )
    renamer_app.on_file_select_table()

    # Mixed movie/scene values clear the fields; the preview must still render
    # the first selected clip's full name, not blank-field fallbacks.
    assert panel.movie_edit.text() == ""
    preview = panel.raw_preview_text
    assert preview.startswith(("Nannaku.Prematho", "Nannaku Prematho"))
    assert "2016" in preview

    # Bulk-mode clarification hint is shown; hidden again in single mode.
    assert not panel.preview_scope_hint.isHidden()
    renamer_app.file_table.selectRow(0)
    renamer_app.on_file_select_table()
    assert panel.preview_scope_hint.isHidden()

    # Bulk "From Filename for all" previews the original basename as the scene.
    renamer_app.file_table.setRangeSelected(
        QTableWidgetSelectionRange(0, 0, 1, renamer_app.file_table.columnCount() - 1), True
    )
    renamer_app.on_file_select_table()
    panel.bulk_use_original_for_scene_checkbox.setChecked(True)
    assert "Clip1" in panel.raw_preview_text
    panel.bulk_use_original_for_scene_checkbox.setChecked(False)


def test_horizontal_scrollbar_eliminated_and_word_wrap(renamer_app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QSizePolicy

    # Horizontal scrollbar policy on inspector scroll area must be ScrollBarAlwaysOff
    assert hasattr(renamer_app.inspector_panel, "inspector_scroll")
    assert (
        renamer_app.inspector_panel.inspector_scroll.horizontalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )

    # Preview label must have word wrap enabled and horizontal size policy Ignored
    assert renamer_app.inspector_panel.preview_label.wordWrap() is True
    assert renamer_app.inspector_panel.preview_label.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Ignored

    # Test syntax highlighter generates wrapping CSS
    long_name = "[scloudx.lol].Nannaku.Prematho.Telugu.SUNNXT.WEB.DL.1080p.AVC.DD5.1.192KbpsAAC2.0.Halwa.5.5GB.2016.1080p.SRC.HN0.mp4"
    html = highlight_filename_syntax(long_name)
    assert "word-break: break-all" in html
    assert "overflow-wrap: anywhere" in html


def test_movie_enrichment_and_cast_chips_ui(renamer_app):
    panel = renamer_app.inspector_panel
    assert hasattr(panel, "tmdb_movie_search_btn")
    assert hasattr(panel, "tmdb_movie_link_btn")
    assert hasattr(panel, "cast_chips_bar")

    # Link button initially hidden
    assert panel.tmdb_movie_link_btn.isHidden()

    # Setting movie link makes button visible
    panel.set_movie_link("https://www.themoviedb.org/movie/12345")
    assert not panel.tmdb_movie_link_btn.isHidden()
    assert panel._movie_tmdb_url == "https://www.themoviedb.org/movie/12345"

    # Set cast
    cast_sample = [
        {"id": 101, "name": "Samantha Ruth Prabhu", "character": "Anasuya"},
        {"id": 102, "name": "Anupama Parameswaran", "character": "Nagavalli"},
    ]
    panel.set_movie_cast(cast_sample)
    assert not panel.cast_chips_bar.isHidden()
    assert len(panel.cast_chips_bar._chips) == 2

    # Click first chip to toggle actress into heroines_edit
    chip1 = panel.cast_chips_bar._chips["samantha ruth prabhu"]
    assert chip1.property("class") == "cast-chip"
    chip1.click()
    assert "Samantha Ruth Prabhu" in panel.heroines_edit.text()
    assert chip1.property("active") == "true"

    # Click second chip to add
    chip2 = panel.cast_chips_bar._chips["anupama parameswaran"]
    chip2.click()
    assert "Anupama Parameswaran" in panel.heroines_edit.text()
    assert chip2.property("active") == "true"

    # Click first chip again to toggle off
    chip1.click()
    assert "Samantha Ruth Prabhu" not in panel.heroines_edit.text()
    assert "Anupama Parameswaran" in panel.heroines_edit.text()
    assert chip1.property("active") == "false"

    # Clear movie cast
    panel.clear_movie_cast()
    assert panel.cast_chips_bar.isHidden()
    assert panel.tmdb_movie_link_btn.isHidden()


def test_on_file_select_table_restores_cached_movie_cast(renamer_app):
    from rename_app import VideoFile

    # Seed local cache with a movie & cast
    renamer_app.tmdb_cache.save_movie(
        {
            "id": 55555,
            "media_type": "movie",
            "title": "Theri",
            "year": "2016",
            "cast": [
                {"id": 201, "name": "Samantha Ruth Prabhu", "character": "Mithra"},
                {"id": 202, "name": "Amy Jackson", "character": "Annie"},
            ],
        }
    )

    v = VideoFile("C:/fake/path/Theri_Song_Clip.mp4")
    v.movie_name = "Theri"
    v.year = "2016"
    renamer_app._add_video_to_table(v)

    # Select row -> should restore cast and link
    renamer_app.file_table.selectRow(0)
    renamer_app.on_file_select_table()

    assert not renamer_app.inspector_panel.tmdb_movie_link_btn.isHidden()
    assert not renamer_app.inspector_panel.cast_chips_bar.isHidden()
    assert len(renamer_app.inspector_panel.cast_chips_bar._chips) == 2

    # Deselect -> should clear cast chips and hide link
    renamer_app.file_table.clearSelection()
    renamer_app.on_file_select_table()

    assert renamer_app.inspector_panel.tmdb_movie_link_btn.isHidden()
    assert renamer_app.inspector_panel.cast_chips_bar.isHidden()


def test_cast_chips_accepts_string_items():
    from ui.widgets.tmdb_widgets import CastChipsBar

    bar = CastChipsBar()
    bar.set_cast(["Kajal Aggarwal", {"name": "Samantha Ruth Prabhu"}])
    assert not bar.isHidden()
    assert len(bar._chips) == 2
    assert "kajal aggarwal" in bar._chips
    assert "samantha ruth prabhu" in bar._chips


def test_spotlight_search_shortcut_registered(renamer_app):
    assert hasattr(renamer_app, "spotlight_shortcut")
    assert renamer_app.spotlight_shortcut.key().toString() == "Ctrl+K"
    assert hasattr(renamer_app, "spotlight_action")
    assert renamer_app.spotlight_action.shortcut().toString() == "Ctrl+K"


def test_spotlight_search_prefills_focused_clip(renamer_app, monkeypatch):
    from rename_engine import VideoFile

    v = VideoFile("C:/fake/path/Leo_2023.mp4")
    v.movie_name = "Leo"
    v.year = "2023"
    renamer_app._add_video_to_table(v)
    renamer_app.file_table.selectRow(0)
    renamer_app.on_file_select_table()

    # Monkeypatch exec to avoid blocking dialog loop
    monkeypatch.setattr(renamer_app.inspector_panel.movie_palette, "exec", lambda: None)

    renamer_app._open_spotlight_search()
    assert renamer_app.inspector_panel.movie_palette.search_input.text() == "Leo"


def test_spotlight_search_selection_updates_inspector_and_clips(renamer_app):
    from rename_engine import VideoFile

    v = VideoFile("C:/fake/path/Sample_Clip.mp4")
    renamer_app._add_video_to_table(v)
    renamer_app.file_table.selectRow(0)
    renamer_app.on_file_select_table()

    # Emit movie chosen from palette
    movie_payload = {
        "id": 1072790,
        "title": "Leo",
        "year": "2023",
        "media_type": "movie",
        "url": "https://www.themoviedb.org/movie/1072790",
    }
    renamer_app.inspector_panel.movie_palette.movieChosen.emit(movie_payload)

    assert renamer_app.inspector_panel.movie_edit.text() == "Leo"
    assert renamer_app.inspector_panel.year_edit.text() == "2023"
    clips = renamer_app.table_controller.clips
    assert len(clips) == 1
    assert clips[0].movie_name == "Leo"
    assert clips[0].year == "2023"


def test_activity_strip_and_drawer_integration(renamer_app):
    assert hasattr(renamer_app, "activity_strip")
    assert hasattr(renamer_app, "drawer_container")
    assert renamer_app.activity_strip.width() == 36
    assert renamer_app.drawer_container.current_tab_id() == "inspector"

    # Tab switching via activate_drawer_tab
    renamer_app.activate_drawer_tab("cover_art")
    assert renamer_app.drawer_container.current_tab_id() == "cover_art"
    assert renamer_app.activity_strip.active_tab() == "cover_art"

    renamer_app.activate_drawer_tab("mkv_props")
    assert renamer_app.drawer_container.current_tab_id() == "mkv_props"
    assert renamer_app.activity_strip.active_tab() == "mkv_props"

    # Collapse via activity strip
    renamer_app.activity_strip.collapseRequested.emit()
    assert renamer_app.sidebar_widget.isHidden()
    assert renamer_app.activity_strip.active_tab() is None

    # Re-expand via shortcut/activation
    renamer_app.activate_drawer_tab("inspector")
    assert not renamer_app.sidebar_widget.isHidden()
    assert renamer_app.drawer_container.current_tab_id() == "inspector"
    assert renamer_app.activity_strip.active_tab() == "inspector"

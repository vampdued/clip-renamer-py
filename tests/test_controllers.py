"""Unit tests for ui.controllers: ClipTableController and MediaProbeQueue."""

import os
import sys
import time
import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

app = QApplication.instance() or QApplication([])

from database.actress_repo import ActressModel, ActressRepository
from database.connection import AppDatabase
from design_system import DSTableWidget
from rename_engine import RenameEngine, VideoFile
from ui.controllers import ClipTableController, MediaProbeQueue


@pytest.fixture
def table_controller(tmp_path):
    db = AppDatabase(str(tmp_path / "actresses.db"))
    repo = ActressRepository(db)
    repo.upsert(ActressModel(canonical_name="Samantha", code="HN1"))
    repo.upsert(ActressModel(canonical_name="Rashmika", code="HN2"))
    table = DSTableWidget()
    engine = RenameEngine(actress_repo=repo)
    controller = ClipTableController(table=table, rename_engine=engine)
    yield controller
    db.close()


def test_table_controller_add_and_get(table_controller):
    v1 = VideoFile("C:/fake/path/Movie.2024.1080p.mkv")
    v1.movie_name = "Kalki"
    v1.year = "2024"
    v1.source = "WEB-DL"
    v1.heroines = ["Samantha"]

    table_controller.add_video(v1)
    assert table_controller.row_count() == 1
    assert table_controller.get_video_for_row(0) == v1
    assert table_controller.get_video_by_filepath("C:/fake/path/Movie.2024.1080p.mkv") == v1

    # Test preview updated
    assert v1.new_filename != ""
    assert "Kalki" in v1.new_filename


def test_table_controller_selection(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v2 = VideoFile("C:/fake/path/Clip2.mp4")
    table_controller.add_videos([v1, v2])

    assert table_controller.selected_count() == 0
    table_controller.select_all()
    assert table_controller.selected_count() == 2

    table_controller.select_none()
    assert table_controller.selected_count() == 0

    table_controller.select_row(0)
    assert table_controller.selected_count() == 1
    assert table_controller.get_selected_videos() == [v1]

    table_controller.invert_selection()
    assert table_controller.selected_count() == 1
    assert table_controller.get_selected_videos() == [v2]


def test_table_controller_filter_by_text(table_controller):
    v1 = VideoFile("C:/fake/path/Pushpa.2021.mp4")
    v1.movie_name = "Pushpa"
    v2 = VideoFile("C:/fake/path/RRR.2022.mp4")
    v2.movie_name = "RRR"
    table_controller.add_videos([v1, v2])

    # Filter for Pushpa
    table_controller.filter_by_text("pushpa")
    assert not table_controller.table.isRowHidden(0)
    assert table_controller.table.isRowHidden(1)

    # Clear filter
    table_controller.filter_by_text("")
    assert not table_controller.table.isRowHidden(0)
    assert not table_controller.table.isRowHidden(1)


def test_table_controller_column_menu(table_controller):
    from design_system import DSMenu

    menu = table_controller._build_column_menu()
    assert isinstance(menu, DSMenu)

    menu_actions = [a for a in menu.actions() if not a.isSeparator()]
    assert len(menu_actions) == len(table_controller.COLUMNS_SPEC) + 1

    by_text = {a.text(): a for a in menu_actions}
    assert not by_text["Original (Locked)"].isEnabled()
    assert by_text["Original (Locked)"].isChecked()
    assert by_text["Movie/Series"].isCheckable()
    assert by_text["Movie/Series"].isChecked()
    assert by_text["Reset Column Visibility"].isEnabled()


def test_table_controller_remove_selected(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v2 = VideoFile("C:/fake/path/Clip2.mp4")
    v3 = VideoFile("C:/fake/path/Clip3.mp4")
    table_controller.add_videos([v1, v2, v3])

    # Select row 1 (v2) and remove
    table_controller.select_row(1)
    removed = table_controller.remove_selected_clips()
    assert removed == ["C:/fake/path/Clip2.mp4"]
    assert table_controller.row_count() == 2
    assert table_controller.video_for_row(0) == v1
    assert table_controller.video_for_row(1) == v3
    assert table_controller.get_video_for_row(0) == v1


def test_table_controller_cell_change_year_validation(table_controller, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: None)
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v1.year = "2020"
    table_controller.add_video(v1)

    # Valid year edit
    item = table_controller.table.item(0, table_controller.COL_YEAR)
    item.setText("2024")
    assert v1.year == "2024"

    # Invalid year edit should revert to 2024
    item.setText("1800")
    assert v1.year == "2024"


def test_table_controller_clipboard_copy(table_controller):
    v1 = VideoFile("C:/fake/path/Sample.mp4")
    v1.movie_name = "Devara"
    table_controller.add_video(v1)
    table_controller.select_row(0)

    copied_text = table_controller.copy_selection_to_clipboard()
    assert "Sample.mp4" in copied_text
    assert "Devara" in copied_text
    app.processEvents()
    cb_text = QApplication.clipboard().text()
    if cb_text:
        assert cb_text == copied_text


def test_probe_queue_lifecycle():
    queue = MediaProbeQueue(max_workers=2)
    assert queue.max_workers == 2
    assert not queue.is_busy()

    completed = []
    progress_records = []

    queue.probe_completed.connect(lambda p: completed.append(p))
    queue.progress_updated.connect(lambda c, t: progress_records.append((c, t)))

    # Enqueue nonexistent files with probing disabled to test scheduler quickly
    f1 = "C:/fake/file1.mp4"
    f2 = "C:/fake/file2.mp4"

    queue.enqueue_batch(
        [f1, f2],
        probe_enabled=False,
        thumb_enabled=False,
    )

    # Wait briefly for execution
    timeout = 3.0
    start = time.time()
    while queue.is_busy() and (time.time() - start) < timeout:
        app.processEvents()
        time.sleep(0.05)

    assert len(completed) == 2
    assert (2, 2) in progress_records
    assert not queue.is_busy()


def test_probe_queue_cancel_all():
    queue = MediaProbeQueue(max_workers=1)
    f1 = "C:/fake/file1.mp4"
    f2 = "C:/fake/file2.mp4"
    f3 = "C:/fake/file3.mp4"

    queue.enqueue_batch(
        [f1, f2, f3],
        probe_enabled=False,
        thumb_enabled=False,
    )

    queue.cancel_all()
    assert not queue.is_busy()
    assert queue.pending_count() == 0


def test_table_controller_cluster_selection(table_controller):
    v1 = VideoFile("C:/FolderA/Clip1.mp4")
    v1.movie_name = "Kalki"
    v2 = VideoFile("C:/FolderA/Clip2.mp4")
    v2.movie_name = "RRR"
    v3 = VideoFile("C:/FolderB/Clip3.mp4")
    v3.movie_name = "Kalki"
    table_controller.add_videos([v1, v2, v3])

    # Cluster select by directory
    table_controller.select_clips_by_directory(0)
    assert table_controller.selected_count() == 2
    assert table_controller.get_selected_videos() == [v1, v2]

    table_controller.select_clips_by_directory(2)
    assert table_controller.selected_count() == 1
    assert table_controller.get_selected_videos() == [v3]

    # Cluster select by movie
    table_controller.select_clips_by_movie(0)
    assert table_controller.selected_count() == 2
    assert table_controller.get_selected_videos() == [v1, v3]

    table_controller.select_clips_by_movie(1)
    assert table_controller.selected_count() == 1
    assert table_controller.get_selected_videos() == [v2]


def test_table_controller_natural_sorting_and_3state_cycle(table_controller):
    v1 = VideoFile("C:/fake/Clip_10.mp4")
    v2 = VideoFile("C:/fake/Clip_2.mp4")
    v3 = VideoFile("C:/fake/Clip_1.mp4")
    table_controller.add_videos([v1, v2, v3])

    # Initial order: Clip_10, Clip_2, Clip_1
    assert [v.filename for v in table_controller.video_files] == ["Clip_10.mp4", "Clip_2.mp4", "Clip_1.mp4"]

    # 1st Click on COL_ORIGINAL -> Ascending (Natural: Clip_1, Clip_2, Clip_10)
    table_controller._on_header_clicked(table_controller.COL_ORIGINAL)
    assert table_controller._sort_order == 1
    assert [v.filename for v in table_controller.video_files] == ["Clip_1.mp4", "Clip_2.mp4", "Clip_10.mp4"]
    assert table_controller.table.item(0, table_controller.COL_ORIGINAL).text() == "Clip_1.mp4"
    assert table_controller.table.item(2, table_controller.COL_ORIGINAL).text() == "Clip_10.mp4"

    # 2nd Click on COL_ORIGINAL -> Descending (Natural: Clip_10, Clip_2, Clip_1)
    table_controller._on_header_clicked(table_controller.COL_ORIGINAL)
    assert table_controller._sort_order == 2
    assert [v.filename for v in table_controller.video_files] == ["Clip_10.mp4", "Clip_2.mp4", "Clip_1.mp4"]

    # 3rd Click on COL_ORIGINAL -> Reset to Default Import Order (Clip_10, Clip_2, Clip_1)
    table_controller._on_header_clicked(table_controller.COL_ORIGINAL)
    assert table_controller._sort_order == 0
    assert [v.filename for v in table_controller.video_files] == ["Clip_10.mp4", "Clip_2.mp4", "Clip_1.mp4"]
    assert not table_controller.table.horizontalHeader().isSortIndicatorShown()


def test_table_controller_resolution_numeric_sorting(table_controller):
    v1 = VideoFile("C:/fake/A.mp4")
    v1.media_info = {"resolution": "720p"}
    v2 = VideoFile("C:/fake/B.mp4")
    v2.media_info = {"resolution": "2160p"}
    v3 = VideoFile("C:/fake/C.mp4")
    v3.media_info = {"resolution": "480p"}
    v4 = VideoFile("C:/fake/D.mp4")
    v4.media_info = {"resolution": "1080p"}
    table_controller.add_videos([v1, v2, v3, v4])

    # Sort Resolution Ascending (480p -> 720p -> 1080p -> 2160p)
    table_controller._on_header_clicked(table_controller.COL_RESOLUTION)
    res_asc = [v.media_info.get("resolution") for v in table_controller.video_files]
    assert res_asc == ["480p", "720p", "1080p", "2160p"]

    # Sort Resolution Descending (2160p -> 1080p -> 720p -> 480p)
    table_controller._on_header_clicked(table_controller.COL_RESOLUTION)
    res_desc = [v.media_info.get("resolution") for v in table_controller.video_files]
    assert res_desc == ["2160p", "1080p", "720p", "480p"]


def test_table_controller_duration_numeric_sorting(table_controller):
    v1 = VideoFile("C:/fake/A.mp4")
    v1.media_info = {"duration": "00:01:30"}  # 90s
    v2 = VideoFile("C:/fake/B.mp4")
    v2.media_info = {"duration": "01:00:00"}  # 3600s
    v3 = VideoFile("C:/fake/C.mp4")
    v3.media_info = {"duration": "00:15:00"}  # 900s
    table_controller.add_videos([v1, v2, v3])

    # Sort Duration Ascending
    table_controller._on_header_clicked(table_controller.COL_DURATION)
    dur_asc = [v.media_info.get("duration") for v in table_controller.video_files]
    assert dur_asc == ["00:01:30", "00:15:00", "01:00:00"]

    # Sort Duration Descending
    table_controller._on_header_clicked(table_controller.COL_DURATION)
    dur_desc = [v.media_info.get("duration") for v in table_controller.video_files]
    assert dur_desc == ["01:00:00", "00:15:00", "00:01:30"]


def test_table_controller_column_visibility_and_locking(table_controller):
    # Verify initial visibility
    initial_cols = table_controller.get_visible_columns()
    assert len(initial_cols) == 10
    assert "original" in initial_cols
    assert "new_name" in initial_cols

    # Test toggling optional column off
    table_controller.set_column_visible(table_controller.COL_YEAR, False)
    assert table_controller.table.isColumnHidden(table_controller.COL_YEAR)
    assert "year" not in table_controller.get_visible_columns()

    # Test toggling New Name column off (user requirement)
    table_controller.set_column_visible(table_controller.COL_NEW_NAME, False)
    assert table_controller.table.isColumnHidden(table_controller.COL_NEW_NAME)
    assert "new_name" not in table_controller.get_visible_columns()

    # Test locked anchor: Original CANNOT be hidden
    table_controller.set_column_visible(table_controller.COL_ORIGINAL, False)
    assert not table_controller.table.isColumnHidden(table_controller.COL_ORIGINAL)
    assert "original" in table_controller.get_visible_columns()

    # Test set_visible_columns with subset (omitting original and new_name)
    table_controller.set_visible_columns(["movie", "resolution"])
    visible = table_controller.get_visible_columns()
    assert "original" in visible  # Locked, must remain visible
    assert "movie" in visible
    assert "resolution" in visible
    assert "new_name" not in visible
    assert "year" not in visible

    # Test reset_column_visibility
    table_controller.reset_column_visibility()
    assert len(table_controller.get_visible_columns()) == 10


def test_settings_store_visible_columns_persistence(tmp_path):
    from settings_store import SettingsStore

    store_file = str(tmp_path / "settings.json")
    store = SettingsStore(store_file)
    store.update(visible_columns=["original", "movie", "resolution"], auto_save=True)

    # Reload from disk
    store2 = SettingsStore(store_file)
    cfg = store2.load()
    assert cfg.visible_columns == ["original", "movie", "resolution"]


def test_video_for_row_is_the_public_row_lookup(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v2 = VideoFile("C:/fake/path/Clip2.mp4")
    table_controller.add_videos([v1, v2])

    assert table_controller.video_for_row(0) == v1
    assert table_controller.video_for_row(1) == v2
    assert table_controller.video_for_row(2) is None
    assert table_controller.video_for_row(-1) is None


def test_selected_videos_is_the_public_selection_lookup(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v2 = VideoFile("C:/fake/path/Clip2.mp4")
    table_controller.add_videos([v1, v2])

    assert table_controller.selected_videos() == []
    table_controller.select_row(1)
    assert table_controller.selected_videos() == [v2]
    assert table_controller.has_selection()
    table_controller.select_none()
    assert not table_controller.has_selection()


def test_sort_reset_never_rebinds_the_clip_list(table_controller):
    """The stale-alias bug: resetting the sort rebound video_files, so a
    consumer holding the old list read stale data. Sorts are in-place now."""
    v1 = VideoFile("C:/fake/Clip_10.mp4")
    v2 = VideoFile("C:/fake/Clip_2.mp4")
    v3 = VideoFile("C:/fake/Clip_1.mp4")
    table_controller.add_videos([v1, v2, v3])

    seen = table_controller.clips  # a consumer holding the reference

    table_controller._on_header_clicked(table_controller.COL_ORIGINAL)  # ascending
    assert [v.filename for v in seen] == ["Clip_1.mp4", "Clip_2.mp4", "Clip_10.mp4"]

    table_controller._on_header_clicked(table_controller.COL_ORIGINAL)  # descending
    table_controller._on_header_clicked(table_controller.COL_ORIGINAL)  # reset to import order
    assert seen is table_controller.clips  # the list object is never rebound
    assert [v.filename for v in seen] == ["Clip_10.mp4", "Clip_2.mp4", "Clip_1.mp4"]
    assert table_controller.video_for_row(0) == v1


def test_set_field_cells_writes_cells_without_touching_the_widget(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    table_controller.add_video(v1)

    v1.movie_name = "Pushpa"
    v1.year = "2021"
    v1.heroines = ["Samantha", "Rashmika"]
    table_controller.set_field_cells(0, v1, {"movie", "year", "heroines"})

    table = table_controller.table
    assert table.item(0, table_controller.COL_MOVIE).text() == "Pushpa"
    assert table.item(0, table_controller.COL_YEAR).text() == "2021"
    assert table.item(0, table_controller.COL_HEROINES).text() == "Samantha, Rashmika"
    # The write is programmatic: the cell-edit handler must not have fired.
    assert v1.new_filename != ""


def test_sync_video_from_row_reads_cells_back_onto_the_clip(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    table_controller.add_video(v1)

    table = table_controller.table
    table.blockSignals(True)
    table.item(0, table_controller.COL_MOVIE).setText("Ala Vaikunthapurramuloo")
    table.item(0, table_controller.COL_SCENE).setText("Interval")
    table.blockSignals(False)

    synced = table_controller.sync_video_from_row(0)
    assert synced is v1
    assert v1.movie_name == "Ala Vaikunthapurramuloo"
    assert v1.scene_tag == "Interval"


def test_source_cell_commit_canonicalises_and_rewrites_the_cell(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    table_controller.add_video(v1)

    table = table_controller.table
    table.item(0, table_controller.COL_SOURCE).setText("webdl")

    assert v1.source == "WEB-DL"
    assert table.item(0, table_controller.COL_SOURCE).text() == "WEB-DL"


def test_source_cell_sync_canonicalises_a_hand_edited_cell(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    table_controller.add_video(v1)

    table = table_controller.table
    table.blockSignals(True)
    table.item(0, table_controller.COL_SOURCE).setText("bd remux")
    table.blockSignals(False)

    table_controller.sync_video_from_row(0)

    assert v1.source == "BDREMUX"
    assert table.item(0, table_controller.COL_SOURCE).text() == "BDREMUX"


def test_apply_renamed_operations_resolves_rows_by_path(table_controller):
    """Operations carry src/dst only — the controller maps them back to rows."""
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v1.movie_name = "Kalki"
    v2 = VideoFile("C:/fake/path/Clip2.mp4")
    v2.movie_name = "RRR"
    table_controller.add_videos([v1, v2])

    # execute_plan has already moved the file and updated the clip's path.
    dst1 = "C:/fake/path/Kalki.2024.1080p.WEB-DL.HN0.mp4"
    v1.filepath = dst1
    v1.filename = os.path.basename(dst1)

    table_controller.apply_renamed_operations(
        [
            {
                "src": "C:/fake/path/Clip1.mp4",
                "dst": dst1,
                "original_name": "Clip1.mp4",
                "new_name": os.path.basename(dst1),
                "status": "renamed",
            },
            {"src": "C:/fake/path/Clip2.mp4", "dst": "", "status": "error", "error": "boom"},
        ]
    )

    table = table_controller.table
    assert table.item(0, table_controller.COL_ORIGINAL).text() == os.path.basename(dst1)
    assert table.item(0, table_controller.COL_NEW_NAME).text() == ""
    # The failed row is untouched by the mirroring.
    assert table.item(1, table_controller.COL_ORIGINAL).text() == "Clip2.mp4"


def test_plan_batch_carries_no_row_indices(table_controller):
    """The headless plan must not read video._table_row or carry row indices."""
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    v1.movie_name = "Kalki"
    v1.year = "2024"
    v1._table_row = 99  # even when a row is stamped, the plan must ignore it

    plan = table_controller.rename_engine.plan_batch([v1])
    assert len(plan.items) == 1
    assert not hasattr(plan.items[0], "row")
    assert plan.items[0].src_path == "C:/fake/path/Clip1.mp4"


def test_row_action_signals_and_video_for_row_safety(table_controller):
    v1 = VideoFile("C:/fake/path/Clip1.mp4")
    table_controller.add_video(v1)

    # video_for_row safety with string or invalid types
    assert table_controller.video_for_row(0) is v1
    assert table_controller.video_for_row("not_an_int") is None
    assert table_controller.video_for_row(None) is None
    assert table_controller.video_for_row(99) is None

    # Signals emit row index as int
    played_rows = []
    inspected_rows = []
    opened_rows = []
    table_controller.item_play_requested.connect(played_rows.append)
    table_controller.item_inspect_requested.connect(inspected_rows.append)
    table_controller.item_open_folder_requested.connect(opened_rows.append)

    table_controller._on_play_requested(0)
    table_controller._on_inspect_requested(0)
    table_controller._on_open_folder_requested(0)

    assert played_rows == [0]
    assert inspected_rows == [0]
    assert opened_rows == [0]


def test_numeric_columns_right_aligned(table_controller):
    """Year and Duration cells and headers are right-aligned (kit section 8);
    Res and Format stay centered."""
    from PySide6.QtCore import Qt

    v1 = VideoFile("C:/fake/path/Movie.2024.1080p.mkv")
    v1.movie_name = "Kalki"
    v1.year = "2024"
    v1.media_info = {"resolution": "1080p", "media_format": "HDR10+", "duration": "1:05:56"}
    table_controller.add_video(v1)

    table = table_controller.table
    year_align = table.item(0, table_controller.COL_YEAR).textAlignment()
    dur_align = table.item(0, table_controller.COL_DURATION).textAlignment()
    assert year_align & Qt.AlignmentFlag.AlignRight
    assert dur_align & Qt.AlignmentFlag.AlignRight
    assert table.horizontalHeaderItem(table_controller.COL_YEAR).textAlignment() & Qt.AlignmentFlag.AlignRight
    assert table.horizontalHeaderItem(table_controller.COL_DURATION).textAlignment() & Qt.AlignmentFlag.AlignRight

    res_align = table.item(0, table_controller.COL_RESOLUTION).textAlignment()
    fmt_align = table.item(0, table_controller.COL_MEDIA_FORMAT).textAlignment()
    assert res_align & Qt.AlignmentFlag.AlignHCenter
    assert fmt_align & Qt.AlignmentFlag.AlignHCenter


# ---------------------------------------------------------------
# Column widths must fit their content (eyeball 2026-11-06)
# ---------------------------------------------------------------


def test_fixed_columns_fit_header_and_longest_value(table_controller):
    """The old hardcoded widths (Year 50, Res/Format/Duration 60) left
    ~0px slack: the Duration header clipped to "Duratior", 7-char
    durations and "HDR10+" elided, and "Resolution" elided to "Res".
    Fixed columns must fit their header label and longest common value
    at exactly their minimum widths — the widths auto-fit actually
    assigns, not the Qt default 100px — with the full delegate/header
    chrome subtracted, not just the QSS padding (the 2026-11-06 test
    used only the padding and so passed while real values elided)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QStyle

    from design_system.font_config import get_monospace_font, get_ui_font
    from design_system.tokens import SpatialTokens

    table = table_controller.table
    for col, width in table_controller.min_column_widths().items():
        table.setColumnWidth(col, width)
    style = table.style()
    # The chrome the text rect actually loses. Note: this deliberately
    # EXCLUDES the 4px slack in min_column_widths() — slack is headroom,
    # not consumed space. The int-rounded advance under-reports the true
    # (fractional) advance by up to ~1px ("Resolution" measures 64 but
    # elides at width 64), so the slack is what absorbs that rounding.
    chrome = (
        2 * SpatialTokens.SPACE_2
        + 2 * style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, table)
        + 2 * style.pixelMetric(QStyle.PM_HeaderMargin, None, table)
        + style.pixelMetric(QStyle.PM_DefaultFrameWidth, None, table)
    )
    body_fm = QFontMetrics(get_ui_font(13))
    header_fm = QFontMetrics(get_ui_font(12, bold=True))
    mono_fm = QFontMetrics(get_monospace_font(13))
    labels = {c: label for c, _key, label, _locked in table_controller.COLUMNS_SPEC}
    for col, samples in table_controller._FIXED_CONTENT_MAXIMA.items():
        area = table.columnWidth(col) - chrome
        fm = mono_fm if col == table_controller.COL_DURATION else body_fm
        assert header_fm.elidedText(labels[col], Qt.TextElideMode.ElideMiddle, area) == labels[col]
        for sample in samples:
            assert fm.elidedText(sample, Qt.TextElideMode.ElideMiddle, area) == sample


def test_min_column_widths_cover_full_chrome(table_controller):
    """Regression for the 2026-11-07 smoke test: the 2026-11-06 minima
    counted only the QSS padding + 4px slack and missed the delegate's
    focus-frame margins, the header margins and the frame width (~9px),
    so real values elided at the computed minima ("2022" -> "...",
    "00:03:21" -> "00...21", "BDREMUX" -> "BD...UX"). The worst-case
    samples are hardcoded here, not read from _FIXED_CONTENT_MAXIMA,
    so narrowing the samples later fails loudly instead of silently
    re-introducing the elision. Chrome is recomputed from the live
    style in the test, so dropping a term from the implementation fails."""
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QStyle

    from design_system.font_config import get_monospace_font, get_ui_font
    from design_system.tokens import SpatialTokens

    table = table_controller.table
    style = table.style()
    chrome = (
        2 * SpatialTokens.SPACE_2
        + 4
        + 2 * style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, table)
        + 2 * style.pixelMetric(QStyle.PM_HeaderMargin, None, table)
        + style.pixelMetric(QStyle.PM_DefaultFrameWidth, None, table)
    )
    body_fm = QFontMetrics(get_ui_font(13))
    header_fm = QFontMetrics(get_ui_font(12, bold=True))
    mono_fm = QFontMetrics(get_monospace_font(13))
    labels = {c: label for c, _key, label, _locked in table_controller.COLUMNS_SPEC}
    worst_case = {
        table_controller.COL_YEAR: ("8888",),
        table_controller.COL_RESOLUTION: ("2160p",),
        table_controller.COL_SOURCE: ("BDREMUX",),
        table_controller.COL_MEDIA_FORMAT: ("HDR10+",),
        table_controller.COL_DURATION: ("00:03:21",),
    }
    minima = table_controller.min_column_widths()
    for col, samples in worst_case.items():
        fm = mono_fm if col == table_controller.COL_DURATION else body_fm
        widest = header_fm.horizontalAdvance(labels[col])
        for sample in samples:
            widest = max(widest, fm.horizontalAdvance(sample))
        assert widest + chrome <= minima[col]


def test_narrow_saved_widths_are_clamped_on_restore(table_controller):
    """A persisted width below a fixed column's content minimum is stale,
    not a preference: restoring it must clamp up instead of re-applying
    the broken state on every launch (the user's screenshot widths)."""
    narrow = [200, 168, 42, 44, 46, 44, 116, 104, 44, 288]
    table_controller.set_column_widths(narrow)
    minima = table_controller.min_column_widths()
    for col, minimum in minima.items():
        assert table_controller.table.columnWidth(col) >= minimum
    # Flex columns keep the restored widths untouched.
    assert table_controller.table.columnWidth(table_controller.COL_NEW_NAME) == 288


def test_column_widths_never_persists_a_sub_minimum_width(table_controller):
    """A drag below a fixed column's content minimum is a live choice,
    but it must never be saved: the persisted widths are clamped."""
    table = table_controller.table
    table.setColumnWidth(table_controller.COL_DURATION, 40)
    widths = table_controller.column_widths()
    assert widths[table_controller.COL_DURATION] >= table_controller.min_column_widths()[table_controller.COL_DURATION]

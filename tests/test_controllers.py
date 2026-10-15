"""Unit tests for ui.controllers: ClipTableController and MediaProbeQueue."""

import os
import sys
import time
import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

app = QApplication.instance() or QApplication([])

from design_system import DSTableWidget
from rename_engine import RenameEngine, VideoFile
from ui.controllers import ClipTableController, MediaProbeQueue
from ui.theme import ThemeManager


@pytest.fixture
def table_controller():
    table = DSTableWidget()
    engine = RenameEngine(heroine_data={"Samantha": {"code": "HN1"}, "Rashmika": {"code": "HN2"}})
    theme_manager = ThemeManager()
    controller = ClipTableController(table=table, rename_engine=engine, theme_manager=theme_manager)
    return controller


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
    assert table_controller.get_video_for_row(0) == v1
    assert table_controller.get_video_for_row(1) == v3
    assert v1._table_row == 0
    assert v3._table_row == 1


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

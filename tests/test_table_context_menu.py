"""Unit tests for modernized DSTableWidget and File Table Context Menu."""

import pytest
from PySide6.QtCore import Qt, QEvent, QPointF
from PySide6.QtGui import QMouseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QTableWidgetItem

app = QApplication.instance() or QApplication([])

from design_system.components.table import DSTableWidget
from rename_app import ClipRenamerApp, VideoFile


@pytest.fixture
def renamer_app(tmp_path, monkeypatch):
    test_settings = tmp_path / "test_settings.json"
    monkeypatch.setattr("rename_app.SETTINGS_FILE", str(test_settings))

    window = ClipRenamerApp()
    window.history_file = str(tmp_path / "test_history.json")
    yield window
    window.close()


def test_file_table_is_ds_table_widget(renamer_app):
    assert isinstance(renamer_app.file_table, DSTableWidget)
    assert renamer_app.file_table.editable_columns == {
        renamer_app.COL_MOVIE,
        renamer_app.COL_YEAR,
        renamer_app.COL_SOURCE,
        renamer_app.COL_HEROINES,
        renamer_app.COL_SCENE,
    }


def test_table_keyboard_shortcuts():
    table = DSTableWidget(rows=3, columns=3)
    table.selectRow(1)

    # 1. Delete key emits itemsRemoveRequested
    removed = []
    table.itemsRemoveRequested.connect(lambda rows: removed.extend(rows))
    del_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier)
    table.keyPressEvent(del_event)
    assert removed == [1]

    # 2. Space key emits itemPlayRequested
    played = []
    table.itemPlayRequested.connect(lambda r: played.append(r))
    space_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    table.keyPressEvent(space_event)
    assert played == [1]

    # 3. Enter key emits itemInspectRequested
    inspected = []
    table.itemInspectRequested.connect(lambda r: inspected.append(r))
    enter_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    table.keyPressEvent(enter_event)
    assert inspected == [1]

    # 4. Ctrl+C emits itemsCopyRequested('name')
    copied = []
    table.itemsCopyRequested.connect(lambda rows, mode: copied.append((rows, mode)))
    ctrl_c = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    table.keyPressEvent(ctrl_c)
    assert copied == [([1], "name")]

    # 5. Ctrl+Shift+C emits itemsCopyRequested('path')
    ctrl_shift_c = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    )
    table.keyPressEvent(ctrl_shift_c)
    assert copied[-1] == ([1], "path")


def test_table_double_click_behavior():
    table = DSTableWidget(rows=2, columns=3)
    table.editable_columns = {1}  # col 1 is editable

    played = []
    table.itemPlayRequested.connect(lambda r: played.append(r))

    # Double-click non-editable column 0 -> plays video
    table.setItem(0, 0, QTableWidgetItem("Video.mp4"))
    rect = table.visualItemRect(table.item(0, 0))
    pos = QPointF(rect.center())
    dbl_click = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    table.mouseDoubleClickEvent(dbl_click)
    assert played == [0]


def test_table_copy_clipboard(renamer_app, tmp_path):
    v1 = VideoFile(str(tmp_path / "Clip1.mp4"))
    v1.new_filename = "Renamed1.mp4"
    v2 = VideoFile(str(tmp_path / "Clip2.mp4"))
    v2.new_filename = "Renamed2.mp4"

    renamer_app.video_files.extend([v1, v2])
    renamer_app._add_video_to_table(v1)
    renamer_app._add_video_to_table(v2)

    # Test copy names
    copied_names = renamer_app._copy_table_items([0, 1], "name")
    assert copied_names == "Renamed1.mp4\nRenamed2.mp4"

    # Test copy paths
    copied_path = renamer_app._copy_table_items([0], "path")
    assert copied_path == str(tmp_path / "Clip1.mp4")

"""Unit tests for layout redesign: horizontal splitter, right sidebar inspector, tabs, and selection counters."""
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidgetItem

app = QApplication.instance() or QApplication([])

from rename_app import ClipRenamerApp


@pytest.fixture
def renamer_app(tmp_path, monkeypatch):
    # Route settings to tmp_path to avoid modifying user settings
    test_settings = tmp_path / "test_settings.json"
    monkeypatch.setattr("rename_app.SETTINGS_FILE", str(test_settings))

    window = ClipRenamerApp()
    window.history_file = str(tmp_path / "test_history.json")
    yield window
    window.close()


def test_main_splitter_horizontal_layout(renamer_app):
    assert renamer_app.main_splitter.orientation() == Qt.Orientation.Horizontal
    # Central widget has file table on left and sidebar on right
    assert renamer_app.main_splitter.count() == 2
    assert renamer_app.main_splitter.widget(0) == renamer_app.file_table
    assert renamer_app.main_splitter.widget(1) == renamer_app.sidebar_widget


def test_sidebar_inspector_structure(renamer_app):
    assert hasattr(renamer_app, "sidebar_widget")
    assert hasattr(renamer_app, "sidebar_tabs")
    assert renamer_app.sidebar_tabs.count() == 2
    assert renamer_app.sidebar_tabs.tabText(0) == "Single Edit"
    assert renamer_app.sidebar_tabs.tabText(1) == "Bulk Edit"
    assert hasattr(renamer_app, "thumbnail_label")
    assert hasattr(renamer_app, "duration_label")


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
    table = renamer_app.file_table
    assert renamer_app.selection_count_label.text() == "0 files"

    # Add 3 dummy rows
    for r in range(3):
        table.insertRow(r)
        for c in range(table.columnCount()):
            table.setItem(r, c, QTableWidgetItem(f"Row {r} Col {c}"))

    renamer_app.update_selection_counter()
    assert renamer_app.selection_count_label.text() == "3 files"

    # Select 1 row
    table.selectRow(0)
    assert renamer_app.sidebar_tabs.currentIndex() == 0  # Single Edit
    assert "1 of 3 selected" in renamer_app.selection_count_label.text()

    # Select all rows
    table.selectAll()
    assert renamer_app.sidebar_tabs.currentIndex() == 1  # Bulk Edit
    assert "3 of 3 selected" in renamer_app.selection_count_label.text()

    # Clear selection
    table.clearSelection()
    assert renamer_app.selection_count_label.text() == "3 files"


def test_status_bar_unified_actions(renamer_app):
    # Central layout only contains command bar and main splitter (footer row eliminated)
    assert renamer_app.centralWidget().layout().count() == 2
    assert renamer_app.centralWidget().layout().itemAt(0).widget() == renamer_app.command_bar
    assert renamer_app.centralWidget().layout().itemAt(1).widget() == renamer_app.main_splitter

    # Global action buttons are permanently embedded in the status bar
    assert hasattr(renamer_app, "status_actions_widget")
    assert renamer_app.preview_all_btn.parent() == renamer_app.status_actions_widget
    assert renamer_app.history_btn.parent() == renamer_app.status_actions_widget
    assert renamer_app.rename_btn.parent() == renamer_app.status_actions_widget

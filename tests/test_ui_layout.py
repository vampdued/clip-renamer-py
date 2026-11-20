"""Unit tests for modernized top command bar, 6-menu hierarchy, and footer action buttons."""

import os
import sys
import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

app = QApplication.instance() or QApplication([])

from data_directory import DataDirectory
from design_system import DSButton
from design_system.icons import SVG_REGISTRY
from rename_app import ClipRenamerApp, VideoFile
from undo_stack import Command


class DummyCommand(Command):
    def __init__(self, label: str = "Test Edit"):
        self._label = label
        self.undone = False
        self.redone = False

    @property
    def label(self) -> str:
        return self._label

    def undo(self) -> None:
        self.undone = True

    def redo(self) -> None:
        self.redone = True


@pytest.fixture
def renamer_window(tmp_path):
    dd = DataDirectory(tmp_path / "data")
    window = ClipRenamerApp(data_dir=dd)
    yield window
    window.close()


def test_redo_icon_registered():
    """Verify official Feather redo SVG vector exists in registry."""
    assert "redo" in SVG_REGISTRY
    assert "<svg" in SVG_REGISTRY["redo"]
    assert "M21 7v6h-6" in SVG_REGISTRY["redo"]


def test_every_action_icon_is_present_and_retints(renamer_window):
    """Actions carry a glyph from construction and keep one across a theme switch.

    The window stamps each icon-bearing action with its glyph name, so a missing
    icon here means a menu entry that was never given one.
    """
    from PySide6.QtGui import QAction

    stamped = [a for a in renamer_window.findChildren(QAction) if a.property("vectorIcon")]
    assert len(stamped) >= 20
    for action in stamped:
        assert not action.icon().isNull(), f"no icon at construction: {action.text()}"

    renamer_window.apply_theme("light")
    for action in stamped:
        assert not action.icon().isNull(), f"icon lost on theme switch: {action.text()}"


def test_previously_bare_menu_actions_have_icons(renamer_window):
    """Actions that had no glyph at all now carry one."""
    for action in (
        renamer_window.spotlight_action,
        renamer_window.spotlight_actresses_action,
        renamer_window.light_theme_action,
        renamer_window.dark_theme_action,
        renamer_window.library_catalogue_action,
        renamer_window.clear_library_catalogue_action,
        renamer_window.preview_all_action,
        renamer_window.dry_run_action,
        renamer_window.history_action,
    ):
        assert not action.icon().isNull(), action.text()


def test_command_bar_clusters_and_undo_redo_sync(renamer_window):
    """Verify 3-zone layout, presence of undo/redo buttons, and live synchronization with UndoStack."""
    assert hasattr(renamer_window, "undo_btn")
    assert hasattr(renamer_window, "redo_btn")
    assert isinstance(renamer_window.undo_btn, DSButton)
    assert isinstance(renamer_window.redo_btn, DSButton)
    assert renamer_window.undo_btn.property("variant") == "ghost"
    assert renamer_window.redo_btn.property("variant") == "ghost"
    assert renamer_window.undo_btn.property("buttonSize") == "sm"
    assert renamer_window.redo_btn.property("buttonSize") == "sm"

    # Brand badge must be removed from command bar
    assert not hasattr(renamer_window, "brand_badge")

    # Initial state: empty undo stack
    assert not renamer_window.undo_btn.isEnabled()
    assert not renamer_window.redo_btn.isEnabled()
    assert "Undo (Ctrl+Z)" in renamer_window.undo_btn.toolTip()

    # Push a command onto the undo stack
    cmd = DummyCommand("Movie Title")
    renamer_window.undo_stack.push(cmd)
    renamer_window._refresh_undo_redo_actions()

    assert renamer_window.undo_btn.isEnabled()
    assert not renamer_window.redo_btn.isEnabled()
    assert "Undo Movie Title (Ctrl+Z)" in renamer_window.undo_btn.toolTip()
    assert renamer_window.undo_action.isEnabled()
    assert "Movie Title" in renamer_window.undo_action.text()

    # Click Undo button
    renamer_window.undo_btn.click()
    assert cmd.undone
    assert not renamer_window.undo_btn.isEnabled()
    assert renamer_window.redo_btn.isEnabled()
    assert "Redo Movie Title (Ctrl+Y)" in renamer_window.redo_btn.toolTip()
    assert renamer_window.redo_action.isEnabled()

    # Click Redo button
    renamer_window.redo_btn.click()
    assert cmd.redone
    assert renamer_window.undo_btn.isEnabled()
    assert not renamer_window.redo_btn.isEnabled()


def test_command_bar_widgets_do_not_repeat_a_glyph(renamer_window):
    """Every control in the command bar keeps its own glyph.

    The template settings button reused the preset combo's template glyph while
    sitting next to the inspector toggle, so the right cluster showed the same
    outline three times. Comparing icon cache keys catches a name being reused.
    """
    controls = (
        renamer_window.select_files_btn,
        renamer_window.undo_btn,
        renamer_window.redo_btn,
        renamer_window.select_btn,
        renamer_window.remove_files_btn,
        renamer_window.preset_combo,
        renamer_window.template_config_btn,
        renamer_window.sidebar_toggle_btn,
    )
    seen: dict[int, str] = {}
    for control in controls:
        label = control.toolTip() or control.text() or type(control).__name__
        key = control.icon().cacheKey()
        assert key not in seen, f"{label} repeats the glyph of {seen[key]}"
        seen[key] = label


def test_footer_buttons_modernization_and_selection_reactivity(renamer_window):
    """Verify footer action buttons use DSButton, emerald commit variant, and update labels dynamically."""
    rename_btn = renamer_window.rename_btn
    history_btn = renamer_window.history_btn

    assert not hasattr(renamer_window, "preview_all_btn")
    assert isinstance(rename_btn, DSButton)
    assert isinstance(history_btn, DSButton)

    assert rename_btn.property("variant") == "primary"
    assert rename_btn.property("buttonSize") == "sm"
    assert history_btn.property("variant") == "ghost"
    assert history_btn.property("buttonSize") == "sm"

    # Initial state (0 files loaded)
    assert rename_btn.text() == "Rename selected"
    assert not rename_btn.isEnabled()

    # Add 3 videos
    for i in range(3):
        v = VideoFile(f"C:/fake/path/Movie{i}.2024.1080p.mkv")
        renamer_window._add_video_to_table(v)

    renamer_window.update_selection_counter()
    assert rename_btn.text() == "Rename selected"
    assert not rename_btn.isEnabled()

    # Select 2 rows
    table = renamer_window.file_table
    table.clearSelection()
    from PySide6.QtCore import QItemSelectionModel

    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    table.selectionModel().select(table.model().index(0, 0), flags)
    table.selectionModel().select(table.model().index(1, 0), flags)
    renamer_window.update_selection_counter()

    assert rename_btn.text() == "Rename selected (2)"
    assert rename_btn.isEnabled()

    # Clear selection
    table.clearSelection()
    renamer_window.update_selection_counter()
    assert rename_btn.text() == "Rename selected"
    assert not rename_btn.isEnabled()


def test_native_six_menu_hierarchy(renamer_window):
    """Verify standard 6-menu hierarchy, presence of Edit and View Columns menus, and action wiring."""
    menubar = renamer_window.menuBar()
    actions = menubar.actions()
    menu_titles = [a.text().replace("&", "") for a in actions]
    assert menu_titles == ["File", "Edit", "View", "Tools", "Settings", "Help"]

    # 1. File Menu
    file_menu = actions[0].menu()
    file_action_texts = [a.text() for a in file_menu.actions() if not a.isSeparator()]
    assert any("Select" in t for t in file_action_texts)
    assert any("Project" in t for t in file_action_texts)
    assert any("Quit" in t for t in file_action_texts)
    # History & Undo must NOT be in File menu anymore
    assert not any("Undo" in t for t in file_action_texts)
    assert not any("History" in t for t in file_action_texts)

    # 2. Edit Menu
    edit_menu = actions[1].menu()
    edit_action_texts = [a.text() for a in edit_menu.actions() if not a.isSeparator()]
    assert any("Undo" in t for t in edit_action_texts)
    assert any("Redo" in t for t in edit_action_texts)
    assert any("Select all" in t for t in edit_action_texts)
    assert any("Select none" in t for t in edit_action_texts)
    assert any("Invert selection" in t for t in edit_action_texts)
    assert any("Remove Selected Clips" in t for t in edit_action_texts)

    # 3. View Menu & Columns Submenu
    view_menu = actions[2].menu()
    view_action_texts = [a.text() for a in view_menu.actions() if not a.isSeparator()]
    assert any("Inspector" in t for t in view_action_texts)
    assert any("Columns" in t for t in view_action_texts)
    assert any("Refresh Previews" in t for t in view_action_texts)

    assert hasattr(renamer_window, "columns_menu")
    renamer_window._sync_view_columns_menu()
    col_actions = [a.text() for a in renamer_window.columns_menu.actions() if not a.isSeparator()]
    assert "Original (Locked)" in col_actions
    assert "Movie/Series" in col_actions
    assert "Reset column visibility" in col_actions

    # 4. Tools Menu
    tools_menu = actions[3].menu()
    tools_action_texts = [a.text() for a in tools_menu.actions() if not a.isSeparator()]
    assert any("Preview" in t for t in tools_action_texts)
    assert any("Dry-Run" in t for t in tools_action_texts)
    assert any("Database Manager" in t for t in tools_action_texts)
    assert any("History" in t for t in tools_action_texts)
    assert any("Log" in t for t in tools_action_texts)

    # 5. Settings Menu
    settings_menu = actions[4].menu()
    settings_action_texts = [a.text() for a in settings_menu.actions() if not a.isSeparator()]
    assert any("Theme" in t for t in settings_action_texts)
    assert any("Collision" in t for t in settings_action_texts)
    assert any("Manage cast directory" in t for t in settings_action_texts)
    assert any("Naming Templates" in t for t in settings_action_texts)
    assert any("TMDB" in t for t in settings_action_texts)
    assert any("Library Catalogue" in t for t in settings_action_texts)

    # 6. Help Menu
    help_menu = actions[5].menu()
    help_action_texts = [a.text() for a in help_menu.actions() if not a.isSeparator()]
    assert any("About Clip Renamer" in t for t in help_action_texts)
    assert any("Documentation" in t for t in help_action_texts)

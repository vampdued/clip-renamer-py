"""tests/test_zero_layout_shift.py — Regression tests ensuring zero layout shift across controls."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QWidget, QHBoxLayout
from design_system.components.button import DSButton
from design_system.components.menu import DSMenu
from design_system.components.input import DSSearchInput
from design_system.styles import build_stylesheet
from design_system import active_tokens


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(build_stylesheet(active_tokens()))
    return app


def test_button_variants_and_sizes_zero_layout_shift(qapp):
    """Every button variant and size must have identical sizeHint across normal, focus, and pressed states."""
    variants = ["default", "primary", "commit", "danger", "ghost"]
    sizes = ["sm", "md", "lg"]

    for variant in variants:
        for size in sizes:
            btn = DSButton("Test Action", variant=variant, size=size, icon_name="check_square")
            btn.show()
            qapp.processEvents()

            normal_hint = btn.sizeHint()
            normal_min_hint = btn.minimumSizeHint()

            # Focus state
            btn.setFocus()
            qapp.processEvents()
            assert btn.sizeHint() == normal_hint, f"Variant {variant} size {size} shifted on focus"
            assert btn.minimumSizeHint() == normal_min_hint

            # Pressed state
            btn.setDown(True)
            qapp.processEvents()
            assert btn.sizeHint() == normal_hint, f"Variant {variant} size {size} shifted when pressed"
            assert btn.minimumSizeHint() == normal_min_hint

            btn.setDown(False)
            btn.clearFocus()
            btn.close()


def test_menu_button_zero_layout_shift(qapp):
    """Buttons with dropdown menus must preserve right padding (24px) and geometry when focused or menu is open."""
    for size in ["sm", "md"]:
        btn = DSButton("Select", variant="default", size=size, icon_name="check_square")
        menu = DSMenu()
        menu.addAction("Option 1")
        menu.addAction("Option 2")
        btn.setMenu(menu)
        btn.show()
        qapp.processEvents()

        assert btn.property("hasMenu") == "true"
        assert btn.property("menuOpen") == "false"

        normal_hint = btn.sizeHint()

        # Focus state
        btn.setFocus()
        qapp.processEvents()
        assert btn.sizeHint() == normal_hint, f"Menu button size {size} shifted on focus"

        # Pressed state
        btn.setDown(True)
        qapp.processEvents()
        assert btn.sizeHint() == normal_hint, f"Menu button size {size} shifted when pressed"
        btn.setDown(False)

        # Menu open state
        menu.aboutToShow.emit()
        qapp.processEvents()
        assert btn.property("menuOpen") == "true"
        assert btn.sizeHint() == normal_hint, f"Menu button size {size} shifted when menu open"

        # Menu closed state
        menu.aboutToHide.emit()
        qapp.processEvents()
        assert btn.property("menuOpen") == "false"
        assert btn.sizeHint() == normal_hint, f"Menu button size {size} shifted when menu closed"

        btn.close()


def test_toolbar_layout_zero_shift(qapp):
    """In a horizontal toolbar layout, pressing or focusing the Select dropdown must not shift adjacent buttons."""
    win = QMainWindow()
    bar = QWidget()
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)

    select_menu = DSMenu(win)
    select_menu.addAction("Select All")

    select_btn = DSButton("Select", variant="default", size="sm", icon_name="check_square")
    select_btn.setFixedHeight(28)
    select_btn.setMenu(select_menu)
    layout.addWidget(select_btn)

    remove_btn = DSButton("Remove", variant="ghost", size="sm", icon_name="trash")
    remove_btn.setFixedHeight(28)
    layout.addWidget(remove_btn)
    layout.addStretch()

    win.setCentralWidget(bar)
    win.resize(400, 100)
    win.show()
    qapp.processEvents()

    initial_select_width = select_btn.width()
    initial_remove_x = remove_btn.x()

    # 1. Focus select_btn
    select_btn.setFocus()
    qapp.processEvents()
    assert select_btn.width() == initial_select_width, "select_btn width changed on focus"
    assert remove_btn.x() == initial_remove_x, "remove_btn position shifted when select_btn gained focus"

    # 2. Press select_btn (down)
    select_btn.setDown(True)
    qapp.processEvents()
    assert select_btn.width() == initial_select_width, "select_btn width changed on press"
    assert remove_btn.x() == initial_remove_x, "remove_btn position shifted when select_btn pressed"
    select_btn.setDown(False)

    # 3. Open menu
    select_menu.aboutToShow.emit()
    qapp.processEvents()
    assert select_btn.width() == initial_select_width, "select_btn width changed on menu open"
    assert remove_btn.x() == initial_remove_x, "remove_btn position shifted when menu opened"

    # 4. Close menu
    select_menu.aboutToHide.emit()
    qapp.processEvents()
    assert select_btn.width() == initial_select_width, "select_btn width changed on menu close"
    assert remove_btn.x() == initial_remove_x, "remove_btn position shifted when menu closed"

    win.close()


def test_search_and_input_fields_zero_layout_shift(qapp):
    """PillSearch and standard QLineEdit must maintain identical sizeHint when focused."""
    search = DSSearchInput(placeholder="Search clips… (Ctrl+F)")
    search.setObjectName("PillSearch")
    search.show()
    qapp.processEvents()

    initial_search_hint = search.sizeHint()
    search.setFocus()
    qapp.processEvents()
    assert search.sizeHint() == initial_search_hint, "DSSearchInput sizeHint shifted on focus"
    search.close()

    line_edit = QLineEdit()
    line_edit.show()
    qapp.processEvents()

    initial_line_hint = line_edit.sizeHint()
    line_edit.setFocus()
    qapp.processEvents()
    assert line_edit.sizeHint() == initial_line_hint, "QLineEdit sizeHint shifted on focus"
    line_edit.close()

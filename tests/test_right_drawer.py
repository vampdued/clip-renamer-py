"""tests/test_right_drawer.py — Unit tests for RightDrawerContainer and wireframe panels."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

app = QApplication.instance() or QApplication([])

from ui.widgets.right_drawer import RightDrawerContainer
from ui.wireframe_panels import CoverArtWireframePanel, MkvPropertiesWireframePanel, SideDrawerPresenter


def test_right_drawer_initial_state():
    drawer = RightDrawerContainer()
    assert drawer.objectName() == "RightDrawerContainer"
    assert drawer.current_tab_id() is None
    assert drawer.current_page() is None


def test_right_drawer_page_registration_and_switching():
    drawer = RightDrawerContainer()
    page1 = QWidget()
    page2 = QWidget()

    drawer.register_page("inspector", "CLIP INSPECTOR", page1)
    drawer.register_page("cover_art", "COVER ART & POSTERS", page2)

    assert drawer.current_tab_id() == "inspector"
    assert drawer.current_page() is page1
    assert drawer.title_label.text() == "CLIP INSPECTOR"

    page_changes = []
    drawer.pageChanged.connect(page_changes.append)

    drawer.set_active_page("cover_art")
    assert drawer.current_tab_id() == "cover_art"
    assert drawer.current_page() is page2
    assert drawer.title_label.text() == "COVER ART & POSTERS"
    assert page_changes == ["cover_art"]


def test_right_drawer_collapse_requested():
    drawer = RightDrawerContainer()
    collapse_events = []
    drawer.collapseRequested.connect(lambda: collapse_events.append(True))

    drawer.close_btn.click()
    assert len(collapse_events) == 1


def test_right_drawer_staged_form_preservation():
    drawer = RightDrawerContainer()

    # Form widget on page 1
    form_page = QWidget()
    line_edit = QLineEdit(form_page)
    line_edit.setText("Inception (2010)")

    # Other widget on page 2
    other_page = QWidget()

    drawer.register_page("inspector", "CLIP INSPECTOR", form_page)
    drawer.register_page("cover_art", "COVER ART & POSTERS", other_page)

    # Switch away from inspector
    drawer.set_active_page("cover_art")
    assert drawer.current_page() is other_page

    # Switch back to inspector
    drawer.set_active_page("inspector")
    assert drawer.current_page() is form_page
    # Form state must be preserved
    assert line_edit.text() == "Inception (2010)"


def test_right_drawer_duck_typed_binding():
    drawer = RightDrawerContainer()

    class MockPresenter(QWidget):
        def __init__(self):
            super().__init__()
            self.bound_clips = []
            self.cleared = False
            self.theme = None

        def bind(self, clips):
            self.bound_clips = list(clips)
            self.cleared = False

        def clear(self):
            self.cleared = True
            self.bound_clips = []

        def refresh_theme(self, theme_name):
            self.theme = theme_name

    presenter = MockPresenter()
    assert isinstance(presenter, SideDrawerPresenter)

    drawer.register_page("mock", "MOCK PRESENTER", presenter)

    drawer.bind_active_page(["clip1.mp4", "clip2.mp4"])
    assert presenter.bound_clips == ["clip1.mp4", "clip2.mp4"]
    assert not presenter.cleared

    drawer.clear_active_page()
    assert presenter.cleared
    assert presenter.bound_clips == []

    drawer.refresh_theme("dark")
    assert presenter.theme == "dark"


def test_wireframe_panels_conformance():
    cover = CoverArtWireframePanel()
    assert isinstance(cover, SideDrawerPresenter)
    assert cover.status_label.text() == "No clip selected"

    cover.bind(["test.mp4"])
    assert "test.mp4" in cover.status_label.text() or "1 clip" in cover.status_label.text()

    cover.clear()
    assert cover.status_label.text() == "No clip selected"

    mkv = MkvPropertiesWireframePanel()
    assert isinstance(mkv, SideDrawerPresenter)
    assert mkv.status_label.text() == "No clip selected"
    mkv.bind(["a.mkv", "b.mkv"])
    assert "2 clips" in mkv.status_label.text()

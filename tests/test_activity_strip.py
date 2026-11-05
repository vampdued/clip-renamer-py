"""tests/test_activity_strip.py — Unit tests for DSActivityStrip component."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from design_system.components.activity_strip import DSActivityStrip


def test_activity_strip_initial_state():
    strip = DSActivityStrip()
    assert strip.objectName() == "ActivityStrip"
    assert strip.width() == 36
    assert strip.active_tab() is None


def test_activity_strip_add_tab():
    strip = DSActivityStrip()
    btn = strip.add_tab("inspector", "Inspector", "sliders", "Alt+1")
    assert btn is not None
    assert btn.objectName() == "ActivityTab_inspector"
    assert btn.width() == 32
    assert btn.height() == 32
    assert btn.toolTip() == "Inspector (Alt+1)"
    assert strip.tab_button("inspector") is btn


def test_activity_strip_activation_and_signals():
    strip = DSActivityStrip()
    strip.add_tab("inspector", "Inspector", "sliders", "Alt+1")
    strip.add_tab("cover_art", "Cover Art", "image", "Alt+2")

    activated_events = []
    collapse_events = []

    strip.tabActivated.connect(activated_events.append)
    strip.collapseRequested.connect(lambda: collapse_events.append(True))

    # Activate via method
    strip.set_active_tab("inspector")
    assert strip.active_tab() == "inspector"
    assert activated_events == ["inspector"]
    assert strip.tab_button("inspector").property("active") is True
    assert strip.tab_button("cover_art").property("active") is False

    # Clicking active tab button emits collapseRequested
    btn_insp = strip.tab_button("inspector")
    btn_insp.click()
    assert len(collapse_events) == 1

    # Clicking inactive tab switches tab and emits tabActivated
    btn_cov = strip.tab_button("cover_art")
    btn_cov.click()
    assert strip.active_tab() == "cover_art"
    assert activated_events == ["inspector", "cover_art"]
    assert strip.tab_button("inspector").property("active") is False
    assert strip.tab_button("cover_art").property("active") is True


def test_activity_strip_clear_active_tab():
    strip = DSActivityStrip()
    strip.add_tab("inspector", "Inspector", "sliders")
    strip.set_active_tab("inspector")
    assert strip.active_tab() == "inspector"

    activated_events = []
    strip.tabActivated.connect(activated_events.append)

    strip.clear_active_tab()
    assert strip.active_tab() is None
    assert strip.tab_button("inspector").property("active") is False
    # clear_active_tab must not emit tabActivated
    assert len(activated_events) == 0


def test_activity_strip_refresh_vector_icon():
    strip = DSActivityStrip()
    strip.add_tab("inspector", "Inspector", "sliders")
    strip.add_tab("cover_art", "Cover Art", "image")
    # Must not raise and preserve icons
    strip.refresh_vector_icon()
    assert not strip.tab_button("inspector").icon().isNull()
    assert not strip.tab_button("cover_art").icon().isNull()

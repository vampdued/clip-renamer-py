"""test_tmdb_widgets.py — Unit tests for TMDB widgets (CastChipsBar, etc.)."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from ui.widgets.tmdb_widgets import CastChipsBar


def test_cast_chips_bar_initial_state():
    bar = CastChipsBar()
    assert not bar.isVisible()
    assert bar.count_chips() if hasattr(bar, "count_chips") else len(bar._chip_buttons) == 0


def test_cast_chips_bar_set_cast_and_toggle_signal():
    bar = CastChipsBar()
    cast = [
        {"name": "Trisha Krishnan"},
        {"name": "Priya Anand"},
        {"name": "Madonna Sebastian"},
    ]
    bar.set_cast(cast, active_text="Trisha Krishnan")

    assert bar.isVisible()
    assert len(bar._chip_buttons) == 3

    # Check active state
    trisha_btn, trisha_name = bar._chip_buttons["trisha krishnan"]
    assert trisha_name == "Trisha Krishnan"
    assert trisha_btn.property("active") == "true"
    assert trisha_btn.text() == "Trisha Krishnan"
    active_icon_key = trisha_btn.icon().cacheKey()

    priya_btn, priya_name = bar._chip_buttons["priya anand"]
    assert priya_name == "Priya Anand"
    assert priya_btn.property("active") == "false"
    assert priya_btn.text() == "Priya Anand"
    assert not priya_btn.icon().isNull()
    assert priya_btn.icon().cacheKey() != active_icon_key

    # Test click signal
    emitted = []
    bar.actress_toggled.connect(emitted.append)
    priya_btn.click()
    assert emitted == ["Priya Anand"]


def test_cast_chips_bar_update_active_heroines():
    bar = CastChipsBar()
    cast = [{"name": "Trisha Krishnan"}, {"name": "Priya Anand"}]
    bar.set_cast(cast, active_text="")

    trisha_btn, _ = bar._chip_buttons["trisha krishnan"]
    assert trisha_btn.property("active") == "false"
    idle_icon_key = trisha_btn.icon().cacheKey()

    bar.update_active_heroines("Trisha Krishnan, Some Other")
    assert trisha_btn.property("active") == "true"
    assert trisha_btn.icon().cacheKey() != idle_icon_key

    bar.update_active_heroines("")
    assert trisha_btn.property("active") == "false"
    assert trisha_btn.icon().cacheKey() == idle_icon_key


def test_cast_chips_bar_clear_and_repopulate():
    bar = CastChipsBar()
    cast1 = [{"name": "Actress One"}, {"name": "Actress Two"}]
    bar.set_cast(cast1)
    assert len(bar._chip_buttons) == 2
    assert bar._chips_layout.count() == 2

    bar.clear_cast()
    assert not bar.isVisible()
    assert len(bar._chip_buttons) == 0
    assert bar._chips_layout.count() == 0

    cast2 = [{"name": "Actress Three"}]
    bar.set_cast(cast2)
    assert bar.isVisible()
    assert len(bar._chip_buttons) == 1
    assert bar._chips_layout.count() == 1


def test_cast_chips_bar_flow_layout_wrapping():
    bar = CastChipsBar()
    # Populate 8 cast members with realistic names
    cast = [
        {"name": "Trisha Krishnan"},
        {"name": "Priya Anand"},
        {"name": "Madonna Sebastian"},
        {"name": "Sandy Master"},
        {"name": "Janany Kunaseelan"},
        {"name": "Maya S. Krishnan"},
        {"name": "Shanthi Mayadevi"},
        {"name": "Iyal"},
    ]
    bar.set_cast(cast)
    assert bar.hasHeightForWidth() is True

    # At wide width (1200px), chips should require fewer rows / less height than at narrow width (250px)
    h_wide = bar.heightForWidth(1200)
    h_narrow = bar.heightForWidth(250)
    assert h_narrow > h_wide

"""test_heroine_chips_input.py — Unit tests for HeroineChipsInput component."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from ui.widgets.heroine_chips_input import HeroineChipsInput


SAMPLE_HEROINE_DATA = {
    "Trisha Krishnan": {
        "code": "TRISHA",
        "aliases": ["Trisha", "Trisha K"],
        "is_favorite": True,
    },
    "Samantha Ruth Prabhu": {
        "code": "SAMANTHA",
        "aliases": ["Samantha"],
        "is_favorite": True,
    },
    "Nayanthara": {
        "code": "NAYAN",
        "aliases": ["Lady Superstar"],
        "is_favorite": False,
    },
}


def test_heroine_chips_input_initial_state():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    assert widget.heroines() == []
    assert widget.text() == ""
    assert not widget.is_mixed()


def test_heroine_chips_input_set_and_get():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    changed = []
    widget.chipsChanged.connect(lambda: changed.append(True))

    widget.set_heroines(["Trisha Krishnan", "Samantha Ruth Prabhu"])
    assert widget.heroines() == ["Trisha Krishnan", "Samantha Ruth Prabhu"]
    assert widget.text() == "Trisha Krishnan, Samantha Ruth Prabhu"
    assert len(changed) == 1
    assert len(widget._heroine_chips) == 2


def test_heroine_chips_input_add_and_remove():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.add_heroine("Trisha Krishnan")
    assert widget.heroines() == ["Trisha Krishnan"]

    # Duplicate addition is ignored
    widget.add_heroine("trisha krishnan")
    assert widget.heroines() == ["Trisha Krishnan"]

    widget.add_heroine("Nayanthara")
    assert widget.heroines() == ["Trisha Krishnan", "Nayanthara"]

    widget.remove_heroine("Trisha Krishnan")
    assert widget.heroines() == ["Nayanthara"]


def test_heroine_chips_input_toggle():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.toggle_heroine("Trisha Krishnan")
    assert widget.heroines() == ["Trisha Krishnan"]

    widget.toggle_heroine("Trisha Krishnan")
    assert widget.heroines() == []


def test_heroine_chips_input_freeform_commit_via_enter():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.inline_edit.setText("Anupama Parameswaran")

    enter_event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    widget.inline_edit.keyPressEvent(enter_event)

    assert widget.heroines() == ["Anupama Parameswaran"]
    assert widget.inline_edit.text() == ""


def test_heroine_chips_input_freeform_commit_via_comma():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.inline_edit.setText("Kajal Aggarwal")

    comma_event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Comma, Qt.KeyboardModifier.NoModifier, text=",")
    widget.inline_edit.keyPressEvent(comma_event)

    assert widget.heroines() == ["Kajal Aggarwal"]
    assert widget.inline_edit.text() == ""


def test_heroine_chips_input_backspace_deletes_last_chip():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.set_heroines(["Trisha Krishnan", "Samantha Ruth Prabhu"])

    # Backspace on empty inline edit
    assert widget.inline_edit.text() == ""
    bs_event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier)
    widget.inline_edit.keyPressEvent(bs_event)

    assert widget.heroines() == ["Trisha Krishnan"]


def test_heroine_chips_input_mixed_state():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.set_heroines(["Trisha Krishnan"])
    assert not widget.is_mixed()

    widget.set_mixed(True)
    assert widget.is_mixed()
    assert not widget._mixed_lbl.isHidden()
    assert len(widget._heroine_chips) == 0

    # Adding a chip clears mixed state
    widget.add_heroine("Samantha Ruth Prabhu")
    assert not widget.is_mixed()
    assert widget._mixed_lbl.isHidden()
    assert widget.heroines() == ["Samantha Ruth Prabhu"]


def test_heroine_chips_input_heroines_commits_pending_text():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.set_heroines(["Trisha Krishnan"])
    # User types a name without pressing enter or comma
    widget.inline_edit.setText("Kajal Aggarwal")
    assert widget.inline_edit.text() == "Kajal Aggarwal"

    # Collecting heroines() automatically commits the pending text
    result = widget.heroines()
    assert result == ["Trisha Krishnan", "Kajal Aggarwal"]
    assert widget.inline_edit.text() == ""


def test_heroine_chips_input_popup_anchored_to_container():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    widget.resize(400, 40)
    widget.show()

    # Trigger autocomplete search
    widget.inline_edit.setText("Tri")
    assert widget.inline_edit._popup.isVisible()
    assert widget.inline_edit._popup.width() == 400
    assert widget.inline_edit._popup.count() == 1
    item = widget.inline_edit._popup.item(0)
    assert "Trisha Krishnan" in item.text()
    widget.inline_edit._popup.hide()
    widget.hide()


def test_heroine_chips_input_size_and_focus_property():
    widget = HeroineChipsInput(heroine_data=SAMPLE_HEROINE_DATA)
    assert widget.minimumHeight() in (28, 30)
    assert widget.property("focused") is False

    # Simulate focus in
    widget._apply_style(focused=True)
    assert widget.property("focused") is True

    # Simulate focus out
    widget._apply_style(focused=False)
    assert widget.property("focused") is False

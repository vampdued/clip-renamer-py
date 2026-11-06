"""Unit tests for the ClipInspectorPanel clip-edit seam.

These exercise the panel as a module: clips go in through ``bind()``, edits come
out of ``collect()``, and the field <-> clip mapping is verified without a window.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ui import ClipEdit, ClipInspectorPanel, display_value

MEDIA_INFO = {"resolution": "1080p", "media_format": "SDR", "duration": "42:00"}


class FakeClip:
    """Duck-typed stand-in for VideoFile — the panel only needs these attributes."""

    def __init__(self, path: str = "C:/fake/Clip.mp4", **fields) -> None:
        self.filepath = path
        self.filename = os.path.basename(path)
        self.movie_name = ""
        self.year = ""
        self.source = ""
        self.scene_tag = ""
        self.heroines: list = []
        self.media_info = dict(MEDIA_INFO)
        self.thumbnail_path = None
        self.new_filename = ""
        self.original_basename_no_ext = os.path.splitext(self.filename)[0]
        for key, value in fields.items():
            setattr(self, key, value)


# --------------------------------------------------------------- ClipEdit ---
def test_apply_to_writes_every_field_and_reports_changes():
    clip = FakeClip()
    edit = ClipEdit(movie="Theri", year="2016", source="WEB-DL", scene_tag="fight", heroines=["A", "B"])

    changed = edit.apply_to(clip)

    assert changed == {"movie", "year", "source", "scene_tag", "heroines"}
    assert clip.movie_name == "Theri"
    assert clip.year == "2016"
    assert clip.source == "WEB-DL"
    assert clip.scene_tag == "fight"
    assert clip.heroines == ["A", "B"]


def test_apply_to_reports_only_differing_fields():
    clip = FakeClip(movie_name="Theri", year="2016")
    edit = ClipEdit(movie="Theri", year="2017")

    changed = edit.apply_to(clip)

    assert changed == {"year"}


def test_bulk_rule_keeps_each_clips_own_value_for_blank_fields():
    clip = FakeClip(movie_name="Theri", year="2016", source="HDTV", scene_tag="dance")
    edit = ClipEdit(movie="Nannaku Prematho", scene_tag="")

    changed = edit.apply_to(clip, only_non_empty=True)

    assert clip.movie_name == "Nannaku Prematho"
    # Blank fields are untouched by the bulk rule.
    assert clip.year == "2016"
    assert clip.source == "HDTV"
    assert clip.scene_tag == "dance"
    assert changed == {"movie"}


def test_use_original_scene_overrides_the_field():
    clip = FakeClip("C:/fake/Theri_Song_Clip.mp4", scene_tag="dance")
    edit = ClipEdit(scene_tag="ignored")

    changed = edit.apply_to(clip, only_non_empty=True, use_original_scene=True)

    assert clip.scene_tag == "Theri_Song_Clip"
    assert changed == {"scene_tag"}


def test_from_clip_round_trips():
    clip = FakeClip(movie_name="Theri", year="2016", source="WEB-DL", scene_tag="fight", heroines=["A"])

    edit = ClipEdit.from_clip(clip)

    assert edit == ClipEdit(movie="Theri", year="2016", source="WEB-DL", scene_tag="fight", heroines=["A"])


def test_display_value_joins_list_fields():
    clip = FakeClip(heroines=["A", "B"], year="2016")

    assert display_value("heroines", clip) == "A, B"
    assert display_value("year", clip) == "2016"


# ------------------------------------------------------------------ Panel ---
def test_bind_empty_disables_the_form():
    panel = ClipInspectorPanel()

    panel.bind([])

    assert panel.mode == "empty"
    assert panel.focus_clip is None
    assert panel.movie_edit.isEnabled() is False
    assert panel.action_btn.isEnabled() is False
    assert panel.action_btn.text() == "Update Details"


def test_bind_single_populates_fields_and_metadata():
    panel = ClipInspectorPanel()
    clip = FakeClip(movie_name="Theri", year="2016", source="WEB-DL", scene_tag="fight", heroines=["A", "B"])

    panel.bind([clip])

    assert panel.mode == "single"
    assert panel.focus_clip is clip
    assert panel.movie_edit.text() == "Theri"
    assert panel.heroines_edit.text() == "A, B"
    assert panel.scene_tag_edit.text() == "fight"
    assert panel.resolution_label.text() == "1080p"
    assert panel.action_btn.text() == "Update Selected Clip"
    assert panel.bulk_use_original_for_scene_checkbox.isHidden()


def test_bind_bulk_detects_shared_and_mixed_values():
    panel = ClipInspectorPanel()
    first = FakeClip("C:/fake/Clip1.mp4", movie_name="Nannaku Prematho", year="2016", source="WEB-DL")
    second = FakeClip("C:/fake/Clip2.mp4", movie_name="Nannaku Prematho", year="2016", source="HDTV")

    panel.bind([first, second])

    assert panel.mode == "bulk"
    assert panel.focus_clip is first
    assert panel.movie_edit.text() == "Nannaku Prematho"
    assert panel.year_edit.text() == "2016"
    # Differing value is cleared and flagged instead of silently picked.
    assert panel.source_edit.text() == ""
    assert panel.source_edit.placeholderText() == "Mixed"
    assert panel.action_btn.text() == "Apply to All 2 Selected Clips"


def test_bind_bulk_treats_a_missing_value_as_mixed():
    panel = ClipInspectorPanel()
    first = FakeClip("C:/fake/Clip1.mp4", movie_name="Theri")
    second = FakeClip("C:/fake/Clip2.mp4", movie_name="")

    panel.bind([first, second])

    assert panel.movie_edit.text() == ""
    assert panel.movie_edit.placeholderText() == "(Mixed — leave blank to keep)"


def test_effective_edit_fills_blanks_from_the_focused_clip_in_bulk():
    panel = ClipInspectorPanel()
    first = FakeClip("C:/fake/Clip1.mp4", movie_name="Nannaku Prematho", year="2016", source="WEB-DL")
    second = FakeClip("C:/fake/Clip2.mp4", movie_name="Theri", year="2016", source="HDTV")

    panel.bind([first, second])
    edit = panel.effective_edit()

    # Mixed/blank fields fall back to the focused clip's own values, so the
    # preview never shows engine fallbacks for an unset field.
    assert edit.movie == "Nannaku Prematho"
    assert edit.source == "WEB-DL"


def test_form_changed_and_edits_applied_signals():
    panel = ClipInspectorPanel()
    changed = []
    applied = []
    panel.formChanged.connect(lambda: changed.append(True))
    panel.editsApplied.connect(lambda: applied.append(True))

    panel.movie_edit.setText("Theri")
    assert changed == [True]

    panel.action_btn.click()
    assert applied == [True]


def test_collect_parses_heroines_list():
    panel = ClipInspectorPanel()
    panel.heroines_edit.setText("A, B ,  C, ")

    assert panel.collect().heroines == ["A", "B", "C"]


def test_use_original_scene_toggle_disables_scene_field():
    panel = ClipInspectorPanel()
    panel.bind([FakeClip(movie_name="Theri"), FakeClip("C:/fake/2.mp4", movie_name="Theri")])

    assert panel.scene_tag_edit.isEnabled() is True

    panel.bulk_use_original_for_scene_checkbox.setChecked(True)
    assert panel.use_original_scene is True
    assert panel.scene_tag_edit.isEnabled() is False

    panel.bulk_use_original_for_scene_checkbox.setChecked(False)
    assert panel.scene_tag_edit.isEnabled() is True


# ------------------------------------------------------------- Source pick-list ---
def _source_menu_groups(panel):
    panel.source_menu.aboutToShow.emit()
    return {action.menu().title(): action.menu() for action in panel.source_menu.actions() if action.menu()}


def test_source_pick_list_offers_factory_groups_and_checks_the_current_value():
    panel = ClipInspectorPanel()
    panel.bind([FakeClip(source="WEB-DL")])

    groups = _source_menu_groups(panel)

    assert list(groups) == ["Platforms", "Standards"]
    checked = [action.text() for action in groups["Standards"].actions() if action.isChecked()]
    assert checked == ["WEB-DL"]


def test_source_pick_list_checks_the_canonical_form_of_what_was_typed():
    panel = ClipInspectorPanel()
    panel.bind([FakeClip()])
    panel.source_edit.setText("webdl")

    groups = _source_menu_groups(panel)

    checked = [action.text() for action in groups["Standards"].actions() if action.isChecked()]
    assert checked == ["WEB-DL"]


def test_source_pick_list_adds_project_tags_outside_the_vocabulary():
    panel = ClipInspectorPanel()
    panel.bind([FakeClip(source="Some Custom Tag"), FakeClip("C:/fake/2.mp4", source="JHS")])

    groups = _source_menu_groups(panel)

    assert list(groups) == ["Platforms", "Standards", "In this project"]
    assert [action.text() for action in groups["In this project"].actions()] == ["SOME CUSTOM TAG"]


def test_source_pick_fills_the_field_and_announces_a_form_change():
    panel = ClipInspectorPanel()
    panel.bind([FakeClip()])
    changed = []
    panel.formChanged.connect(lambda: changed.append(True))

    panel._pick_source("JHS")

    assert panel.source_edit.text() == "JHS"
    assert changed


def test_source_pick_replaces_the_bulk_mixed_placeholder():
    panel = ClipInspectorPanel()
    panel.bind([FakeClip(source="WEB-DL"), FakeClip("C:/fake/2.mp4", source="HDTV")])
    assert panel.source_edit.text() == ""
    assert panel.source_edit.placeholderText() == "Mixed"

    panel._pick_source("ZEE5")

    assert panel.collect().source == "ZEE5"


def test_source_pick_list_is_disabled_with_no_selection():
    panel = ClipInspectorPanel()
    panel.bind([])

    assert panel.source_menu_btn.isEnabled() is False


def test_source_button_draws_its_own_chevron_icon():
    from PySide6.QtCore import Qt

    panel = ClipInspectorPanel()

    # A native menu-indicator box would paint an unthemed light square, so the
    # button carries a design-system chevron and no native arrow instead.
    assert panel.source_menu_btn.arrowType() == Qt.ArrowType.NoArrow
    assert not panel.source_menu_btn.icon().isNull()
    assert panel.source_menu_btn.menu() is panel.source_menu


def test_heroines_browse_button_sits_alongside_input():
    panel = ClipInspectorPanel()
    assert hasattr(panel, "browse_heroines_btn")
    assert panel.browse_heroines_btn.width() == 26
    assert panel.browse_heroines_btn.height() == 26
    assert panel.heroines_input.minimumHeight() == 28


def test_bind_single_shows_start_of_long_movie_title():
    """Eyeball 2026-11-06: a long title showed its tail ("eason 2 S01E03
    ...") because setText leaves the cursor at the end and the field
    scrolls to it. Binding must leave the cursor at the start."""
    panel = ClipInspectorPanel()
    clip = FakeClip(
        movie_name="Jayammu Nischayammuraa with Jagapathi Babu Season 2 S01E03 Allu Arjun",
        year="2016",
        source="WEB-DL",
    )

    panel.bind([clip])

    assert panel.movie_edit.text().startswith("Jayammu")
    assert panel.movie_edit.cursorPosition() == 0


def test_metadata_pills_fit_at_narrow_drawer_width():
    """Eyeball 2026-11-06: the DUR pill's value clipped to "1:05:5:" — the
    three pills' sizeHints totalled ~290px against a ~288px row at a
    320px panel. At that width every pill value must fit its label."""
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    panel = ClipInspectorPanel()
    panel.resize(320, 900)
    panel.show()
    app.processEvents()
    clip = FakeClip(movie_name="Jayammu", year="2016", source="WEB-DL")
    clip.media_info = {"resolution": "1080p", "media_format": "SDR", "duration": "1:05:56"}

    panel.bind([clip])
    app.processEvents()

    for label in (panel.resolution_label, panel.media_format_label, panel.duration_label):
        need = QFontMetrics(label.font()).horizontalAdvance(label.text())
        assert label.width() >= need, f"{label.text()!r} needs {need}px, label is {label.width()}px"
    panel.close()

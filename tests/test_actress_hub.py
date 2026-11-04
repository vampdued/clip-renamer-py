"""tests/test_actress_hub.py — Unit and integration tests for Rich Actress & Identity Hub."""

import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from ui import ManageActressesDialog, TmdbHeroineEdit, CommaSeparatedCompleterLineEdit
from ui.dialogs.actress_manager_dialog import _calculate_age
from ui.tmdb_worker import TmdbEnrichmentWorker
from database.connection import AppDatabase
from database.actress_repo import ActressModel, ActressRepository


@pytest.fixture
def sample_hub_data():
    return {
        "Pooja Hegde": {
            "code": "HN26",
            "aliases": ["pooja", "ph"],
            "tmdb_id": 12345,
            "is_favorite": True,
            "tags": ["Tollywood", "Lead"],
            "birthday": "1990-10-13",
            "place_of_birth": "Mumbai, India",
            "biography": "Popular Indian actress and model.",
        },
        "Deepika Padukone": {
            "code": "HN1",
            "aliases": ["dp", "deepika"],
            "tmdb_id": 53975,
            "is_favorite": False,
            "tags": ["Bollywood"],
            "birthday": "1986-01-05",
            "place_of_birth": "Copenhagen, Denmark",
            "biography": "One of the highest-paid actresses in India.",
        },
        "Keerthy Suresh": {
            "code": "HN37",
            "aliases": ["keerthy"],
            "tmdb_id": None,
            "is_favorite": False,
            "tags": ["Tollywood", "National Award"],
        },
    }


@pytest.fixture
def dialog_plane(tmp_path):
    """A throwaway plane for UI-only dialog constructions (never saved)."""
    from control_plane import build_control_plane

    plane = build_control_plane(data_dir=str(tmp_path / "plane-data"))
    yield plane
    plane.db.close()


def test_calculate_age():
    assert _calculate_age(None) == ""
    age_str = _calculate_age("1990-01-01")
    assert "1990-01-01" in age_str
    assert "yrs" in age_str


def test_manage_actresses_drawer_and_favorites(sample_hub_data, tmp_path, dialog_plane):
    dlg = ManageActressesDialog(sample_hub_data, plane=dialog_plane)

    assert dlg.table.rowCount() == 3

    # Row 0 should be the favorite (Pooja Hegde)
    assert dlg.table.item(0, 1).text() == "Pooja Hegde"

    # Select row 0 and verify drawer is populated
    dlg.table.selectRow(0)
    assert dlg.drawer_name_label.text() == "Pooja Hegde"
    assert dlg.drawer_code_badge.text() == "HN26"
    assert dlg.drawer_fav_btn.isChecked() is True
    assert "[Tollywood]" in dlg.drawer_tags_label.text()
    assert "Mumbai" in dlg.drawer_meta_label.text()
    assert "Popular Indian actress" in dlg.drawer_bio_text.toPlainText()

    # Toggle favorite off
    dlg._toggle_current_favorite()
    assert dlg.heroine_data["Pooja Hegde"]["is_favorite"] is False
    assert dlg.drawer_fav_btn.isChecked() is False

    # Toggle favorite back on
    dlg._toggle_current_favorite()
    assert dlg.heroine_data["Pooja Hegde"]["is_favorite"] is True


def test_manage_actresses_filter_pills(sample_hub_data, tmp_path, dialog_plane):
    dlg = ManageActressesDialog(sample_hub_data, plane=dialog_plane)

    # 1. Default (All)
    assert dlg.table.rowCount() == 3

    # 2. Filter by Favorites pill
    dlg._set_filter_tag(None, favorites_only=True)
    assert dlg.table.rowCount() == 1
    assert dlg.table.item(0, 1).text() == "Pooja Hegde"

    # 3. Filter by Tag pill (Tollywood)
    dlg._set_filter_tag("Tollywood", favorites_only=False)
    assert dlg.table.rowCount() == 2
    names = {dlg.table.item(r, 1).text() for r in range(dlg.table.rowCount())}
    assert "Pooja Hegde" in names
    assert "Keerthy Suresh" in names
    assert "Deepika Padukone" not in names

    # 4. Reset to All
    dlg._set_filter_tag(None, favorites_only=False)
    assert dlg.table.rowCount() == 3


def test_autocomplete_favorites_prioritization(sample_hub_data):
    # Test CommaSeparatedCompleterLineEdit
    completer_edit = CommaSeparatedCompleterLineEdit(
        autocomplete_list=list(sample_hub_data.keys()),
        heroine_data=sample_hub_data,
    )

    # Searching with empty prefix or "p"
    matches = completer_edit.get_matches("p")
    # Both Pooja Hegde and Deepika Padukone match (Deepika has alias "dp" / "deepika", wait: "p" matches Pooja)
    # Let's check matching "e" or ""
    # "Pooja Hegde" starts with "p", "Deepika" has "dp" which ends with p but alias starts with d.
    # What about matching ""? get_matches("") returns []
    # What about matching "e"? Keerthy Suresh (keerthy), Deepika (deepika)
    # What about matching with "a"? All or some
    # Let's search with letter that matches both Pooja and Deepika:
    matches_all = completer_edit.get_matches("d")
    assert "Deepika Padukone" in matches_all
    # Let's search with empty or common:
    sample_hub_data["Deepika Padukone"]["aliases"].append("p1")
    matches = completer_edit.get_matches("p")
    assert len(matches) >= 2
    # Pooja Hegde (favorite) must be first!
    assert matches[0] == "Pooja Hegde"

    # Test TmdbHeroineEdit
    heroine_edit = TmdbHeroineEdit(
        heroine_names=list(sample_hub_data.keys()),
        heroine_data=sample_hub_data,
    )
    items = heroine_edit._local_items("p")
    assert len(items) >= 1
    assert items[0]["name"] == "Pooja Hegde"


def test_hub_defers_and_caches_portraits(sample_hub_data, tmp_path, dialog_plane):
    """Opening/filtering must never decode photos synchronously; icons are cached per row."""
    dlg = ManageActressesDialog(sample_hub_data, plane=dialog_plane)

    # 1. Construction queues deferred portrait work instead of decoding it inline
    assert dlg._pending_icons
    assert dlg._icon_cache == {}

    # 2. Processing the batches fills the cache and applies icons
    generation = dlg._populate_generation
    while dlg._pending_icons:
        dlg._process_icon_batch(generation)
    assert not dlg.table.item(0, 0).icon().isNull()
    assert len(dlg._icon_cache) == len(sample_hub_data)

    # 3. Re-populating (e.g. filter keystroke) hits the cache: zero pending work
    dlg.populate_table()
    assert dlg._pending_icons == []


def test_hub_closing_cancels_pending_portrait_work(sample_hub_data, tmp_path, dialog_plane):
    dlg = ManageActressesDialog(sample_hub_data, plane=dialog_plane)
    assert dlg._pending_icons

    stale_generation = dlg._populate_generation
    dlg.reject()
    assert dlg._pending_icons == []

    # A stale batch callback is a no-op after close
    dlg._process_icon_batch(stale_generation)


def test_hub_add_tag_button_not_clipped(sample_hub_data, tmp_path, dialog_plane):
    """Regression: the Add Tag button was pinned at 80px and clipped its label."""
    dlg = ManageActressesDialog(sample_hub_data, plane=dialog_plane)

    btn = dlg.drawer_add_tag_btn
    assert btn.maximumWidth() != 80
    assert btn.sizeHint().width() >= btn.fontMetrics().horizontalAdvance(btn.text()) + btn.iconSize().width()


def test_tmdb_enrichment_worker(tmp_path):
    db_path = str(tmp_path / "test_enrich.db")
    db = AppDatabase(db_path)
    repo = ActressRepository(db)

    # Seed actresses
    repo.upsert(
        ActressModel(
            canonical_name="Alia Bhatt",
            code="HN2",
            tmdb_id=1108120,
        )
    )
    repo.upsert(
        ActressModel(
            canonical_name="Manual Star",
            code="HN99",
            tmdb_id=None,  # No TMDB ID, should be skipped
        )
    )

    # Mock client
    class MockTmdbClient:
        def has_token(self):
            return True

        def enrich_person(self, tmdb_id, known_for=None, local_photo=None, force_refresh=False):
            if tmdb_id == 1108120:
                return {
                    "biography": "British-Indian actress.",
                    "birthday": "1993-03-15",
                    "place_of_birth": "London, UK",
                    "popularity": 75.0,
                    "profile_path": "/alia.jpg",
                    "local_photo": "tmdb_photos/tmdb_1108120.jpg",
                }
            return None

    worker = TmdbEnrichmentWorker(actress_repo=repo, tmdb_client=MockTmdbClient(), only_missing=True)

    progress_events = []
    updated_models = []
    finished_summary = []

    worker.progress.connect(lambda c, t, n: progress_events.append((c, t, n)))
    worker.actress_updated.connect(lambda m: updated_models.append(m))
    worker.finished_summary.connect(lambda s, e: finished_summary.append((s, e)))

    worker.run()

    assert len(progress_events) == 1
    assert progress_events[0][2] == "Alia Bhatt"
    assert len(updated_models) == 1
    assert updated_models[0].biography == "British-Indian actress."
    assert finished_summary == [(1, 0)]

    # Verify DB was updated
    alia = repo.get_by_name("Alia Bhatt")
    assert alia.biography == "British-Indian actress."
    assert alia.birthday == "1993-03-15"
    assert alia.place_of_birth == "London, UK"

    db.close()

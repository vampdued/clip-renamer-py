"""Unit tests for redesigned actress management and TMDB import dialogs."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication, QMessageBox

# Ensure QApplication exists for GUI widgets
app = QApplication.instance() or QApplication([])

from ui.dialogs.tmdb_import_dialog import TmdbImportDialog, TmdbActressCard
from ui.dialogs.actress_manager_dialog import (
    ManageActressesDialog,
    ManualAddActressDialog,
    EditAliasesDialog,
    _create_avatar_icon,
)
from ui.widgets.tmdb_widgets import TmdbHeroineEdit
import tmdb


@pytest.fixture
def sample_heroines():
    return {
        "Deepika Padukone": {
            "code": "HN1",
            "aliases": ["dp", "deepika"],
        },
        "Alia Bhatt": {
            "code": "HN2",
            "aliases": ["alia", "ab"],
        },
        "Sydney Sweeney": {
            "code": "TMDB115440",
            "tmdb_id": 115440,
            "aliases": ["sydney", "syd"],
            "known_for": "Euphoria",
        },
    }


@pytest.fixture
def dialog_plane(tmp_path):
    """A throwaway plane for UI-only dialog constructions (never saved)."""
    from control_plane import build_control_plane

    plane = build_control_plane(data_dir=str(tmp_path / "plane-data"))
    yield plane
    plane.db.close()


# -------------------------------------------------- TmdbActressCard Tests ---


def test_tmdb_actress_card():
    data = {
        "name": "Margot Robbie",
        "tmdb_id": 234352,
        "known_for": "Barbie, The Wolf of Wall Street",
        "birthday": "1990-07-02",
        "place_of_birth": "Dalby, Australia",
    }
    card = TmdbActressCard(data, is_in_library=False)
    assert not card.is_checked()
    assert card.tmdb_id == 234352
    assert not card.is_in_library

    # Toggle check
    card.set_checked(True)
    assert card.is_checked()
    card.set_checked(False)
    assert not card.is_checked()


def test_tmdb_actress_card_in_library():
    data = {
        "name": "Sydney Sweeney",
        "tmdb_id": 115440,
    }
    card = TmdbActressCard(data, is_in_library=True)
    assert card.is_in_library


# -------------------------------------------------- TmdbImportDialog Tests ---


def test_tmdb_import_dialog_conflict_detection(sample_heroines):
    dlg = TmdbImportDialog(existing_heroines=sample_heroines)

    # Sydney Sweeney is already in library by TMDB ID and name
    assert dlg._is_in_library({"name": "Sydney Sweeney", "tmdb_id": 115440})
    assert dlg._is_in_library({"name": "sydney sweeney", "tmdb_id": 99999})
    assert dlg._is_in_library({"name": "Different Name", "tmdb_id": 115440})

    # Margot Robbie is not in library
    assert not dlg._is_in_library({"name": "Margot Robbie", "tmdb_id": 234352})


def test_tmdb_import_dialog_selection_logic(sample_heroines):
    dlg = TmdbImportDialog(existing_heroines=sample_heroines)

    # Add 2 dummy result cards
    p1 = {"name": "Margot Robbie", "tmdb_id": 234352}
    p2 = {"name": "Ana de Armas", "tmdb_id": 224513}
    dlg._add_result_card(p1)
    dlg._add_result_card(p2)

    assert len(dlg._cards) == 2
    assert dlg.results_count_label.text() == "2 results"

    # Select all
    dlg.select_all()
    assert len(dlg._selected_ids) == 2
    assert dlg.import_button.isEnabled()
    assert "2" in dlg.import_button.text()

    # Deselect all
    dlg.deselect_all()
    assert len(dlg._selected_ids) == 0
    assert not dlg.import_button.isEnabled()


def test_tmdb_actress_card_close_match_badge():
    card = TmdbActressCard(
        {
            "name": "Pooja Hegde",
            "tmdb_id": 123,
            "match_kind": "close",
        }
    )
    badges = [label.text() for label in card.findChildren(type(card.name_label))]
    assert "Close match" in badges


class _WorkerOnlyClient:
    """A client configured with a Worker URL and no local token."""

    def get_token(self):
        return None

    def has_token(self):
        return True


class _FakeThreadPool:
    def __init__(self):
        self.started = []

    def start(self, worker):
        self.started.append(worker)


def test_tmdb_heroine_edit_searches_with_worker_only(monkeypatch):
    client = _WorkerOnlyClient()
    edit = TmdbHeroineEdit([], {}, tmdb_client=client)
    edit.setText("pooja")
    edit._debounce.stop()
    pool = _FakeThreadPool()
    edit._pool = pool

    edit._run_search()

    assert len(pool.started) == 1
    job = pool.started[0]
    assert job._query == "pooja"
    assert job._token is None
    edit.deleteLater()


def test_import_dialog_searches_with_worker_only(monkeypatch):
    client = _WorkerOnlyClient()
    dlg = TmdbImportDialog(tmdb_client=client)
    dlg.search_edit.setText("Margot Robbie")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: pytest.fail("Worker-only search must not ask for a local token"),
    )
    pool = _FakeThreadPool()
    dlg.thread_pool = pool

    dlg.start_search()

    assert len(pool.started) == 1
    worker = pool.started[0]
    assert worker.queries == ["Margot Robbie"]
    assert worker.token is None
    dlg.deleteLater()


def test_import_dialog_imports_with_worker_only(monkeypatch):
    client = _WorkerOnlyClient()
    dlg = TmdbImportDialog(tmdb_client=client)
    dlg._results_data = [{"name": "Margot Robbie", "tmdb_id": 234352}]
    dlg._selected_ids = {234352}
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: pytest.fail("Worker-only import must not ask for a local token"),
    )
    pool = _FakeThreadPool()
    dlg.thread_pool = pool

    dlg.start_import()

    assert len(pool.started) == 1
    worker = pool.started[0]
    assert worker.token is None
    dlg.deleteLater()


# ------------------------------------------------ ManageActressesDialog Tests ---


def test_manage_actresses_dialog_populate_and_filter(sample_heroines, tmp_path, dialog_plane):
    dlg = ManageActressesDialog(sample_heroines, plane=dialog_plane)
    assert dlg.table.rowCount() == 3

    # Filter by name
    dlg.filter_edit.setText("Sydney")
    assert dlg.table.rowCount() == 1
    assert dlg.table.item(0, 1).text() == "Sydney Sweeney"

    # Filter by code
    dlg.filter_edit.setText("HN1")
    assert dlg.table.rowCount() == 1
    assert dlg.table.item(0, 1).text() == "Deepika Padukone"

    # Clear filter
    dlg.filter_edit.clear()
    assert dlg.table.rowCount() == 3


def test_manage_actresses_dialog_next_code(sample_heroines, tmp_path, dialog_plane):
    dlg = ManageActressesDialog(sample_heroines, plane=dialog_plane)
    # Highest HN is HN2 -> next should be HN3
    assert dlg.get_next_hn_code() == "HN3"


def test_manage_actresses_manual_dialog():
    dlg = ManualAddActressDialog(
        suggested_code="HN5",
        existing_names=["Alia Bhatt"],
    )
    dlg.name_edit.setText("Kareena Kapoor")
    dlg.code_edit.setText("HN5")
    dlg.aliases_edit.setText("kareena, bebo")

    data = dlg.get_data()
    assert data["name"] == "Kareena Kapoor"
    assert data["code"] == "HN5"
    assert data["aliases"] == ["kareena", "bebo"]


def test_table_avatars_use_the_row_name_initials(dialog_plane):
    """The deferred portrait pass must keep the row name.

    Regression: the pending-icon payload used to drop it, so every placeholder
    avatar was rebuilt from an empty name and rendered as a blank glyph.
    """
    data = {
        "Anushka Shetty": {"code": "ANUSHKA", "aliases": []},
        "Nayanthara": {"code": "NAYANTHARA", "aliases": []},
    }
    dlg = ManageActressesDialog(data, plane=dialog_plane)
    try:
        dlg._process_icon_batch(dlg._populate_generation)
        blank = _create_avatar_icon("", 36, 46).pixmap(36, 46).toImage()
        for row in range(dlg.table.rowCount()):
            name = dlg.table.item(row, 1).text()
            shown = dlg.table.item(row, 0).icon().pixmap(36, 46).toImage()
            assert shown == _create_avatar_icon(name, 36, 46).pixmap(36, 46).toImage()
            assert shown != blank
    finally:
        dlg.close()


def test_manage_actresses_edit_aliases_dialog():
    dlg = EditAliasesDialog(
        name="Deepika Padukone",
        current_code="HN1",
        current_aliases=["dp", "deepika"],
    )
    dlg.aliases_edit.setText("dp, deepika, queen")
    dlg.code_edit.setText("HN1_NEW")

    data = dlg.get_data()
    assert data["code"] == "HN1_NEW"
    assert data["aliases"] == ["dp", "deepika", "queen"]


def test_manage_actresses_dialog_save_writes_database_only(sample_heroines, tmp_path, monkeypatch):
    """Accepting the dialog persists to SQLite; no JSON file is created anywhere."""
    from PySide6.QtWidgets import QMessageBox

    from database.actress_repo import ActressRepository
    from database.connection import AppDatabase
    from control_plane import build_control_plane_from_handles
    from data_directory import DataDirectory

    db = AppDatabase(str(tmp_path / "actresses.db"))
    try:
        repo = ActressRepository(db)
        plane = build_control_plane_from_handles(
            data_dir=DataDirectory(tmp_path / "data"),
            db=db,
            actress_repo=repo,
            actor="user",
        )
        dlg = ManageActressesDialog(sample_heroines, actress_repo=repo, plane=plane)

        # Modify data: add new entry
        dlg.heroine_data["New Actress"] = {"code": "HN99", "aliases": ["new"]}

        # Mock QMessageBox.question to simulate user clicking Yes
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)

        dlg.accept()

        # Verify the database was updated and no JSON file appeared
        row = repo.get_by_name("New Actress")
        assert row is not None
        assert row.code == "HN99"
        assert list(tmp_path.glob("*.json")) == []
    finally:
        db.close()


def test_manage_actresses_save_keeps_database_only_fields(tmp_path, monkeypatch):
    """Saving the manager edits the Codebook; it must not clear the database.

    The Codebook carries a subset of the columns (no biography, birthday,
    popularity, favourite flag, tags), so a replace-style sync would wipe
    everything the restored TMDB import filled in.
    """
    from PySide6.QtWidgets import QMessageBox

    from database.actress_repo import ActressModel, ActressRepository
    from database.connection import AppDatabase
    from control_plane import build_control_plane_from_handles
    from data_directory import DataDirectory

    db = AppDatabase(str(tmp_path / "actresses.db"))
    try:
        repo = ActressRepository(db)
        plane = build_control_plane_from_handles(
            data_dir=DataDirectory(tmp_path / "data"),
            db=db,
            actress_repo=repo,
            actor="user",
        )
        repo.upsert(
            ActressModel(
                canonical_name="Samantha Ruth Prabhu",
                code="HN19",
                tmdb_id=225312,
                aliases=["samantha"],
                biography="Bio text",
                birthday="1987-04-28",
                popularity=30.0,
                local_photo=str(tmp_path / "photo.jpg"),
                is_favorite=True,
                tags=["tollywood"],
            )
        )

        heroine_data = {"Samantha Ruth Prabhu": {"code": "HN19", "aliases": ["samantha"], "tmdb_id": 225312}}

        dlg = ManageActressesDialog(heroine_data, actress_repo=repo, plane=plane)
        # Mark the data dirty so accept() takes the save path.
        dlg.heroine_data["Samantha Ruth Prabhu"]["aliases"] = ["samantha", "srp"]
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)

        dlg.accept()

        row = repo.get_by_name("Samantha Ruth Prabhu")
        assert row.aliases == ["samantha", "srp"]  # the edit landed
        assert row.biography == "Bio text"  # the rest survived
        assert row.birthday == "1987-04-28"
        assert row.popularity == 30.0
        assert row.local_photo == str(tmp_path / "photo.jpg")
        assert row.is_favorite is True
        assert row.tags == ["tollywood"]
    finally:
        db.close()


def test_manage_actresses_save_preserves_remote_additions(sample_heroines, tmp_path, monkeypatch):
    """A remote codebook_add that landed after the dialog opened survives save.

    Scenario: dialog opens (open-time snapshot taken) -> another instance
    adds an actress to the repo -> the dialog has staged edits, so a refresh
    was refused -> on save the delete set must be computed against the
    snapshot, never the live repo, or the remote entry would be silently
    reverted.
    """
    from PySide6.QtWidgets import QMessageBox

    from database.actress_repo import ActressModel, ActressRepository
    from database.connection import AppDatabase
    from control_plane import build_control_plane_from_handles
    from data_directory import DataDirectory

    db = AppDatabase(str(tmp_path / "actresses.db"))
    try:
        repo = ActressRepository(db)
        plane = build_control_plane_from_handles(
            data_dir=DataDirectory(tmp_path / "data"),
            db=db,
            actress_repo=repo,
            actor="user",
        )
        dlg = ManageActressesDialog(sample_heroines, actress_repo=repo, plane=plane)

        # Remote addition AFTER the dialog snapshotted its working set.
        repo.upsert(ActressModel(canonical_name="Remote Actress", code="HN77", aliases=["remote"]))

        # Stage a local edit so accept() takes the save path.
        dlg.heroine_data["Alia Bhatt"]["aliases"] = ["alia", "ab", "ali"]
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)

        dlg.accept()

        # The local edit landed...
        assert repo.get_by_name("Alia Bhatt").aliases == ["alia", "ab", "ali"]
        # ...and the remote addition survived the save.
        remote = repo.get_by_name("Remote Actress")
        assert remote is not None
        assert remote.code == "HN77"
    finally:
        db.close()


def test_tmdb_enrichment_does_not_permanently_dirty_refresh(tmp_path):
    """Regression: TMDB enrichment syncs into ``_original_data`` too, so the
    dirty check in ``refresh_from_repo()`` is not permanently tripped.

    Before the fix, the enrichment ``_on_updated`` handler updated
    ``heroine_data`` only, injecting in-memory-only keys (``revision``,
    ``biography``, ...) — the dirty check then stayed True forever, so
    every remote codebook event only toasted "kept your edits" and dialog
    close nagged about phantom changes.
    """
    from database.actress_repo import ActressModel, ActressRepository
    from database.connection import AppDatabase
    from control_plane import build_control_plane_from_handles
    from data_directory import DataDirectory

    db = AppDatabase(str(tmp_path / "actresses.db"))
    try:
        repo = ActressRepository(db)
        plane = build_control_plane_from_handles(
            data_dir=DataDirectory(tmp_path / "data"),
            db=db,
            actress_repo=repo,
            actor="user",
        )
        repo.upsert(ActressModel(canonical_name="Samantha Ruth Prabhu", code="HN19", aliases=["samantha"]))
        dlg = ManageActressesDialog(repo.as_codebook_dict(), actress_repo=repo, plane=plane)

        # Simulate the enrichment signal path: the worker persists the
        # enriched model, then emits it; the handler mirrors it into the
        # in-memory working set.
        enriched = repo.get_by_name("Samantha Ruth Prabhu")
        enriched.biography = "Bio text"
        enriched.imdb_id = "nm0000001"
        enriched.birthday = "1987-04-28"
        enriched.place_of_birth = "Chennai"
        enriched.popularity = 30.0
        enriched.tmdb_id = 225312
        repo.upsert(enriched)
        dlg._apply_enrichment_update(repo.get_by_name("Samantha Ruth Prabhu"))

        # The drawer-facing data carries the enrichment...
        assert dlg.heroine_data["Samantha Ruth Prabhu"]["biography"] == "Bio text"
        # ...but the dirty check stays clean.
        assert dlg.heroine_data == dlg._original_data
        assert dlg.refresh_from_repo() is True

        # A subsequent remote codebook event refreshes the dialog (not a toast).
        remote = repo.get_by_name("Samantha Ruth Prabhu")
        remote.code = "TMDB999"
        repo.upsert(remote)
        assert dlg.refresh_from_repo() is True
        assert dlg.heroine_data["Samantha Ruth Prabhu"]["code"] == "TMDB999"
        assert dlg._original_data["Samantha Ruth Prabhu"]["code"] == "TMDB999"
    finally:
        db.close()


# ----------------------------------------------- Indian Preference Tests ---


def test_find_alias_expansions():
    library = {
        "Samantha Ruth Prabhu": {
            "code": "HN19",
            "aliases": ["samantha", "ruth", "srp"],
        },
        "Alia Bhatt": {
            "code": "HN2",
            "aliases": ["alia", "ab"],
        },
    }
    # Exact alias match
    assert tmdb.find_alias_expansions("samantha", library) == ["Samantha Ruth Prabhu"]
    assert tmdb.find_alias_expansions("SAMANTHA", library) == ["Samantha Ruth Prabhu"]
    assert tmdb.find_alias_expansions("srp", library) == ["Samantha Ruth Prabhu"]

    # First-name / canonical match
    assert tmdb.find_alias_expansions("alia", library) == ["Alia Bhatt"]
    assert tmdb.find_alias_expansions("Alia Bhatt", library) == ["Alia Bhatt"]

    # Non-match / short input
    assert tmdb.find_alias_expansions("xyz_nobody", library) == []
    assert tmdb.find_alias_expansions("a", library) == []
    assert tmdb.find_alias_expansions("", library) == []


def test_is_indian_person():
    # Detect by language in known_for
    telugu_person = {
        "name": "Samantha Ruth Prabhu",
        "known_for": [{"original_language": "te", "title": "Ye Maaya Chesave"}],
    }
    assert tmdb.is_indian_person(telugu_person)

    # Detect by country IN
    hindi_person = {
        "name": "Alia Bhatt",
        "known_for": [{"origin_country": ["IN"], "title": "Raazi"}],
    }
    assert tmdb.is_indian_person(hindi_person)

    # Detect by place of birth
    birth_person = {
        "name": "Deepika Padukone",
        "place_of_birth": "Copenhagen, Denmark; Mumbai, India",
    }
    assert tmdb.is_indian_person(birth_person)

    # Hollywood / non-Indian
    hollywood_person = {
        "name": "Samantha Sloyan",
        "place_of_birth": "Los Angeles, California, USA",
        "known_for": [{"original_language": "en", "origin_country": ["US"], "title": "Midnight Mass"}],
    }
    assert not tmdb.is_indian_person(hollywood_person)


def test_search_or_lookup_person_indian_preference(monkeypatch, tmp_path):
    library = {
        "Samantha Ruth Prabhu": {
            "code": "HN19",
            "aliases": ["samantha"],
        }
    }

    # Mock search_person to return Hollywood Samantha for query "samantha"
    # and Samantha Ruth Prabhu for query "Samantha Ruth Prabhu"
    # Mock the private search primitive; the single public seam is TmdbClient.
    def fake_search(query, token=None, page=1, proxy_url=None):
        if "ruth prabhu" in query.lower():
            return [
                {
                    "id": 225312,
                    "name": "Samantha Ruth Prabhu",
                    "gender": 1,
                    "popularity": 1.49,
                    "known_for": [{"original_language": "te", "title": "Ye Maaya Chesave"}],
                }
            ]
        elif query.lower() == "samantha":
            return [
                {
                    "id": 111111,
                    "name": "Samantha Sloyan",
                    "gender": 1,
                    "popularity": 8.5,
                    "known_for": [{"original_language": "en", "title": "Midnight Mass"}],
                }
            ]
        return []

    monkeypatch.setattr(tmdb, "_search_person", fake_search)
    monkeypatch.setattr(tmdb, "_get_token", lambda: "fake_token")

    client = tmdb.TmdbClient(
        db_path=str(tmp_path / "indian_pref.db"),
        settings_path=str(tmp_path / "settings.json"),
    )

    # With Indian preference: Samantha Ruth Prabhu should be boosted to #1 despite lower popularity
    results = client.search_or_lookup(
        "samantha",
        indian_preference=True,
        existing_heroines=library,
    )
    assert len(results) == 2
    assert results[0]["name"] == "Samantha Ruth Prabhu"
    assert results[0]["is_indian"] is True
    assert results[1]["name"] == "Samantha Sloyan"
    assert results[1]["is_indian"] is False

    # Without Indian preference: only query "samantha" runs, Hollywood Samantha is returned
    results_no_pref = client.search_or_lookup(
        "samantha",
        indian_preference=False,
        existing_heroines=library,
    )
    assert len(results_no_pref) == 1
    assert results_no_pref[0]["name"] == "Samantha Sloyan"
    client.close()


def test_actress_card_indian_badge():
    from PySide6.QtWidgets import QLabel

    data_indian = {
        "name": "Samantha Ruth Prabhu",
        "tmdb_id": 225312,
        "is_indian": True,
    }
    card = TmdbActressCard(data_indian)
    badges = [lbl.text() for lbl in card.findChildren(QLabel)]
    assert any("Indian Cinema" in b for b in badges)

    data_global = {
        "name": "Margot Robbie",
        "tmdb_id": 234352,
        "is_indian": False,
    }
    card_global = TmdbActressCard(data_global)
    badges_global = [lbl.text() for lbl in card_global.findChildren(QLabel)]
    assert not any("Indian Cinema" in b for b in badges_global)


def test_import_dialog_indian_preference_toggle(sample_heroines):
    dlg = TmdbImportDialog(existing_heroines=sample_heroines)
    assert hasattr(dlg, "indian_preference_check")
    assert dlg.indian_preference_check.isChecked()


def test_design_system_icon_registry():
    from design_system.icons import get_icon

    for name in ["sparkles", "plus", "pencil", "trash", "copy", "folder", "check", "search", "film", "play", "link"]:
        icon = get_icon(name)
        assert not icon.isNull()

    # Test color tint override
    white_icon = get_icon("sparkles", color_override="#ffffff")
    assert not white_icon.isNull()


def test_actress_manager_dynamic_button_states_and_icons(sample_heroines, dialog_plane):
    dlg = ManageActressesDialog(heroine_data=sample_heroines, plane=dialog_plane)

    # Initial state: no selection -> Edit and Delete must be disabled
    assert not dlg.edit_btn.isEnabled()
    assert not dlg.delete_btn.isEnabled()
    assert "actresses" in dlg.count_badge.text()

    # Emojis removed from button texts
    import re

    emoji_pattern = re.compile(r'[\U00010000-\U0010ffff]|[\u2600-\u27bf]|[\u2300-\u23ff]')
    for btn in [dlg.add_tmdb_btn, dlg.add_manual_btn, dlg.edit_btn, dlg.delete_btn, dlg.save_btn]:
        assert not emoji_pattern.search(btn.text()), f"Emoji found in {btn.text()}"

    # Buttons have QIcon icons set
    assert not dlg.add_tmdb_btn.icon().isNull()
    assert not dlg.add_manual_btn.icon().isNull()
    assert not dlg.edit_btn.icon().isNull()
    assert not dlg.delete_btn.icon().isNull()
    assert not dlg.save_btn.icon().isNull()

    # Select 1 row: Edit and Delete enabled
    dlg.table.selectRow(0)
    assert dlg.edit_btn.isEnabled()
    assert dlg.delete_btn.isEnabled()
    assert "1 of" in dlg.count_badge.text()

    # Select multiple rows: Edit disabled, Delete enabled
    dlg.table.selectAll()
    assert not dlg.edit_btn.isEnabled()
    assert dlg.delete_btn.isEnabled()
    assert "3 of 3 selected" in dlg.count_badge.text()

    # Clear selection: Edit and Delete disabled
    dlg.table.clearSelection()
    assert not dlg.edit_btn.isEnabled()
    assert not dlg.delete_btn.isEnabled()

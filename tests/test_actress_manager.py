"""Unit tests for redesigned actress management and TMDB import dialogs."""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication

# Ensure QApplication exists for GUI widgets
app = QApplication.instance() or QApplication([])

from tmdb_import_dialog import TmdbImportDialog, TmdbActressCard
from actress_manager_dialog import (
    ManageActressesDialog,
    ManualAddActressDialog,
    EditAliasesDialog,
    _create_avatar_icon,
    _load_portrait_icon,
)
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


# ------------------------------------------------ ManageActressesDialog Tests ---

def test_manage_actresses_dialog_populate_and_filter(sample_heroines, tmp_path):
    target_json = str(tmp_path / "heroines.json")
    with open(target_json, "w") as f:
        json.dump(sample_heroines, f)

    dlg = ManageActressesDialog(sample_heroines, filename=target_json)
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


def test_manage_actresses_dialog_next_code(sample_heroines, tmp_path):
    target_json = str(tmp_path / "heroines.json")
    dlg = ManageActressesDialog(sample_heroines, filename=target_json)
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


def test_manage_actresses_dialog_atomic_save(sample_heroines, tmp_path, monkeypatch):
    target_json = str(tmp_path / "heroines.json")
    with open(target_json, "w") as f:
        json.dump(sample_heroines, f)

    dlg = ManageActressesDialog(sample_heroines, filename=target_json)

    # Modify data: add new entry
    dlg.heroine_data["New Actress"] = {"code": "HN99", "aliases": ["new"]}

    # Mock QMessageBox.question to simulate user clicking Yes
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)

    dlg.accept()

    # Verify file on disk was atomically updated
    with open(target_json, "r", encoding="utf-8") as f:
        saved = json.load(f)
    assert "New Actress" in saved
    assert saved["New Actress"]["code"] == "HN99"

"""Phase 1b (unified-plane design): Actress Manager dialog save via plane ops.

The dialog's staged save must survive the move from repository writes to
``op_codebook_add``/``op_codebook_edit``/``op_codebook_delete`` with the
recorded Q2 merge rules: snapshot-judged deletes, field-scoped updates
against the snapshot, remote-untouched fields preserved, contested fields
kept at the dialog's value, and failed saves staying open instead of
silently dropping.
"""

import os
import sys

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import build_control_plane, op_codebook_lookup
from database.actress_repo import ActressModel
from ui.dialogs.actress_manager_dialog import ManageActressesDialog


@pytest.fixture
def plane(tmp_path):
    p = build_control_plane(data_dir=str(tmp_path / "data"))
    p.actress_repo.upsert(
        ActressModel(
            canonical_name="Asha",
            code="HN1",
            aliases=["asha"],
            biography="Bio kept",
            tags=["old"],
        )
    )
    p.actress_repo.upsert(
        ActressModel(canonical_name="Bela", code="HN2", aliases=["bela"], tmdb_id=222, profile_path="/b.jpg")
    )
    p.actress_repo.upsert(ActressModel(canonical_name="Cara", code="HN3", aliases=["cara"]))
    yield p
    p.db.close()


def _dialog(plane, monkeypatch):
    heroine_data = plane.actress_repo.as_codebook_dict()
    dlg = ManageActressesDialog(heroine_data, actress_repo=plane.actress_repo, plane=plane)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    return dlg


def test_plane_save_add_update_delete(plane, monkeypatch):
    dlg = _dialog(plane, monkeypatch)
    dlg.heroine_data["Asha"]["aliases"] = ["asha", "ash"]
    dlg.heroine_data["Bela"]["is_favorite"] = True
    dlg.heroine_data["New"] = {"code": "HN99", "aliases": ["n"], "tags": ["fresh"], "is_favorite": True}
    del dlg.heroine_data["Cara"]
    dlg.accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    asha = plane.actress_repo.get_by_name("Asha")
    assert asha.aliases == ["asha", "ash"]
    assert asha.biography == "Bio kept"  # dialog never carries it: untouched
    assert asha.tags == ["old"]
    assert plane.actress_repo.get_by_name("Bela").is_favorite is True
    new = plane.actress_repo.get_by_name("New")
    assert new is not None and new.tags == ["fresh"] and new.is_favorite is True
    assert plane.actress_repo.get_by_name("Cara") is None
    ops = {e.operation for e in plane.history_repo.list_data_edits()}
    assert "codebook.edit" in ops and "codebook.delete" in ops


def test_plane_save_preserves_remote_additions(plane, monkeypatch):
    dlg = _dialog(plane, monkeypatch)
    plane.actress_repo.upsert(ActressModel(canonical_name="Remote", code="HN77", aliases=["remote"]))
    dlg.heroine_data["Asha"]["aliases"] = ["asha", "ab", "ali"]
    dlg.accept()

    assert plane.actress_repo.get_by_name("Asha").aliases == ["asha", "ab", "ali"]
    remote = plane.actress_repo.get_by_name("Remote")
    assert remote is not None and remote.code == "HN77"


def test_plane_save_merge_rules(plane, monkeypatch):
    dlg = _dialog(plane, monkeypatch)
    # Remote edits Asha's code (untouched by the dialog) and Bela's aliases
    # (contested: the dialog edits them too).
    asha = plane.actress_repo.get_by_name("Asha")
    asha.code = "HN9"
    plane.actress_repo.upsert(asha)
    bela = plane.actress_repo.get_by_name("Bela")
    bela.aliases = ["remote"]
    plane.actress_repo.upsert(bela)
    dlg.heroine_data["Bela"]["aliases"] = ["dialog"]
    dlg.heroine_data["Asha"]["tags"] = ["dialog-tag"]
    dlg.accept()

    asha_after = plane.actress_repo.get_by_name("Asha")
    assert asha_after.code == "HN9"  # remote untouched-field edit survives
    assert asha_after.tags == ["dialog-tag"]  # dialog's own field landed
    assert plane.actress_repo.get_by_name("Bela").aliases == ["dialog"]  # contested: dialog wins


def test_plane_save_failed_entry_stays_open(plane, monkeypatch):
    dlg = _dialog(plane, monkeypatch)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    dlg.heroine_data["Asha"]["code"] = "BAD!"
    dlg.accept()

    assert warnings, "a failed save must surface, not silently drop"
    assert dlg.result() != QDialog.DialogCode.Accepted
    assert plane.actress_repo.get_by_name("Asha").code == "HN1"


def test_plane_save_delete_of_remotely_deleted_is_tolerated(plane, monkeypatch):
    dlg = _dialog(plane, monkeypatch)
    plane.actress_repo.delete("Cara")
    del dlg.heroine_data["Cara"]
    dlg.accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    assert plane.actress_repo.get_by_name("Cara") is None


def test_plane_save_readds_entry_deleted_remotely(plane, monkeypatch):
    dlg = _dialog(plane, monkeypatch)
    plane.actress_repo.delete("Asha")
    dlg.heroine_data["Asha"]["aliases"] = ["asha", "readded"]
    dlg.accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    row = plane.actress_repo.get_by_name("Asha")
    assert row is not None and row.aliases == ["asha", "readded"] and row.code == "HN1"
    assert op_codebook_lookup(plane, "Asha")["entries"]

"""Phase 1b (unified-plane design): codebook plane extensions + delete op.

Direct picks and the Actress Manager dialog carry fields the original
``codebook.edit`` could not write (tmdb_id, profile_path, tags, is_favorite)
and a delete the plane structurally refused. These tests pin the extended
checked path: field-scoped writes via ``update_checked``, undo of the new
fields, and delete with snapshot undo — before any GUI surface routes
through them.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import (
    AlreadyUndoneError,
    ControlPlaneError,
    NotFoundError,
    build_control_plane,
    op_codebook_add,
    op_codebook_delete,
    op_codebook_edit,
    op_codebook_lookup,
    op_undo_data_edit,
)
from database.actress_repo import ActressModel


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    plane = build_control_plane(data_dir=str(data))
    yield plane
    plane.db.close()


def _add(cp, name="Asha", code="HN1", **kw):
    return op_codebook_add(cp, name=name, code=code, confirmed=True, **kw)["added"]


def _lookup(cp, name):
    entries = op_codebook_lookup(cp, name)["entries"]
    assert len(entries) == 1, entries
    return entries[0]


def test_codebook_add_carries_profile_path(cp):
    added = _add(cp, profile_path="/t/p.jpg")
    assert added["profile_path"] == "/t/p.jpg"
    assert _lookup(cp, "Asha")["profile_path"] == "/t/p.jpg"


def test_codebook_edit_new_fields_preserves_uncarried_fields(cp):
    # Biography is outside the checked path; a field-scoped edit must not touch it.
    cp.actress_repo.upsert(ActressModel(canonical_name="Asha", code="HN1", biography="Bio kept", tags=["old"]))
    entry = _lookup(cp, "Asha")
    result = op_codebook_edit(
        cp,
        entry_id=entry["id"],
        expected_revision=entry["revision"],
        fields={"tmdb_id": 123, "profile_path": "/t/p.jpg", "tags": ["new"], "is_favorite": True},
        confirmed=True,
    )
    edited = result["edited"]
    assert edited["tmdb_id"] == 123
    assert edited["profile_path"] == "/t/p.jpg"
    assert edited["tags"] == ["new"]
    assert edited["is_favorite"] is True
    assert edited["biography"] == "Bio kept"
    assert result["changed"] == ["is_favorite", "profile_path", "tags", "tmdb_id"]


def test_codebook_edit_tmdb_clash_refused(cp):
    _add(cp, name="Asha", code="HN1", tmdb_id=111)
    other = _add(cp, name="Bela", code="HN2", tmdb_id=222)
    with pytest.raises(ControlPlaneError, match="already belongs"):
        op_codebook_edit(
            cp,
            entry_id=other["id"],
            expected_revision=other["revision"],
            fields={"tmdb_id": 111},
            confirmed=True,
        )


def test_codebook_edit_still_refuses_uneditable_columns(cp):
    entry = _add(cp)
    # biography is editable now (bulk enrichment routes through the plane);
    # imdb_id is a real column the op still refuses.
    with pytest.raises(ControlPlaneError, match="unknown field"):
        op_codebook_edit(
            cp,
            entry_id=entry["id"],
            expected_revision=entry["revision"],
            fields={"imdb_id": 123},
            confirmed=True,
        )


def test_codebook_edit_new_fields_undo_restores(cp):
    entry = _add(cp)
    result = op_codebook_edit(
        cp,
        entry_id=entry["id"],
        expected_revision=entry["revision"],
        fields={"tags": ["a"], "is_favorite": True},
        confirmed=True,
    )
    op_undo_data_edit(cp, result["data_edit_id"], confirmed=True)
    restored = _lookup(cp, "Asha")
    assert restored["tags"] == []
    assert restored["is_favorite"] is False


def test_codebook_delete_requires_confirm_and_resolves_by_name(cp):
    entry = _add(cp)
    with pytest.raises(ControlPlaneError):
        op_codebook_delete(cp, entry_id=entry["id"], confirmed=False)
    with pytest.raises(NotFoundError):
        op_codebook_delete(cp, name="Nobody", confirmed=True)
    deleted = op_codebook_delete(cp, name="Asha", confirmed=True)
    assert deleted["entry_id"] == entry["id"]
    assert op_codebook_lookup(cp, "Asha")["entries"] == []


def test_codebook_delete_undo_restores_under_new_id(cp):
    entry = _add(cp, tmdb_id=123)
    deleted = op_codebook_delete(cp, entry_id=entry["id"], confirmed=True)
    undone = op_undo_data_edit(cp, deleted["data_edit_id"], confirmed=True)
    assert undone["operation"] == "codebook.delete"
    assert undone["restored_entry_id"] != entry["id"]
    restored = _lookup(cp, "Asha")
    assert restored["code"] == "HN1"
    assert restored["tmdb_id"] == 123
    with pytest.raises(AlreadyUndoneError):
        op_undo_data_edit(cp, deleted["data_edit_id"], confirmed=True)


def test_codebook_delete_undo_refused_when_identity_occupied(cp):
    entry = _add(cp, tmdb_id=123)
    deleted = op_codebook_delete(cp, entry_id=entry["id"], confirmed=True)
    _add(cp, name="Asha", code="HN9", tmdb_id=999)
    with pytest.raises(ControlPlaneError, match="already exists"):
        op_undo_data_edit(cp, deleted["data_edit_id"], confirmed=True)


# --- GUI pick path (Phase 1b item 3) ---------------------------------------


def test_repick_of_unchanged_entry_writes_nothing(tmp_path):
    """A re-pick carrying nothing new must not bump the revision or log."""
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    try:
        person = {"name": "New Actress", "tmdb_id": 12345, "profile_path": "/p.jpg"}
        window._on_person_chosen(person)
        first = window.actress_repo.get_by_name("New Actress")
        assert first is not None
        activity_before = window.activity_repo.latest_id()
        window._on_person_chosen(person)
        second = window.actress_repo.get_by_name("New Actress")
        assert second.revision == first.revision
        assert window.activity_repo.latest_id() == activity_before
    finally:
        window.close()

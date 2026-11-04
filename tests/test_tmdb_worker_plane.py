"""tests/test_tmdb_worker_plane.py — bulk TMDB enrichment writes through the plane.

The worker used to mutate models and call ``actress_repo.upsert`` directly,
bypassing the plane's confirm/read-only gates and emitting no data-edit or
activity rows. These tests prove the routed path: every field enrichment
writes today still lands, with the same merge semantics, plus the plane's
rows — for both the injected-plane path and the no-plane fallback.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from control_plane import build_control_plane_from_handles, op_undo_data_edit
from database.actress_repo import ActressModel, ActressRepository
from database.connection import AppDatabase
from ui.tmdb_worker import TmdbEnrichmentWorker

FULL_REC = {
    "biography": "British-Indian actress.",
    "birthday": "1993-03-15",
    "place_of_birth": "London, UK",
    "popularity": 75.0,
    "profile_path": "/alia.jpg",
    "local_photo": "tmdb_photos/tmdb_1108120.jpg",
    "known_for": "Acting",
}


class MockTmdbClient:
    """Mock client returning a fixed record for one TMDB id."""

    def __init__(self, rec=None):
        self.rec = FULL_REC if rec is None else rec

    def enrich_person(self, tmdb_id, known_for=None, local_photo=None, force_refresh=False):
        if tmdb_id == 1108120:
            return dict(self.rec)
        return None


@pytest.fixture
def repo(tmp_path):
    db = AppDatabase(str(tmp_path / "test_enrich.db"))
    repo = ActressRepository(db)
    yield repo
    db.close()


def _seed(repo, **kwargs):
    values = {"canonical_name": "Alia Bhatt", "code": "HN2", "tmdb_id": 1108120}
    values.update(kwargs)
    return repo.upsert(ActressModel(**values))


def _run_worker(repo, client, **kwargs):
    worker = TmdbEnrichmentWorker(actress_repo=repo, tmdb_client=client, **kwargs)
    updated = []
    finished = []
    worker.actress_updated.connect(lambda m: updated.append(m))
    worker.finished_summary.connect(lambda s, e: finished.append((s, e)))
    worker.run()
    return worker, updated, finished


def _data_edits(repo, entry_id):
    row = repo.db.fetchone(
        "SELECT id, operation, target, forward_json, inverse_json FROM data_edit_history"
        " WHERE target = ? ORDER BY id DESC LIMIT 1",
        (f"codebook:{entry_id}",),
    )
    return row


def _activity_count(repo):
    row = repo.db.fetchone("SELECT COUNT(*) FROM activity_events WHERE operation = 'codebook.edit'")
    return row[0]


def test_fallback_plane_writes_all_fields_and_rows(repo):
    entry = _seed(repo)
    _, updated, finished = _run_worker(repo, MockTmdbClient())

    assert finished == [(1, 0)]
    assert len(updated) == 1
    assert updated[0].biography == FULL_REC["biography"]
    assert updated[0].revision == 2

    after = repo.get_by_id(entry.id)
    for field, value in FULL_REC.items():
        assert getattr(after, field) == value

    edit = _data_edits(repo, entry.id)
    assert edit is not None
    assert edit["operation"] == "codebook.edit"
    assert json.loads(edit["forward_json"])["fields"] == FULL_REC
    assert _activity_count(repo) == 1


def test_explicit_plane_writes_and_undo_restores(repo, tmp_path):
    plane = build_control_plane_from_handles(
        data_dir=tmp_path, db=repo.db, actress_repo=repo, tmdb_client=None, actor="user"
    )
    entry = _seed(repo, biography="Old bio", birthday="1990-01-01", popularity=10.0)
    _, _, finished = _run_worker(repo, MockTmdbClient(), plane=plane)

    assert finished == [(1, 0)]
    after = repo.get_by_id(entry.id)
    assert after.biography == FULL_REC["biography"]
    assert after.birthday == FULL_REC["birthday"]

    edit = _data_edits(repo, entry.id)
    op_undo_data_edit(plane, edit["id"], confirmed=True)

    restored = repo.get_by_id(entry.id)
    assert restored.biography == "Old bio"
    assert restored.birthday == "1990-01-01"
    assert restored.popularity == 10.0


def test_read_only_plane_refuses(repo, tmp_path):
    plane = build_control_plane_from_handles(
        data_dir=tmp_path, db=repo.db, actress_repo=repo, tmdb_client=None, actor="user", read_only=True
    )
    entry = _seed(repo)
    _, _, finished = _run_worker(repo, MockTmdbClient(), plane=plane)

    assert finished == [(0, 1)]
    assert repo.get_by_id(entry.id).biography is None
    assert _data_edits(repo, entry.id) is None


def test_partial_rec_preserves_other_fields(repo):
    entry = _seed(repo, birthday="1990-01-01", popularity=10.0)
    _, _, finished = _run_worker(repo, MockTmdbClient(rec={"biography": "New bio"}))

    assert finished == [(1, 0)]
    after = repo.get_by_id(entry.id)
    assert after.biography == "New bio"
    assert after.birthday == "1990-01-01"
    assert after.popularity == 10.0

    edit = _data_edits(repo, entry.id)
    assert json.loads(edit["forward_json"])["fields"] == {"biography": "New bio"}


def test_no_usable_fields_counts_success_without_bump(repo):
    entry = _seed(repo)
    _, _, finished = _run_worker(repo, MockTmdbClient(rec={"tmdb_id": 1108120, "name": "Alia Bhatt"}))

    assert finished == [(1, 0)]
    assert repo.get_by_id(entry.id).revision == 1
    assert _data_edits(repo, entry.id) is None


def test_only_missing_skips_fully_enriched(repo):
    _seed(repo, biography="Bio", local_photo="tmdb_photos/x.jpg", birthday="1993-03-15")
    _, _, finished = _run_worker(repo, MockTmdbClient())

    assert finished == [(0, 0)]


def test_entry_without_tmdb_id_skipped(repo):
    _seed(repo, canonical_name="Manual Star", code="HN99", tmdb_id=None)
    _, _, finished = _run_worker(repo, MockTmdbClient())

    assert finished == [(0, 0)]

"""Tests for database.seed — the curated actress fixture replacing heroine_codes.json."""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database.actress_repo import ActressModel, ActressRepository
from database.connection import AppDatabase
from database.seed import SEED_ACTRESSES, SEED_ENTRY_COUNT, ensure_seed_actresses


@pytest.fixture
def temp_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = AppDatabase(os.path.join(tmpdir, "test.db"))
        yield db
        db.close()


def test_seed_inserts_all_entries_into_an_empty_database(temp_db):
    inserted = ensure_seed_actresses(temp_db)
    assert inserted == SEED_ENTRY_COUNT == 113
    assert len(SEED_ACTRESSES) == 113
    assert ActressRepository(temp_db).count() == 113


def test_seed_content_spot_checks(temp_db):
    ensure_seed_actresses(temp_db)
    repo = ActressRepository(temp_db)

    aditi = repo.find_by_name("Aditi Rao Hydari")
    assert aditi is not None
    assert aditi.code == "TMDB88797"
    assert aditi.tmdb_id == 88797
    assert aditi.aliases == ["aditi", "rao", "hydari", "arh"]
    assert aditi.profile_path == "/iVbsdPXzs4CjlG98qIxG2lsQl31.jpg"
    assert aditi.known_for == "Rockstar, The Girl on the Train, Wazir"

    # Entries without TMDB data keep their legacy codes and empty aliases.
    gayatri = repo.find_by_name("Gayatri Rao")
    assert gayatri is not None
    assert gayatri.tmdb_id is None
    assert gayatri.profile_path is None


def test_seed_is_idempotent(temp_db):
    assert ensure_seed_actresses(temp_db) == 113
    assert ensure_seed_actresses(temp_db) == 0
    assert ActressRepository(temp_db).count() == 113


def test_seed_never_touches_a_populated_database(temp_db):
    repo = ActressRepository(temp_db)
    repo.upsert(ActressModel(canonical_name="Only One", code="HN1"))
    assert ensure_seed_actresses(temp_db) == 0
    assert repo.count() == 1
    assert repo.find_by_name("Only One") is not None
    assert repo.find_by_name("Aditi Rao Hydari") is None


def test_seed_projection_matches_the_curated_content(temp_db):
    """The DB->dict projection of a seeded DB carries every entry faithfully."""
    ensure_seed_actresses(temp_db)
    projected = ActressRepository(temp_db).as_codebook_dict()
    assert len(projected) == 113
    assert projected["Aditi Rao Hydari"]["code"] == "TMDB88797"
    assert set(projected["Aishwarya Rajesh"]["aliases"]) == {"aishwarya", "rajesh", "ar"}
    # No phantom entries, no missing entries.
    assert {e["canonical_name"] for e in SEED_ACTRESSES} == set(projected)

"""tests/test_database.py — Unit and integration tests for SQLite persistence and Repository layer."""

import json
import os
import sqlite3
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database.connection import AppDatabase
from database.actress_repo import ActressModel, ActressRepository
from database.history_repo import HistoryRepository, RenameBatchModel, RenameItemModel
from database.migration import LegacyDataMigrator


@pytest.fixture
def temp_db():
    """Provides a fresh isolated database in a temporary directory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        db = AppDatabase(db_path)
        yield db
        db.close()


def test_database_initialization_and_pragmas(temp_db):
    """Test that database initializes with migrations, WAL mode, and foreign keys."""
    # Check tables
    tables = [r[0] for r in temp_db.fetchall("SELECT name FROM sqlite_master WHERE type='table'")]
    assert "schema_migrations" in tables
    assert "actresses" in tables
    assert "rename_batches" in tables
    assert "rename_items" in tables
    assert "clip_records" in tables

    # Check foreign keys pragma
    fk_row = temp_db.fetchone("PRAGMA foreign_keys")
    assert fk_row[0] == 1

    # Check journal mode (in memory or temp dir it could be wal or memory)
    jm_row = temp_db.fetchone("PRAGMA journal_mode")
    assert jm_row[0].lower() in ["wal", "memory"]

    # Check migration ledger
    mig_rows = temp_db.fetchall("SELECT version, name FROM schema_migrations ORDER BY version")
    assert [row["version"] for row in mig_rows] == [1, 2]
    assert mig_rows[0]["name"] == "initial_schema"
    assert mig_rows[1]["name"] == "clip_records"


def test_database_transaction_rollback(temp_db):
    """Test that transactions roll back changes if an exception occurs."""
    repo = ActressRepository(temp_db)
    repo.upsert(ActressModel(canonical_name="Keerthy Suresh", code="HN37"))

    assert repo.count() == 1

    # Attempt a failed transaction
    with pytest.raises(ValueError):
        with temp_db.transaction() as conn:
            conn.execute(
                "INSERT INTO actresses (canonical_name, code, created_at, updated_at) VALUES ('Fail Actress', 'HN99', '2026-01-01', '2026-01-01')"
            )
            raise ValueError("Forced error to test rollback")

    # Verify second actress was NOT inserted
    assert repo.count() == 1
    assert repo.find_by_name("Fail Actress") is None


def test_actress_repository_crud_and_aliases(temp_db):
    """Test actress repository insertion, retrieval, alias matching, and deletion."""
    repo = ActressRepository(temp_db)

    # 1. Insert actress
    model = ActressModel(
        canonical_name="Pooja Hegde",
        code="HN26",
        tmdb_id=12345,
        aliases=["pooja", "hegde", "ph"],
        known_for="Beast, Ala Vaikunthapurramuloo",
        is_favorite=True,
        tags=["action", "comedy"],
    )
    saved = repo.upsert(model)
    assert saved.id is not None
    assert repo.count() == 1

    # 2. Get by ID & TMDB ID
    by_id = repo.get_by_id(saved.id)
    assert by_id is not None
    assert by_id.canonical_name == "Pooja Hegde"
    assert by_id.is_favorite is True
    assert "pooja" in by_id.aliases

    by_tmdb = repo.get_by_tmdb_id(12345)
    assert by_tmdb is not None
    assert by_tmdb.id == saved.id

    # 3. Find by exact name & alias (case-insensitive)
    assert repo.find_by_name("Pooja Hegde") is not None
    assert repo.find_by_name("pooja hegde") is not None
    assert repo.find_by_name("ph") is not None
    assert repo.find_by_name("HEGDE") is not None
    assert repo.find_by_name("NonExistent") is None

    # 4. Prefix search
    repo.upsert(ActressModel(canonical_name="Priyanka Chopra", code="HN20"))
    repo.upsert(ActressModel(canonical_name="Deepika Padukone", code="HN10"))

    results = repo.search_prefix("p")
    # Pooja Hegde (favorite) should come first, then Priyanka Chopra
    names = [a.canonical_name for a in results]
    assert "Pooja Hegde" in names
    assert "Priyanka Chopra" in names
    assert "Deepika Padukone" not in names

    # 5. Toggle favorite
    new_fav = repo.toggle_favorite(saved.id)
    assert new_fav is False
    assert repo.get_by_id(saved.id).is_favorite is False

    # 6. Legacy codebook adapter
    codebook = repo.as_codebook_dict()
    assert "Pooja Hegde" in codebook
    assert codebook["Pooja Hegde"]["code"] == "HN26"
    assert "pooja" in codebook["Pooja Hegde"]["aliases"]

    # 7. Delete
    assert repo.delete(saved.id) is True
    assert repo.count() == 2
    assert repo.find_by_name("Pooja Hegde") is None


def test_apply_codebook_entry_keeps_database_only_fields(temp_db):
    """A Codebook entry carries a subset; applying it must not clear the rest."""
    repo = ActressRepository(temp_db)
    repo.upsert(
        ActressModel(
            canonical_name="Samantha Ruth Prabhu",
            code="HN19",
            tmdb_id=225312,
            aliases=["samantha", "srp"],
            known_for="Theri, Mersal",
            biography="A biography from TMDB.",
            birthday="1987-04-28",
            place_of_birth="Chennai, India",
            popularity=42.5,
            local_photo=r"C:\photos\tmdb_225312.jpg",
            is_favorite=True,
            tags=["tollywood"],
        )
    )

    repo.apply_codebook_entry(
        "Samantha Ruth Prabhu",
        {"code": "TMDB225312", "aliases": ["samantha"], "tmdb_id": 225312, "profile_path": "/x.jpg"},
    )

    row = repo.find_by_name("Samantha Ruth Prabhu")
    assert row.code == "TMDB225312"
    assert row.profile_path == "/x.jpg"
    assert row.aliases == ["samantha"]
    # Everything the entry did not mention stays as it was.
    assert row.biography == "A biography from TMDB."
    assert row.birthday == "1987-04-28"
    assert row.place_of_birth == "Chennai, India"
    assert row.popularity == 42.5
    assert row.local_photo == r"C:\photos\tmdb_225312.jpg"
    assert row.is_favorite is True
    assert row.tags == ["tollywood"]


def test_apply_codebook_entry_resolves_aliases_and_tmdb_ids(temp_db):
    """Applying an entry under another spelling must not duplicate the person."""
    repo = ActressRepository(temp_db)
    repo.upsert(ActressModel(canonical_name="Tripti Dimri", code="HN16", tmdb_id=2100209, aliases=["td"]))

    merged = repo.apply_codebook_entry(
        "Triptii Dimri",
        {"code": "TMDB2100209", "tmdb_id": 2100209, "aliases": ["td", "Triptii Dimri"]},
    )

    assert merged.canonical_name == "Tripti Dimri"
    assert repo.count() == 1
    assert "Triptii Dimri" in merged.aliases
    assert merged.code == "TMDB2100209"

    # When a name matches one row but the TMDB id matches another, the
    # TMDB-linked row wins (one person, one row, one TMDB id).
    repo.upsert(ActressModel(canonical_name="Stray Entry", code="HN98", aliases=["famous alias"]))
    repo.upsert(ActressModel(canonical_name="Real Person", code="TMDB999", tmdb_id=999))

    landed = repo.apply_codebook_entry(
        "Famous Alias", {"code": "TMDB999", "tmdb_id": 999, "profile_path": "/p.jpg"}
    )

    assert landed.canonical_name == "Real Person"
    assert landed.profile_path == "/p.jpg"
    assert repo.find_by_name("Stray Entry").tmdb_id is None


def test_history_repository_operations(temp_db):
    """Test batch recording, item linking, retrieval, and undo marking."""
    repo = HistoryRepository(temp_db)

    items = [
        RenameItemModel(src_path="C:\\vid\\clip1.mkv", dst_path="C:\\vid\\movie.2025.HN1.clip1.mkv", status="success"),
        RenameItemModel(src_path="C:\\vid\\clip2.mkv", dst_path="C:\\vid\\movie.2025.HN2.clip2.mkv", status="success"),
    ]
    batch = RenameBatchModel(
        timestamp="2026-10-15T10:00:00",
        total_files=2,
        strategy_used="ask",
        items=items,
    )

    saved_batch = repo.record_batch(batch)
    assert saved_batch.id is not None
    assert repo.count() == 1

    fetched = repo.get_batch(saved_batch.id)
    assert fetched is not None
    assert fetched.total_files == 2
    assert len(fetched.items) == 2
    assert fetched.items[0].src_path == "C:\\vid\\clip1.mkv"
    assert fetched.is_undone is False

    # Check legacy history representation
    legacy = repo.as_legacy_history()
    assert len(legacy) == 1
    assert legacy[0]["timestamp"] == "2026-10-15T10:00:00"
    assert len(legacy[0]["renames"]) == 2
    assert legacy[0]["renames"][0]["src"] == "C:\\vid\\clip1.mkv"

    # Mark undone
    assert repo.mark_undone(saved_batch.id) is True
    undone_batch = repo.get_batch(saved_batch.id)
    assert undone_batch.is_undone is True
    assert undone_batch.undone_at is not None

    # Delete batch
    assert repo.delete_batch(saved_batch.id) is True
    assert repo.count() == 0


def test_history_undo_batch_file_rollback(temp_db):
    """Test that undo_batch safely reverts files and NFO files on disk."""
    with tempfile.TemporaryDirectory() as tmpdir:
        src_file = os.path.join(tmpdir, "orig.mkv")
        dst_file = os.path.join(tmpdir, "renamed.mkv")
        dst_nfo = os.path.join(tmpdir, "renamed.nfo")
        src_nfo = os.path.join(tmpdir, "orig.nfo")

        # Simulate renamed state (dst exists, src does not)
        with open(dst_file, "w") as f:
            f.write("video content")
        with open(dst_nfo, "w") as f:
            f.write("nfo content")

        repo = HistoryRepository(temp_db)
        batch = RenameBatchModel(
            timestamp="2026-10-15T12:00:00",
            total_files=1,
            items=[RenameItemModel(src_path=src_file, dst_path=dst_file, status="success", nfo_path=dst_nfo)],
        )
        saved = repo.record_batch(batch)

        success_count, issues = repo.undo_batch(saved.id)
        assert success_count == 1
        assert len(issues) == 0

        # Verify files were moved back
        assert os.path.exists(src_file)
        assert not os.path.exists(dst_file)
        assert os.path.exists(src_nfo)
        assert not os.path.exists(dst_nfo)

        # Batch should now be marked undone
        assert repo.get_batch(saved.id).is_undone is True


def test_legacy_data_migrator_with_mock_files(temp_db):
    """Test importing legacy heroine_codes.json and rename_history.json into AppDatabase."""
    with tempfile.TemporaryDirectory() as tmpdir:
        heroine_path = os.path.join(tmpdir, "heroine_codes.json")
        history_path = os.path.join(tmpdir, "rename_history.json")
        tmdb_path = os.path.join(tmpdir, "tmdb_cache.db")

        # 1. Create mock heroine_codes.json
        heroine_data = {
            "Rashmika Mandanna": {
                "code": "HN10",
                "aliases": ["rashmika", "mandanna"],
                "tmdb_id": 99999,
                "profile_path": "/rash.jpg",
                "known_for": "Pushpa, Animal",
            }
        }
        with open(heroine_path, "w", encoding="utf-8") as f:
            json.dump(heroine_data, f)

        # 2. Create mock tmdb_cache.db
        cache_conn = sqlite3.connect(tmdb_path)
        cache_conn.execute("""
            CREATE TABLE tmdb_person (
                tmdb_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                aliases TEXT NOT NULL DEFAULT '[]',
                profile_path TEXT,
                local_photo TEXT,
                known_for TEXT,
                biography TEXT,
                birthday TEXT,
                place_of_birth TEXT,
                popularity REAL,
                fetched_at TEXT NOT NULL
            )
        """)
        cache_conn.execute(
            """
            INSERT INTO tmdb_person (
                tmdb_id, name, biography, birthday, place_of_birth, popularity, fetched_at
            ) VALUES (99999, 'Rashmika Mandanna', 'Acclaimed actress', '1996-04-05', 'Virajpet', 85.5, '2026-01-01')
            """
        )
        cache_conn.commit()
        cache_conn.close()

        # 3. Create mock rename_history.json
        history_data = [
            {
                "timestamp": "2025-11-01T10:00:00",
                "renames": [
                    {
                        "src": "C:\\cuts\\song.mkv",
                        "dst": "C:\\cuts\\Pushpa.2021.HN10.song.mkv",
                        "original_name": "song.mkv",
                        "new_name": "Pushpa.2021.HN10.song.mkv",
                    }
                ],
                "safety_adjustments": 0,
                "path_too_long_skips": 0,
            }
        ]
        with open(history_path, "w", encoding="utf-8") as f:
            json.dump(history_data, f)

        # Run migrator
        migrator = LegacyDataMigrator(
            db=temp_db,
            heroine_json_path=heroine_path,
            history_json_path=history_path,
            tmdb_cache_path=tmdb_path,
        )

        summary = migrator.run_auto_migration_if_needed()
        assert summary.actresses_imported == 1
        assert summary.batches_imported == 1
        assert summary.items_imported == 1
        assert summary.heroine_backup_created is True
        assert summary.history_backup_created is True

        # Check .bak files exist
        assert os.path.exists(heroine_path + ".bak")
        assert os.path.exists(history_path + ".bak")

        # Verify data in database
        actress_repo = ActressRepository(temp_db)
        rash = actress_repo.find_by_name("Rashmika Mandanna")
        assert rash is not None
        assert rash.code == "HN10"
        assert rash.tmdb_id == 99999
        # Enriched from tmdb_cache.db
        assert rash.birthday == "1996-04-05"
        assert rash.biography == "Acclaimed actress"
        assert rash.place_of_birth == "Virajpet"

        history_repo = HistoryRepository(temp_db)
        batches = history_repo.get_all_batches()
        assert len(batches) == 1
        assert batches[0].items[0].src_path == "C:\\cuts\\song.mkv"

        # Idempotency check: running again shouldn't re-import
        summary2 = migrator.run_auto_migration_if_needed()
        assert summary2.actresses_imported == 0
        assert summary2.batches_imported == 0
        assert actress_repo.count() == 1
        assert history_repo.count() == 1

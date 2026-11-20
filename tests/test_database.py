"""tests/test_database.py — Unit and integration tests for SQLite persistence and Repository layer."""

import os
import sqlite3
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database.connection import AppDatabase
from database.actress_repo import ActressModel, ActressRepository
from database.clip_repo import ClipRecordModel, ClipRepository, ClipQueryFilter, CastMember
from database.history_repo import HistoryRepository, RenameBatchModel, RenameItemModel
from database.migration import FirstRunSeeder
from database.schema import MIGRATIONS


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
    assert "data_edit_history" in tables  # Phase 6 undo capture

    # Check foreign keys pragma
    fk_row = temp_db.fetchone("PRAGMA foreign_keys")
    assert fk_row[0] == 1

    # Check journal mode (in memory or temp dir it could be wal or memory)
    jm_row = temp_db.fetchone("PRAGMA journal_mode")
    assert jm_row[0].lower() in ["wal", "memory"]

    # Check migration ledger
    mig_rows = temp_db.fetchall("SELECT version, name FROM schema_migrations ORDER BY version")
    # Versions are spread across feature branches; the ledger applies by name.
    assert [row["version"] for row in mig_rows] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert mig_rows[0]["name"] == "initial_schema"
    assert mig_rows[1]["name"] == "clip_records"
    assert mig_rows[3]["name"] == "activity_events_phase2_columns"
    assert mig_rows[4]["name"] == "revision_columns"
    assert mig_rows[5]["name"] == "data_edit_undo_capture"
    assert mig_rows[6]["name"] == "rename_item_undo_state"
    assert mig_rows[7]["name"] == "clip_identity"
    assert mig_rows[8]["name"] == "content_type"
    assert mig_rows[9]["name"] == "data_edit_undo_groups"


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
    assert repo.get_by_name("Fail Actress") is None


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
    assert repo.get_by_name("Pooja Hegde") is not None
    assert repo.get_by_name("pooja hegde") is not None
    assert repo.get_by_name("ph") is not None
    assert repo.get_by_name("HEGDE") is not None
    assert repo.get_by_name("NonExistent") is None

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
    assert repo.get_by_name("Pooja Hegde") is None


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

    row = repo.get_by_name("Samantha Ruth Prabhu")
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

    landed = repo.apply_codebook_entry("Famous Alias", {"code": "TMDB999", "tmdb_id": 999, "profile_path": "/p.jpg"})

    assert landed.canonical_name == "Real Person"
    assert landed.profile_path == "/p.jpg"
    assert repo.get_by_name("Stray Entry").tmdb_id is None


def test_history_repository_operations(temp_db):
    """Test batch recording, item linking, retrieval, and undo marking."""
    repo = HistoryRepository(temp_db, ClipRepository(temp_db))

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

        repo = HistoryRepository(temp_db, ClipRepository(temp_db))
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


def test_legacy_data_migrator_seeds_actresses(temp_db):
    """Test first-run actress seeding (no legacy JSON import anymore)."""
    migrator = FirstRunSeeder(db=temp_db)

    summary = migrator.run_auto_migration_if_needed()
    assert summary.actresses_imported == 113  # curated seed

    # Verify seeded actress data in database
    actress_repo = ActressRepository(temp_db)
    assert actress_repo.count() == 113
    aditi = actress_repo.get_by_name("Aditi Rao Hydari")
    assert aditi is not None
    assert aditi.code == "TMDB88797"
    assert aditi.tmdb_id == 88797

    # Idempotency check: running again shouldn't re-seed
    summary2 = migrator.run_auto_migration_if_needed()
    assert summary2.actresses_imported == 0
    assert actress_repo.count() == 113


# --- Clip identity migration ----------------------------------------------


def _build_v7_database(path):
    """Create a database at the pre-Clip-ID schema, with one legacy row."""
    conn = sqlite3.connect(path)
    try:
        for version, name, migrate in MIGRATIONS[:7]:
            with conn:
                migrate(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, "2026-01-01T00:00:00"),
                )
        with conn:
            conn.execute(
                "INSERT INTO clip_records (path_key, path, last_seen_at, updated_at)"
                " VALUES ('/tmp/legacy.mp4', '/tmp/legacy.mp4', '2026-01-01T00:00:00', '2026-01-01T00:00:00')"
            )
            conn.execute(
                "INSERT INTO rename_batches (batch_uuid, timestamp, total_files, strategy_used)"
                " VALUES ('legacy-batch', '2026-01-01T00:00:00', 1, 'ask')"
            )
            conn.execute(
                "INSERT INTO rename_items (batch_id, src_path, dst_path, status)"
                " VALUES (1, '/tmp/from.mp4', '/tmp/legacy.mp4', 'success')"
            )
    finally:
        conn.close()


def test_clip_identity_migration_is_additive_and_idempotent(tmp_path):
    path = str(tmp_path / "v7.db")
    _build_v7_database(path)

    db = AppDatabase(path)
    try:
        clip_columns = {row[1] for row in db.fetchall("PRAGMA table_info(clip_records)")}
        assert {"clip_id", "size_bytes", "mtime", "content_type"} <= clip_columns
        item_columns = {row[1] for row in db.fetchall("PRAGMA table_info(rename_items)")}
        assert "clip_id" in item_columns

        # Pre-migration rows survive untouched and keep a NULL identity.
        legacy = db.fetchone("SELECT clip_id, path FROM clip_records WHERE path = '/tmp/legacy.mp4'")
        assert legacy["path"] == "/tmp/legacy.mp4"
        assert legacy["clip_id"] is None
        assert db.fetchone("SELECT clip_id FROM rename_items WHERE id = 1")["clip_id"] is None

        index = db.fetchone("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_clip_records_clip_id'")
        assert index is not None and "WHERE clip_id IS NOT NULL" in index["sql"]
        assert [row[0] for row in db.fetchall("SELECT version FROM schema_migrations ORDER BY version")] == [
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
            10,
        ]
    finally:
        db.close()

    # Re-applying the migration body (or reopening through the engine) is a no-op.
    conn = sqlite3.connect(path)
    try:
        migrate = MIGRATIONS[7][2]
        migrate(conn)
        migrate(conn)
        with conn:
            conn.execute(
                "INSERT INTO clip_records (path_key, path, last_seen_at, updated_at) VALUES (?, ?, '', '')",
                ("/tmp/another.mp4", "/tmp/another.mp4"),
            )
    finally:
        conn.close()

    reopened = AppDatabase(path)
    try:
        assert reopened.fetchone("SELECT COUNT(*) AS n FROM clip_records")["n"] == 2
        assert reopened.fetchone("SELECT COUNT(*) AS n FROM schema_migrations WHERE version = 8")["n"] == 1
    finally:
        reopened.close()


def test_clip_id_index_is_partial_and_unique(temp_db):
    """Many NULL identities coexist; a duplicate non-null ID is rejected."""
    clip_repo = ClipRepository(temp_db)
    with temp_db.transaction() as conn:
        for index in range(2):
            conn.execute(
                "INSERT INTO clip_records (path_key, path, last_seen_at, updated_at) VALUES (?, ?, '', '')",
                (f"/tmp/legacy{index}.mp4", f"/tmp/legacy{index}.mp4"),
            )
    assert clip_repo.count() == 2  # both NULL IDs allowed

    first = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("first.mp4")))
    with pytest.raises(sqlite3.IntegrityError):
        with temp_db.transaction() as conn:
            conn.execute(
                "INSERT INTO clip_records (path_key, path, clip_id, last_seen_at, updated_at)"
                " VALUES ('/tmp/duplicate.mp4', '/tmp/duplicate.mp4', ?, '', '')",
                (first.clip_id,),
            )


def test_rename_history_round_trips_the_clip_id(temp_db):
    repo = HistoryRepository(temp_db, ClipRepository(temp_db))
    batch = RenameBatchModel(
        timestamp="2026-10-20T10:00:00",
        total_files=1,
        items=[
            RenameItemModel(
                src_path="/tmp/from.mp4",
                dst_path="/tmp/legacy.mp4",
                status="success",
                clip_id="cr_7k3m2q9xrt",
            )
        ],
    )

    saved = repo.record_batch(batch)
    fetched = repo.get_batch(saved.id)

    assert fetched.items[0].clip_id == "cr_7k3m2q9xrt"
    assert fetched.items[0].to_legacy_dict()["clip_id"] == "cr_7k3m2q9xrt"
    assert repo.as_legacy_history()[0]["renames"][0]["clip_id"] == "cr_7k3m2q9xrt"


def test_clip_repo_query_records_search_and_pagination(temp_db):
    """Test query_records filtering, token search, wildcard escaping, and pagination."""
    repo = ClipRepository(temp_db)

    # Insert 3 test clips
    repo.upsert(
        ClipRecordModel(
            path="/media/Aravinda.Sametha.2018.Anaganaganaga.mkv",
            filename="Aravinda.Sametha.2018.Anaganaganaga.mkv",
            movie_title="Aravinda Sametha Veera Raghava",
            year="2018",
            scene_tag="Anaganaganaga",
            media_format="mkv",
            source="BDREMUX",
            cast=[CastMember(code="HN587", name="Pooja Hegde", tmdb_person_id=587753)],
        )
    )
    repo.upsert(
        ClipRecordModel(
            path="/media/Aravinda.Sametha.2018.Peniviti.mkv",
            filename="Aravinda.Sametha.2018.Peniviti.mkv",
            movie_title="Aravinda Sametha Veera Raghava",
            year="2018",
            scene_tag="Peniviti",
            media_format="mkv",
            source="WEB-DL",
        )
    )
    repo.upsert(
        ClipRecordModel(
            path="/media/Ala.Vaikunthapurramuloo.2020.Samajavaragamana.mp4",
            filename="Ala.Vaikunthapurramuloo.2020.Samajavaragamana.mp4",
            movie_title="Ala Vaikunthapurramuloo",
            year="2020",
            scene_tag="Samajavaragamana",
            media_format="mp4",
            source="BDREMUX",
            cast=[CastMember(code="HN587", name="Pooja Hegde", tmdb_person_id=587753)],
        )
    )

    # 1. Total count with default filter
    records, total = repo.query_records()
    assert total == 3
    assert len(records) == 3

    # 2. Search token across movie_title / scene_tag
    records, total = repo.query_records(ClipQueryFilter(search_text="Peniviti"))
    assert total == 1
    assert records[0].scene_tag == "Peniviti"

    # Multi-token search (movie + year)
    records, total = repo.query_records(ClipQueryFilter(search_text="Aravinda 2018"))
    assert total == 2
    assert {r.scene_tag for r in records} == {"Anaganaganaga", "Peniviti"}

    # Search token matching cast member name in cast_json
    records, total = repo.query_records(ClipQueryFilter(search_text="Pooja"))
    assert total == 2
    assert {r.movie_title for r in records} == {"Aravinda Sametha Veera Raghava", "Ala Vaikunthapurramuloo"}

    # 3. Dedicated column filters
    records, total = repo.query_records(ClipQueryFilter(year="2020"))
    assert total == 1
    assert records[0].year == "2020"

    records, total = repo.query_records(ClipQueryFilter(media_format="mp4"))
    assert total == 1
    assert records[0].media_format == "mp4"

    records, total = repo.query_records(ClipQueryFilter(source="BDREMUX"))
    assert total == 2

    # 4. Sorting & whitelist fallback
    # Invalid sort column falls back to updated_at
    records, total = repo.query_records(ClipQueryFilter(sort_by="malicious_col; DROP TABLE--", sort_order="asc"))
    assert total == 3

    # Valid sort column: movie_title asc
    records, total = repo.query_records(ClipQueryFilter(sort_by="movie_title", sort_order="asc"))
    assert records[0].movie_title == "Ala Vaikunthapurramuloo"

    # Valid sort column: year desc
    records, total = repo.query_records(ClipQueryFilter(sort_by="year", sort_order="desc"))
    assert records[0].year == "2020"

    # 5. Pagination (limit + offset)
    records, total = repo.query_records(ClipQueryFilter(limit=2, offset=0, sort_by="year", sort_order="asc"))
    assert total == 3
    assert len(records) == 2
    assert records[0].year == "2018"
    assert records[1].year == "2018"

    records, total = repo.query_records(ClipQueryFilter(limit=2, offset=2, sort_by="year", sort_order="asc"))
    assert total == 3
    assert len(records) == 1
    assert records[0].year == "2020"


def test_repositories_tolerate_json_null_columns(tmp_path):
    """JSON 'null' stored in list/dict columns must deserialize to []/{}, never None."""
    from database.activity_repo import ActivityRepository
    from database.actress_repo import ActressRepository
    from database.clip_repo import ClipRepository
    from database.connection import AppDatabase
    from database.history_repo import HistoryRepository

    ts = "2026-01-01T00:00:00Z"
    db = AppDatabase(str(tmp_path / "null_json.db"))
    try:
        db.execute(
            "INSERT INTO actresses (canonical_name, code, aliases_json, tags_json, created_at, updated_at) "
            "VALUES ('Null Test', 'HN999', 'null', 'null', ?, ?)",
            (ts, ts),
        )
        actresses = [a for a in ActressRepository(db).get_all() if a.code == "HN999"]
        assert actresses and actresses[0].aliases == [] and actresses[0].tags == []

        db.execute(
            "INSERT INTO clip_records (clip_id, path, path_key, original_path, filename, cast_json, last_seen_at, updated_at) "
            "VALUES ('cr_2222222222', '/tmp/null.mp4', '/tmp/null.mp4', '/tmp/null.mp4', 'null.mp4', 'null', ?, ?)",
            (ts, ts),
        )
        recs, total = ClipRepository(db).query_records()
        assert total == 1 and recs[0].cast == []

        db.execute(
            "INSERT INTO activity_events (created_at, actor, instance_id, operation, summary, details_json, affected_json) "
            "VALUES (?, 'user', 'inst1', 'test', 'null test', 'null', 'null')",
            (ts,),
        )
        events = ActivityRepository(db).since(0)
        assert events and events[0].details == {} and events[0].affected == {}

        db.execute(
            "INSERT INTO data_edit_history (batch_uuid, kind, created_at, actor, operation, target, "
            "revision_type, revision_before, revision_after, inverse_json, forward_json, summary) "
            "VALUES ('u1', 'clip', ?, 'user', 'clip.edit', 'cr_2222222222', 'int', '1', '2', 'null', 'null', 'null edit')",
            (ts,),
        )
        edits = HistoryRepository(db, ClipRepository(db)).list_data_edits(limit=5)
        assert edits and edits[0].inverse == {} and edits[0].forward == {}
    finally:
        db.close()

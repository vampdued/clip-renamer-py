"""tests/test_phase5.py — Phase 5: new read tools + revision model.

Covers the load-bearing revision work Phase 6's staleness guard depends on:

- Schema migration v4 -> latest (v6 as of Phase 6) on a real v4 DB: old
  rows get revision=1, reopening is idempotent (ledger-driven, 0 migrations
  applied).
- Every writer bumps: repo upserts, the GUI codebook-save path
  (``apply_codebook_entry``), ``toggle_favorite``, the plane's
  ``op_codebook_add``, and clip-record writes via ``ClipRecorder`` — plus a
  two-writer simulation proving the second writer sees the bumped revision.
- Read tools return revisions: per-preset and whole-set SHA-256 for
  ``templates.detail``, SHA-256 for ``settings.read``/``plans.saved``
  (stable for identical content, different for any change), and integer
  revisions on ``codebook_lookup`` entries.
- ``tmdb.cache`` lists cached actress/movie entries and carries NO revision
  (cache-only, not agent-editable).
- ``instance_id`` targeting works on all four new tools.
"""

import hashlib
import json
import os
import sqlite3

import pytest

from clip_mcp.server import (
    tool_plans_saved,
    tool_settings_read,
    tool_templates_detail,
    tool_tmdb_cache,
)
from control_plane import (
    ACTOR_CLI,
    build_control_plane,
    op_codebook_add,
    op_codebook_lookup,
    op_plans_saved,
    op_settings_read,
    op_templates_detail,
    op_tmdb_cache,
    save_plan,
)
from data_directory import SETTINGS_NAME, DataDirectory
from database import ActressModel
from database.actress_repo import ActressRepository
from database.clip_repo import ClipRecorder, ClipRecordModel, ClipRepository
from database.connection import AppDatabase
from database.schema import (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    MigrationEngine,
)
from instance_registry import register_instance, unregister_instance
from settings_store import SettingsStore
from tmdb import person_record


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_CLI)
    yield plane
    plane.db.close()


@pytest.fixture
def two_data_dirs(tmp_path, monkeypatch):
    home = tmp_path / "xdg"
    home.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    cp = build_control_plane(data_dir=str(dir_a), actor=ACTOR_CLI)
    yield cp, dir_a, dir_b
    cp.db.close()


@pytest.fixture
def instance_b(two_data_dirs):
    _cp, _dir_a, dir_b = two_data_dirs
    instance_id = register_instance(data_dir=dir_b, argv_label="gui")
    yield instance_id
    unregister_instance(instance_id)


# ---------------------------------------------------------------------------
# Migration v4 -> v5
# ---------------------------------------------------------------------------


def _build_v4_database(path: str) -> None:
    """Create a real schema-v4 database: DDL + ledger rows 1-4 + sample rows."""
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA_V1)
        conn.executescript(SCHEMA_V2)
        conn.executescript(SCHEMA_V3)
        conn.executescript(SCHEMA_V4)
        for ver, name in (
            (1, "initial_schema"),
            (2, "clip_records"),
            (3, "activity_events"),
            (4, "activity_events_phase2_columns"),
        ):
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (ver, name, "2026-10-18T00:00:00"),
            )
        # Pre-revision rows: no revision column exists yet.
        conn.execute(
            "INSERT INTO actresses (canonical_name, code, tmdb_id, aliases_json, tags_json,"
            " created_at, updated_at) VALUES (?, ?, ?, '[]', '[]', ?, ?)",
            ("Old Actress", "HN1", None, "2026-10-18T00:00:00", "2026-10-18T00:00:00"),
        )
        conn.execute(
            "INSERT INTO clip_records (path_key, path, last_seen_at, updated_at) VALUES (?, ?, ?, ?)",
            ("/tmp/old.mp4", "/tmp/old.mp4", "2026-10-18T00:00:00", "2026-10-18T00:00:00"),
        )
        conn.commit()
    finally:
        conn.close()


def _applied_versions(conn) -> list:
    # The merged MigrationEngine has no get_current_version (removed as dead
    # code on the main lineage); read the by-name ledger directly.
    return [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]


# NOTE: the migration chain now runs to v7 (v6 data-edit undo capture from
# the live-GUI lineage, v7 per-item undo state from the main lineage), so the
# "latest" assertions below cover the full chain. The v5 revision backfill is
# still verified as part of the v4 -> latest migration.
def test_migration_v4_to_latest_backfills_revision_1(tmp_path):
    path = str(tmp_path / "v4.db")
    _build_v4_database(path)
    assert _applied_versions(sqlite3.connect(path)) == [1, 2, 3, 4]

    db = AppDatabase(path)
    try:
        # v5 applies on reopen (alongside v6, the main lineage's v7/v8, and
        # v9 content_type).
        assert _applied_versions(db.connection) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        row = db.fetchone("SELECT revision FROM actresses WHERE canonical_name = 'Old Actress'")
        assert row["revision"] == 1
        row = db.fetchone("SELECT revision FROM clip_records WHERE path_key = '/tmp/old.mp4'")
        assert row["revision"] == 1
        # Idempotent reopen: the ledger reports nothing left to apply.
        assert MigrationEngine.apply_all(db.connection) == 0
    finally:
        db.close()


def test_migration_v6_is_idempotent_on_reopen(tmp_path):
    path = str(tmp_path / "v4b.db")
    _build_v4_database(path)
    first = AppDatabase(path)
    first.close()
    second = AppDatabase(path)
    try:
        assert _applied_versions(second.connection) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        assert MigrationEngine.apply_all(second.connection) == 0
    finally:
        second.close()


# ---------------------------------------------------------------------------
# Every writer bumps
# ---------------------------------------------------------------------------


def test_actress_upsert_bumps_revision(cp):
    repo = ActressRepository(cp.db)
    model = repo.upsert(ActressModel(canonical_name="Rev Person", code="HN900"))
    assert model.revision == 1

    again = repo.upsert(ActressModel(canonical_name="Rev Person", code="HN900", biography="x"))
    assert again.revision == 2
    assert repo.get_by_id(model.id).revision == 2
    assert repo.get_by_name("Rev Person").to_dict()["revision"] == 2


def test_actress_apply_codebook_entry_bumps_revision(cp):
    """The GUI codebook-save path (rename_app + actress manager dialog)."""
    repo = ActressRepository(cp.db)
    first = repo.apply_codebook_entry("GUI Person", {"code": "HN901", "aliases": ["GP"]})
    assert first.revision == 1
    second = repo.apply_codebook_entry("GUI Person", {"code": "HN901", "biography": "edited in GUI"})
    assert second.revision == 2


def test_actress_toggle_favorite_bumps_revision(cp):
    """toggle_favorite is a writer too — it funnels through upsert."""
    repo = ActressRepository(cp.db)
    model = repo.upsert(ActressModel(canonical_name="Fav Person", code="HN902"))
    assert model.revision == 1

    assert repo.toggle_favorite("Fav Person") is True
    assert repo.get_by_name("Fav Person").revision == 2
    assert repo.toggle_favorite(model.id) is False
    assert repo.get_by_name("Fav Person").revision == 3
    assert repo.toggle_favorite("Nobody Here") is False


def test_toggle_favorite_canonical_name_wins_over_alias_collision(cp):
    """Pin the lookup precedence: a canonical-name match wins over an alias
    collision. Entry B's alias collides with entry A's canonical name;
    toggling that name must toggle entry A, never B."""
    repo = ActressRepository(cp.db)
    entry_a = repo.upsert(ActressModel(canonical_name="Anna Bell", code="HN910"))
    entry_b = repo.upsert(ActressModel(canonical_name="Betty Cane", code="HN911", aliases=["Anna Bell"]))
    assert repo.get_by_name("Anna Bell").id == entry_a.id

    assert repo.toggle_favorite("Anna Bell") is True
    assert repo.get_by_id(entry_a.id).is_favorite is True
    assert repo.get_by_id(entry_b.id).is_favorite is False


def test_plane_codebook_add_bumps_existing_entry(cp):
    first = op_codebook_add(cp, name="Plane Person", code="HN903", confirmed=True)
    assert first["added"]["revision"] == 1
    second = op_codebook_add(cp, name="Plane Person", code="HN903", aliases=["PP"], confirmed=True)
    assert second["added"]["revision"] == 2
    # And codebook_lookup surfaces the token agents will spend in Phase 6.
    entries = op_codebook_lookup(cp, "Plane Person")["entries"]
    assert [e["revision"] for e in entries] == [2]


def test_clip_upsert_bumps_revision(cp):
    repo = ClipRepository(cp.db)
    path = os.path.abspath("movies/rev.mp4")
    first = repo.upsert(ClipRecordModel(path=path))
    assert first.revision == 1

    second = repo.upsert(ClipRecordModel(path=path, movie_title="Changed"))
    assert second.revision == 2
    assert repo.get_by_path(path).revision == 2
    assert repo.get_by_path(path).to_dict()["revision"] == 2


def test_clip_recorder_record_bumps_revision(cp):
    """ClipRecorder is the GUI's clip-record writer; bumps must flow through."""
    repo = ClipRepository(cp.db)
    recorder = ClipRecorder(repo, clock=lambda: "2026-10-19T01:00:00")

    class FakeClip:
        filepath = os.path.abspath("movies/rec.mp4")
        filename = "rec.mp4"
        movie_name = "First"
        year = "2024"
        heroines = []
        scene_tag = ""
        source = ""
        media_info = {}

    first = recorder.record(FakeClip())
    assert first.revision == 1
    FakeClip.movie_name = "Second"
    second = recorder.record(FakeClip())
    assert second.revision == 2


def test_two_writers_second_sees_bumped_revision(tmp_path):
    """Concurrent-write simulation: a second handle sees writer 1's bump."""
    path = str(tmp_path / "shared.db")
    db1 = AppDatabase(path)
    db2 = AppDatabase(path)
    try:
        repo1 = ActressRepository(db1)
        repo2 = ActressRepository(db2)
        repo1.upsert(ActressModel(canonical_name="Shared", code="HN910"))
        assert repo1.upsert(ActressModel(canonical_name="Shared", code="HN910")).revision == 2
        # The second writer's own write bumps from what writer 1 left behind.
        assert repo2.upsert(ActressModel(canonical_name="Shared", code="HN910")).revision == 3
        assert repo1.get_by_id(repo1.get_by_name("Shared").id).revision == 3
    finally:
        db1.close()
        db2.close()


def test_seed_rows_start_at_revision_1(cp):
    """Migrator seeding (first-run) creates rows at revision 1 via upsert inserts."""
    repo = ActressRepository(cp.db)
    assert repo.count() > 0  # seeded on build_control_plane
    assert all(m.revision == 1 for m in repo.get_all())


# ---------------------------------------------------------------------------
# Read tools return revisions
# ---------------------------------------------------------------------------


def test_templates_detail_revisions_are_stable_sha256(cp):
    first = op_templates_detail(cp)
    second = op_templates_detail(cp)
    assert first["revision"] == second["revision"]
    by_name = {p["name"]: p for p in first["presets"]}
    assert by_name == {p["name"]: p for p in second["presets"]}
    assert all(len(p["revision"]) == 64 for p in first["presets"])
    assert all(p["source"] in ("factory", "custom") for p in first["presets"])


def test_templates_detail_revision_changes_with_content(cp):
    before = op_templates_detail(cp)
    canonical = {p["name"]: p for p in before["presets"]}["Canonical (Default)"]

    store = SettingsStore(cp.settings_path)
    cfg = store.load()
    cfg.custom_naming_presets = {"P5 Preset": "{movie} - {heroines}{ext}"}
    assert store.save(cfg) is True

    after = op_templates_detail(cp)
    assert after["revision"] != before["revision"]
    by_name = {p["name"]: p for p in after["presets"]}
    assert by_name["P5 Preset"]["source"] == "custom"
    assert len(by_name["P5 Preset"]["revision"]) == 64
    # Untouched presets keep their per-preset hash: stable for same content.
    assert by_name["Canonical (Default)"]["revision"] == canonical["revision"]


def test_settings_read_revision_stable_then_changes(cp):
    first = op_settings_read(cp)
    assert op_settings_read(cp)["revision"] == first["revision"]
    assert len(first["revision"]) == 64
    assert first["settings"]["collision_strategy"]  # real settings, not a stub

    store = SettingsStore(cp.settings_path)
    store.set("collision_strategy", "suffix")
    try:
        second = op_settings_read(cp)
        assert second["revision"] != first["revision"]
        assert second["settings"]["collision_strategy"] == "suffix"
        assert op_settings_read(cp)["revision"] == second["revision"]
    finally:
        store.set("collision_strategy", "ask")


def test_plans_saved_lists_sha256_without_parsing(cp):
    plan = {"plan_id": "a" * 12, "items": [{"src": "x", "dst": "y"}], "counts": {"total": 1}}
    plan_id = save_plan(cp, plan)
    out = op_plans_saved(cp)
    assert out["count"] == 1
    entry = out["plans"][0]
    assert entry["plan_id"] == plan_id
    assert entry["filename"] == f"{plan_id}.json"
    assert entry["size_bytes"] > 0
    assert entry["modified_at"]
    raw = (cp.plans_dir / f"{plan_id}.json").read_bytes()
    assert entry["revision"] == hashlib.sha256(raw).hexdigest()


def test_tmdb_cache_lists_people_and_movies_without_revision(cp):
    cache = cp.tmdb_client.cache
    cache.save(person_record(111, "Cache Person", aliases=["CP"]))
    cache.save_movie({"id": 222, "title": "Cache Film", "year": "2024", "cast": []})

    out = op_tmdb_cache(cp)
    assert out["returned"] == {"people": 1, "movies": 1}
    assert out["people"][0]["name"] == "Cache Person"
    assert out["movies"][0]["title"] == "Cache Film"
    # Cache-only data: not agent-editable, so no revision token anywhere.
    assert all("revision" not in p for p in out["people"])
    assert all("revision" not in m for m in out["movies"])

    filtered = op_tmdb_cache(cp, query="cache per")
    assert [p["name"] for p in filtered["people"]] == ["Cache Person"]
    assert op_tmdb_cache(cp, query="zzz-no-hit")["returned"] == {"people": 0, "movies": 0}


# ---------------------------------------------------------------------------
# instance_id targeting on the new tools
# ---------------------------------------------------------------------------


def test_new_tools_reject_unknown_instance_id(cp):
    for tool in (tool_tmdb_cache, tool_templates_detail, tool_settings_read, tool_plans_saved):
        out = json.loads(tool(cp, instance_id="no-such-instance"))
        assert out["error"]["code"] == "not_found", tool.__name__


def test_new_tools_target_other_instance(two_data_dirs, instance_b):
    cp, dir_a, dir_b = two_data_dirs
    # Seed dir_b only: a plan file and a custom preset.
    cp_b = build_control_plane(data_dir=str(dir_b), actor=ACTOR_CLI)
    try:
        plan_id = save_plan(cp_b, {"plan_id": "b" * 12, "items": [], "counts": {"total": 0}})
        store = SettingsStore(str(DataDirectory(dir_b).file(SETTINGS_NAME)))
        cfg = store.load()
        cfg.custom_naming_presets = {"B Preset": "{movie}"}
        assert store.save(cfg) is True
    finally:
        cp_b.db.close()

    plans = op_plans_saved(cp, instance_id=instance_b)
    assert [p["plan_id"] for p in plans["plans"]] == [plan_id]
    # The caller's own plan store is empty.
    assert op_plans_saved(cp)["count"] == 0

    detail = op_templates_detail(cp, instance_id=instance_b)
    assert "B Preset" in {p["name"] for p in detail["presets"]}
    assert "B Preset" not in {p["name"] for p in op_templates_detail(cp)["presets"]}

    settings = op_settings_read(cp, instance_id=instance_b)
    assert settings["settings"]["custom_naming_presets"] == {"B Preset": "{movie}"}

    tmdb = op_tmdb_cache(cp, instance_id=instance_b)
    assert tmdb["returned"] == {"people": 0, "movies": 0}

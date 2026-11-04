"""tests/test_phase6.py — Phase 6: data edit tools.

Adversarial coverage for the new attack surface:

- Staleness: happy-path edit (rev matches -> applied, revision bumped);
  stale rev -> refused with current values echoed; tampered non-integer
  rev -> clean error.
- Confirm gating: every edit without confirm -> ConfirmationRequiredError;
  --read-only -> ReadOnlyError even with confirm.
- No-delete: entry removal / required-field nulling through each edit tool
  -> rejected at the op layer (not just docs).
- Undo-capture: each edit writes a kind="data_edit" history row with a
  correct inverse payload (the test applies the inverse manually and
  asserts the old values return). Capture failure (record_data_edit
  raising) rolls the edit back — pre-edit values in the DB, a clean
  operational-category error, no traceback leak, no partial write.
- Feed: each edit emits activity_events with the actor label +
  affected_json; targeted edits land in the target instance's feed.
- Staged-conflict: the edit applies and the feed fires with exactly the
  affected shape Phase 4's dispatcher needs (the badge/toast behavior is
  Phase 4's, covered there).
- template.add duplicate name -> clean refusal, no overwrite.
- clips.list: the read-only token-acquisition path (Clip IDs, stats, path
  filter, limit/offset, no confirm, works read-only).
- clip.get: direct lookup by Clip ID or path, read-only, plus CLI and MCP.
- instance_id targeting on the edit tools; unknown id -> not_found.
- Schema v6: data_edit_history migrates cleanly from a v5 database.
"""

import json
import sqlite3

import pytest

from clip_mcp.server import (
    tool_clip_edit,
    tool_clip_get,
    tool_clips_list,
    tool_codebook_edit,
    tool_template_add,
    tool_template_edit,
)
from control_plane import (
    ACTOR_CLI,
    ACTOR_MCP,
    ConfirmationRequiredError,
    ControlPlaneError,
    NotFoundError,
    ReadOnlyError,
    RevisionMismatchError,
    build_control_plane,
    op_clip_edit,
    op_clip_get,
    op_clips_list,
    op_codebook_add,
    op_codebook_edit,
    op_template_add,
    op_template_edit,
    op_templates_detail,
)
from database import ActressModel
from database.clip_repo import ClipRecordModel, ClipRepository
from database.connection import AppDatabase
from database.history_repo import DataEditModel, HistoryRepository
from database.schema import (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    SCHEMA_V5,
)
from instance_registry import register_instance, unregister_instance


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    # One seeded actress so cast resolution produces real codes.
    plane.actress_repo.upsert(ActressModel(canonical_name="Rashmika Mandanna", code="HN26"))
    yield plane
    plane.db.close()


@pytest.fixture
def ro_cp(cp):
    """A read-only plane on the SAME data dir: --read-only must kill edits."""
    plane = build_control_plane(data_dir=str(cp.data_dir.root), read_only=True, actor=ACTOR_CLI)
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
    cp = build_control_plane(data_dir=str(dir_a), actor=ACTOR_MCP)
    yield cp, dir_a, dir_b
    cp.db.close()


@pytest.fixture
def instance_b(two_data_dirs):
    _cp, _dir_a, dir_b = two_data_dirs
    instance_id = register_instance(data_dir=dir_b, argv_label="gui")
    yield instance_id
    unregister_instance(instance_id)


def _seed_clip(cp, path="/tmp/p6/clip1.mp4", **fields):
    fields.setdefault("filename", "clip1.mp4")
    record = ClipRecordModel(path=path, **fields)
    return cp.clip_repo.upsert(record)


# ---------------------------------------------------------------------------
# Schema v6 migration
# ---------------------------------------------------------------------------


def _build_v5_database(path: str) -> None:
    conn = sqlite3.connect(path)
    try:
        for ddl in (SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4, SCHEMA_V5):
            conn.executescript(ddl)
        for ver, name in (
            (1, "initial_schema"),
            (2, "clip_records"),
            (3, "activity_events"),
            (4, "activity_events_phase2_columns"),
            (5, "revision_columns"),
        ):
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (ver, name, "2026-10-18T00:00:00"),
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


def test_migration_v5_to_v6_creates_data_edit_history(tmp_path):
    path = str(tmp_path / "v5.db")
    _build_v5_database(path)
    assert _applied_versions(sqlite3.connect(path)) == [1, 2, 3, 4, 5]

    db = AppDatabase(path)
    try:
        # v6 applies on reopen (alongside the main lineage's v7/v8 and v9).
        assert _applied_versions(db.connection) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        # Pre-existing clip rows survive the migration.
        row = db.fetchone("SELECT revision FROM clip_records WHERE path_key = '/tmp/old.mp4'")
        assert row["revision"] == 1
        # And the capture table is writable.
        hr = HistoryRepository(db, ClipRepository(db))
        edit = hr.record_data_edit(
            DataEditModel(
                operation="clip.edit",
                target="/tmp/old.mp4",
                revision_type="int",
                revision_before="1",
                revision_after="2",
                inverse={"fields": {"title": "Old"}},
                forward={"fields": {"title": "New"}},
                summary="x",
                actor="mcp",
            )
        )
        assert edit.id == 1
        assert hr.get_data_edit(1).inverse == {"fields": {"title": "Old"}}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# clips.list — the read-only token-acquisition path
# ---------------------------------------------------------------------------


def test_clips_list_returns_revisions_and_record_ids(cp):
    _seed_clip(cp, path="/tmp/p6/a.mp4", movie_title="Alpha")
    _seed_clip(cp, path="/tmp/p6/b.mp4", movie_title="Beta")

    out = op_clips_list(cp)
    assert out["total"] == 2 and out["count"] == 2
    by_path = {c["path"]: c for c in out["clips"]}
    assert by_path["/tmp/p6/a.mp4"]["revision"] == 1
    assert by_path["/tmp/p6/b.mp4"]["revision"] == 1
    assert all(isinstance(c["record_id"], int) for c in out["clips"])
    assert len({c["record_id"] for c in out["clips"]}) == 2


def test_clips_list_path_filter_and_paging(cp):
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        _seed_clip(cp, path=f"/tmp/p6/{name}")
    _seed_clip(cp, path="/tmp/other/z.mp4")

    filtered = op_clips_list(cp, path_filter="/tmp/p6")
    assert filtered["total"] == 3

    page1 = op_clips_list(cp, limit=2, offset=0)
    page2 = op_clips_list(cp, limit=2, offset=2)
    assert page1["count"] == 2 and page2["count"] == 2
    assert {c["path"] for c in page1["clips"]} | {c["path"] for c in page2["clips"]} == {
        "/tmp/p6/a.mp4",
        "/tmp/p6/b.mp4",
        "/tmp/p6/c.mp4",
        "/tmp/other/z.mp4",
    }
    # LIKE wildcards in the filter are escaped: a literal % matches nothing extra.
    assert op_clips_list(cp, path_filter="%")["total"] == 0


def test_clips_list_needs_no_confirmation_and_works_read_only(cp, ro_cp):
    _seed_clip(cp, path="/tmp/p6/a.mp4")
    # No confirm kwarg exists; and the read-only plane reads fine.
    assert op_clips_list(ro_cp)["total"] == 1
    assert json.loads(tool_clips_list(ro_cp))["total"] == 1


def test_clips_list_rejects_bad_limit_offset(cp):
    with pytest.raises(Exception) as exc:
        op_clips_list(cp, limit="all")
    assert "limit" in str(exc.value)
    with pytest.raises(Exception):
        op_clips_list(cp, offset=-1)


def test_clips_list_exposes_clip_ids_and_file_stats(cp):
    record = _seed_clip(cp, path="/tmp/p6/stats.mp4", size_bytes=123, mtime=456)

    listed = op_clips_list(cp)["clips"][0]

    assert listed["clip_id"] == record.clip_id
    assert listed["size_bytes"] == 123
    assert listed["mtime"] == 456


# ---------------------------------------------------------------------------
# clip.get — direct identity lookup
# ---------------------------------------------------------------------------


def test_clip_get_by_id_and_path(cp):
    record = _seed_clip(cp, path="/tmp/p6/get.mp4", movie_title="Get")

    by_id = op_clip_get(cp, clip_id=record.clip_id)
    by_path = op_clip_get(cp, path=record.path)

    assert by_id["clip"]["record_id"] == record.record_id
    assert by_id["clip"]["path"] == record.path
    assert by_path["clip"]["clip_id"] == record.clip_id


def test_clip_get_by_id_does_not_parse_the_filename(cp):
    stored = _seed_clip(cp, path="/tmp/p6/Movie.cr_0000000000.mkv", clip_id="cr_1111111111")

    assert op_clip_get(cp, clip_id="cr_1111111111")["clip"]["record_id"] == stored.record_id
    # The filename's token is not an identity: only the stored key resolves.
    with pytest.raises(NotFoundError):
        op_clip_get(cp, clip_id="cr_0000000000")


def test_clip_get_needs_exactly_one_identity(cp):
    with pytest.raises(ControlPlaneError) as exc:
        op_clip_get(cp)
    assert exc.value.code == "usage"

    with pytest.raises(ControlPlaneError) as exc:
        op_clip_get(cp, clip_id="cr_1111111111", path="/tmp/p6/a.mp4")
    assert exc.value.code == "usage"


def test_clip_get_rejects_a_malformed_id(cp):
    with pytest.raises(ControlPlaneError) as exc:
        op_clip_get(cp, clip_id="Movie.cr_1111111111.mkv")
    assert exc.value.code == "usage"


def test_clip_get_unknown_identity_is_not_found(cp):
    with pytest.raises(NotFoundError):
        op_clip_get(cp, clip_id="cr_1111111111")
    with pytest.raises(NotFoundError):
        op_clip_get(cp, path="/tmp/p6/missing.mp4")


def test_clip_get_and_list_work_read_only(cp, ro_cp):
    record = _seed_clip(cp, path="/tmp/p6/ro.mp4")

    assert op_clip_get(ro_cp, clip_id=record.clip_id)["clip"]["record_id"] == record.record_id
    assert json.loads(tool_clip_get(ro_cp, path=record.path))["clip"]["clip_id"] == record.clip_id
    assert op_clips_list(ro_cp)["clips"][0]["clip_id"] == record.clip_id


def test_clip_get_targets_another_instance(two_data_dirs, instance_b):
    cp, _dir_a, dir_b = two_data_dirs
    other = build_control_plane(data_dir=str(dir_b), actor=ACTOR_MCP)
    try:
        record = other.clip_repo.upsert(ClipRecordModel(path="/tmp/b/target.mp4"))
    finally:
        other.db.close()

    by_id = op_clip_get(cp, clip_id=record.clip_id, instance_id=instance_b)
    by_path = op_clip_get(cp, path="/tmp/b/target.mp4", instance_id=instance_b)

    assert by_id["clip"]["path"] == "/tmp/b/target.mp4"
    assert by_path["clip"]["clip_id"] == record.clip_id


# ---------------------------------------------------------------------------
# clip.edit — staleness contract
# ---------------------------------------------------------------------------


def test_clip_edit_happy_path_bumps_revision(cp):
    rec = _seed_clip(cp, movie_title="Old", year="2020")
    out = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "New", "year": "2024"}, confirmed=True)
    assert out["revision"] == 2
    assert out["revision_before"] == 1
    assert out["changed"] == ["title", "year"]
    assert out["edited"]["movie_title"] == "New"
    assert out["edited"]["year"] == "2024"
    assert out["edited"]["revision"] == 2
    # And the token moved: clips.list now reports rev 2.
    assert op_clips_list(cp)["clips"][0]["revision"] == 2


def test_clip_edit_metadata_fields(cp):
    """Source/scene/resolution/media_format/duration fill the Clip Record."""
    rec = _seed_clip(cp, movie_title="Old")
    out = op_clip_edit(
        cp,
        src=rec.path,
        expected_revision=1,
        fields={
            "source": "webdl",
            "scene": "Hookah Bar",
            "resolution": "1080p",
            "media_format": "SDR",
            "duration": "04:12",
        },
        confirmed=True,
    )
    edited = out["edited"]
    assert edited["source"] == "WEB-DL"  # canonicalised at the op boundary
    assert edited["scene_tag"] == "Hookah Bar"
    assert edited["resolution"] == "1080p"
    assert edited["media_format"] == "SDR"
    assert edited["duration"] == "04:12"
    assert edited["revision"] == 2


def test_clip_edit_by_record_id(cp):
    rec = _seed_clip(cp, movie_title="Old")
    out = op_clip_edit(
        cp, record_id=rec.record_id, expected_revision=1, fields={"manual_name": "renamed.mp4"}, confirmed=True
    )
    assert out["edited"]["filename"] == "renamed.mp4"
    assert out["revision"] == 2


def test_clip_edit_cast_resolves_through_rulebook(cp):
    rec = _seed_clip(cp)
    out = op_clip_edit(
        cp, src=rec.path, expected_revision=1, fields={"cast": ["Rashmika Mandanna", "Nobody Real"]}, confirmed=True
    )
    cast = out["edited"]["cast"]
    assert cast[0] == {"code": "HN26", "name": "Rashmika Mandanna", "tmdb_person_id": None}
    # Unresolvable name: visible gap, never dropped.
    assert cast[1] == {"code": "", "name": "Nobody Real", "tmdb_person_id": None}


def test_clip_edit_stale_revision_refused_with_current_values(cp):
    rec = _seed_clip(cp, movie_title="One")
    op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "Two"}, confirmed=True)

    with pytest.raises(RevisionMismatchError) as exc:
        op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "Three"}, confirmed=True)
    err = exc.value.to_dict()
    assert err["code"] == "revision_mismatch"
    assert err["current_revision"] == 2
    assert err["current_values"]["movie_title"] == "Two"
    assert err["current_values"]["revision"] == 2
    # The failed write changed nothing.
    assert cp.clip_repo.get_by_path(rec.path).movie_title == "Two"


def test_clip_edit_tampered_revision_is_clean_error(cp):
    rec = _seed_clip(cp)
    for bad in ("1", 1.0, None, True):
        with pytest.raises(Exception) as exc:
            op_clip_edit(cp, src=rec.path, expected_revision=bad, fields={"title": "X"}, confirmed=True)
        assert getattr(exc.value, "code", None) == "usage", bad


def test_clip_edit_unknown_target(cp):
    with pytest.raises(NotFoundError):
        op_clip_edit(cp, src="/tmp/p6/nope.mp4", expected_revision=1, fields={"title": "X"}, confirmed=True)
    with pytest.raises(NotFoundError):
        op_clip_edit(cp, record_id=424242, expected_revision=1, fields={"title": "X"}, confirmed=True)
    with pytest.raises(Exception) as exc:
        op_clip_edit(cp, expected_revision=1, fields={"title": "X"}, confirmed=True)
    assert exc.value.code == "usage"  # neither src nor record_id
    with pytest.raises(Exception) as exc:
        op_clip_edit(cp, src="/tmp/p6/a.mp4", record_id=1, expected_revision=1, fields={"title": "X"}, confirmed=True)
    assert exc.value.code == "usage"  # both: ambiguous


def test_clip_edit_unknown_field_rejected(cp):
    rec = _seed_clip(cp)
    with pytest.raises(Exception) as exc:
        op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"path": "/tmp/evil.mp4"}, confirmed=True)
    assert exc.value.code == "usage"
    # The identity column is not on the menu at all.
    with pytest.raises(Exception):
        op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"revision": 99}, confirmed=True)


# ---------------------------------------------------------------------------
# clip.edit — no-delete enforcement
# ---------------------------------------------------------------------------


def test_clip_edit_rejects_total_content_wipe(cp):
    rec = _seed_clip(cp, movie_title="Keep Me", year="2020", filename="keep.mp4")
    with pytest.raises(Exception) as exc:
        op_clip_edit(
            cp,
            src=rec.path,
            expected_revision=1,
            fields={"title": "", "year": "", "cast": [], "manual_name": ""},
            confirmed=True,
        )
    assert exc.value.code == "usage"
    assert "delete" in str(exc.value).lower()
    # Nothing was written.
    assert cp.clip_repo.get_by_path(rec.path).revision == 1


def test_clip_edit_allows_clearing_single_field(cp):
    """Clearing ONE field is a legitimate edit; only the full wipe is delete-shaped."""
    rec = _seed_clip(cp, movie_title="Old", year="2020")
    out = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": ""}, confirmed=True)
    assert out["edited"]["movie_title"] == ""
    assert out["edited"]["year"] == "2020"


def test_clip_edit_empty_src_rejected(cp):
    with pytest.raises(Exception) as exc:
        op_clip_edit(cp, src="  ", expected_revision=1, fields={"title": "X"}, confirmed=True)
    assert exc.value.code == "usage"


# ---------------------------------------------------------------------------
# codebook.edit
# ---------------------------------------------------------------------------


def test_codebook_edit_happy_path(cp):
    op_codebook_add(cp, name="Edit Star", code="HN901", confirmed=True)
    # Agents address entries via codebook_lookup (to_dict carries no id).
    entry = op_codebook_edit(cp, name="Edit Star", expected_revision=1, fields={"code": "TMDB555"}, confirmed=True)[
        "edited"
    ]
    assert entry["code"] == "TMDB555"
    assert entry["revision"] == 2
    assert entry["canonical_name"] == "Edit Star"


def test_codebook_edit_by_entry_id_and_rename(cp):
    added = op_codebook_add(cp, name="Rename Me", code="HN902", confirmed=True)
    from control_plane import op_codebook_lookup

    entry_id = op_codebook_lookup(cp, "Rename Me")["entries"][0]["id"]
    assert added["added"]["revision"] == 1
    out = op_codebook_edit(
        cp, entry_id=entry_id, expected_revision=1, fields={"name": "Renamed Star", "aliases": ["RS"]}, confirmed=True
    )
    assert out["edited"]["canonical_name"] == "Renamed Star"
    assert out["edited"]["aliases"] == ["RS"]
    # The resolver index was invalidated: the new name resolves immediately.
    assert cp.actress_repo.get_by_name("Renamed Star").code == "HN902"


def test_codebook_edit_stale_revision_refused(cp):
    op_codebook_add(cp, name="Stale Star", code="HN903", confirmed=True)
    op_codebook_edit(cp, name="Stale Star", expected_revision=1, fields={"code": "HN904"}, confirmed=True)
    with pytest.raises(RevisionMismatchError) as exc:
        op_codebook_edit(cp, name="Stale Star", expected_revision=1, fields={"code": "HN905"}, confirmed=True)
    err = exc.value.to_dict()
    assert err["current_revision"] == 2
    assert err["current_values"]["code"] == "HN904"


def test_codebook_edit_rejects_empty_name_and_code(cp):
    op_codebook_add(cp, name="NoDelete Star", code="HN906", confirmed=True)
    for fields in ({"name": ""}, {"name": "   "}, {"code": ""}, {"code": None}):
        with pytest.raises(Exception) as exc:
            op_codebook_edit(cp, name="NoDelete Star", expected_revision=1, fields=fields, confirmed=True)
        assert exc.value.code == "usage", fields
        assert "delete" in str(exc.value).lower()
    # Aliases MAY be legitimately emptied (optional field, not identity).
    out = op_codebook_edit(cp, name="NoDelete Star", expected_revision=1, fields={"aliases": ["X"]}, confirmed=True)
    out = op_codebook_edit(cp, name="NoDelete Star", expected_revision=2, fields={"aliases": []}, confirmed=True)
    assert out["edited"]["aliases"] == []


def test_codebook_edit_rejects_bad_code_shape_and_rename_clash(cp):
    op_codebook_add(cp, name="Shape Star", code="HN907", confirmed=True)
    op_codebook_add(cp, name="Other Star", code="HN908", confirmed=True)
    with pytest.raises(Exception) as exc:
        op_codebook_edit(cp, name="Shape Star", expected_revision=1, fields={"code": "bogus"}, confirmed=True)
    assert exc.value.code == "usage"
    with pytest.raises(Exception) as exc:
        op_codebook_edit(cp, name="Shape Star", expected_revision=1, fields={"name": "Other Star"}, confirmed=True)
    assert exc.value.code == "usage"
    assert "already exists" in str(exc.value)


def test_codebook_edit_unknown_entry(cp):
    with pytest.raises(NotFoundError):
        op_codebook_edit(cp, name="Nobody Here", expected_revision=1, fields={"code": "HN1"}, confirmed=True)
    with pytest.raises(NotFoundError):
        op_codebook_edit(cp, entry_id=424242, expected_revision=1, fields={"code": "HN1"}, confirmed=True)


# ---------------------------------------------------------------------------
# template.edit / template.add
# ---------------------------------------------------------------------------


def test_template_add_then_edit_happy_path(cp):
    added = op_template_add(cp, name="P6 Test", pattern="{movie} - {year}{ext}", confirmed=True)
    assert len(added["revision"]) == 64
    assert added["added"]["source"] == "custom"

    detail = op_templates_detail(cp)
    token = {p["name"]: p["revision"] for p in detail["presets"]}["P6 Test"]
    assert token == added["revision"]

    edited = op_template_edit(cp, name="P6 Test", expected_revision=token, pattern="{movie}{ext}", confirmed=True)
    assert edited["revision"] != token
    assert edited["revision_before"] == token
    assert (
        op_templates_detail(cp)["presets"]
        and {p["name"]: p["pattern"] for p in op_templates_detail(cp)["presets"]}["P6 Test"] == "{movie}{ext}"
    )


def test_template_add_duplicate_refused_no_overwrite(cp):
    op_template_add(cp, name="P6 Dup", pattern="{movie}", confirmed=True)
    before = op_templates_detail(cp)
    with pytest.raises(Exception) as exc:
        op_template_add(cp, name="P6 Dup", pattern="{year}", confirmed=True)
    assert exc.value.code == "usage"
    assert "already exists" in str(exc.value)
    # Factory names are taken too.
    with pytest.raises(Exception):
        op_template_add(cp, name="Canonical (Default)", pattern="{movie}", confirmed=True)
    # Nothing was overwritten.
    after = op_templates_detail(cp)
    assert before["revision"] == after["revision"]


def test_template_edit_rejects_factory_empty_pattern_and_unknown(cp):
    with pytest.raises(Exception) as exc:
        op_template_edit(cp, name="Canonical (Default)", expected_revision="a" * 64, pattern="{x}", confirmed=True)
    assert exc.value.code == "usage"
    assert "immutable" in str(exc.value)

    op_template_add(cp, name="P6 Victim", pattern="{movie}", confirmed=True)
    token = {p["name"]: p["revision"] for p in op_templates_detail(cp)["presets"]}["P6 Victim"]
    with pytest.raises(Exception) as exc:
        op_template_edit(cp, name="P6 Victim", expected_revision=token, pattern="  ", confirmed=True)
    assert exc.value.code == "usage"
    assert "delete" in str(exc.value).lower()

    with pytest.raises(NotFoundError):
        op_template_edit(cp, name="No Such Preset", expected_revision="a" * 64, pattern="{x}", confirmed=True)


def test_template_edit_stale_sha_refused_with_current_definition(cp):
    added = op_template_add(cp, name="P6 Stale", pattern="{movie}", confirmed=True)
    first = added["revision"]
    op_template_edit(cp, name="P6 Stale", expected_revision=first, pattern="{year}", confirmed=True)
    with pytest.raises(RevisionMismatchError) as exc:
        op_template_edit(cp, name="P6 Stale", expected_revision=first, pattern="{title}", confirmed=True)
    err = exc.value.to_dict()
    assert err["code"] == "revision_mismatch"
    assert err["current_values"]["pattern"] == "{year}"
    assert len(err["current_revision"]) == 64


def test_template_edit_tampered_sha_is_clean_error(cp):
    op_template_add(cp, name="P6 Tamper", pattern="{movie}", confirmed=True)
    for bad in ("zzz", "a" * 63, "a" * 65, None, 123):
        with pytest.raises(Exception) as exc:
            op_template_edit(cp, name="P6 Tamper", expected_revision=bad, pattern="{x}", confirmed=True)
        assert exc.value.code == "usage", bad


def test_template_write_never_touches_other_settings(cp):
    """The settings-abuse guard: template ops may only change custom_naming_presets."""
    from settings_store import SettingsStore

    store = SettingsStore(cp.settings_path)
    store.set("collision_strategy", "suffix")
    try:
        op_template_add(cp, name="P6 Guard", pattern="{movie}", confirmed=True)
        cfg = SettingsStore(cp.settings_path).load()
        assert cfg.collision_strategy == "suffix"
        assert cfg.active_template_preset == "Canonical (Default)"
        assert cfg.custom_naming_presets["P6 Guard"] == "{movie}"
    finally:
        store.set("collision_strategy", "ask")


# ---------------------------------------------------------------------------
# Confirm gating + read-only on every edit
# ---------------------------------------------------------------------------


def _all_edits(cp, rev_clip=1, rev_code=1, rev_tpl="a" * 64):
    rec = _seed_clip(cp, path="/tmp/p6/gate.mp4")
    op_codebook_add(cp, name="Gate Star", code="HN920", confirmed=True)
    return [
        lambda c, **kw: op_clip_edit(c, src=rec.path, expected_revision=rev_clip, fields={"title": "X"}, **kw),
        lambda c, **kw: op_codebook_edit(
            c, name="Gate Star", expected_revision=rev_code, fields={"code": "HN921"}, **kw
        ),
        lambda c, **kw: op_template_edit(c, name="nope", expected_revision=rev_tpl, pattern="{x}", **kw),
        lambda c, **kw: op_template_add(c, name="P6 Gate", pattern="{x}", **kw),
    ]


def test_every_edit_requires_confirmation(cp):
    for edit in _all_edits(cp):
        with pytest.raises(ConfirmationRequiredError) as exc:
            edit(cp)  # confirmed defaults to False
        assert exc.value.code == "confirmation_required"


def test_every_edit_disabled_in_read_only_even_when_confirmed(cp, ro_cp):
    # Seed through the writable plane; attempt through the read-only one.
    for edit in _all_edits(cp):
        with pytest.raises(ReadOnlyError) as exc:
            edit(ro_cp, confirmed=True)
        assert exc.value.code == "read_only"


def test_mcp_tools_enforce_confirm_and_read_only(cp):
    rec = _seed_clip(cp, path="/tmp/p6/mcp.mp4")
    out = json.loads(tool_clip_edit(cp, src=rec.path, expected_revision=1, title="X"))
    assert out["error"]["code"] == "confirmation_required"
    out = json.loads(tool_codebook_edit(cp, name="Nobody", expected_revision=1, code="HN1"))
    assert out["error"]["code"] == "confirmation_required"
    out = json.loads(tool_template_add(cp, name="P6 MCP", pattern="{x}"))
    assert out["error"]["code"] == "confirmation_required"
    out = json.loads(tool_template_edit(cp, name="P6 MCP", expected_revision="a" * 64, pattern="{x}"))
    assert out["error"]["code"] == "confirmation_required"
    # Read-only plane: even confirm=true is refused.
    ro = build_control_plane(data_dir=str(cp.data_dir.root), read_only=True, actor=ACTOR_MCP)
    try:
        out = json.loads(tool_template_add(ro, name="P6 RO", pattern="{x}", confirm=True))
        assert out["error"]["code"] == "read_only"
    finally:
        ro.db.close()


# ---------------------------------------------------------------------------
# Undo capture: kind="data_edit" rows with correct inverse payloads
# ---------------------------------------------------------------------------


def test_clip_edit_captures_undoable_inverse(cp):
    rec = _seed_clip(cp, movie_title="Before", year="2001", filename="before.mp4")
    out = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "After", "year": "2002"}, confirmed=True)
    row = cp.history_repo.get_data_edit(out["data_edit_id"])
    assert row is not None
    assert row.kind == "data_edit"
    assert row.operation == "clip.edit"
    assert row.actor == ACTOR_MCP
    assert row.revision_type == "int"
    assert (row.revision_before, row.revision_after) == ("1", "2")
    assert row.inverse == {"fields": {"title": "Before", "year": "2001"}}
    assert row.forward == {"fields": {"title": "After", "year": "2002"}}
    assert row.is_undone is False

    # Apply the inverse manually through the checked path: old values return.
    restored = op_clip_edit(
        cp,
        src=rec.path,
        expected_revision=int(row.revision_after),
        fields=row.inverse["fields"],
        confirmed=True,
    )
    assert restored["edited"]["movie_title"] == "Before"
    assert restored["edited"]["year"] == "2001"
    assert restored["revision"] == 3


def test_clip_edit_cast_inverse_round_trips_verbatim(cp):
    rec = _seed_clip(cp)
    out = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"cast": ["Rashmika Mandanna"]}, confirmed=True)
    row = cp.history_repo.get_data_edit(out["data_edit_id"])
    assert row.inverse == {"fields": {"cast": []}}
    restored = op_clip_edit(cp, src=rec.path, expected_revision=2, fields=row.inverse["fields"], confirmed=True)
    assert restored["edited"]["cast"] == []


def test_codebook_edit_captures_undoable_inverse(cp):
    op_codebook_add(cp, name="Undo Star", code="HN930", confirmed=True)
    out = op_codebook_edit(
        cp, name="Undo Star", expected_revision=1, fields={"code": "TMDB777", "aliases": ["US"]}, confirmed=True
    )
    row = cp.history_repo.get_data_edit(out["data_edit_id"])
    assert row.operation == "codebook.edit"
    assert row.target.startswith("codebook:")
    assert row.inverse == {"fields": {"code": "HN930", "aliases": []}}
    assert row.forward == {"fields": {"code": "TMDB777", "aliases": ["US"]}}

    restored = op_codebook_edit(
        cp,
        name="Undo Star",
        expected_revision=int(row.revision_after),
        fields=row.inverse["fields"],
        confirmed=True,
    )
    assert restored["edited"]["code"] == "HN930"
    assert restored["edited"]["aliases"] == []


def test_template_edit_captures_undoable_inverse(cp):
    added = op_template_add(cp, name="P6 Undo", pattern="{movie}", confirmed=True)
    out = op_template_edit(cp, name="P6 Undo", expected_revision=added["revision"], pattern="{year}", confirmed=True)
    row = cp.history_repo.get_data_edit(out["data_edit_id"])
    assert row.operation == "template.edit"
    assert row.revision_type == "sha256"
    assert row.inverse == {"pattern": "{movie}"}
    assert row.forward == {"pattern": "{year}"}
    assert row.target == "template:P6 Undo"

    restored = op_template_edit(
        cp, name="P6 Undo", expected_revision=row.revision_after, pattern=row.inverse["pattern"], confirmed=True
    )
    by_name = {p["name"]: p["pattern"] for p in op_templates_detail(cp)["presets"]}
    assert by_name["P6 Undo"] == "{movie}"
    assert restored["revision_before"] == row.revision_after


def test_template_add_captures_inverse_for_undo_removal(cp):
    out = op_template_add(cp, name="P6 UndoAdd", pattern="{movie}", confirmed=True)
    row = cp.history_repo.get_data_edit(out["data_edit_id"])
    assert row.operation == "template.add"
    assert row.revision_before is None  # nothing preceded it
    assert row.inverse == {"name": "P6 UndoAdd"}
    # The sanctioned removal (what Phase 7's undo will do) drops exactly it.
    from control_plane import _remove_custom_template

    _remove_custom_template(cp, row.inverse["name"])
    assert "P6 UndoAdd" not in {p["name"] for p in op_templates_detail(cp)["presets"]}


def test_capture_failure_rolls_back_edit(cp, monkeypatch):
    """Capture failure is load-bearing: ``record_data_edit`` raising must
    roll the edit back (pre-edit values in the DB) and surface a clean
    ``operational``-category error — no traceback leak, no partial write."""
    rec = _seed_clip(cp, movie_title="Before", year="2001", filename="before.mp4")

    def _boom(edit):
        raise RuntimeError("capture table exploded")

    monkeypatch.setattr(cp.history_repo, "record_data_edit", _boom)

    with pytest.raises(ControlPlaneError) as exc_info:
        op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "After"}, confirmed=True)
    err = exc_info.value
    # A clean operational-category error, not the raw RuntimeError.
    assert err.code == "operational"
    assert "Traceback" not in str(err)
    assert err.message.startswith("clip.edit: ")
    # Nothing was captured.
    assert cp.history_repo.list_data_edits() == []

    # The edit was rolled back: pre-edit values back in the DB, no partial write.
    current = cp.clip_repo.get_by_path(rec.path)
    assert current.movie_title == "Before"
    assert current.year == "2001"
    assert current.filename == "before.mp4"
    # The rollback went through the revision-checked path (edit 1->2,
    # rollback 2->3), so the revision advanced rather than resetting.
    assert current.revision == 3


# ---------------------------------------------------------------------------
# Feed: actor label + affected_json; staged-conflict event shape
# ---------------------------------------------------------------------------


def test_edits_emit_feed_events_with_affected_shapes(cp):
    rec = _seed_clip(cp, path="/tmp/p6/feed.mp4", filename="feed.mp4")
    op_codebook_add(cp, name="Feed Star", code="HN940", confirmed=True)
    op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "Fed"}, confirmed=True)
    op_codebook_edit(cp, name="Feed Star", expected_revision=1, fields={"code": "HN941"}, confirmed=True)
    op_template_add(cp, name="P6 Feed", pattern="{movie}", confirmed=True)

    events = {e.operation: e for e in cp.activity_repo.since(0)}
    assert events["clip.edit"].actor == ACTOR_MCP
    assert events["clip.edit"].affected == {"paths": ["/tmp/p6/feed.mp4"]}
    assert events["codebook.edit"].affected["codebook_ids"] == [cp.actress_repo.get_by_name("Feed Star").id]
    assert events["template.add"].affected == {"templates": ["P6 Feed"]}
    assert all(e.instance_id is None for e in events.values())  # untargeted: own data dir


def test_staged_conflict_db_updates_and_feed_fires_with_dispatcher_shape(cp):
    """The GUI may hold staged (unsaved) edits on the row: the op still
    applies to the DB and fires the feed. The Phase 4 dispatcher's rule —
    stale badge + reload toast instead of stomping in-memory edits — keys off
    the affected shape asserted here ({"paths": [...]}).

    (The badge/toast behavior itself is Phase 4's, covered by
    test_live_rescan.py; here we pin the contract between the two phases.)
    """
    from database.activity_repo import ActivityEvent  # noqa: F401  (shape pin below)

    rec = _seed_clip(cp, path="/tmp/p6/staged.mp4", movie_title="DB Title")
    # Simulate the GUI's staged edits: in-memory only, invisible to the op.
    staged_snapshot = {"staged_edits": {"/tmp/p6/staged.mp4": {"movie": "Staged Title"}}}

    out = op_clip_edit(cp, src=rec.path, expected_revision=1, fields={"title": "Agent Title"}, confirmed=True)
    # DB updated despite the staged edits.
    assert cp.clip_repo.get_by_path(rec.path).movie_title == "Agent Title"
    assert out["revision"] == 2
    # Feed fired with exactly the shape Phase 4's _dispatch_event reads:
    # affected["paths"] as a list of the touched clip paths.
    event = cp.activity_repo.since(0)[-1]
    assert event.operation == "clip.edit"
    assert isinstance(event.affected.get("paths"), list)
    assert event.affected["paths"] == ["/tmp/p6/staged.mp4"]
    # The staged edits were never consulted nor clobbered by the op.
    assert staged_snapshot["staged_edits"]["/tmp/p6/staged.mp4"]["movie"] == "Staged Title"


def test_targeted_edit_lands_in_target_instance_feed(two_data_dirs, instance_b):
    cp, dir_a, dir_b = two_data_dirs
    _seed_clip(cp, path="/tmp/p6/a.mp4")
    # Seed dir_b too, so the targeted edit has something to hit there.
    cp_b = build_control_plane(data_dir=str(dir_b), actor=ACTOR_MCP)
    try:
        _seed_clip(cp_b, path="/tmp/p6/b.mp4", movie_title="B")
    finally:
        cp_b.db.close()

    out = op_clip_edit(
        cp,
        src="/tmp/p6/b.mp4",
        expected_revision=1,
        fields={"title": "B2"},
        confirmed=True,
        instance_id=instance_b,
    )
    assert out["revision"] == 2

    cp_b2 = build_control_plane(data_dir=str(dir_b), actor=ACTOR_MCP)
    try:
        events = cp_b2.activity_repo.since(0)
        assert [e.operation for e in events] == ["clip.edit"]
        assert events[0].instance_id == instance_b
        assert events[0].affected == {"paths": ["/tmp/p6/b.mp4"]}
        # The caller's own feed is untouched.
        assert cp.activity_repo.since(0) == []
    finally:
        cp_b2.db.close()


def test_edits_reject_unknown_instance_id(cp):
    rec = _seed_clip(cp, path="/tmp/p6/a.mp4")
    with pytest.raises(NotFoundError):
        op_clip_edit(
            cp,
            src=rec.path,
            expected_revision=1,
            fields={"title": "X"},
            confirmed=True,
            instance_id="no-such-instance",
        )
    with pytest.raises(NotFoundError):
        op_template_add(cp, name="P6 X", pattern="{x}", confirmed=True, instance_id="no-such-instance")


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------


def test_cli_clips_list_and_clip_edit_round_trip(cp, tmp_path, monkeypatch):
    from cli.__main__ import main as cli_main

    monkeypatch.setenv("CLIP_RENAMER_DATA_DIR", str(cp.data_dir.root))
    _seed_clip(cp, path="/tmp/p6/cli.mp4", movie_title="CLI Old")
    assert cli_main(["clips-list", "--path-filter", "/tmp/p6"]) == 0
    assert (
        cli_main(
            ["clip", "edit", "--src", "/tmp/p6/cli.mp4", "--set", "title=CLI New", "--expected-revision", "1", "--yes"]
        )
        == 0
    )
    assert cp.clip_repo.get_by_path("/tmp/p6/cli.mp4").movie_title == "CLI New"
    # Stale revision -> exit 2 (refusal), JSON error on stderr.
    assert (
        cli_main(["clip", "edit", "--src", "/tmp/p6/cli.mp4", "--set", "title=X", "--expected-revision", "1", "--yes"])
        == 2
    )


def test_cli_clip_enrich_alias_proposes_then_applies(cp, monkeypatch, capsys):
    from cli.__main__ import main as cli_main

    monkeypatch.setenv("CLIP_RENAMER_DATA_DIR", str(cp.data_dir.root))
    record = _seed_clip(cp, path="/tmp/p6/enrich.mp4", movie_title="")

    assert (
        cli_main(
            [
                "--read-only",
                "clip-enrich",
                "--record-id",
                str(record.record_id),
                "--override",
                "title=CLI Enriched",
                "--pretty",
            ]
        )
        == 0
    )
    proposal = json.loads(capsys.readouterr().out)
    assert proposal["applied"] is False
    assert proposal["proposals"][0]["status"] == "ready"
    assert proposal["proposals"][0]["accepted_fields"] == ["title"]
    assert cp.clip_repo.get_by_path(record.path).movie_title == ""

    assert (
        cli_main(
            [
                "clip",
                "enrich",
                "--record-id",
                str(record.record_id),
                "--override",
                "title=CLI Enriched",
                "--apply",
            ]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "confirmation_required"
    assert cp.clip_repo.get_by_path(record.path).revision == record.revision

    assert (
        cli_main(
            [
                "clip",
                "enrich",
                "--record-id",
                str(record.record_id),
                "--override",
                "title=CLI Enriched",
                "--apply",
                "--yes",
                "--pretty",
            ]
        )
        == 0
    )
    applied = json.loads(capsys.readouterr().out)
    assert applied["applied_count"] == 1
    assert applied["results"][0]["status"] == "applied"
    assert cp.clip_repo.get_by_path(record.path).movie_title == "CLI Enriched"


def test_cli_clip_list_and_get_round_trip(cp, monkeypatch, capsys):
    from cli.__main__ import main as cli_main

    monkeypatch.setenv("CLIP_RENAMER_DATA_DIR", str(cp.data_dir.root))
    record = _seed_clip(cp, path="/tmp/p6/cli-get.mp4", movie_title="CLI Get")

    assert cli_main(["clip", "list", "--path-filter", "/tmp/p6/cli-get", "--pretty"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["clips"][0]["clip_id"] == record.clip_id

    assert cli_main(["clip", "get", "--clip-id", record.clip_id, "--pretty"]) == 0
    assert json.loads(capsys.readouterr().out)["clip"]["path"] == record.path

    assert cli_main(["--read-only", "clip", "get", "--path", record.path, "--pretty"]) == 0
    assert json.loads(capsys.readouterr().out)["clip"]["clip_id"] == record.clip_id

    # The backward-compatible alias stays on the same contract.
    assert cli_main(["clips-list", "--path-filter", "/tmp/p6/cli-get"]) == 0
    assert json.loads(capsys.readouterr().out)["clips"][0]["clip_id"] == record.clip_id

    # A valid but unknown ID is a clean refusal (exit 2), not a crash.
    assert cli_main(["clip", "get", "--clip-id", "cr_1111111111"]) == 2
    error = json.loads(capsys.readouterr().err)
    assert error["error"]["code"] == "not_found"


def test_cli_codebook_edit_and_template_verbs(cp, tmp_path, monkeypatch):
    from cli.__main__ import main as cli_main

    monkeypatch.setenv("CLIP_RENAMER_DATA_DIR", str(cp.data_dir.root))
    op_codebook_add(cp, name="CLI Star", code="HN950", confirmed=True)
    assert (
        cli_main(
            ["codebook", "edit", "--name", "CLI Star", "--set", "code=TMDB950", "--expected-revision", "1", "--yes"]
        )
        == 0
    )
    assert cp.actress_repo.get_by_name("CLI Star").code == "TMDB950"
    # Missing --yes -> exit 2.
    assert cli_main(["codebook", "edit", "--name", "CLI Star", "--set", "code=HN950", "--expected-revision", "2"]) == 2

    assert cli_main(["template", "add", "--name", "P6 CLI", "--pattern", "{movie}", "--yes"]) == 0
    token = {p["name"]: p["revision"] for p in op_templates_detail(cp)["presets"]}["P6 CLI"]
    assert (
        cli_main(["template", "edit", "--name", "P6 CLI", "--pattern", "{year}", "--expected-revision", token, "--yes"])
        == 0
    )
    # Duplicate add -> exit 2, no overwrite.
    assert cli_main(["template", "add", "--name", "P6 CLI", "--pattern", "{x}", "--yes"]) == 2

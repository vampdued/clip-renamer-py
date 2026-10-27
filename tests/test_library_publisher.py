"""Library publisher: Clip Records -> V.FaP's catalogue.sqlite (#21, #22).

The publisher is the producer side of the Clip ID contract: it projects the
operational Clip Record into the library catalogue idempotently, adopting
legacy path-only scenes and refusing path conflicts, and it never fails a
rename — failures are recorded as activity and returned, not raised.

#22 completes the projection: cast upserted by TMDB person ID then name with
the scene's Clip Cast Assignment replaced, the TMDB movie link written or
updated when a movie ID is known (no scene link is ever deleted), same-file
copies marked duplicate_pending against the oldest scene, and the missing
marker following the file.
"""

import json
import logging
import os
import sqlite3
from typing import Any, Optional

import pytest

import clip_identity
import library_publisher
from cli.__main__ import main as cli_main
from clip_mcp.server import tool_clip_backfill, tool_clip_publish
from control_plane import (
    ACTOR_MCP,
    ConfirmationRequiredError,
    ControlPlaneError,
    NotFoundError,
    ReadOnlyError,
    build_control_plane,
    op_clip_backfill,
    op_clip_publish,
    op_execute,
    op_plan,
    op_undo,
)
from database.clip_repo import CastMember, ClipRecordModel
from library_publisher import (
    PublishResult,
    publish_record_best_effort,
    inspect_publish_conflicts,
    PublishPreflightReport,
    LibraryPublishError,
)

logger = logging.getLogger(__name__)


def _auto_publish_record(clip_repo: Any, library_path: Any, path: str) -> Optional[PublishResult]:
    """Test-only helper (moved from library_publisher per F-015).

    Best-effort publish of one clip for callers holding a ClipRepository.
    Returns None when no library is configured or no Clip Record exists for
    the path; never raises. Production code uses publish_record_best_effort.
    """
    if not (str(library_path or "").strip()):
        return None
    try:
        record = clip_repo.get_by_path(path)
    except Exception as exc:
        logger.debug("Auto-publish skipped for %s: %s", path, exc)
        return None
    if record is None:
        return None
    return publish_record_best_effort(record, library_path)


#: The library schema the publisher writes: titles plus the scenes table with
#: V.FaP's 0002_clip_identity columns, and the actresses / scene_cast /
#: scene_links tables the #22 projection writes to (DDL mirrors V.FaP's
#: migrate_baseline + migrate_clip_identity at v-fap@56929c3).
LIBRARY_SCHEMA = """
CREATE TABLE titles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    year INTEGER,
    tmdb_id INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(name, year)
);
CREATE TABLE scenes (
    id INTEGER PRIMARY KEY,
    title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'scene',
    video_path TEXT NOT NULL DEFAULT '',
    sort INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    clip_id TEXT,
    original_filename TEXT,
    current_filename TEXT,
    size_bytes INTEGER,
    mtime INTEGER,
    resolution TEXT,
    source TEXT,
    media_format TEXT,
    duration REAL,
    last_seen_at INTEGER,
    missing_since INTEGER,
    duplicate_pending INTEGER NOT NULL DEFAULT 0,
    duplicate_of INTEGER REFERENCES scenes(id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX idx_scenes_clip_id ON scenes(clip_id) WHERE clip_id IS NOT NULL;
CREATE TABLE actresses (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    tmdb_id INTEGER,
    profile_path TEXT,
    biography TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE scene_cast (
    scene_id INTEGER NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    actress_id INTEGER NOT NULL REFERENCES actresses(id) ON DELETE CASCADE,
    PRIMARY KEY (scene_id, actress_id)
);
CREATE TABLE scene_links (
    id INTEGER PRIMARY KEY,
    scene_id INTEGER NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    url TEXT NOT NULL,
    label TEXT,
    created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX idx_scene_links_unique ON scene_links(scene_id, kind, url);
"""


def make_plane(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return build_control_plane(data_dir=str(data), actor=ACTOR_MCP)


def make_record(plane, path, movie_title="Test Movie", year="2022", cast=None, tmdb_movie_id=None):
    return plane.clip_repo.upsert(
        ClipRecordModel(
            path=str(path),
            original_path=str(path) + ".orig",
            filename=os.path.basename(str(path)),
            movie_title=movie_title,
            year=year,
            tmdb_movie_id=tmdb_movie_id,
            resolution="1080p",
            source="WEB-DL",
            cast=list(cast or []),
            size_bytes=1234,
            mtime=1700000000,
        )
    )


def make_cast_member(code="", name="", tmdb_person_id=None):
    return CastMember(code=code, name=name, tmdb_person_id=tmdb_person_id)


def make_library(tmp_path, name="catalogue.sqlite"):
    lib = tmp_path / name
    conn = sqlite3.connect(str(lib))
    try:
        conn.executescript(LIBRARY_SCHEMA)
        conn.commit()
    finally:
        conn.close()
    return str(lib)


def library_counts(lib):
    conn = sqlite3.connect(lib)
    try:
        titles = conn.execute("SELECT COUNT(*) FROM titles").fetchone()[0]
        scenes = conn.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]
        return titles, scenes
    finally:
        conn.close()


def library_scene(lib, clip_id):
    conn = sqlite3.connect(lib)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM scenes WHERE clip_id = ?", (clip_id,)).fetchone()
    finally:
        conn.close()


# ---------------------------------------------------------------- publish ---


def test_publish_creates_one_title_and_one_scene(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is True
    assert result["reason"] == "published"
    assert result["created_title"] is True
    assert result["created_scene"] is True
    assert result["adopted_legacy"] is False
    assert library_counts(lib) == (1, 1)
    scene = library_scene(lib, record.clip_id)
    assert scene is not None
    assert scene["video_path"] == record.path
    assert scene["current_filename"] == "clip.mp4"
    assert scene["size_bytes"] == 1234
    assert scene["mtime"] == 1700000000
    title_id = scene["title_id"]
    conn = sqlite3.connect(lib)
    try:
        title = conn.execute("SELECT name, year FROM titles WHERE id = ?", (title_id,)).fetchone()
    finally:
        conn.close()
    assert title == ("Test Movie", 2022)


def test_publish_twice_is_idempotent(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    first = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)
    second = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert first["published"] and second["published"]
    assert first["scene_id"] == second["scene_id"]
    assert first["title_id"] == second["title_id"]
    assert second["created_title"] is False
    assert second["created_scene"] is False
    assert library_counts(lib) == (1, 1)


def test_publish_two_clips_share_one_title(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    first = make_record(plane, tmp_path / "a.mp4")
    second = make_record(plane, tmp_path / "b.mp4")

    op_clip_publish(plane, clip_id=first.clip_id, library_path=lib, confirmed=True)
    op_clip_publish(plane, clip_id=second.clip_id, library_path=lib, confirmed=True)

    assert library_counts(lib) == (1, 2)


def test_publish_matches_title_by_tmdb_id_first(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    library_execute(
        lib,
        "INSERT INTO titles (name, year, tmdb_id, created_at, updated_at) VALUES (?, ?, ?, 1, 1)",
        ("Library Title", 1999, 550),
    )
    expected_title_id = library_query(lib, "SELECT id FROM titles")[0]["id"]
    record = make_record(
        plane,
        tmp_path / "clip.mp4",
        movie_title="Producer Title",
        year="2022",
        tmdb_movie_id=550,
    )

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is True
    assert result["title_id"] == expected_title_id
    assert result["created_title"] is False
    assert library_counts(lib) == (1, 1)
    # The TMDB ID won over the producer's spelling and year: the title row is
    # shared, not duplicated.
    rows = library_query(lib, "SELECT id, name, year, tmdb_id FROM titles")
    assert rows == [{"id": expected_title_id, "name": "Library Title", "year": 1999, "tmdb_id": 550}]


def test_publish_name_year_match_adopts_missing_tmdb_id(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    library_execute(
        lib,
        "INSERT INTO titles (name, year, tmdb_id, created_at, updated_at) VALUES (?, ?, NULL, 1, 1)",
        ("Test Movie", 2022),
    )
    record = make_record(plane, tmp_path / "clip.mp4", tmdb_movie_id=777)

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is True
    assert result["created_title"] is False
    rows = library_query(lib, "SELECT name, year, tmdb_id FROM titles")
    assert rows == [{"name": "Test Movie", "year": 2022, "tmdb_id": 777}]


def test_publish_name_year_match_never_overwrites_a_different_tmdb_id(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    library_execute(
        lib,
        "INSERT INTO titles (name, year, tmdb_id, created_at, updated_at) VALUES (?, ?, ?, 1, 1)",
        ("Test Movie", 2022, 111),
    )
    record = make_record(plane, tmp_path / "clip.mp4", tmdb_movie_id=222)

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is True
    rows = library_query(lib, "SELECT name, year, tmdb_id FROM titles")
    assert rows == [{"name": "Test Movie", "year": 2022, "tmdb_id": 111}]


def test_publish_adopts_legacy_scene_by_video_path(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    conn = sqlite3.connect(lib)
    try:
        conn.execute(
            "INSERT INTO titles (name, year, created_at, updated_at) VALUES (?, ?, 1, 1)",
            ("Test Movie", 2022),
        )
        title_id = conn.execute("SELECT id FROM titles").fetchone()[0]
        cursor = conn.execute(
            """INSERT INTO scenes
               (title_id, title, type, video_path, sort, created_at, updated_at,
                clip_id, original_filename, current_filename, size_bytes, mtime)
               VALUES (?, ?, 'scene', ?, 0, 1, 1, NULL, 'old.mp4', 'old.mp4', 10, 20)""",
            (title_id, "Test Movie", record.path),
        )
        legacy_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is True
    assert result["adopted_legacy"] is True
    assert result["scene_id"] == legacy_id
    assert library_counts(lib) == (1, 1)
    scene = library_scene(lib, record.clip_id)
    assert scene is not None
    assert scene["id"] == legacy_id
    assert scene["current_filename"] == "clip.mp4"
    # The legacy original filename is kept, not overwritten.
    assert scene["original_filename"] == "old.mp4"


def test_publish_skips_path_conflict_with_different_clip_id(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")
    other_id = clip_identity.mint_clip_id()
    assert other_id != record.clip_id

    conn = sqlite3.connect(lib)
    try:
        conn.execute(
            "INSERT INTO titles (name, year, created_at, updated_at) VALUES (?, ?, 1, 1)",
            ("Other Movie", 2020),
        )
        title_id = conn.execute("SELECT id FROM titles").fetchone()[0]
        cursor = conn.execute(
            """INSERT INTO scenes
               (title_id, title, type, video_path, sort, created_at, updated_at, clip_id)
               VALUES (?, ?, 'scene', ?, 0, 1, 1, ?)""",
            (title_id, "Other Movie", record.path, other_id),
        )
        other_scene_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is False
    assert result["reason"] == "conflict"
    assert result["conflict_clip_id"] == other_id
    assert result["scene_id"] == other_scene_id
    # The other clip's row is untouched and nothing is written for the loser:
    # no merge, no overwrite, not even a title row.
    assert library_scene(lib, record.clip_id) is None
    assert library_counts(lib) == (1, 1)
    conn = sqlite3.connect(lib)
    try:
        row = conn.execute("SELECT clip_id FROM scenes WHERE id = ?", (other_scene_id,)).fetchone()
    finally:
        conn.close()
    assert row[0] == other_id


def test_publish_conflicts_when_record_scene_would_overwrite_another_id_path(tmp_path):
    """A scene found by Clip ID must not move onto a path owned by another ID."""
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")
    other_id = clip_identity.mint_clip_id()
    old_path = str(tmp_path / "old.mp4")

    conn = sqlite3.connect(lib)
    try:
        conn.execute(
            "INSERT INTO titles (name, year, created_at, updated_at) VALUES (?, ?, 1, 1)",
            ("Test Movie", 2022),
        )
        title_id = conn.execute("SELECT id FROM titles").fetchone()[0]
        conn.execute(
            """INSERT INTO scenes
               (title_id, title, type, video_path, sort, created_at, updated_at, clip_id)
               VALUES (?, ?, 'scene', ?, 0, 1, 1, ?)""",
            (title_id, "Test Movie", old_path, record.clip_id),
        )
        cursor = conn.execute(
            """INSERT INTO scenes
               (title_id, title, type, video_path, sort, created_at, updated_at, clip_id)
               VALUES (?, ?, 'scene', ?, 0, 2, 2, ?)""",
            (title_id, "Other Movie", record.path, other_id),
        )
        other_scene_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is False
    assert result["reason"] == "conflict"
    assert result["conflict_clip_id"] == other_id
    assert result["scene_id"] == other_scene_id
    # The record's scene stays where it was; the other clip's path is not taken.
    scene = library_scene(lib, record.clip_id)
    assert scene is not None
    assert scene["video_path"] == old_path
    assert library_counts(lib) == (1, 2)


def test_publish_conflicts_on_garbage_clip_id_instead_of_adopting(tmp_path):
    """A legacy row carrying a malformed ID is another clip's broken row, not an
    adoptable legacy row: it must be skipped, never silently overwritten."""
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    conn = sqlite3.connect(lib)
    try:
        conn.execute(
            "INSERT INTO titles (name, year, created_at, updated_at) VALUES (?, ?, 1, 1)",
            ("Test Movie", 2022),
        )
        title_id = conn.execute("SELECT id FROM titles").fetchone()[0]
        conn.execute(
            """INSERT INTO scenes
               (title_id, title, type, video_path, sort, created_at, updated_at, clip_id)
               VALUES (?, ?, 'scene', ?, 0, 1, 1, 'not-a-clip-id')""",
            (title_id, "Test Movie", record.path),
        )
        conn.commit()
    finally:
        conn.close()

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is False
    assert result["reason"] == "conflict"
    assert result["conflict_clip_id"] == "not-a-clip-id"
    assert library_scene(lib, record.clip_id) is None
    assert library_counts(lib) == (1, 1)


def test_publish_matches_clip_id_case_insensitively(tmp_path):
    """A scene stored with a non-canonical case still resolves by Clip ID and is
    updated in place, never duplicated."""
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    conn = sqlite3.connect(lib)
    try:
        conn.execute(
            "INSERT INTO titles (name, year, created_at, updated_at) VALUES (?, ?, 1, 1)",
            ("Test Movie", 2022),
        )
        title_id = conn.execute("SELECT id FROM titles").fetchone()[0]
        cursor = conn.execute(
            """INSERT INTO scenes
               (title_id, title, type, video_path, sort, created_at, updated_at, clip_id)
               VALUES (?, ?, 'scene', ?, 0, 1, 1, ?)""",
            (title_id, "Test Movie", record.path, record.clip_id.upper()),
        )
        upper_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is True
    assert result["scene_id"] == upper_id
    assert library_counts(lib) == (1, 1)


def test_publish_without_library_path_is_a_noop(tmp_path):
    plane = make_plane(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    for library_path in (None, "", "   "):
        result = op_clip_publish(plane, clip_id=record.clip_id, library_path=library_path, confirmed=True)
        assert result["published"] is False
        assert result["reason"] == "no_library_configured"
    # The no-op writes nothing anywhere, not even the activity feed.
    assert plane.activity_repo.since(0) == []


def test_publish_refuses_a_pre_clip_id_schema(tmp_path):
    plane = make_plane(tmp_path)
    lib = str(tmp_path / "old.sqlite")
    conn = sqlite3.connect(lib)
    try:
        conn.execute("CREATE TABLE titles (id INTEGER PRIMARY KEY, name TEXT NOT NULL, year INTEGER)")
        conn.execute(
            "CREATE TABLE scenes (id INTEGER PRIMARY KEY, title_id INTEGER NOT NULL, "
            "title TEXT NOT NULL, video_path TEXT NOT NULL)"
        )
        conn.execute("CREATE TABLE actresses (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)")
        conn.execute("CREATE TABLE scene_cast (scene_id INTEGER NOT NULL, actress_id INTEGER NOT NULL)")
        conn.execute(
            "CREATE TABLE scene_links (id INTEGER PRIMARY KEY, scene_id INTEGER NOT NULL, "
            "kind TEXT NOT NULL, url TEXT NOT NULL)"
        )
        conn.commit()
    finally:
        conn.close()
    record = make_record(plane, tmp_path / "clip.mp4")

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is False
    assert result["reason"] == "error"
    assert "too old" in result["error"]
    events = plane.activity_repo.since(0)
    assert len(events) == 1
    assert events[0].operation == "clip.publish"
    assert "too old" in events[0].summary


def test_publish_failure_is_logged_and_never_raises(tmp_path):
    plane = make_plane(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")
    # A directory is not a catalogue: sqlite cannot open it.
    not_a_db = tmp_path / "not-a-db"
    not_a_db.mkdir()

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=str(not_a_db), confirmed=True)

    assert result["published"] is False
    assert result["reason"] == "error"
    assert result["error"]
    events = plane.activity_repo.since(0)
    assert len(events) == 1
    assert events[0].operation == "clip.publish"
    assert "failed" in events[0].summary.lower()


def test_publish_records_success_in_the_activity_feed(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    op_clip_publish(plane, path=record.path, library_path=lib, confirmed=True)

    events = plane.activity_repo.since(0)
    assert len(events) == 1
    assert events[0].operation == "clip.publish"
    assert record.clip_id in events[0].summary


# ------------------------------------------------------------- safety ---


def test_publish_requires_confirmation(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")
    with pytest.raises(ConfirmationRequiredError):
        op_clip_publish(plane, clip_id=record.clip_id, library_path=lib)


def test_publish_blocked_in_read_only(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP, read_only=True)
    record = make_record(plane, tmp_path / "clip.mp4")
    lib = make_library(tmp_path)
    with pytest.raises(ReadOnlyError):
        op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)


def test_publish_rejects_ambiguous_addressing(tmp_path):
    plane = make_plane(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")
    with pytest.raises(ControlPlaneError):
        op_clip_publish(plane, clip_id=record.clip_id, path=record.path, confirmed=True)
    with pytest.raises(ControlPlaneError):
        op_clip_publish(plane, confirmed=True)


def test_publish_rejects_a_malformed_clip_id(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(ControlPlaneError):
        op_clip_publish(plane, clip_id="not-a-clip-id", confirmed=True)


def test_publish_unknown_clip_raises_not_found(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(NotFoundError):
        op_clip_publish(plane, clip_id=clip_identity.mint_clip_id(), confirmed=True)


def test_publish_by_path_resolves_the_record(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    result = op_clip_publish(plane, path=record.path, library_path=lib, confirmed=True)

    assert result["published"] is True
    assert result["clip_id"] == record.clip_id


def test_publish_all_publishes_every_record_and_summarizes(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    one = make_record(plane, tmp_path / "one.mp4")
    two = make_record(plane, tmp_path / "two.mp4")

    result = op_clip_publish(plane, all_clips=True, library_path=lib, confirmed=True)

    assert result["all_clips"] is True
    assert result["total"] == 2
    assert result["published"] == 2
    assert result["conflicts"] == 0
    assert result["errors"] == 0
    assert {entry["clip_id"] for entry in result["results"]} == {one.clip_id, two.clip_id}
    assert library_counts(lib) == (1, 2)
    # One summary activity event, not one per record.
    events = plane.activity_repo.since(0)
    assert len(events) == 1
    assert events[0].operation == "clip.publish"
    assert "2 published" in events[0].summary
    assert events[0].details["all_clips"] is True
    assert set(events[0].affected["clip_ids"]) == {one.clip_id, two.clip_id}


def test_publish_all_without_library_is_a_noop(tmp_path):
    plane = make_plane(tmp_path)
    make_record(plane, tmp_path / "one.mp4")
    make_record(plane, tmp_path / "two.mp4")

    result = op_clip_publish(plane, all_clips=True, library_path=None, confirmed=True)

    assert result["all_clips"] is True
    assert result["reason"] == "no_library_configured"
    assert result["total"] == 2
    assert result["published"] == 0
    assert result["results"] == []
    assert plane.activity_repo.since(0) == []


def test_publish_all_rejects_a_single_record_selector(tmp_path):
    plane = make_plane(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")
    with pytest.raises(ControlPlaneError):
        op_clip_publish(plane, all_clips=True, clip_id=record.clip_id, confirmed=True)
    with pytest.raises(ControlPlaneError):
        op_clip_publish(plane, all_clips=True, path=record.path, confirmed=True)


# ----------------------------------------------------------------- CLI ---


def run_cli(argv, capsys):
    code = cli_main(argv)
    out = capsys.readouterr()
    try:
        payload = json.loads(out.out) if out.out.strip() else None
    except json.JSONDecodeError:
        payload = None
    return code, payload, out.err


def test_cli_publish_needs_yes(tmp_path, capsys):
    clips = tmp_path / "clips"
    clips.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    lib = make_library(tmp_path)

    code, _, err = run_cli(
        ["--data-dir", str(data), "clip", "publish", "--clip-id", clip_identity.mint_clip_id(), "--library", lib],
        capsys,
    )
    assert code == 2
    assert json.loads(err)["error"]["code"] == "confirmation_required"


def test_cli_publish_round_trip(tmp_path, capsys):
    clips = tmp_path / "clips"
    clips.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    lib = make_library(tmp_path)
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    src = clips / "clip.mp4"
    src.write_bytes(b"\x00" * 64)
    record = make_record(plane, src)

    code, payload, _ = run_cli(
        ["--data-dir", str(data), "clip", "publish", "--clip-id", record.clip_id, "--library", lib, "--yes"],
        capsys,
    )
    assert code == 0
    assert payload["published"] is True
    assert payload["clip_id"] == record.clip_id
    assert library_counts(lib) == (1, 1)


def test_cli_publish_all_round_trip(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    lib = make_library(tmp_path)
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    one = make_record(plane, tmp_path / "one.mp4")
    two = make_record(plane, tmp_path / "two.mp4")

    code, payload, _ = run_cli(
        ["--data-dir", str(data), "clip", "publish", "--all", "--library", lib, "--yes"],
        capsys,
    )

    assert code == 0
    assert payload["all_clips"] is True
    assert payload["published"] == 2
    assert {entry["clip_id"] for entry in payload["results"]} == {one.clip_id, two.clip_id}
    assert library_counts(lib) == (1, 2)


def test_cli_publish_without_library_is_a_noop(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"\x00" * 64)
    record = make_record(plane, src)

    code, payload, _ = run_cli(
        ["--data-dir", str(data), "clip", "publish", "--clip-id", record.clip_id, "--yes"],
        capsys,
    )
    assert code == 0
    assert payload["published"] is False
    assert payload["reason"] == "no_library_configured"


# ----------------------------------------------------------------- MCP ---


def test_mcp_publish_tool_round_trip(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"\x00" * 64)
    record = make_record(plane, src)

    payload = json.loads(tool_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirm=True))

    assert "error" not in payload
    assert payload["published"] is True
    assert payload["clip_id"] == record.clip_id


def test_mcp_publish_tool_all_round_trip(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    one = make_record(plane, tmp_path / "one.mp4")
    two = make_record(plane, tmp_path / "two.mp4")

    payload = json.loads(tool_clip_publish(plane, all_clips=True, library_path=lib, confirm=True))

    assert "error" not in payload
    assert payload["all_clips"] is True
    assert payload["published"] == 2
    assert {entry["clip_id"] for entry in payload["results"]} == {one.clip_id, two.clip_id}


def test_mcp_publish_tool_requires_confirm(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    payload = json.loads(tool_clip_publish(plane, clip_id=record.clip_id, library_path=lib))

    assert payload["error"]["code"] == "confirmation_required"


def test_mcp_publish_tool_blocked_in_read_only(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP, read_only=True)
    record = make_record(plane, tmp_path / "clip.mp4")
    lib = make_library(tmp_path)

    payload = json.loads(tool_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirm=True))

    assert payload["error"]["code"] == "read_only"


def test_publisher_module_is_importable_without_qt():
    assert library_publisher.LibraryPublishError is not None
    assert callable(library_publisher.publish_clip_record)


# ---------------------------------------------------------------------------
# #22: cast, links, duplicates, and missing state
# ---------------------------------------------------------------------------


def library_query(lib, sql, args=()):
    conn = sqlite3.connect(str(lib))
    try:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def library_execute(lib, sql, args=()):
    conn = sqlite3.connect(str(lib))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def test_cast_upsert_prefers_tmdb_person_id_over_name(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    library_execute(
        lib,
        "INSERT INTO actresses (name, tmdb_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
        ("Catalogue Name", 4242, 1, 1),
    )
    record = make_record(
        plane,
        tmp_path / "clip.mp4",
        cast=[make_cast_member(code="HN1", name="Wrong Name", tmdb_person_id=4242)],
    )

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["published"] is True
    assert result["cast_count"] == 1
    # The TMDB hit wins: no new actress row, and the scene points at the
    # existing one despite the different name.
    assert library_query(lib, "SELECT COUNT(*) AS n FROM actresses")[0]["n"] == 1
    cast = library_query(lib, "SELECT actress_id FROM scene_cast WHERE scene_id = ?", (result["scene_id"],))
    assert [row["actress_id"] for row in cast] == [1]


def test_cast_upsert_by_name_adopts_tmdb_id(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    library_execute(
        lib,
        "INSERT INTO actresses (name, tmdb_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
        ("Pooja Hegde", None, 1, 1),
    )
    record = make_record(
        plane,
        tmp_path / "clip.mp4",
        cast=[make_cast_member(code="HN7", name="Pooja Hegde", tmdb_person_id=987)],
    )

    op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    rows = library_query(lib, "SELECT id, tmdb_id FROM actresses")
    assert len(rows) == 1
    assert rows[0]["tmdb_id"] == 987


def test_cast_upsert_by_name_never_overwrites_a_different_tmdb_id(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    library_execute(
        lib,
        "INSERT INTO actresses (name, tmdb_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
        ("Pooja Hegde", 111, 1, 1),
    )
    record = make_record(
        plane,
        tmp_path / "clip.mp4",
        cast=[make_cast_member(code="HN7", name="Pooja Hegde", tmdb_person_id=222)],
    )

    op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    rows = library_query(lib, "SELECT id, tmdb_id FROM actresses")
    assert len(rows) == 1
    assert rows[0]["tmdb_id"] == 111  # two identities are never merged


def test_scene_cast_matches_the_producers_set(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(
        plane,
        tmp_path / "clip.mp4",
        cast=[
            make_cast_member(code="HN1", name="Actress One", tmdb_person_id=1),
            make_cast_member(code="HN2", name="Actress Two", tmdb_person_id=2),
        ],
    )
    first = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)
    assert first["cast_count"] == 2

    # Re-resolve with a different cast: the junction is replaced, not appended.
    plane.clip_repo.upsert(
        ClipRecordModel(
            path=record.path,
            clip_id=record.clip_id,
            original_path=record.original_path,
            filename=record.filename,
            movie_title=record.movie_title,
            year=record.year,
            cast=[make_cast_member(code="HN3", name="Actress Three", tmdb_person_id=3)],
            size_bytes=record.size_bytes,
            mtime=record.mtime,
        )
    )
    second = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert second["cast_count"] == 1
    names = library_query(
        lib,
        "SELECT a.name FROM scene_cast sc JOIN actresses a ON a.id = sc.actress_id "
        "WHERE sc.scene_id = ? ORDER BY a.name",
        (second["scene_id"],),
    )
    assert [row["name"] for row in names] == ["Actress Three"]


def test_tmdb_link_written_when_movie_id_known(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4", tmdb_movie_id=550)

    result = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert result["tmdb_linked"] is True
    links = library_query(lib, "SELECT kind, url, label FROM scene_links WHERE scene_id = ?", (result["scene_id"],))
    assert links == [{"kind": "tmdb", "url": "https://www.themoviedb.org/movie/550", "label": "Test Movie"}]
    # Re-publishing is idempotent: still exactly one TMDB link.
    op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)
    assert library_query(lib, "SELECT COUNT(*) AS n FROM scene_links")[0]["n"] == 1


def test_manual_links_are_never_touched(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4", tmdb_movie_id=550)
    first = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    library_execute(
        lib,
        "INSERT INTO scene_links (scene_id, kind, url, label, created_at) VALUES (?, ?, ?, ?, ?)",
        (first["scene_id"], "official", "https://example.com/official", "Official site", 1),
    )

    # A later publish without a movie ID writes no TMDB link and deletes
    # nothing: both the publisher's earlier link and the manual link survive.
    plane.clip_repo.upsert(
        ClipRecordModel(
            path=record.path,
            clip_id=record.clip_id,
            original_path=record.original_path,
            filename=record.filename,
            movie_title=record.movie_title,
            year=record.year,
            cast=[],
            size_bytes=record.size_bytes,
            mtime=record.mtime,
        )
    )
    second = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert second["tmdb_linked"] is False
    links = library_query(
        lib, "SELECT kind, url FROM scene_links WHERE scene_id = ? ORDER BY kind, url", (second["scene_id"],)
    )
    assert links == [
        {"kind": "official", "url": "https://example.com/official"},
        {"kind": "tmdb", "url": "https://www.themoviedb.org/movie/550"},
    ]


def test_changed_movie_adds_link_without_deleting_the_old_one(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4", tmdb_movie_id=550)
    first = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    plane.clip_repo.upsert(
        ClipRecordModel(
            path=record.path,
            clip_id=record.clip_id,
            original_path=record.original_path,
            filename=record.filename,
            movie_title=record.movie_title,
            year=record.year,
            tmdb_movie_id=551,
            cast=[],
            size_bytes=record.size_bytes,
            mtime=record.mtime,
        )
    )
    second = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)

    assert second["tmdb_linked"] is True
    links = library_query(lib, "SELECT url FROM scene_links WHERE scene_id = ? ORDER BY url", (first["scene_id"],))
    assert [row["url"] for row in links] == [
        "https://www.themoviedb.org/movie/550",
        "https://www.themoviedb.org/movie/551",
    ]


def test_duplicate_copy_marked_against_oldest_scene_by_time(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    first = make_record(plane, tmp_path / "a.mp4")
    second = make_record(plane, tmp_path / "b.mp4")  # same size_bytes + mtime

    published_first = op_clip_publish(plane, clip_id=first.clip_id, library_path=lib, confirmed=True)
    published_second = op_clip_publish(plane, clip_id=second.clip_id, library_path=lib, confirmed=True)

    assert published_first["duplicate_pending"] is False
    assert published_second["duplicate_pending"] is True
    row = library_query(
        lib, "SELECT duplicate_pending, duplicate_of FROM scenes WHERE id = ?", (published_second["scene_id"],)
    )[0]
    assert row["duplicate_pending"] == 1
    assert row["duplicate_of"] == published_first["scene_id"]

    # Hand-age the second scene: oldest by *time* wins even with the larger id,
    # dethroning the earlier publish across the whole group.
    library_execute(
        lib, "UPDATE scenes SET created_at = created_at - 100000 WHERE id = ?", (published_second["scene_id"],)
    )
    dethroned = op_clip_publish(plane, clip_id=first.clip_id, library_path=lib, confirmed=True)

    assert dethroned["duplicate_pending"] is True
    rows = {
        row["id"]: row for row in library_query(lib, "SELECT id, duplicate_pending, duplicate_of, clip_id FROM scenes")
    }
    assert (
        rows[published_second["scene_id"]]["duplicate_pending"],
        rows[published_second["scene_id"]]["duplicate_of"],
    ) == (0, None)
    assert rows[published_first["scene_id"]]["duplicate_pending"] == 1
    assert rows[published_first["scene_id"]]["duplicate_of"] == published_second["scene_id"]
    # Both Clip IDs survive the duplicate decision.
    assert rows[published_first["scene_id"]]["clip_id"] == first.clip_id
    assert rows[published_second["scene_id"]]["clip_id"] == second.clip_id


def test_oldest_scene_clears_a_stale_duplicate_flag(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    first = make_record(plane, tmp_path / "a.mp4")
    second = make_record(plane, tmp_path / "b.mp4")
    published_first = op_clip_publish(plane, clip_id=first.clip_id, library_path=lib, confirmed=True)
    published_second = op_clip_publish(plane, clip_id=second.clip_id, library_path=lib, confirmed=True)

    # Simulate a stale flag left by an earlier run: the oldest scene claims to
    # be a pending duplicate of its own copy.
    library_execute(
        lib,
        "UPDATE scenes SET duplicate_pending = 1, duplicate_of = ? WHERE id = ?",
        (published_second["scene_id"], published_first["scene_id"]),
    )
    # Re-publishing the oldest copy clears its own flag and re-marks the peer.
    again = op_clip_publish(plane, clip_id=first.clip_id, library_path=lib, confirmed=True)
    assert again["duplicate_pending"] is False
    rows = {row["id"]: row for row in library_query(lib, "SELECT id, duplicate_pending, duplicate_of FROM scenes")}
    assert (
        rows[published_first["scene_id"]]["duplicate_pending"],
        rows[published_first["scene_id"]]["duplicate_of"],
    ) == (0, None)
    assert (
        rows[published_second["scene_id"]]["duplicate_pending"],
        rows[published_second["scene_id"]]["duplicate_of"],
    ) == (
        1,
        published_first["scene_id"],
    )


def test_no_duplicate_marking_without_file_stats(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    first = plane.clip_repo.upsert(ClipRecordModel(path=str(tmp_path / "a.mp4")))
    second = plane.clip_repo.upsert(ClipRecordModel(path=str(tmp_path / "b.mp4")))

    op_clip_publish(plane, clip_id=first.clip_id, library_path=lib, confirmed=True)
    result = op_clip_publish(plane, clip_id=second.clip_id, library_path=lib, confirmed=True)

    assert result["duplicate_pending"] is False


def test_missing_file_marked_and_later_cleared(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    missing_path = tmp_path / "gone.mp4"
    record = make_record(plane, missing_path)

    marked = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)
    assert marked["file_missing"] is True
    row = library_query(lib, "SELECT missing_since FROM scenes WHERE id = ?", (marked["scene_id"],))[0]
    first_stamp = row["missing_since"]
    assert first_stamp is not None

    # A second publish while the file is still missing keeps the first stamp:
    # the marker is never bumped on re-publish.
    op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)
    row = library_query(lib, "SELECT missing_since FROM scenes WHERE id = ?", (marked["scene_id"],))[0]
    assert row["missing_since"] == first_stamp

    # The file comes back: the marker clears, never deleted rows.
    missing_path.write_bytes(b"x")
    cleared = op_clip_publish(plane, clip_id=record.clip_id, library_path=lib, confirmed=True)
    assert cleared["file_missing"] is False
    row = library_query(lib, "SELECT missing_since FROM scenes WHERE id = ?", (cleared["scene_id"],))[0]
    assert row["missing_since"] is None


# ---------------------------------------------------------------------------
# #23: auto-publish after rename (best-effort, never rolls back the rename)
# ---------------------------------------------------------------------------


def test_auto_publish_without_library_path_is_a_noop(tmp_path):
    plane = make_plane(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    for library_path in (None, "", "   "):
        assert _auto_publish_record(plane.clip_repo, library_path, record.path) is None


def test_auto_publish_without_a_record_is_a_noop(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)

    assert _auto_publish_record(plane.clip_repo, lib, str(tmp_path / "ghost.mp4")) is None


def test_auto_publish_publishes_the_record(tmp_path):
    plane = make_plane(tmp_path)
    lib = make_library(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")

    result = _auto_publish_record(plane.clip_repo, lib, record.path)

    assert result is not None
    assert result.published is True
    assert result.reason == "published"
    assert result.clip_id == record.clip_id


def test_auto_publish_failure_never_raises(tmp_path):
    plane = make_plane(tmp_path)
    record = make_record(plane, tmp_path / "clip.mp4")
    bad_lib = str(tmp_path / "not-a-database.sqlite")
    with open(bad_lib, "w") as fh:
        fh.write("this is not sqlite")

    result = _auto_publish_record(plane.clip_repo, bad_lib, record.path)

    assert result is not None
    assert result.published is False
    assert result.reason == "error"
    assert result.error
    assert result.clip_id == record.clip_id


def test_auto_publish_survives_a_broken_repo(tmp_path):
    lib = make_library(tmp_path)

    class BrokenRepo:
        def get(self, path):
            raise RuntimeError("database is gone")

    assert _auto_publish_record(BrokenRepo(), lib, "/x/clip.mp4") is None


# ---------------------------------------------------------------------------
# #24: backfill Clip IDs + the full loop
# ---------------------------------------------------------------------------


def make_legacy_record(plane, path):
    """A pre-Clip-ID row, as the lazy migration would find it (NULL clip_id)."""
    from database.clip_repo import path_key

    with plane.clip_repo.db.transaction() as conn:
        conn.execute(
            "INSERT INTO clip_records (path_key, path, filename, last_seen_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (
                path_key(str(path)),
                str(path),
                os.path.basename(str(path)),
                "2026-01-01T00:00:00",
                "2026-01-01T00:00:00",
            ),
        )


def test_backfill_dry_run_reports_without_changing(tmp_path):
    plane = make_plane(tmp_path)
    clip = tmp_path / "plain.mp4"
    clip.write_bytes(b"x")
    make_legacy_record(plane, clip)

    result = op_clip_backfill(plane, rename=True, publish=True, library_path=str(tmp_path / "c.sqlite"))

    assert result["dry_run"] is True
    assert result["scanned"] == 1
    assert [r["path"] for r in result["to_mint"]] == [str(clip)]
    assert [r["old"] for r in result["to_rename"]] == [str(clip)]
    preview = result["to_rename"][0]
    assert clip_identity.strip_clip_id(preview["new"]) == "plain.mp4"
    assert clip_identity.extract_clip_id(preview["new"]) == preview["preview_clip_id"]
    assert len(result["to_publish"]) == 1
    # Nothing changed: still no ID, the file is untouched, no catalogue exists.
    assert plane.clip_repo.get_by_path(str(clip)).clip_id is None
    assert clip.exists()
    assert not (tmp_path / "c.sqlite").exists()


def test_backfill_apply_mints_only_missing_ids(tmp_path):
    plane = make_plane(tmp_path)
    legacy = tmp_path / "legacy.mp4"
    legacy.write_bytes(b"x")
    modern = tmp_path / "modern.mp4"
    modern.write_bytes(b"x")
    make_legacy_record(plane, legacy)
    modern_rec = make_record(plane, modern)

    result = op_clip_backfill(plane, apply=True, confirmed=True)

    assert result["dry_run"] is False
    assert [m["path"] for m in result["minted"]] == [str(legacy)]
    assert plane.clip_repo.get_by_path(str(legacy)).clip_id is not None
    # The modern record kept its ID: never re-minted.
    assert plane.clip_repo.get_by_path(str(modern)).clip_id == modern_rec.clip_id


def test_backfill_apply_requires_confirmation(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(ConfirmationRequiredError):
        op_clip_backfill(plane, apply=True, confirmed=False)


def test_backfill_apply_blocked_in_read_only(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP, read_only=True)
    with pytest.raises(ReadOnlyError):
        op_clip_backfill(plane, apply=True, confirmed=True)
    # The dry-run stays available in read-only mode.
    assert op_clip_backfill(plane)["dry_run"] is True


def test_backfill_rename_and_publish_are_idempotent(tmp_path):
    plane = make_plane(tmp_path)
    clip = tmp_path / "plain.mp4"
    clip.write_bytes(b"x")
    make_legacy_record(plane, clip)
    lib = make_library(tmp_path)

    first = op_clip_backfill(plane, apply=True, rename=True, publish=True, library_path=lib, confirmed=True)
    assert len(first["minted"]) == 1
    assert len(first["renamed"]) == 1
    assert first["batch_id"] is not None
    assert first["publish_errors"] == 0
    new_path = first["renamed"][0]["new"]
    assert clip_identity.extract_clip_id(os.path.basename(new_path)) == first["minted"][0]["clip_id"]

    second = op_clip_backfill(plane, apply=True, rename=True, publish=True, library_path=lib, confirmed=True)
    assert second["minted"] == []
    assert second["renamed"] == []
    assert second["batch_id"] is None
    assert second["publish_errors"] == 0
    # One scene per Clip ID after two full applies.
    assert library_query(lib, "SELECT COUNT(*) AS n FROM scenes")[0]["n"] == 1


def test_mcp_backfill_dry_run_and_apply(tmp_path):
    plane = make_plane(tmp_path)
    clip = tmp_path / "plain.mp4"
    clip.write_bytes(b"x")
    make_legacy_record(plane, clip)

    dry = json.loads(tool_clip_backfill(plane))
    assert "error" not in dry
    assert dry["dry_run"] is True
    assert [entry["path"] for entry in dry["to_mint"]] == [str(clip)]

    refused = json.loads(tool_clip_backfill(plane, apply=True))
    assert refused["error"]["code"] == "confirmation_required"

    applied = json.loads(tool_clip_backfill(plane, apply=True, confirm=True))
    assert "error" not in applied
    assert applied["dry_run"] is False
    assert len(applied["minted"]) == 1
    assert plane.clip_repo.get_by_path(str(clip)).clip_id == applied["minted"][0]["clip_id"]


def test_full_loop_rename_record_catalogue_php_undo(tmp_path):
    """The whole #11 loop: plan, rename, record, catalogue, PHP lookup, undo."""
    import shutil
    import subprocess

    plane = make_plane(tmp_path)
    clip = tmp_path / "Dune.2021.2160p.mkv"
    clip.write_bytes(b"fake-video-bytes")

    # Plan a rename appending the minted ID, then execute the plan verbatim.
    record = plane.clip_repo.upsert(
        ClipRecordModel(path=str(clip), filename=clip.name, movie_title="Dune", year="2021")
    )
    clip_id = record.clip_id
    assert clip_id
    plan = op_plan(plane, [str(clip)], movie="Dune", year="2021")
    item = plan["items"][0]
    assert item["clip_id"] == clip_id
    dst = clip.parent / os.path.basename(item["dst"])
    executed = op_execute(plane, plan, confirmed=True)
    assert executed["renamed"] == 1

    # One Clip Record: the same ID at the new path.
    reread = plane.clip_repo.get_by_path(str(dst))
    assert reread is not None
    assert reread.clip_id == clip_id

    # The library catalogue carries the scene.
    lib = make_library(tmp_path)
    published = op_clip_publish(plane, clip_id=clip_id, library_path=lib, confirmed=True)
    assert published["published"] is True

    # The PHP consumer lookup is the only optional segment: it needs a real
    # v-fap checkout and a PHP binary. The Python half of the loop always runs.
    vfap = os.environ.get("VFAP_LIB_DIR")
    php = shutil.which("php")
    if vfap and php:
        script = tmp_path / "lookup.php"
        script.write_text(
            "<?php\n"
            "require $argv[1] . '/lib/db.php';\n"
            "require $argv[1] . '/lib/clip_lookup.php';\n"
            "$pdo = new PDO('sqlite:' . $argv[2]);\n"
            "$pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);\n"
            "$found = clip_find($pdo, ['video_path' => $argv[3]]);\n"
            "if (!$found) { fwrite(STDERR, \"clip not found\\n\"); exit(1); }\n"
            "echo $found['clip_id'], \"\\n\";\n"
        )
        out = subprocess.run(
            [php, str(script), vfap, lib, str(dst)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert out.returncode == 0, out.stderr
        assert out.stdout.strip() == clip_id

    # Undo the batch: the file returns, and the Clip ID survives.
    undone = op_undo(plane, executed["batch_id"], confirmed=True, kind="batch")
    assert undone["success_count"] == 1
    assert clip.exists()
    assert not dst.exists()
    final = plane.clip_repo.get_by_path(str(clip))
    assert final is not None
    assert final.clip_id == clip_id


def test_inspect_publish_conflicts_scenarios(tmp_path):
    """Test read-only preflight simulation across create, link, adopt, conflict, and duplicate scenarios."""
    lib = make_library(tmp_path)
    make_plane(tmp_path)

    # Pre-populate catalogue with:
    # 1. Existing title (id 1, name "Existing Title", year 2020, tmdb_id 1111)
    # 2. Legacy scene at "/media/legacy.mp4" (no clip_id)
    # 3. Conflicting scene at "/media/conflict.mp4" with clip_id "cr_1111111111"
    # 4. Same-file scene for duplicate detection (size_bytes=9999, mtime=12345678)
    conn = sqlite3.connect(str(lib))
    conn.execute(
        "INSERT INTO titles (id, name, year, tmdb_id, created_at, updated_at) VALUES (1, 'Existing Title', 2020, 1111, 100, 100)"
    )
    conn.execute(
        "INSERT INTO scenes (id, title_id, title, video_path, created_at, updated_at, size_bytes, mtime) "
        "VALUES (10, 1, 'Legacy Scene', '/media/legacy.mp4', 100, 100, 5000, 100)"
    )
    conn.execute(
        "INSERT INTO scenes (id, title_id, title, video_path, clip_id, created_at, updated_at) "
        "VALUES (20, 1, 'Conflict Scene', '/media/conflict.mp4', 'cr_1111111111', 100, 100)"
    )
    conn.execute(
        "INSERT INTO scenes (id, title_id, title, video_path, clip_id, created_at, updated_at, size_bytes, mtime) "
        "VALUES (30, 1, 'Duplicate Base Scene', '/media/dup_base.mp4', 'cr_2222222222', 100, 100, 9999, 12345678)"
    )
    conn.commit()
    conn.close()

    # Create candidate records
    # Candidate A: Brand new title and scene
    rec_fresh = ClipRecordModel(
        path="/media/brand_new.mp4",
        clip_id="cr_3333333333",
        movie_title="Brand New Movie",
        year="2024",
    )
    # Candidate B: Links existing title (matching TMDB ID 1111)
    rec_link_title = ClipRecordModel(
        path="/media/linked_scene.mp4",
        clip_id="cr_4444444444",
        movie_title="Different Name",
        year="2020",
        tmdb_movie_id=1111,
    )
    # Candidate C: Adopts legacy scene at /media/legacy.mp4
    rec_adopt = ClipRecordModel(
        path="/media/legacy.mp4",
        clip_id="cr_5555555555",
        movie_title="Existing Title",
        year="2020",
    )
    # Candidate D: Hard conflict at /media/conflict.mp4
    rec_conflict = ClipRecordModel(
        path="/media/conflict.mp4",
        clip_id="cr_6666666666",
        movie_title="Existing Title",
        year="2020",
    )
    # Candidate E: Duplicate signature (matches duplicate base scene size/mtime)
    rec_dup = ClipRecordModel(
        path="/media/dup_copy.mp4",
        clip_id="cr_7777777777",
        movie_title="Existing Title",
        year="2020",
        size_bytes=9999,
        mtime=12345678,
    )

    report = inspect_publish_conflicts(
        [rec_fresh, rec_link_title, rec_adopt, rec_conflict, rec_dup],
        lib,
    )

    assert isinstance(report, PublishPreflightReport)
    assert report.total_ready == 4  # fresh, link_title, adopt, dup
    assert report.total_conflicts == 1  # rec_conflict
    assert report.total_adoptions == 1  # rec_adopt

    c_map = {c.record.path: c for c in report.candidates}

    assert c_map["/media/brand_new.mp4"].action == "create_title_and_scene"
    assert c_map["/media/brand_new.mp4"].duplicate_pending is False

    assert c_map["/media/linked_scene.mp4"].action == "link_existing_title"
    assert c_map["/media/linked_scene.mp4"].duplicate_pending is False

    assert c_map["/media/legacy.mp4"].action == "adopt_legacy"
    assert c_map["/media/legacy.mp4"].existing_scene_id == 10

    assert c_map["/media/conflict.mp4"].action == "conflict_skip"
    assert "cr_1111111111" in (c_map["/media/conflict.mp4"].conflict_reason or "")

    assert c_map["/media/dup_copy.mp4"].action == "link_existing_title"
    assert c_map["/media/dup_copy.mp4"].duplicate_pending is True

    # Verify report is JSON serializable
    dict_repr = report.to_dict()
    assert dict_repr["total_ready"] == 4
    assert dict_repr["total_conflicts"] == 1
    assert dict_repr["total_adoptions"] == 1

    # Verify zero-write guarantee: catalogue row counts must be identical
    check_conn = sqlite3.connect(str(lib))
    title_count = check_conn.execute("SELECT COUNT(*) FROM titles").fetchone()[0]
    scene_count = check_conn.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]
    check_conn.close()
    assert title_count == 1
    assert scene_count == 3


def test_inspect_publish_conflicts_missing_catalogue(tmp_path):
    """Refuses inspection if library path does not exist."""
    rec = ClipRecordModel(path="/media/test.mp4", clip_id="cr_9999999999")
    with pytest.raises(LibraryPublishError):
        inspect_publish_conflicts([rec], tmp_path / "does_not_exist.sqlite")

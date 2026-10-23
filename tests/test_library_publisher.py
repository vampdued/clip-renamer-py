"""Library publisher: Clip Records -> V.FaP's catalogue.sqlite (#21).

The publisher is the producer side of the Clip ID contract: it projects the
operational Clip Record into the library catalogue idempotently, adopting
legacy path-only scenes and refusing path conflicts, and it never fails a
rename — failures are recorded as activity and returned, not raised.
"""

import json
import os
import sqlite3

import pytest

import clip_identity
import library_publisher
from cli.__main__ import main as cli_main
from clip_mcp.server import tool_clip_publish
from control_plane import (
    ACTOR_MCP,
    ConfirmationRequiredError,
    ControlPlaneError,
    NotFoundError,
    ReadOnlyError,
    build_control_plane,
    op_clip_publish,
)
from database.clip_repo import ClipRecordModel

#: The library schema the publisher writes: titles plus the scenes table with
#: V.FaP's 0002_clip_identity columns.
LIBRARY_SCHEMA = """
CREATE TABLE titles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    year INTEGER,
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
"""


def make_plane(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return build_control_plane(data_dir=str(data), actor=ACTOR_MCP)


def make_record(plane, path, movie_title="Test Movie", year="2022"):
    return plane.clip_repo.upsert(
        ClipRecordModel(
            path=str(path),
            original_path=str(path) + ".orig",
            filename=os.path.basename(str(path)),
            movie_title=movie_title,
            year=year,
            resolution="1080p",
            source="WEB-DL",
            size_bytes=1234,
            mtime=1700000000,
        )
    )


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

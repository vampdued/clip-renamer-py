"""Headless unit tests for rename_engine.py."""

import os
import shutil
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import clip_identity
from rename_engine import (
    VideoFile,
    RenameEngine,
    RenameOptions,
    format_filename,
    WINDOWS_RESERVED_NAMES,
)
from database.connection import AppDatabase
from database.clip_repo import ClipRepository
from database.history_repo import HistoryRepository


def _engine_with_history_repo(tmp_path):
    """RenameEngine backed by a real HistoryRepository in a temp database."""
    db = AppDatabase(str(tmp_path / "test.db"))
    repo = HistoryRepository(db, ClipRepository(db))
    engine = RenameEngine(history_repo=repo)
    return engine, repo


def test_format_filename_windows_reserved_names():
    for name in ["CON", "PRN", "AUX", "NUL", "COM1"]:
        formatted = format_filename(name, 2024, "1080p", "WEB", ["HN1"], "", ".mkv")
        # Should not start with reserved word followed immediately by dot
        base_no_ext, _ = os.path.splitext(formatted)
        assert base_no_ext.upper() not in WINDOWS_RESERVED_NAMES

    # Single-word reserved name becomes RESERVED_FILE.ext
    raw = format_filename("CON", "", "", "", [], "", ".mkv")
    assert raw.startswith("CON")
    base_no_ext, _ = os.path.splitext(raw)
    assert base_no_ext.upper() not in WINDOWS_RESERVED_NAMES


def test_format_filename_trailing_dots_and_spaces():
    name = format_filename("Movie . ", 2024, "1080p", "SRC", ["HN1"], "Scene . ", ".mp4")
    assert not name.endswith(" .mp4")
    assert not name.endswith("..mp4")
    assert name.endswith(".mp4")


def test_retarget_preserves_import_basename_provenance(tmp_path):
    original = tmp_path / "rough cut.mp4"
    original.write_text("video")
    video = VideoFile(str(original))
    moved = tmp_path / "My.Movie.2024.1080p.SRC.mp4"
    original.rename(moved)

    video.retarget(str(moved))

    assert video.filepath == str(moved)
    assert video.filename == "My.Movie.2024.1080p.SRC.mp4"
    assert video.directory == str(tmp_path)
    assert video.ext == ".mp4"
    assert video.missing is False
    # "From Filename" provenance is not a byproduct of the current path.
    assert video.original_basename_no_ext == "rough cut"


def test_plan_batch_detects_statuses(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    clip1 = tmp_path / "Old.Movie.2023.mkv"
    clip1.write_text("dummy video")
    clip2 = tmp_path / f"Target.Exists.2023.1080p.SRC.HN0.{clip_id}.mkv"
    clip2.write_text("existing target")

    v1 = VideoFile(str(clip1))
    v1.clip_id = clip_id
    v1.movie_name = "Target Exists"
    v1.year = "2023"
    v1.source = "SRC"
    v1.media_info = {"resolution": "1080p"}

    v2 = VideoFile(str(clip2))
    v2.clip_id = clip_id
    v2.movie_name = "Target Exists"
    v2.year = "2023"
    v2.source = "SRC"
    v2.media_info = {"resolution": "1080p"}

    engine = RenameEngine()
    plan = engine.plan_batch([v1, v2], RenameOptions())

    assert plan.total_count == 2
    # v1 wants to rename to clip2 which already exists on disk
    assert "exists" in plan.items[0].status
    # v2 is already named properly
    assert plan.items[1].status == "unchanged"


def test_plan_pending_items_exclude_unchanged(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    clip = tmp_path / f"Already.Right.2023.1080p.SRC.HN0.{clip_id}.mkv"
    clip.write_text("dummy")
    other = tmp_path / "Other.mkv"
    other.write_text("dummy")

    unchanged = VideoFile(str(clip))
    unchanged.clip_id = clip_id
    unchanged.movie_name = "Already Right"
    unchanged.year = "2023"
    unchanged.source = "SRC"
    unchanged.media_info = {"resolution": "1080p"}

    pending = VideoFile(str(other))
    pending.movie_name = "Pending Movie"

    plan = RenameEngine().plan_batch([unchanged, pending], RenameOptions())

    assert plan.total_count == 2
    assert [item.video for item in plan.pending_items] == [pending]


def test_execute_plan_touches_only_pending_items(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    clip = tmp_path / f"Already.Right.2023.1080p.SRC.HN0.{clip_id}.mkv"
    clip.write_text("dummy")
    other = tmp_path / "Other.mkv"
    other.write_text("dummy")

    unchanged = VideoFile(str(clip))
    unchanged.clip_id = clip_id
    unchanged.movie_name = "Already Right"
    unchanged.year = "2023"
    unchanged.source = "SRC"
    unchanged.media_info = {"resolution": "1080p"}

    pending = VideoFile(str(other))
    pending.movie_name = "Pending Movie"
    pending.media_info = {"resolution": "1080p"}

    engine = RenameEngine()
    options = RenameOptions()
    plan = engine.plan_batch([unchanged, pending], options)

    result = engine.execute_plan(plan, options)

    assert result.total_considered == 1
    assert result.renamed == 1
    # The already-correct clip was never considered, let alone moved.
    assert unchanged.filepath == str(clip)
    assert clip.exists()
    assert pending.filepath != str(other)


def test_execute_plan_collision_suffix(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    clip_src = tmp_path / "Clip.mkv"
    clip_src.write_text("source content")

    existing_target = tmp_path / f"My.Movie.2024.1080p.SRC.HN0.{clip_id}.mkv"
    existing_target.write_text("existing content")

    video = VideoFile(str(clip_src))
    video.clip_id = clip_id
    video.movie_name = "My Movie"
    video.year = "2024"
    video.source = "SRC"
    video.media_info = {"resolution": "1080p"}

    engine = RenameEngine()
    options = RenameOptions(collision_strategy="suffix")
    plan = engine.plan_batch([video], options)

    result = engine.execute_plan(plan, options)
    assert result.renamed == 1
    assert result.collisions == 1
    # Renaming changes path-derived fields only; provenance is import-time.
    assert video.original_basename_no_ext == "Clip"

    # The suffix goes before the identity, never between ID and extension.
    expected_path = tmp_path / f"My.Movie.2024.1080p.SRC.HN0 (1).{clip_id}.mkv"
    assert expected_path.exists()
    assert video.filepath == str(expected_path)
    assert clip_identity.extract_clip_id(video.filename) == clip_id


def test_execute_plan_collision_skip(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    clip_src = tmp_path / "Clip.mkv"
    clip_src.write_text("source content")

    existing_target = tmp_path / f"My.Movie.2024.1080p.SRC.HN0.{clip_id}.mkv"
    existing_target.write_text("existing content")

    video = VideoFile(str(clip_src))
    video.clip_id = clip_id
    video.movie_name = "My Movie"
    video.year = "2024"
    video.source = "SRC"
    video.media_info = {"resolution": "1080p"}

    engine = RenameEngine()
    options = RenameOptions(collision_strategy="skip")
    plan = engine.plan_batch([video], options)

    result = engine.execute_plan(plan, options)
    assert result.renamed == 0
    assert result.skipped == 1
    assert clip_src.exists()
    # A skipped item is still reported per-item, with its reason.
    assert result.operations == [
        {
            "src": str(clip_src),
            "dst": str(existing_target),
            "original_name": "Clip.mkv",
            "new_name": existing_target.name,
            "clip_id": clip_id,
            "status": "skipped",
            "reason": "destination exists",
        }
    ]


def test_execute_plan_cancel_reports_remaining_items(tmp_path):
    clips = []
    for name in ("Clip One.mkv", "Clip Two.mkv"):
        clip = tmp_path / name
        clip.write_text("source")
        video = VideoFile(str(clip))
        video.movie_name = "My Movie"
        video.year = "2024"
        video.source = "SRC"
        video.media_info = {"resolution": "1080p"}
        clips.append(video)

    engine = RenameEngine()
    options = RenameOptions(collision_strategy="ask")
    plan = engine.plan_batch(clips, options)
    # Force both destinations to collide so the callback decides each item.
    for item in plan.items:
        open(item.dst_path, "w").close()

    result = engine.execute_plan(plan, options, on_collision=lambda _src, _dst: "cancel")

    assert result.cancelled is True
    assert [op["status"] for op in result.operations] == ["cancelled", "cancelled"]
    assert all(op["reason"] == "batch cancelled" for op in result.operations)
    assert all(os.path.exists(str(clip.filepath)) for clip in clips)


def test_execute_plan_history_records_only_applied_renames(tmp_path, monkeypatch):
    good = tmp_path / "Good.mkv"
    good.write_text("good")
    bad = tmp_path / "Bad.mkv"
    bad.write_text("bad")

    videos = []
    for path, movie in ((good, "Good Movie"), (bad, "Bad Movie")):
        video = VideoFile(str(path))
        video.movie_name = movie
        video.media_info = {"resolution": "1080p"}
        videos.append(video)

    engine, repo = _engine_with_history_repo(tmp_path)
    options = RenameOptions()
    plan = engine.plan_batch(videos, options)

    real_move = shutil.move

    def flaky_move(src, dst):
        if os.path.basename(src) == "Bad.mkv":
            raise OSError("disk full")
        return real_move(src, dst)

    monkeypatch.setattr("rename_engine.shutil.move", flaky_move)
    result = engine.execute_plan(plan, options)

    assert result.renamed == 1
    assert result.errors_count == 1
    assert result.batch_id is not None
    batch = repo.get_batch(result.batch_id)
    # History is the undo store: the failed move must not inflate it.
    assert batch.total_files == 1
    assert [item.status for item in batch.items] == ["renamed"]
    assert batch.items[0].dst_path


def test_execute_plan_history_excludes_skipped_and_cancelled(tmp_path):
    videos = []
    for name, movie in (
        ("First.mkv", "First Movie"),
        ("Second.mkv", "Second Movie"),
        ("Third.mkv", "Third Movie"),
    ):
        path = tmp_path / name
        path.write_text(name)
        video = VideoFile(str(path))
        video.movie_name = movie
        videos.append(video)

    engine, repo = _engine_with_history_repo(tmp_path)
    options = RenameOptions(collision_strategy="ask")
    plan = engine.plan_batch(videos, options)
    assert len(plan.pending_items) == 3

    # Let the first move proceed, skip the second collision, and cancel the
    # third. Skipped/cancelled items are reported but never undoable.
    for item in plan.items[1:]:
        open(item.dst_path, "w").close()

    def decide(src, _dst):
        return "skip" if os.path.basename(src) == "Second.mkv" else "cancel"

    result = engine.execute_plan(plan, options, on_collision=decide)

    assert [op["status"] for op in result.operations] == ["renamed", "skipped", "cancelled"]
    assert result.renamed == 1
    assert result.skipped == 1
    assert result.cancelled is True
    assert result.batch_id is not None

    batch = repo.get_batch(result.batch_id)
    assert batch is not None
    assert batch.total_files == 1
    assert [item.status for item in batch.items] == ["renamed"]
    assert [item.src_path for item in batch.items] == [str(tmp_path / "First.mkv")]
    assert [item.dst_path for item in batch.items] == [plan.items[0].dst_path]


def test_execute_plan_nfo_generation(tmp_path):
    clip_src = tmp_path / "Scene.Clip.mkv"
    clip_src.write_text("video stream")

    video = VideoFile(str(clip_src))
    video.movie_name = "Blockbuster"
    video.year = "2025"
    video.source = "AMZN"
    video.heroines = ["Kareena Kapoor"]
    video.scene_tag = "Intro"
    video.media_info = {"resolution": "2160p"}

    engine = RenameEngine()
    options = RenameOptions(generate_nfo=True)
    plan = engine.plan_batch([video], options)

    result = engine.execute_plan(plan, options)
    assert result.renamed == 1

    renamed_path = video.filepath
    assert os.path.exists(renamed_path)

    nfo_path = os.path.splitext(renamed_path)[0] + ".nfo"
    assert os.path.exists(nfo_path)

    # Validate NFO content
    tree = ET.parse(nfo_path)
    root = tree.getroot()
    assert root.tag == "movie"
    assert root.find("title").text == "Blockbuster - Intro"
    assert root.find("year").text == "2025"
    actor_names = [a.find("name").text for a in root.findall("actor")]
    assert "Kareena Kapoor" in actor_names


def test_undo_batch(tmp_path):
    clip_src = tmp_path / "Original_Name.mkv"
    clip_src.write_text("video data")
    original_path = str(clip_src)

    video = VideoFile(original_path)
    video.movie_name = "Renamed Movie"
    video.year = "2024"
    video.source = "SRC"

    engine, repo = _engine_with_history_repo(tmp_path)
    options = RenameOptions(generate_nfo=True)
    plan = engine.plan_batch([video], options)

    result = engine.execute_plan(plan, options)
    assert result.renamed == 1
    renamed_path = video.filepath
    assert os.path.exists(renamed_path)
    renamed_nfo = os.path.splitext(renamed_path)[0] + ".nfo"
    assert os.path.exists(renamed_nfo)

    batches = repo.as_legacy_history()
    assert len(batches) == 1
    batch_id = batches[0]["id"]

    # Now execute undo by stable batch id
    undo_result = engine.undo_batch(batch_id)
    assert undo_result.success_count == 1
    assert len(undo_result.issues) == 0

    assert os.path.exists(original_path)
    assert not os.path.exists(renamed_path)
    original_nfo = os.path.splitext(original_path)[0] + ".nfo"
    assert os.path.exists(original_nfo)
    assert not os.path.exists(renamed_nfo)

    # Batch stays in history but is marked undone
    assert repo.get_batch(batch_id).is_undone


def test_undo_by_id_ignores_divergent_json(tmp_path):
    """Regression test for the reported 'Invalid history index: 1' undo failure.

    The history dialog lists batches from HistoryRepository, but the old
    engine.read JSON-first undo indexed the JSON file with the dialog's index.
    When the two stores diverged, undo failed (or worse, hit the wrong batch).
    Undo is now id-addressed against the single store: a divergent JSON file
    must not affect it.
    """
    import json

    engine, repo = _engine_with_history_repo(tmp_path)

    # Two batches recorded in the repo
    originals = []
    renamed = []
    batch_ids = []
    for name in ("First.mkv", "Second.mkv"):
        clip_src = tmp_path / name
        clip_src.write_text("video data")
        originals.append(str(clip_src))
        video = VideoFile(str(clip_src))
        video.movie_name = f"Movie {name}"
        video.year = "2024"
        options = RenameOptions()
        result = engine.execute_plan(engine.plan_batch([video], options), options)
        assert result.renamed == 1
        renamed.append(video.filepath)
        batch_ids.append(repo.as_legacy_history()[-1]["id"])
    assert len(batch_ids) == 2
    assert all(os.path.exists(p) for p in renamed)

    # A divergent legacy JSON file: fewer entries, unrelated content
    json_path = tmp_path / "rename_history.json"
    json_path.write_text(json.dumps([{"timestamp": "2020-01-01T00:00:00", "renames": []}]))

    # Undo the second batch by id: succeeds, restores the right file,
    # leaves the JSON file untouched and the first batch intact.
    undo_result = engine.undo_batch(batch_ids[1])
    assert undo_result.success_count == 1
    assert len(undo_result.issues) == 0

    assert os.path.exists(originals[1])
    assert not os.path.exists(renamed[1])
    # The other batch is untouched
    assert os.path.exists(renamed[0])
    assert not os.path.exists(originals[0])
    assert not repo.get_batch(batch_ids[0]).is_undone
    assert repo.get_batch(batch_ids[1]).is_undone
    assert json.loads(json_path.read_text()) == [{"timestamp": "2020-01-01T00:00:00", "renames": []}]

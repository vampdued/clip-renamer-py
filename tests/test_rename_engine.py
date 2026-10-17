"""Headless unit tests for rename_engine.py."""

import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from rename_engine import (
    VideoFile,
    RenameEngine,
    RenameOptions,
    format_filename,
    load_history,
    WINDOWS_RESERVED_NAMES,
)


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


def test_plan_batch_detects_statuses(tmp_path):
    clip1 = tmp_path / "Old.Movie.2023.mkv"
    clip1.write_text("dummy video")
    clip2 = tmp_path / "Target.Exists.2023.1080p.SRC.HN0.mkv"
    clip2.write_text("existing target")

    v1 = VideoFile(str(clip1))
    v1.movie_name = "Target Exists"
    v1.year = "2023"
    v1.source = "SRC"
    v1.media_info = {"resolution": "1080p"}

    v2 = VideoFile(str(clip2))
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
    clip = tmp_path / "Already.Right.2023.1080p.SRC.HN0.mkv"
    clip.write_text("dummy")
    other = tmp_path / "Other.mkv"
    other.write_text("dummy")

    unchanged = VideoFile(str(clip))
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
    clip = tmp_path / "Already.Right.2023.1080p.SRC.HN0.mkv"
    clip.write_text("dummy")
    other = tmp_path / "Other.mkv"
    other.write_text("dummy")

    unchanged = VideoFile(str(clip))
    unchanged.movie_name = "Already Right"
    unchanged.year = "2023"
    unchanged.source = "SRC"
    unchanged.media_info = {"resolution": "1080p"}

    pending = VideoFile(str(other))
    pending.movie_name = "Pending Movie"
    pending.media_info = {"resolution": "1080p"}

    engine = RenameEngine()
    options = RenameOptions(history_file="")
    plan = engine.plan_batch([unchanged, pending], options)

    result = engine.execute_plan(plan, options)

    assert result.total_considered == 1
    assert result.renamed == 1
    # The already-correct clip was never considered, let alone moved.
    assert unchanged.filepath == str(clip)
    assert clip.exists()
    assert pending.filepath != str(other)


def test_execute_plan_collision_suffix(tmp_path):
    clip_src = tmp_path / "Clip.mkv"
    clip_src.write_text("source content")

    existing_target = tmp_path / "My.Movie.2024.1080p.SRC.HN0.mkv"
    existing_target.write_text("existing content")

    video = VideoFile(str(clip_src))
    video.movie_name = "My Movie"
    video.year = "2024"
    video.source = "SRC"
    video.media_info = {"resolution": "1080p"}

    history_file = str(tmp_path / "history.json")
    engine = RenameEngine()
    options = RenameOptions(collision_strategy="suffix", history_file=history_file)
    plan = engine.plan_batch([video], options)

    result = engine.execute_plan(plan, options)
    assert result.renamed == 1
    assert result.collisions == 1

    # Should have renamed to suffix '(1)'
    expected_path = tmp_path / "My.Movie.2024.1080p.SRC.HN0 (1).mkv"
    assert expected_path.exists()
    assert video.filepath == str(expected_path)


def test_execute_plan_collision_skip(tmp_path):
    clip_src = tmp_path / "Clip.mkv"
    clip_src.write_text("source content")

    existing_target = tmp_path / "My.Movie.2024.1080p.SRC.HN0.mkv"
    existing_target.write_text("existing content")

    video = VideoFile(str(clip_src))
    video.movie_name = "My Movie"
    video.year = "2024"
    video.source = "SRC"
    video.media_info = {"resolution": "1080p"}

    engine = RenameEngine()
    options = RenameOptions(collision_strategy="skip", history_file="")
    plan = engine.plan_batch([video], options)

    result = engine.execute_plan(plan, options)
    assert result.renamed == 0
    assert result.skipped == 1
    assert clip_src.exists()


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
    options = RenameOptions(generate_nfo=True, history_file="")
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

    history_file = str(tmp_path / "history.json")
    engine = RenameEngine()
    options = RenameOptions(generate_nfo=True, history_file=history_file)
    plan = engine.plan_batch([video], options)

    result = engine.execute_plan(plan, options)
    assert result.renamed == 1
    renamed_path = video.filepath
    assert os.path.exists(renamed_path)
    renamed_nfo = os.path.splitext(renamed_path)[0] + ".nfo"
    assert os.path.exists(renamed_nfo)

    # Now execute undo
    undo_result = engine.undo_batch(history_index=-1, history_file=history_file)
    assert undo_result.success_count == 1
    assert len(undo_result.issues) == 0

    assert os.path.exists(original_path)
    assert not os.path.exists(renamed_path)
    original_nfo = os.path.splitext(original_path)[0] + ".nfo"
    assert os.path.exists(original_nfo)
    assert not os.path.exists(renamed_nfo)

    # History should be cleared
    history = load_history(history_file)
    assert len(history) == 0

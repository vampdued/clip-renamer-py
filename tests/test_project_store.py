"""Headless tests for project_store.py: schema, atomic I/O, and restore helpers."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database.connection import AppDatabase
from database.history_repo import HistoryRepository, RenameBatchModel, RenameItemModel
from project_store import (
    SCHEMA_VERSION,
    ProjectData,
    ProjectFormatError,
    ProjectStore,
    ProjectTooNewError,
    build_rename_map,
    clip_from_dict,
    clip_to_dict,
    find_relink_candidates,
    push_recent,
    resolve_existing_path,
)
from rename_engine import VideoFile


def _sample_video(tmp_path):
    path = tmp_path / "Sample Clip 2024.mkv"
    path.write_bytes(b"video-bytes")
    video = VideoFile(str(path))
    video.movie_name = "Sample Movie"
    video.year = "2024"
    video.source = "WEB"
    video.heroines = ["Alice", "Bob"]
    video.scene_tag = "scene"
    video.media_info = {
        "resolution": "1080p",
        "media_format": "HDR",
        "width": 1920,
        "height": 1080,
        "not-persisted": "drop-me",
    }
    return video


# --- clip mapping -----------------------------------------------------------


def test_clip_round_trip_preserves_domain_fields(tmp_path):
    video = _sample_video(tmp_path)
    record = clip_to_dict(video)

    assert record["path"] == video.filepath
    assert record["file_size"] == len(b"video-bytes")
    assert record["heroines"] == ["Alice", "Bob"]
    assert "not-persisted" not in record["media_info"]

    restored = clip_from_dict(record)
    assert restored.filepath == video.filepath
    assert restored.filename == video.filename
    assert restored.ext == video.ext
    assert restored.movie_name == "Sample Movie"
    assert restored.year == "2024"
    assert restored.source == "WEB"
    assert restored.scene_tag == "scene"
    assert restored.heroines == ["Alice", "Bob"]
    assert restored.media_info["resolution"] == "1080p"
    assert restored.media_info["width"] == 1920
    assert restored.missing is False


def test_clip_from_dict_canonicalises_source():
    assert clip_from_dict({"path": "a.mkv", "source": "webdl"}).source == "WEB-DL"
    assert clip_from_dict({"path": "a.mkv", "source": None}).source == ""


def test_clip_from_dict_tolerates_garbage():
    restored = clip_from_dict({"path": None, "heroines": "nope", "media_info": [1, 2], "year": 2024})
    assert restored.filepath == ""
    assert restored.year == "2024"
    assert restored.heroines == []
    assert restored.media_info == {}


# --- store I/O --------------------------------------------------------------


def test_store_round_trip_and_atomic_write(tmp_path):
    store = ProjectStore(str(tmp_path / "My Project.crproj"))
    data = ProjectData(
        recipe={"collision_strategy": "suffix"},
        view={"filter_text": "ab"},
        clips=[{"path": "x.mkv"}],
    )
    store.save(data, app_version="9.9.9")

    loaded = store.load()
    assert loaded.schema_version == SCHEMA_VERSION
    assert loaded.app_version == "9.9.9"
    assert len(loaded.saved_at) == 19  # second-precision timestamp
    assert loaded.recipe["collision_strategy"] == "suffix"
    assert loaded.view["filter_text"] == "ab"
    assert loaded.clips == [{"path": "x.mkv"}]

    leftovers = [name for name in os.listdir(tmp_path) if name.endswith(".tmp")]
    assert leftovers == []

    store.save(ProjectData(clips=[]), app_version="9.9.9")
    with open(store.path, encoding="utf-8") as handle:
        raw = json.load(handle)
    assert raw["schema_version"] == SCHEMA_VERSION
    assert raw["clips"] == []


def test_store_load_rejects_missing_corrupt_and_newer(tmp_path):
    with pytest.raises(ProjectFormatError):
        ProjectStore(str(tmp_path / "missing.crproj")).load()

    corrupt = tmp_path / "corrupt.crproj"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(ProjectFormatError):
        ProjectStore(str(corrupt)).load()

    listing = tmp_path / "list.crproj"
    listing.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ProjectFormatError):
        ProjectStore(str(listing)).load()

    newer = tmp_path / "newer.crproj"
    newer.write_text(json.dumps({"schema_version": SCHEMA_VERSION + 1, "clips": []}), encoding="utf-8")
    with pytest.raises(ProjectTooNewError):
        ProjectStore(str(newer)).load()


def test_store_load_drops_non_dict_clip_entries(tmp_path):
    path = tmp_path / "mixed.crproj"
    path.write_text(
        json.dumps({"schema_version": 1, "clips": [{"path": "a.mkv"}, "junk", 3]}),
        encoding="utf-8",
    )
    loaded = ProjectStore(str(path)).load()
    assert loaded.clips == [{"path": "a.mkv"}]


# --- rename following -------------------------------------------------------


def _exists_in(paths):
    normalized = {os.path.normcase(p) for p in paths}
    return lambda candidate: os.path.normcase(candidate) in normalized


def test_resolve_existing_path_follows_chains():
    rename_map = build_rename_map([("C:/v/a.mkv", "C:/v/b.mkv"), ("C:/v/b.mkv", "C:/v/c.mkv")])
    exists = _exists_in(["C:/v/c.mkv", "C:/v/unrelated.mkv"])

    assert resolve_existing_path("C:/v/a.mkv", rename_map, exists=exists) == "C:/v/c.mkv"
    assert resolve_existing_path("C:/v/c.mkv", rename_map, exists=exists) == "C:/v/c.mkv"
    assert resolve_existing_path("C:/v/unrelated.mkv", rename_map, exists=exists) == "C:/v/unrelated.mkv"
    assert resolve_existing_path("C:/v/gone.mkv", rename_map, exists=exists) is None


def test_resolve_existing_path_survives_cycles():
    cycle = build_rename_map([("C:/v/x.mkv", "C:/v/y.mkv"), ("C:/v/y.mkv", "C:/v/x.mkv")])
    assert resolve_existing_path("C:/v/x.mkv", cycle, exists=lambda _path: False) is None


@pytest.mark.skipif(os.name != "nt", reason="normcase is identity off Windows")
def test_resolve_existing_path_is_case_insensitive_on_windows():
    rename_map = build_rename_map([("C:/Videos/Old Name.mkv", "C:/Videos/New Name.mkv")])
    exists = _exists_in(["C:/Videos/New Name.mkv"])
    assert resolve_existing_path("c:/videos/OLD NAME.MKV", rename_map, exists=exists) == "C:/Videos/New Name.mkv"


# --- relink candidates ------------------------------------------------------


def test_find_relink_candidates_matches_name_and_size(tmp_path):
    search_dir = tmp_path / "search"
    search_dir.mkdir()
    (search_dir / "Clip One.mkv").write_bytes(b"abcdefghij")
    (search_dir / "Clip Two.mkv").write_bytes(b"xy")

    missing_one = str(tmp_path / "gone" / "Clip One.mkv")
    missing_two = str(tmp_path / "gone" / "Clip Two.mkv")
    found = find_relink_candidates([(missing_one, 10), (missing_two, 99)], str(search_dir))

    assert found[missing_one].endswith("Clip One.mkv")
    assert missing_two not in found  # stored size does not match

    found_without_size = find_relink_candidates([(missing_two, None)], str(search_dir))
    assert found_without_size[missing_two].endswith("Clip Two.mkv")


def test_find_relink_candidates_returns_empty_for_unreadable_folder(tmp_path):
    assert find_relink_candidates([(str(tmp_path / "x.mkv"), None)], str(tmp_path / "nope")) == {}


# --- recent projects --------------------------------------------------------


def test_push_recent_dedupes_caps_and_reorders(tmp_path):
    paths = [str(tmp_path / f"p{index}.crproj") for index in range(7)]
    recent = []
    for path in paths:
        recent = push_recent(recent, path)

    assert recent == [os.path.abspath(path) for path in reversed(paths[-5:])]

    recent = push_recent(recent, paths[4])
    assert recent[0] == os.path.abspath(paths[4])
    assert len(recent) == 5


# --- rename history feed ----------------------------------------------------


def test_renamed_items_since_filters_by_timestamp_status_and_undo(tmp_path):
    db = AppDatabase(str(tmp_path / "history.db"))
    try:
        repo = HistoryRepository(db)
        before = RenameBatchModel(
            timestamp="2026-01-01T10:00:00",
            total_files=1,
            items=[RenameItemModel(src_path="C:/v/old.mkv", dst_path="C:/v/stale.mkv", status="success")],
        )
        after = RenameBatchModel(
            timestamp="2026-01-02T10:00:00",
            total_files=2,
            items=[
                RenameItemModel(src_path="C:/v/a.mkv", dst_path="C:/v/b.mkv", status="success"),
                RenameItemModel(src_path="C:/v/skipped.mkv", dst_path="", status="error"),
            ],
        )
        undone = RenameBatchModel(
            timestamp="2026-01-03T10:00:00",
            total_files=1,
            items=[RenameItemModel(src_path="C:/v/u1.mkv", dst_path="C:/v/u2.mkv", status="success")],
        )
        repo.record_batch(before)
        repo.record_batch(after)
        repo.record_batch(undone)
        repo.mark_undone(undone.id)

        assert repo.renamed_items_since("2026-01-02T09:00:00") == [("C:/v/a.mkv", "C:/v/b.mkv")]

        everything = repo.renamed_items_since("2026-01-01T00:00:00")
        assert [dst for _src, dst in everything] == ["C:/v/stale.mkv", "C:/v/b.mkv"]
    finally:
        db.close()


def test_resolve_existing_path_rejects_wrong_size_on_follow():
    rename_map = build_rename_map([("C:/v/a.mkv", "C:/v/b.mkv")])
    exists = _exists_in(["C:/v/b.mkv"])
    sizes = {"C:/v/b.mkv": 999}

    # Followed path, size matches -> accepted.
    assert (
        resolve_existing_path("C:/v/a.mkv", rename_map, exists=exists, expected_size=999, getsize=sizes.__getitem__)
        == "C:/v/b.mkv"
    )
    # Followed path, size differs -> an unrelated file now sits at B: refuse.
    assert (
        resolve_existing_path("C:/v/a.mkv", rename_map, exists=exists, expected_size=123, getsize=sizes.__getitem__)
        is None
    )
    # No stored size -> cannot verify, follow as before.
    assert resolve_existing_path("C:/v/a.mkv", rename_map, exists=exists) == "C:/v/b.mkv"
    # The original path itself existing is never size-gated (nothing was followed).
    assert (
        resolve_existing_path("C:/v/b.mkv", rename_map, exists=exists, expected_size=123, getsize=sizes.__getitem__)
        == "C:/v/b.mkv"
    )

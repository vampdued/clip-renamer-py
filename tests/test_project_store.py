"""Headless tests for project_store.py: schema, atomic I/O, and restore helpers."""

import ctypes
import json
import os
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import clip_identity
from database.connection import AppDatabase
from database.clip_repo import ClipRepository
from database.history_repo import HistoryRepository, RenameBatchModel, RenameItemModel
from project_store import (
    SCHEMA_VERSION,
    ProjectData,
    ProjectFormatError,
    ProjectStore,
    ProjectTooNewError,
    _own_process_created_filetime,
    _pid_alive,
    _windows_pid_alive,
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


def test_clip_round_trip_preserves_identity_revision_and_content(tmp_path):
    video = _sample_video(tmp_path)
    video.clip_id = clip_identity.mint_clip_id()
    video.record_revision = 7
    video.tmdb_movie_id = 42
    video.media_type = "movie"
    video.content_type = "movie"

    record = clip_to_dict(video)

    assert record["clip_id"] == video.clip_id
    assert record["record_revision"] == 7
    assert record["tmdb_movie_id"] == 42
    assert record["media_type"] == "movie"
    assert record["content_type"] == "movie"

    restored = clip_from_dict(record)

    assert restored.clip_id == video.clip_id
    assert restored.record_revision == 7
    assert restored.tmdb_movie_id == 42
    assert restored.media_type == "movie"
    assert restored.content_type == "movie"


def test_clip_from_old_project_defaults_identity_and_revision(tmp_path):
    video = _sample_video(tmp_path)
    record = clip_to_dict(video)
    for key in ("clip_id", "record_revision", "tmdb_movie_id", "media_type", "content_type"):
        record.pop(key)

    restored = clip_from_dict(record)

    assert restored.clip_id is None
    assert restored.record_revision == 0
    assert restored.tmdb_movie_id is None
    assert restored.media_type == ""
    assert restored.content_type == ""


def test_clip_from_old_project_keeps_a_filename_derived_clip_id(tmp_path):
    clip_id = clip_identity.mint_clip_id()
    path = tmp_path / "Movie Title 2024.mkv"
    path.write_bytes(b"video-bytes")
    with_id = tmp_path / clip_identity.insert_clip_id(path.name, clip_id)
    with_id.write_bytes(b"video-bytes")
    video = VideoFile(str(with_id))
    record = clip_to_dict(video)
    record.pop("clip_id")

    restored = clip_from_dict(record)

    assert restored.clip_id == clip_id


def test_clip_from_dict_tolerates_corrupt_identity_and_content_fields(tmp_path):
    video = _sample_video(tmp_path)
    record = clip_to_dict(video)
    record["clip_id"] = "not-a-clip-id"
    record["record_revision"] = -4
    record["tmdb_movie_id"] = "not-an-int"
    record["media_type"] = None
    record["content_type"] = None

    restored = clip_from_dict(record)

    assert restored.clip_id is None
    assert restored.record_revision == 0
    assert restored.tmdb_movie_id is None
    assert restored.media_type == ""
    assert restored.content_type == ""


def test_clip_round_trip_preserves_original_basename_provenance(tmp_path):
    video = _sample_video(tmp_path)
    video.original_basename_no_ext = "import-time name"

    record = clip_to_dict(video)
    assert record["original_basename_no_ext"] == "import-time name"

    restored = clip_from_dict(record)
    assert restored.original_basename_no_ext == "import-time name"


def test_clip_from_dict_derives_provenance_for_old_projects(tmp_path):
    video = _sample_video(tmp_path)
    record = clip_to_dict(video)
    record.pop("original_basename_no_ext")

    restored = clip_from_dict(record)
    assert restored.original_basename_no_ext == "Sample Clip 2024"


def test_clip_from_dict_ignores_non_string_original_basename(tmp_path):
    video = _sample_video(tmp_path)
    record = clip_to_dict(video)
    record["original_basename_no_ext"] = ["not", "a", "string"]

    restored = clip_from_dict(record)

    # Corrupt provenance must not stringify into "['not', ...]".
    assert restored.original_basename_no_ext == "Sample Clip 2024"


def test_clip_from_dict_tolerates_garbage():
    restored = clip_from_dict({"path": None, "heroines": "nope", "media_info": [1, 2], "year": 2024})
    assert restored.filepath == ""
    assert restored.year == "2024"
    assert restored.heroines == []
    assert restored.media_info == {}


# --- store I/O --------------------------------------------------------------


def test_store_round_trip_preserves_original_basename(tmp_path):
    video = _sample_video(tmp_path)
    video.original_basename_no_ext = "import-time name"
    store = ProjectStore(str(tmp_path / "Provenance.crproj"))

    store.save(ProjectData(clips=[clip_to_dict(video)]))
    loaded = store.load()

    assert loaded.clips[0]["original_basename_no_ext"] == "import-time name"
    assert clip_from_dict(loaded.clips[0]).original_basename_no_ext == "import-time name"


def test_store_accepts_projects_without_original_basename(tmp_path):
    video = _sample_video(tmp_path)
    record = clip_to_dict(video)
    record.pop("original_basename_no_ext")
    store = ProjectStore(str(tmp_path / "Legacy.crproj"))

    store.save(ProjectData(clips=[record]))
    loaded = store.load()

    assert clip_from_dict(loaded.clips[0]).original_basename_no_ext == "Sample Clip 2024"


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
        repo = HistoryRepository(db, ClipRepository(db))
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


# --- Windows PID probe ------------------------------------------------------


def _fake_kernel32(*, handle=123, exit_code=259, get_exit=True, created_filetime=None, get_times=True):
    kernel32 = Mock()
    kernel32.OpenProcess.return_value = handle

    def _get_exit_code(_handle, pointer):
        if not get_exit:
            return 0
        pointer._obj.value = exit_code
        return 1

    kernel32.GetExitCodeProcess.side_effect = _get_exit_code

    def _get_process_times(_handle, creation_pointer, *_ignored):
        if not get_times:
            return 0
        value = created_filetime or 0
        creation_pointer._obj.dwLowDateTime = value & 0xFFFFFFFF
        creation_pointer._obj.dwHighDateTime = (value >> 32) & 0xFFFFFFFF
        return 1

    kernel32.GetProcessTimes.side_effect = _get_process_times
    kernel32.CloseHandle.return_value = 1
    return kernel32


def _use_fake_kernel32(monkeypatch, kernel32, *, last_error=0):
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: kernel32, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error, raising=False)


def test_windows_pid_alive_reports_still_active_process(monkeypatch):
    kernel32 = _fake_kernel32(exit_code=259)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123) is True
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_reports_exited_process(monkeypatch):
    kernel32 = _fake_kernel32(exit_code=0)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123) is False
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_treats_access_denied_as_alive(monkeypatch):
    kernel32 = _fake_kernel32(handle=0)
    _use_fake_kernel32(monkeypatch, kernel32, last_error=5)

    assert _windows_pid_alive(123) is True
    kernel32.CloseHandle.assert_not_called()


def test_windows_pid_alive_reports_missing_process(monkeypatch):
    kernel32 = _fake_kernel32(handle=0)
    _use_fake_kernel32(monkeypatch, kernel32, last_error=1168)

    assert _windows_pid_alive(123) is False


def test_windows_pid_alive_returns_false_when_query_fails(monkeypatch):
    kernel32 = _fake_kernel32(get_exit=False)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123) is False
    kernel32.CloseHandle.assert_called_once()


# --- Windows PID-recycling guard (creation-time matching) --------------------

#: An arbitrary process creation FILETIME (100ns ticks since 1601).
_CREATED = 133_500_000_000_000_000
_ONE_SECOND_TICKS = 10_000_000


def test_windows_pid_alive_accepts_process_created_at_recorded_time(monkeypatch):
    kernel32 = _fake_kernel32(exit_code=259, created_filetime=_CREATED)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123, _CREATED) is True
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_rejects_recycled_pid(monkeypatch):
    # Still active, but created a minute after the sidecar's writer: the PID
    # was recycled by an unrelated process, so the sidecar is stale.
    kernel32 = _fake_kernel32(exit_code=259, created_filetime=_CREATED + 60 * _ONE_SECOND_TICKS)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123, _CREATED) is False
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_tolerates_subsecond_creation_drift(monkeypatch):
    kernel32 = _fake_kernel32(exit_code=259, created_filetime=_CREATED + _ONE_SECOND_TICKS // 2)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123, _CREATED) is True
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_without_recorded_time_never_queries_times(monkeypatch):
    # Legacy sidecars carry no creation time: the probe stays unguarded and
    # must not consult GetProcessTimes at all.
    kernel32 = _fake_kernel32(exit_code=259, get_times=False)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123) is True
    kernel32.GetProcessTimes.assert_not_called()
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_returns_false_when_times_query_fails(monkeypatch):
    kernel32 = _fake_kernel32(exit_code=259, get_times=False)
    _use_fake_kernel32(monkeypatch, kernel32)

    assert _windows_pid_alive(123, _CREATED) is False
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_access_denied_stays_alive_with_recorded_time(monkeypatch):
    kernel32 = _fake_kernel32(handle=0)
    _use_fake_kernel32(monkeypatch, kernel32, last_error=5)

    assert _windows_pid_alive(123, _CREATED) is True
    kernel32.CloseHandle.assert_not_called()


def test_own_process_created_filetime_combines_filetime_parts(monkeypatch):
    kernel32 = _fake_kernel32(created_filetime=_CREATED)
    _use_fake_kernel32(monkeypatch, kernel32)
    monkeypatch.setattr(os, "name", "nt")

    assert _own_process_created_filetime() == _CREATED
    kernel32.CloseHandle.assert_called_once()


def test_own_process_created_filetime_is_none_when_open_fails(monkeypatch):
    kernel32 = _fake_kernel32(handle=0)
    _use_fake_kernel32(monkeypatch, kernel32, last_error=1168)
    monkeypatch.setattr(os, "name", "nt")

    assert _own_process_created_filetime() is None
    kernel32.CloseHandle.assert_not_called()


def test_own_process_created_filetime_is_none_when_times_query_fails(monkeypatch):
    kernel32 = _fake_kernel32(get_times=False)
    _use_fake_kernel32(monkeypatch, kernel32)
    monkeypatch.setattr(os, "name", "nt")

    assert _own_process_created_filetime() is None
    kernel32.CloseHandle.assert_called_once()


def test_windows_pid_alive_tolerance_boundary_is_inclusive(monkeypatch):
    # Exactly one second of drift still counts as the same process (<=),
    # in either direction; one tick beyond it does not.
    for drift, expected in (
        (_ONE_SECOND_TICKS, True),
        (-_ONE_SECOND_TICKS, True),
        (_ONE_SECOND_TICKS + 1, False),
        (-_ONE_SECOND_TICKS - 1, False),
    ):
        kernel32 = _fake_kernel32(exit_code=259, created_filetime=_CREATED + drift)
        _use_fake_kernel32(monkeypatch, kernel32)

        assert _windows_pid_alive(123, _CREATED) is expected
        kernel32.CloseHandle.assert_called_once()


@pytest.mark.skipif(os.name == "nt", reason="POSIX has no process creation time to record")
def test_own_process_created_filetime_is_none_on_posix():
    assert _own_process_created_filetime() is None


@pytest.mark.skipif(os.name == "nt", reason="the POSIX probe ignores recorded creation times")
def test_pid_alive_posix_ignores_recorded_creation_time():
    assert _pid_alive(os.getpid(), 1) is True
    assert _pid_alive(999999999, 1) is False

"""Headless tests for clip_metadata_reconciler.py: exact revisions and hydration."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import clip_identity
from clip_metadata_reconciler import (
    ClipMetadataReconciler,
    RevisionState,
    changed_fields,
)
from database.clip_repo import CastMember, ClipRecordModel, ClipRepository
from database.connection import AppDatabase
from rename_engine import VideoFile


@pytest.fixture
def repo(tmp_path):
    db = AppDatabase(str(tmp_path / "reconciler.db"))
    try:
        yield ClipRepository(db)
    finally:
        db.close()


def _path(tmp_path, name="reconciler.mp4"):
    path = tmp_path / name
    path.write_bytes(b"video")
    return path


def _bump_to_three(repo, path):
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title="V1"))
    record = repo.update_checked(str(path), record.revision, {"movie_title": "V2"})
    return repo.update_checked(str(path), record.revision, {"movie_title": "Record Title"})


def _video(path, record, revision):
    video = VideoFile(str(path))
    video.clip_id = record.clip_id
    video.record_revision = revision
    return video


@pytest.mark.parametrize(
    ("project_revision", "expected"),
    [
        (3, RevisionState.CURRENT),
        (2, RevisionState.STALE),
        (0, RevisionState.UNKNOWN),
        (4, RevisionState.CONFLICT),
    ],
)
def test_compare_uses_the_exact_revision_token(repo, tmp_path, project_revision, expected):
    path = _path(tmp_path)
    record = _bump_to_three(repo, path)
    video = _video(path, record, project_revision)

    comparison = ClipMetadataReconciler(repo).compare(video)

    assert comparison.state == expected
    assert comparison.record_revision == 3
    assert comparison.project_revision == project_revision
    assert comparison.record is not None
    assert comparison.record.record_id == record.record_id
    assert comparison.can_hydrate is (expected in (RevisionState.STALE, RevisionState.UNKNOWN))


def test_path_fallback_matches_when_the_project_has_no_clip_id(repo, tmp_path):
    path = _path(tmp_path)
    record = _bump_to_three(repo, path)
    video = VideoFile(str(path))
    video.record_revision = 2

    comparison = ClipMetadataReconciler(repo).compare(video)

    assert comparison.state == RevisionState.STALE
    assert comparison.clip_id == record.clip_id
    assert comparison.record is not None
    assert comparison.record.clip_id == record.clip_id


def test_identity_conflict_is_refused_by_refresh(repo, tmp_path):
    path = _path(tmp_path)
    record = _bump_to_three(repo, path)
    video = _video(path, record, record.revision)
    video.clip_id = clip_identity.mint_clip_id()
    video.movie_name = "Working Title"

    reconciler = ClipMetadataReconciler(repo)
    comparison = reconciler.compare(video)

    assert comparison.state == RevisionState.IDENTITY_CONFLICT
    assert comparison.can_hydrate is False
    report = reconciler.refresh([video])
    assert report.identity_conflict == 1
    assert report.hydrated == 0
    assert video.movie_name == "Working Title"


def test_missing_record_is_reported_not_invented(repo, tmp_path):
    video = VideoFile(str(_path(tmp_path, "absent.mp4")))

    comparison = ClipMetadataReconciler(repo).compare(video)

    assert comparison.state == RevisionState.MISSING
    assert comparison.record is None
    assert comparison.can_hydrate is False


def test_changed_fields_lists_every_durable_difference(repo, tmp_path):
    path = _path(tmp_path)
    record = repo.upsert(
        ClipRecordModel(
            path=str(path),
            movie_title="Record Title",
            year="2024",
            tmdb_movie_id=42,
            media_type="movie",
            content_type="movie",
            source="WEB-DL",
            scene_tag="Scene",
            resolution="1080p",
            media_format="HDR",
            duration="04:53",
            cast=[CastMember(code="HN1", name="Alice", tmdb_person_id=1)],
        )
    )
    video = VideoFile(str(path))
    video.clip_id = record.clip_id
    video.record_revision = record.revision
    video.movie_name = "Working Title"
    video.year = "1999"
    video.tmdb_movie_id = None
    video.media_type = ""
    video.content_type = ""
    video.source = "JHS"
    video.scene_tag = ""
    video.media_info = {"resolution": "720p", "media_format": "", "duration": ""}
    video.heroines = ["Bob"]

    differences = changed_fields(video, record)

    assert set(differences) == {
        "title",
        "year",
        "tmdb_movie_id",
        "media_type",
        "content_type",
        "source",
        "scene",
        "resolution",
        "media_format",
        "duration",
        "cast",
    }


def test_empty_record_values_do_not_count_as_differences(repo, tmp_path):
    path = _path(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title="Only Title"))
    video = VideoFile(str(path))
    video.clip_id = record.clip_id
    video.record_revision = record.revision
    video.movie_name = "Only Title"
    video.content_type = record.content_type
    video.source = "JHS"
    video.scene_tag = "Manual Scene"
    video.media_info = {"resolution": "720p"}
    video.heroines = ["Manual"]

    assert changed_fields(video, record) == ()


def test_hydrate_copies_every_durable_field_and_keeps_extra_media(repo, tmp_path):
    path = _path(tmp_path)
    record = repo.upsert(
        ClipRecordModel(
            path=str(path),
            movie_title="Record Title",
            year="2024",
            tmdb_movie_id=42,
            media_type="movie",
            content_type="movie",
            source="WEB-DL",
            scene_tag="Scene",
            resolution="1080p",
            media_format="HDR",
            duration="04:53",
            cast=[CastMember(code="HN1", name="Alice", tmdb_person_id=1)],
        )
    )
    video = VideoFile(str(path))
    video.media_info = {"width": 1920}

    ClipMetadataReconciler(repo).hydrate(video, record)

    assert video.record_revision == record.revision
    assert video.clip_id == record.clip_id
    assert video.movie_name == "Record Title"
    assert video.year == "2024"
    assert video.tmdb_movie_id == 42
    assert video.media_type == "movie"
    assert video.content_type == "movie"
    assert video.source == "WEB-DL"
    assert video.scene_tag == "Scene"
    assert video.heroines == ["Alice"]
    assert video.media_info["width"] == 1920
    assert video.media_info["resolution"] == "1080p"
    assert video.media_info["media_format"] == "HDR"
    assert video.media_info["duration"] == "04:53"


def test_hydrate_never_wipes_a_working_set_value_with_an_empty_record_value(repo, tmp_path):
    path = _path(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title="Record Title"))
    video = VideoFile(str(path))
    video.movie_name = "Stale Working Title"
    video.source = "JHS"
    video.scene_tag = "Manual Scene"
    video.media_info = {"resolution": "720p"}
    video.heroines = ["Manual"]

    ClipMetadataReconciler(repo).hydrate(video, record)

    assert video.movie_name == "Record Title"
    assert video.source == "JHS"
    assert video.scene_tag == "Manual Scene"
    assert video.media_info["resolution"] == "720p"
    assert video.heroines == ["Manual"]
    assert video.record_revision == record.revision


def test_refresh_hydrates_stale_and_unknown_but_never_conflict(repo, tmp_path):
    path = _path(tmp_path)
    record = _bump_to_three(repo, path)
    current = _video(path, record, 3)
    current.movie_name = "Record Title"
    stale = _video(path, record, 2)
    stale.movie_name = "Stale Working"
    unknown = _video(path, record, 0)
    unknown.movie_name = "Unknown Working"
    conflict = _video(path, record, 4)
    conflict.movie_name = "Conflict Working"
    missing = VideoFile(str(_path(tmp_path, "missing-record.mp4")))

    report = ClipMetadataReconciler(repo).refresh([current, stale, unknown, conflict, missing])

    assert report.compared == 5
    assert report.current == 1
    assert report.stale == 1
    assert report.unknown == 1
    assert report.conflict == 1
    assert report.missing == 1
    assert report.hydrated == 2
    assert stale.movie_name == "Record Title"
    assert unknown.movie_name == "Record Title"
    assert conflict.movie_name == "Conflict Working"
    assert conflict.record_revision == 4
    assert report.to_dict()["hydrated"] == 2

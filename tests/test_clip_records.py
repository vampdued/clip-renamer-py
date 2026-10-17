"""Tests for Clip Records: the durable current-state projection of each clip."""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database.actress_repo import ActressModel, ActressRepository
from database.clip_repo import (
    CastMember,
    ClipRecordModel,
    ClipRecorder,
    ClipRepository,
    path_key,
)
from database.connection import AppDatabase


class FakeClip:
    """Minimal stand-in for VideoFile — the recorder reads clips duck-typed."""

    def __init__(self, filepath, **overrides):
        self.filepath = filepath
        self.filename = os.path.basename(filepath)
        self.movie_name = "Pushpa The Rise"
        self.year = "2021"
        self.source = "WEB-DL"
        self.heroines = ["Rashmika Mandanna"]
        self.scene_tag = "Climax"
        self.media_info = {"resolution": "1080p", "media_format": "SDR", "duration": "412"}
        for key, value in overrides.items():
            setattr(self, key, value)


@pytest.fixture
def temp_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = AppDatabase(os.path.join(tmpdir, "test.db"))
        yield db
        db.close()


@pytest.fixture
def clip_repo(temp_db):
    return ClipRepository(temp_db)


@pytest.fixture
def actress_repo(temp_db):
    repo = ActressRepository(temp_db)
    repo.upsert(ActressModel(canonical_name="Rashmika Mandanna", code="HN26", tmdb_id=1723113))
    repo.upsert(ActressModel(canonical_name="Samantha Ruth Prabhu", code="HN7", tmdb_id=1, aliases=["Sam"]))
    return repo


# --- Identity --------------------------------------------------------------


def test_path_key_is_idempotent_and_normalised():
    raw = os.path.join("some", "dir", "..", "clip.mp4")
    assert path_key(raw) == path_key(path_key(raw))
    assert path_key("clip.mp4") == os.path.normcase("clip.mp4")


def test_path_key_is_stable_across_separator_variants():
    assert path_key("a/b.mp4") == path_key(os.path.normpath("a/b.mp4"))


@pytest.mark.skipif(sys.platform != "win32", reason="case folding is a Windows filesystem property")
def test_path_key_folds_case_on_windows():
    assert path_key("C:/Movies/Clip.MP4") == path_key("c:\\movies\\clip.mp4")


# --- Repository ------------------------------------------------------------


def test_upsert_creates_and_reads_back(clip_repo):
    record = ClipRecordModel(
        path=os.path.abspath("movies/clip.mp4"),
        original_path=os.path.abspath("incoming/clip.mp4"),
        filename="Movie.2021.1080p.WEB-DL.HN26.Climax.mp4",
        movie_title="Pushpa The Rise",
        year="2021",
        tmdb_movie_id=693134,
        media_type="movie",
        resolution="1080p",
        media_format="SDR",
        duration="412",
        source="WEB-DL",
        scene_tag="Climax",
        cast=[CastMember(code="HN26", name="Rashmika Mandanna", tmdb_person_id=1723113)],
    )

    clip_repo.upsert(record)
    fetched = clip_repo.get(record.path)

    assert fetched is not None
    assert fetched.movie_title == "Pushpa The Rise"
    assert fetched.tmdb_movie_id == 693134
    assert fetched.media_type == "movie"
    assert fetched.cast == [CastMember(code="HN26", name="Rashmika Mandanna", tmdb_person_id=1723113)]
    assert clip_repo.count() == 1


def test_upsert_replaces_in_place_keyed_by_path(clip_repo):
    path = os.path.abspath("movies/clip.mp4")
    clip_repo.upsert(ClipRecordModel(path=path, movie_title="First", year="2021"))
    clip_repo.upsert(ClipRecordModel(path=path, movie_title="Second", year="2022"))

    assert clip_repo.count() == 1
    fetched = clip_repo.get(path)
    assert fetched.movie_title == "Second"
    assert fetched.year == "2022"


def test_get_returns_none_for_unknown_path(clip_repo):
    assert clip_repo.get(os.path.abspath("nope.mp4")) is None


def test_cast_round_trips_through_json(clip_repo):
    path = os.path.abspath("movies/cast.mp4")
    clip_repo.upsert(
        ClipRecordModel(
            path=path,
            cast=[
                CastMember(code="HN7", name="Samantha Ruth Prabhu", tmdb_person_id=1),
                CastMember(code="", name="Unknown Performer", tmdb_person_id=None),
            ],
        )
    )

    fetched = clip_repo.get(path)
    assert [member.code for member in fetched.cast] == ["HN7", ""]
    assert fetched.cast[1].name == "Unknown Performer"


def test_get_all_orders_most_recently_updated_first(clip_repo):
    clip_repo.upsert(
        ClipRecordModel(path=os.path.abspath("a.mp4"), movie_title="A", updated_at="2026-01-01T00:00:00")
    )
    clip_repo.upsert(
        ClipRecordModel(path=os.path.abspath("b.mp4"), movie_title="B", updated_at="2026-06-01T00:00:00")
    )

    assert [record.movie_title for record in clip_repo.get_all()] == ["B", "A"]


def test_get_all_respects_limit(clip_repo):
    for index in range(3):
        clip_repo.upsert(ClipRecordModel(path=os.path.abspath(f"{index}.mp4")))
    assert len(clip_repo.get_all(limit=2)) == 2


def test_stale_since_returns_only_older_records(clip_repo):
    old = os.path.abspath("old.mp4")
    recent = os.path.abspath("recent.mp4")
    clip_repo.upsert(ClipRecordModel(path=old, last_seen_at="2026-01-01T00:00:00"))
    clip_repo.upsert(ClipRecordModel(path=recent, last_seen_at="2026-09-01T00:00:00"))

    stale = clip_repo.stale_since("2026-06-01T00:00:00")

    assert [record.path for record in stale] == [old]


def test_is_stale_reflects_the_filesystem(tmp_path, clip_repo):
    present = tmp_path / "present.mp4"
    present.write_text("x", encoding="utf-8")
    clip_repo.upsert(ClipRecordModel(path=str(present)))
    clip_repo.upsert(ClipRecordModel(path=str(tmp_path / "gone.mp4")))

    assert clip_repo.get(str(present)).is_stale is False
    assert clip_repo.get(str(tmp_path / "gone.mp4")).is_stale is True


def test_delete_and_clear_all(clip_repo):
    first = os.path.abspath("one.mp4")
    clip_repo.upsert(ClipRecordModel(path=first))
    clip_repo.upsert(ClipRecordModel(path=os.path.abspath("two.mp4")))

    assert clip_repo.delete(first) is True
    assert clip_repo.delete(first) is False
    assert clip_repo.count() == 1

    clip_repo.clear_all()
    assert clip_repo.count() == 0


def test_record_serialises_to_contract_dict(clip_repo):
    path = os.path.abspath("movies/clip.mp4")
    record = ClipRecordModel(
        path=path,
        cast=[CastMember(code="HN26", name="Rashmika Mandanna", tmdb_person_id=1723113)],
    )
    payload = record.to_dict()

    assert payload["path"] == path
    assert payload["cast"][0] == {"code": "HN26", "name": "Rashmika Mandanna", "tmdb_person_id": 1723113}
    assert "tmdb_movie_id" in payload


# --- ClipRecorder projection ----------------------------------------------


def test_recorder_projects_clip_fields(clip_repo):
    ticks = iter(["2026-10-17T10:00:00", "2026-10-17T10:00:00"])
    recorder = ClipRecorder(clip_repo, clock=lambda: next(ticks, "2026-10-17T10:00:00"))
    clip = FakeClip(os.path.abspath("movies/clip.mp4"))

    record = recorder.record(clip)

    assert record.movie_title == "Pushpa The Rise"
    assert record.year == "2021"
    assert record.resolution == "1080p"
    assert record.media_format == "SDR"
    assert record.duration == "412"
    assert record.source == "WEB-DL"
    assert record.scene_tag == "Climax"
    assert record.filename == "clip.mp4"
    assert record.original_path == record.path


def test_recorder_resolves_cast_codes_and_tmdb_ids(clip_repo, actress_repo):
    recorder = ClipRecorder(clip_repo, actress_repo)
    clip = FakeClip(os.path.abspath("movies/clip.mp4"), heroines=["Rashmika Mandanna", "Sam"])

    record = recorder.record(clip)

    assert record.cast == [
        CastMember(code="HN26", name="Rashmika Mandanna", tmdb_person_id=1723113),
        CastMember(code="HN7", name="Samantha Ruth Prabhu", tmdb_person_id=1),
    ]


def test_recorder_keeps_unresolved_performer_visible(clip_repo, actress_repo):
    recorder = ClipRecorder(clip_repo, actress_repo)
    clip = FakeClip(os.path.abspath("movies/clip.mp4"), heroines=["Nobody Known"])

    record = recorder.record(clip)

    assert record.cast == [CastMember(code="", name="Nobody Known", tmdb_person_id=None)]


def test_recorder_records_movie_identity_when_supplied(clip_repo):
    recorder = ClipRecorder(clip_repo)
    clip = FakeClip(os.path.abspath("movies/clip.mp4"))

    record = recorder.record(
        clip,
        movie={"id": 693134, "title": "Pushpa: The Rise", "year": "2021", "media_type": "movie"},
    )

    assert record.tmdb_movie_id == 693134
    assert record.movie_title == "Pushpa: The Rise"
    assert record.media_type == "movie"


def test_recorder_claims_no_tmdb_identity_when_absent(clip_repo):
    recorder = ClipRecorder(clip_repo)
    record = recorder.record(FakeClip(os.path.abspath("movies/clip.mp4")))

    assert record.tmdb_movie_id is None
    assert record.media_type == ""


def test_recorder_records_the_renamed_moment(clip_repo):
    recorder = ClipRecorder(clip_repo, clock=lambda: "2026-10-17T12:00:00")
    clip = FakeClip(os.path.abspath("movies/New.Name.mp4"))
    clip.filepath = os.path.abspath("movies/New.Name.mp4")

    record = recorder.record(clip, original_path=os.path.abspath("incoming/Old.Name.mp4"), renamed=True)

    assert record.renamed_at == "2026-10-17T12:00:00"
    assert record.original_path == os.path.abspath("incoming/Old.Name.mp4")


def test_reresolution_preserves_the_renamed_moment_and_original_path(clip_repo):
    """Applying details later must not erase that the clip was renamed, or where it came from."""
    destination = os.path.abspath("movies/New.Name.mp4")
    source = os.path.abspath("incoming/Old.Name.mp4")
    ClipRecorder(clip_repo, clock=lambda: "2026-10-17T12:00:00").record(
        FakeClip(destination), original_path=source, renamed=True
    )

    later = ClipRecorder(clip_repo, clock=lambda: "2026-10-18T09:00:00").record(
        FakeClip(destination, movie_name="Corrected Title")
    )

    assert later.renamed_at == "2026-10-17T12:00:00"
    assert later.original_path == source
    assert later.movie_title == "Corrected Title"
    assert later.updated_at == "2026-10-18T09:00:00"
    assert clip_repo.count() == 1


def test_recorder_stamps_last_seen_and_updated(clip_repo):
    recorder = ClipRecorder(clip_repo, clock=lambda: "2026-10-17T12:00:00")
    record = recorder.record(FakeClip(os.path.abspath("movies/clip.mp4")))

    assert record.last_seen_at == "2026-10-17T12:00:00"
    assert record.updated_at == "2026-10-17T12:00:00"


def test_recorder_reuses_the_codebook_lookup_across_clips(clip_repo, actress_repo, monkeypatch):
    recorder = ClipRecorder(clip_repo, actress_repo)
    calls = []
    original = actress_repo.get_all

    def counting_get_all(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(actress_repo, "get_all", counting_get_all)

    recorder.record(FakeClip(os.path.abspath("a.mp4")))
    recorder.record(FakeClip(os.path.abspath("b.mp4")))

    assert len(calls) == 1


def test_recorder_invalidate_forces_a_codebook_reread(clip_repo, actress_repo, monkeypatch):
    recorder = ClipRecorder(clip_repo, actress_repo)
    calls = []
    original = actress_repo.get_all

    def counting_get_all(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(actress_repo, "get_all", counting_get_all)

    recorder.record(FakeClip(os.path.abspath("a.mp4")))
    recorder.invalidate()
    recorder.record(FakeClip(os.path.abspath("b.mp4")))

    assert len(calls) == 2


def test_recorder_without_an_actress_repository_keeps_names(clip_repo):
    record = ClipRecorder(clip_repo).record(FakeClip(os.path.abspath("clip.mp4")))

    assert record.cast == [CastMember(code="", name="Rashmika Mandanna", tmdb_person_id=None)]


def test_recorder_ignores_blank_performer_names(clip_repo):
    record = ClipRecorder(clip_repo).record(
        FakeClip(os.path.abspath("clip.mp4"), heroines=["  ", "", "Rashmika Mandanna"])
    )

    assert [member.name for member in record.cast] == ["Rashmika Mandanna"]


def test_recorder_tolerates_a_clip_that_was_never_probed(clip_repo):
    record = ClipRecorder(clip_repo).record(
        FakeClip(os.path.abspath("clip.mp4"), media_info={}, heroines=[])
    )

    assert record.resolution == ""
    assert record.duration == ""
    assert record.cast == []


def test_recorder_rejects_a_non_numeric_tmdb_movie_id(clip_repo):
    record = ClipRecorder(clip_repo).record(
        FakeClip(os.path.abspath("clip.mp4")), movie={"id": "not-a-number", "title": "X"}
    )

    assert record.tmdb_movie_id is None
    assert record.movie_title == "X"

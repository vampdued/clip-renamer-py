"""Tests for Clip Records: the durable current-state projection of each clip."""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import clip_identity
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
        self.cast = ["Rashmika Mandanna"]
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


# --- Clip ID primitive -----------------------------------------------------


def test_mint_clip_id_is_canonical_and_random():
    minted = {clip_identity.mint_clip_id() for _ in range(200)}

    assert len(minted) == 200
    assert all(clip_identity.is_valid_clip_id(value) for value in minted)
    assert all(len(value) == clip_identity.CLIP_ID_LENGTH for value in minted)
    assert all(value.startswith(clip_identity.CLIP_ID_PREFIX) for value in minted)
    assert all(set(value[3:]) <= set(clip_identity.CLIP_ID_ALPHABET) for value in minted)


def test_is_valid_clip_id_is_anchored_and_lowercase_only():
    assert clip_identity.is_valid_clip_id("cr_7k3m2q9xrt")
    assert not clip_identity.is_valid_clip_id("CR_7K3M2Q9XRT")
    assert not clip_identity.is_valid_clip_id("cr_7k3m2q9xrt.mkv")
    assert not clip_identity.is_valid_clip_id("xcr_7k3m2q9xrt")
    assert not clip_identity.is_valid_clip_id("cr_7k3m2q9xr")
    assert not clip_identity.is_valid_clip_id("cr_7k3m2q9xrtt")
    assert not clip_identity.is_valid_clip_id("cr_7k3m2q9xri")  # 'i' is not Crockford
    assert not clip_identity.is_valid_clip_id(None)
    assert not clip_identity.is_valid_clip_id(123)


def test_normalize_clip_id_forgives_case_and_whitespace():
    assert clip_identity.normalize_clip_id("  CR_7K3M2Q9XRT ") == "cr_7k3m2q9xrt"
    assert clip_identity.normalize_clip_id("not-an-id") is None


def test_extract_clip_id_uses_only_the_last_stem_token():
    expected = "cr_7k3m2q9xrt"
    assert clip_identity.extract_clip_id(f"Movie.2024.2160p.NF.HDR10.Scene.{expected}.mkv") == expected
    assert clip_identity.extract_clip_id(f"C:\\Movies\\Movie.{expected}.mkv") == expected
    assert clip_identity.extract_clip_id(f"/movies/Movie.{expected.upper()}.MP4") == expected
    assert clip_identity.extract_clip_id(f"{expected}.mkv") == expected
    # A middle token, a directory token, and a plain filename are not IDs.
    assert clip_identity.extract_clip_id(f"Movie.{expected}.Scene.mkv") is None
    assert clip_identity.extract_clip_id(f"/movies/{expected}/clip.mkv") is None
    assert clip_identity.extract_clip_id("Movie.2024.mkv") is None
    assert clip_identity.extract_clip_id(None) is None
    assert clip_identity.extract_clip_id(123) is None


def test_strip_clip_id_preserves_directory_and_extension():
    expected = "cr_7k3m2q9xrt"
    assert clip_identity.strip_clip_id(f"/movies/Movie.2024.{expected}.mkv") == "/movies/Movie.2024.mkv"
    assert clip_identity.strip_clip_id(f"C:\\Movies\\Movie.{expected}.mkv") == "C:\\Movies\\Movie.mkv"
    assert clip_identity.strip_clip_id(f"Movie.{expected}.mkv") == "Movie.mkv"
    assert clip_identity.strip_clip_id("Movie.2024.mkv") == "Movie.2024.mkv"


def test_insert_clip_id_appends_the_id_and_is_idempotent():
    expected = "cr_7k3m2q9xrt"
    inserted = clip_identity.insert_clip_id("/movies/Movie.2024.mkv", expected)

    assert inserted == f"/movies/Movie.2024.{expected}.mkv"
    assert clip_identity.insert_clip_id(inserted, expected) == inserted
    assert clip_identity.extract_clip_id(inserted) == expected

    replaced = clip_identity.insert_clip_id(inserted, "cr_0000000000")
    assert replaced == "/movies/Movie.2024.cr_0000000000.mkv"
    assert clip_identity.extract_clip_id(replaced) == "cr_0000000000"


def test_clip_id_suffix_rejects_a_non_id():
    with pytest.raises(ValueError):
        clip_identity.clip_id_suffix("7k3m2q9xrt")
    with pytest.raises(ValueError):
        clip_identity.insert_clip_id("Movie.mkv", "not-an-id")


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
    fetched = clip_repo.get_by_path(record.path)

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
    fetched = clip_repo.get_by_path(path)
    assert fetched.movie_title == "Second"
    assert fetched.year == "2022"


def test_get_returns_none_for_unknown_path(clip_repo):
    assert clip_repo.get_by_path(os.path.abspath("nope.mp4")) is None


# --- Clip identity in the repository ---------------------------------------


def test_upsert_mints_a_distinct_canonical_id_for_each_new_record(clip_repo):
    first = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("one.mp4")))
    second = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("two.mp4")))

    assert clip_identity.is_valid_clip_id(first.clip_id)
    assert clip_identity.is_valid_clip_id(second.clip_id)
    assert first.clip_id != second.clip_id
    assert clip_repo.get_by_path(first.path).clip_id == first.clip_id


def test_upsert_keeps_the_id_when_the_same_path_is_rewritten(clip_repo):
    path = os.path.abspath("movies/clip.mp4")
    first = clip_repo.upsert(ClipRecordModel(path=path, movie_title="First"))
    second = clip_repo.upsert(ClipRecordModel(path=path, movie_title="Second"))

    assert second.clip_id == first.clip_id
    assert second.record_id == first.record_id
    assert second.revision == first.revision + 1
    assert clip_repo.count() == 1


def test_upsert_resolves_by_clip_id_and_rekeys_the_row(clip_repo):
    old_path = os.path.abspath("movies/old.mp4")
    new_path = os.path.abspath("movies/new.mp4")
    first = clip_repo.upsert(
        ClipRecordModel(path=old_path, original_path=os.path.abspath("incoming/source.mp4"), movie_title="Keep")
    )

    moved = clip_repo.upsert(ClipRecordModel(path=new_path, clip_id=first.clip_id, movie_title="Keep"))

    assert moved.record_id == first.record_id
    assert moved.clip_id == first.clip_id
    assert moved.path == new_path
    assert moved.movie_title == "Keep"
    assert clip_repo.count() == 1
    assert clip_repo.get_by_path(old_path) is None


def test_upsert_refuses_to_merge_two_different_clip_ids(clip_repo):
    first = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("one.mp4")))
    second = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("two.mp4")))

    with pytest.raises(ValueError):
        clip_repo.upsert(ClipRecordModel(path=second.path, clip_id=first.clip_id))

    assert clip_repo.count() == 2
    assert clip_repo.get_by_path(first.path).clip_id == first.clip_id
    assert clip_repo.get_by_path(second.path).clip_id == second.clip_id


def test_upsert_rejects_a_malformed_clip_id(clip_repo):
    with pytest.raises(ValueError):
        clip_repo.upsert(ClipRecordModel(path=os.path.abspath("clip.mp4"), clip_id="not-a-clip-id"))


def test_mint_collision_is_retried_with_a_fresh_id(clip_repo, monkeypatch):
    first = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("one.mp4")))
    sequence = iter([first.clip_id, "cr_1111111111"])
    monkeypatch.setattr(clip_identity, "mint_clip_id", lambda: next(sequence))

    second = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("two.mp4")))

    assert second.clip_id == "cr_1111111111"
    assert clip_repo.count() == 2


def test_get_by_clip_id_normalizes_case_and_whitespace(clip_repo):
    record = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("clip.mp4")))

    assert clip_repo.get_by_clip_id(record.clip_id.upper()).record_id == record.record_id
    assert clip_repo.get_by_clip_id(f"  {record.clip_id} ").record_id == record.record_id
    assert clip_repo.get_by_clip_id("not-an-id") is None
    assert clip_repo.get_by_clip_id(None) is None


def test_record_round_trips_size_and_mtime(clip_repo):
    path = os.path.abspath("clip.mp4")
    clip_repo.upsert(ClipRecordModel(path=path, size_bytes=12345, mtime=1700000000))

    fetched = clip_repo.get_by_path(path)
    assert fetched.size_bytes == 12345
    assert fetched.mtime == 1700000000
    assert fetched.to_dict()["clip_id"] == fetched.clip_id


def test_rekey_moves_one_row_and_preserves_identity_and_metadata(clip_repo):
    old_path = os.path.abspath("movies/old.mp4")
    new_path = os.path.abspath("movies/new.mp4")
    source = os.path.abspath("incoming/source.mp4")
    created = clip_repo.upsert(
        ClipRecordModel(
            path=old_path,
            original_path=source,
            movie_title="Keep",
            tmdb_movie_id=42,
            cast=[CastMember(code="HN26", name="Rashmika Mandanna", tmdb_person_id=1723113)],
            size_bytes=10,
            mtime=20,
        )
    )

    moved = clip_repo.rekey(old_path, new_path, size_bytes=100, mtime=200)

    assert moved.record_id == created.record_id
    assert moved.clip_id == created.clip_id
    assert moved.path == new_path
    assert moved.filename == "new.mp4"
    assert moved.original_path == source
    assert moved.movie_title == "Keep"
    assert moved.tmdb_movie_id == 42
    assert moved.cast == created.cast
    assert moved.size_bytes == 100
    assert moved.mtime == 200
    assert moved.revision == created.revision + 1
    assert clip_repo.count() == 1
    assert clip_repo.get_by_path(old_path) is None


def test_rekey_removes_an_untracked_destination_duplicate(clip_repo, temp_db):
    old_path = os.path.abspath("movies/old.mp4")
    new_path = os.path.abspath("movies/new.mp4")
    created = clip_repo.upsert(ClipRecordModel(path=old_path))
    # A legacy path-only row (NULL ID) already occupies the destination.
    with temp_db.transaction() as conn:
        conn.execute(
            "INSERT INTO clip_records (path_key, path, last_seen_at, updated_at) VALUES (?, ?, '', '')",
            (path_key(new_path), new_path),
        )

    moved = clip_repo.rekey(old_path, new_path)

    assert moved.clip_id == created.clip_id
    assert clip_repo.count() == 1
    assert clip_repo.get_by_path(new_path).clip_id == created.clip_id


def test_rekey_refuses_to_overwrite_a_different_clip(clip_repo):
    first = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("one.mp4")))
    second = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("two.mp4")))

    with pytest.raises(ValueError):
        clip_repo.rekey(first.path, second.path)

    assert clip_repo.count() == 2
    assert clip_repo.get_by_path(second.path).clip_id == second.clip_id


def test_rekey_returns_none_when_nothing_matches(clip_repo):
    assert clip_repo.rekey(os.path.abspath("missing.mp4"), os.path.abspath("new.mp4")) is None


def test_rekey_can_locate_by_clip_id_when_the_old_path_is_unknown(clip_repo):
    record = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("moved-externally.mp4")))
    new_path = os.path.abspath("found-again.mp4")

    moved = clip_repo.rekey("", new_path, clip_id=record.clip_id)

    assert moved.clip_id == record.clip_id
    assert moved.path == new_path
    assert clip_repo.count() == 1


def test_rekey_refuses_a_clip_id_that_does_not_match_the_old_path(clip_repo):
    first = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("one.mp4")))
    second = clip_repo.upsert(ClipRecordModel(path=os.path.abspath("two.mp4")))

    with pytest.raises(ValueError):
        clip_repo.rekey(first.path, os.path.abspath("renamed.mp4"), clip_id=second.clip_id)

    assert clip_repo.count() == 2
    assert clip_repo.get_by_path(first.path).clip_id == first.clip_id


def test_rekey_lazily_mints_an_id_for_a_legacy_row(clip_repo, temp_db):
    old_path = os.path.abspath("legacy.mp4")
    new_path = os.path.abspath("renamed.mp4")
    with temp_db.transaction() as conn:
        conn.execute(
            "INSERT INTO clip_records (path_key, path, last_seen_at, updated_at) VALUES (?, ?, '', '')",
            (path_key(old_path), old_path),
        )

    moved = clip_repo.rekey(old_path, new_path)

    assert clip_identity.is_valid_clip_id(moved.clip_id)
    assert moved.path == new_path
    assert clip_repo.count() == 1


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

    fetched = clip_repo.get_by_path(path)
    assert [member.code for member in fetched.cast] == ["HN7", ""]
    assert fetched.cast[1].name == "Unknown Performer"


def test_get_all_orders_most_recently_updated_first(clip_repo):
    clip_repo.upsert(ClipRecordModel(path=os.path.abspath("a.mp4"), movie_title="A", updated_at="2026-01-01T00:00:00"))
    clip_repo.upsert(ClipRecordModel(path=os.path.abspath("b.mp4"), movie_title="B", updated_at="2026-06-01T00:00:00"))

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

    assert clip_repo.get_by_path(str(present)).is_stale is False
    assert clip_repo.get_by_path(str(tmp_path / "gone.mp4")).is_stale is True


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
    clip = FakeClip(os.path.abspath("movies/clip.mp4"), cast=["Rashmika Mandanna", "Sam"])

    record = recorder.record(clip)

    assert record.cast == [
        CastMember(code="HN26", name="Rashmika Mandanna", tmdb_person_id=1723113),
        CastMember(code="HN7", name="Samantha Ruth Prabhu", tmdb_person_id=1),
    ]


def test_recorder_keeps_unresolved_performer_visible(clip_repo, actress_repo):
    recorder = ClipRecorder(clip_repo, actress_repo)
    clip = FakeClip(os.path.abspath("movies/clip.mp4"), cast=["Nobody Known"])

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
    assert record.content_type == "movie"


def test_recorder_upgrades_the_other_fallback_when_media_evidence_arrives(clip_repo):
    recorder = ClipRecorder(clip_repo)
    clip = FakeClip(os.path.abspath("movies/clip.mp4"))

    first = recorder.record(clip)
    assert first.content_type == "other"

    clip.media_type = "movie"
    second = recorder.record(clip)
    assert second.content_type == "movie"

    clip.media_type = "tv"
    clip.content_type = "tv"
    third = recorder.record(
        clip,
        movie={"id": 900, "title": "A Show", "year": "2024", "media_type": "tv"},
    )
    assert third.media_type == "tv"
    assert third.content_type == "tv"


def test_recorder_preserves_an_explicit_non_other_content_type(clip_repo):
    recorder = ClipRecorder(clip_repo)
    clip = FakeClip(os.path.abspath("movies/clip.mp4"), content_type="tv", media_type="movie")

    record = recorder.record(
        clip,
        movie={"id": 42, "title": "A Movie", "year": "2024", "media_type": "movie"},
    )

    assert record.media_type == "movie"
    assert record.content_type == "tv"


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
    record = ClipRecorder(clip_repo).record(FakeClip(os.path.abspath("clip.mp4"), cast=["  ", "", "Rashmika Mandanna"]))

    assert [member.name for member in record.cast] == ["Rashmika Mandanna"]


def test_recorder_tolerates_a_clip_that_was_never_probed(clip_repo):
    record = ClipRecorder(clip_repo).record(FakeClip(os.path.abspath("clip.mp4"), media_info={}, cast=[]))

    assert record.resolution == ""
    assert record.duration == ""
    assert record.cast == []


def test_recorder_rejects_a_non_numeric_tmdb_movie_id(clip_repo):
    record = ClipRecorder(clip_repo).record(
        FakeClip(os.path.abspath("clip.mp4")), movie={"id": "not-a-number", "title": "X"}
    )

    assert record.tmdb_movie_id is None
    assert record.movie_title == "X"


# --- Clip identity through the recorder ------------------------------------


def test_recorder_merges_a_poorer_observation_without_losing_identity_or_metadata(clip_repo, actress_repo):
    path = os.path.abspath("movies/clip.mp4")
    first = ClipRecorder(clip_repo, actress_repo, clock=lambda: "2026-10-17T10:00:00").record(
        FakeClip(path),
        movie={"id": 693134, "title": "Pushpa: The Rise", "year": "2021", "media_type": "movie"},
    )

    poorer = FakeClip(path, cast=[], media_info={}, movie_name="", year="", source="", scene_tag="")
    second = ClipRecorder(clip_repo, actress_repo, clock=lambda: "2026-10-18T10:00:00").record(poorer)

    assert second.clip_id == first.clip_id
    assert second.record_id == first.record_id
    assert second.tmdb_movie_id == 693134
    assert second.movie_title == "Pushpa: The Rise"
    assert second.year == "2021"
    assert second.media_type == "movie"
    assert second.resolution == "1080p"
    assert second.media_format == "SDR"
    assert second.duration == "412"
    assert second.cast == first.cast
    assert second.original_path == first.original_path
    assert second.scene_tag == "Climax"
    assert clip_repo.count() == 1


def test_recorder_keeps_identity_and_provenance_across_two_renames(clip_repo):
    imported = os.path.abspath("incoming/Original.mkv")
    first_rename = os.path.abspath("movies/First.Name.mkv")
    second_rename = os.path.abspath("movies/Second.Name.mkv")
    first = ClipRecorder(clip_repo, clock=lambda: "2026-10-17T10:00:00").record(
        FakeClip(first_rename), original_path=imported, renamed=True
    )

    second = ClipRecorder(clip_repo, clock=lambda: "2026-10-18T10:00:00").record(
        FakeClip(second_rename), original_path=first_rename, renamed=True
    )

    assert second.clip_id == first.clip_id
    assert second.record_id == first.record_id
    assert second.path == second_rename
    assert second.original_path == imported
    assert second.renamed_at == "2026-10-18T10:00:00"
    assert clip_repo.count() == 1
    assert clip_repo.get_by_path(first_rename) is None


def test_recorder_rekeys_a_legacy_record_found_by_original_path(clip_repo, temp_db):
    old_path = os.path.abspath("incoming/Legacy.mkv")
    new_path = os.path.abspath("movies/Renamed.mkv")
    with temp_db.transaction() as conn:
        conn.execute(
            "INSERT INTO clip_records "
            "(path_key, path, original_path, filename, movie_title, last_seen_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, '', '')",
            (path_key(old_path), old_path, old_path, "Legacy.mkv", "Legacy"),
        )
    legacy_id = temp_db.fetchone("SELECT rowid FROM clip_records WHERE path_key = ?", (path_key(old_path),))[0]

    record = ClipRecorder(clip_repo).record(FakeClip(new_path), original_path=old_path, renamed=True)

    assert clip_identity.is_valid_clip_id(record.clip_id)
    assert record.record_id == legacy_id
    assert record.original_path == old_path
    assert record.movie_title == "Pushpa The Rise"
    assert clip_repo.count() == 1
    assert clip_repo.get_by_path(old_path) is None
    assert clip_repo.get_by_path(new_path).clip_id == record.clip_id


def test_recorder_extracts_an_id_from_the_filename(clip_repo):
    expected = "cr_7k3m2q9xrt"
    path = os.path.abspath(os.path.join("movies", f"Movie.2024.{expected}.mkv"))

    record = ClipRecorder(clip_repo).record(FakeClip(path))

    assert record.clip_id == expected
    assert clip_repo.get_by_clip_id(expected).record_id == record.record_id


def test_recorder_records_file_stats(clip_repo, tmp_path):
    media = tmp_path / "clip.mkv"
    media.write_bytes(b"abcde")

    record = ClipRecorder(clip_repo).record(FakeClip(str(media)))

    assert record.size_bytes == 5
    assert record.mtime == int(os.stat(media).st_mtime)


def test_row_to_model_tolerates_null_cast_json(temp_db):
    repo = ClipRepository(temp_db)
    temp_db.execute(
        "INSERT INTO clip_records (clip_id, path, path_key, original_path, filename, cast_json, last_seen_at, updated_at) "
        "VALUES ('cr_1111111111', '/tmp/a.mp4', '/tmp/a.mp4', '/tmp/a.mp4', 'a.mp4', 'null', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    rec = repo.get_by_clip_id('cr_1111111111')
    assert rec is not None and rec.cast == []

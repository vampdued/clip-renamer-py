"""Headless tests for clip_enrichment.py: proposals, validation, and apply."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from clip_enrichment import (
    ClipEnrichment,
    EnrichmentValidationError,
    validate_content_type,
    validate_duration,
    validate_media_format,
    validate_media_type,
    validate_resolution,
    normalize_scene,
    validate_source,
    normalize_title,
    validate_tmdb_id,
    validate_year,
)
from database.clip_repo import ClipRecordModel, ClipRepository
from database.connection import AppDatabase


class FakeTmdb:
    """A deterministic stand-in for the parts of TmdbClient enrichment uses."""

    def __init__(
        self,
        *,
        token=True,
        search_results=None,
        by_title=None,
        by_id=None,
        credits=None,
    ):
        self.token = token
        self.search_results = list(search_results or [])
        self.by_title = {str(key).casefold(): value for key, value in (by_title or {}).items()}
        self.by_id = dict(by_id or {})
        self.credits = dict(credits or {})
        self.title_calls = []
        self.search_calls = []
        self.credit_calls = []
        self.saved = []

    def has_token(self):
        return self.token

    def find_movie_by_title(self, title, year=None):
        self.title_calls.append((title, year))
        return self.by_title.get(str(title).casefold())

    def find_movie_by_id(self, tmdb_id):
        return self.by_id.get(tmdb_id)

    def search_media(self, query, media_type="all"):
        self.search_calls.append((query, media_type))
        return list(self.search_results)

    def get_media_credits(self, tmdb_id, media_type="movie", female_only=False, limit=8):
        self.credit_calls.append((tmdb_id, media_type, female_only, limit))
        return list(self.credits.get((tmdb_id, media_type), []))

    def save_movie(self, movie):
        self.saved.append(dict(movie))


@pytest.fixture
def repo(tmp_path):
    db = AppDatabase(str(tmp_path / "enrichment.db"))
    try:
        yield ClipRepository(db)
    finally:
        db.close()


def _media_file(tmp_path, name="clip.mp4"):
    path = tmp_path / name
    path.write_bytes(b"video")
    return path


def _accepted(proposal):
    return {change.field for change in proposal.accepted_fields}


def _warning_codes(proposal):
    return {warning.code for warning in proposal.warnings}


def test_propose_then_apply_fills_evidence_and_preserves_manual_values(repo, tmp_path):
    path = _media_file(tmp_path)
    record = repo.upsert(
        ClipRecordModel(
            path=str(path),
            movie_title="Manual Title",
            year="1999",
            source="JHS",
            resolution="720p",
            content_type="other",
        )
    )
    tmdb = FakeTmdb(
        search_results=[
            {
                "id": 42,
                "title": "Manual Title",
                "year": "2024",
                "media_type": "movie",
            }
        ],
        credits={(42, "movie"): [{"name": "Alice"}, {"name": "Bob"}]},
    )
    enrichment = ClipEnrichment(
        repo,
        tmdb_client=tmdb,
        probe=lambda _path: {"resolution": "1080p", "media_format": "Dolby Vision", "duration": "1:04:53"},
    )

    proposal = enrichment.propose([{"src": str(path)}])[0]

    assert proposal.status == "ready"
    assert proposal.record_id == record.record_id
    assert proposal.record_revision == record.revision
    assert proposal.selected_movie is not None
    assert proposal.selected_movie.tmdb_id == 42
    by_field = {change.field: change for change in proposal.fields}
    assert by_field["title"].accepted is False
    assert by_field["year"].accepted is False
    assert by_field["resolution"].accepted is False
    assert by_field["media_format"].proposed == "DoVi"
    assert _accepted(proposal) == {
        "tmdb_movie_id",
        "media_type",
        "content_type",
        "cast",
        "media_format",
        "duration",
    }
    # Proposals are inert: the durable record is untouched before apply.
    before = repo.get_by_path(str(path))
    assert before.movie_title == "Manual Title"
    assert before.year == "1999"
    assert before.tmdb_movie_id is None
    assert before.revision == record.revision

    result = enrichment.apply([proposal])[0]

    assert result.status == "applied"
    assert set(result.changed_fields) == _accepted(proposal)
    assert result.revision_before == record.revision
    assert result.revision_after == record.revision + 1
    after = repo.get_by_path(str(path))
    assert after.movie_title == "Manual Title"
    assert after.year == "1999"
    assert after.source == "JHS"
    assert after.resolution == "720p"
    assert after.tmdb_movie_id == 42
    assert after.media_type == "movie"
    assert after.content_type == "movie"
    assert [member.name for member in after.cast] == ["Alice", "Bob"]
    assert after.media_format == "DoVi"
    assert after.duration == "1:04:53"
    assert after.revision == record.revision + 1
    assert tmdb.saved and tmdb.saved[0]["cast"] == ["Alice", "Bob"]


def test_ambiguous_match_returns_candidates_and_apply_writes_nothing(repo, tmp_path):
    path = _media_file(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title="Ambiguous Movie"))
    tmdb = FakeTmdb(
        search_results=[
            {"id": 1, "title": "Ambiguous Movie", "year": "2020", "media_type": "movie"},
            {"id": 2, "title": "Ambiguous Movie", "year": "2021", "media_type": "movie"},
        ]
    )
    enrichment = ClipEnrichment(repo, tmdb_client=tmdb, probe=lambda _path: {})

    proposal = enrichment.propose([{"src": str(path), "overrides": {"source": "webdl"}}])[0]

    assert proposal.status == "ambiguous"
    assert [candidate.tmdb_id for candidate in proposal.candidates] == [1, 2]
    assert "ambiguous_match" in _warning_codes(proposal)
    # The explicit override is a valid proposal, but the ambiguous match means
    # the whole item is inert rather than partially applied.
    assert "source" in _accepted(proposal)

    result = enrichment.apply([proposal])[0]

    assert result.status == "ambiguous"
    assert "nothing was written" in result.message
    after = repo.get_by_path(str(path))
    assert after.revision == record.revision
    assert after.source == ""


def test_explicit_tmdb_id_uses_cache_without_a_search(repo, tmp_path):
    path = _media_file(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title=""))
    tmdb = FakeTmdb(
        by_id={
            77: {
                "id": 77,
                "title": "Cached Show",
                "year": "2022",
                "media_type": "tv",
                "cast": ["Cached Actor"],
            }
        }
    )
    enrichment = ClipEnrichment(repo, tmdb_client=tmdb, probe=lambda _path: {})

    proposal = enrichment.propose([{"record_id": record.record_id, "tmdb_id": 77}])[0]

    assert proposal.status == "ready"
    assert proposal.selected_movie is not None
    assert proposal.selected_movie.media_type == "tv"
    assert _accepted(proposal) == {
        "title",
        "year",
        "tmdb_movie_id",
        "media_type",
        "content_type",
        "cast",
    }
    assert tmdb.title_calls == []
    assert tmdb.search_calls == []

    result = enrichment.apply([proposal])[0]

    assert result.status == "applied"
    after = repo.get_by_path(str(path))
    assert after.movie_title == "Cached Show"
    assert after.year == "2022"
    assert after.tmdb_movie_id == 77
    assert after.media_type == "tv"
    assert after.content_type == "tv"
    assert [member.name for member in after.cast] == ["Cached Actor"]


def test_missing_token_and_uncached_movie_is_invalid_and_inert(repo, tmp_path):
    path = _media_file(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title="Uncached"))
    enrichment = ClipEnrichment(
        repo,
        tmdb_client=FakeTmdb(token=False),
        probe=lambda _path: {},
    )

    proposal = enrichment.propose([{"src": str(path)}])[0]

    assert proposal.status == "invalid"
    assert "invalid_tmdb_target" in _warning_codes(proposal)
    result = enrichment.apply([proposal])[0]
    assert result.status == "invalid"
    assert repo.get_by_path(str(path)).revision == record.revision


def test_apply_refuses_stale_conflict_and_unknown_revisions(repo, tmp_path):
    path = _media_file(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title=""))
    enrichment = ClipEnrichment(repo, probe=lambda _path: {})
    proposal = enrichment.propose([{"src": str(path), "overrides": {"title": "Proposed"}}])[0]
    assert proposal.status == "ready"

    concurrent = repo.update_checked(
        str(path),
        record.revision,
        {"movie_title": "Concurrent"},
    )
    assert concurrent.revision == record.revision + 1

    stale = enrichment.apply([proposal])[0]
    assert stale.status == "stale"
    assert stale.revision_before == concurrent.revision
    assert repo.get_by_path(str(path)).movie_title == "Concurrent"

    proposal.record_revision = concurrent.revision + 1
    conflict = enrichment.apply([proposal])[0]
    assert conflict.status == "conflict"
    assert repo.get_by_path(str(path)).movie_title == "Concurrent"

    proposal.record_revision = 0
    unknown = enrichment.apply([proposal])[0]
    assert unknown.status == "unknown_revision"
    assert repo.get_by_path(str(path)).movie_title == "Concurrent"
    assert repo.get_by_path(str(path)).revision == concurrent.revision


def test_batch_apply_is_best_effort_per_clip(repo, tmp_path):
    first_path = _media_file(tmp_path, "first.mp4")
    second_path = _media_file(tmp_path, "second.mp4")
    first = repo.upsert(ClipRecordModel(path=str(first_path), movie_title=""))
    repo.upsert(ClipRecordModel(path=str(second_path), movie_title=""))
    enrichment = ClipEnrichment(repo, probe=lambda _path: {})
    proposals = enrichment.propose(
        [
            {"src": str(first_path), "overrides": {"title": "First Proposed"}},
            {"src": str(second_path), "overrides": {"title": "Second Proposed"}},
        ]
    )
    assert [proposal.status for proposal in proposals] == ["ready", "ready"]

    repo.update_checked(str(first_path), first.revision, {"movie_title": "Concurrent"})

    results = enrichment.apply(proposals)

    assert [result.status for result in results] == ["stale", "applied"]
    assert repo.get_by_path(str(first_path)).movie_title == "Concurrent"
    assert repo.get_by_path(str(second_path)).movie_title == "Second Proposed"


def test_explicit_overrides_are_validated_and_canonicalised(repo, tmp_path):
    path = _media_file(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title=""))
    enrichment = ClipEnrichment(repo, probe=lambda _path: {})

    proposal = enrichment.propose(
        [
            {
                "src": str(path),
                "overrides": {
                    "title": "Override Title",
                    "year": "2026",
                    "tmdb_movie_id": "99",
                    "media_type": "movie",
                    "content_type": "movie",
                    "cast": ["Alice"],
                    "resolution": "1080P",
                    "media_format": "dolby vision",
                    "duration": "1:04:53",
                    "source": "webdl",
                    "scene": " Dance ",
                },
            }
        ]
    )[0]

    assert proposal.status == "ready"
    assert _accepted(proposal) == {
        "title",
        "year",
        "tmdb_movie_id",
        "media_type",
        "content_type",
        "cast",
        "resolution",
        "media_format",
        "duration",
        "source",
        "scene",
    }
    result = enrichment.apply([proposal])[0]
    assert result.status == "applied"
    after = repo.get_by_path(str(path))
    assert after.movie_title == "Override Title"
    assert after.year == "2026"
    assert after.tmdb_movie_id == 99
    assert after.media_type == "movie"
    assert after.content_type == "movie"
    assert [member.name for member in after.cast] == ["Alice"]
    assert after.resolution == "1080p"
    assert after.media_format == "DoVi"
    assert after.duration == "1:04:53"
    assert after.source == "WEB-DL"
    assert after.scene_tag == "Dance"
    assert after.revision == record.revision + 1


def test_invalid_override_marks_the_whole_proposal_invalid(repo, tmp_path):
    path = _media_file(tmp_path)
    record = repo.upsert(ClipRecordModel(path=str(path), movie_title=""))
    enrichment = ClipEnrichment(repo, probe=lambda _path: {})

    proposal = enrichment.propose([{"src": str(path), "overrides": {"title": "Would Be Valid", "year": "99"}}])[0]

    assert proposal.status == "invalid"
    assert "invalid_override" in _warning_codes(proposal)
    result = enrichment.apply([proposal])[0]
    assert result.status == "invalid"
    after = repo.get_by_path(str(path))
    assert after.movie_title == ""
    assert after.revision == record.revision


def test_missing_record_and_invalid_batch_items_do_not_abort_batch(repo, tmp_path):
    path = _media_file(tmp_path)
    repo.upsert(ClipRecordModel(path=str(path), movie_title=""))
    enrichment = ClipEnrichment(repo, probe=lambda _path: {})

    proposals = enrichment.propose(
        [
            "not-an-object",
            {"src": str(path), "record_id": 1},
            {"src": str(path), "overrides": {"title": "Still Works"}},
            {"src": str(tmp_path / "absent.mp4")},
        ]
    )

    assert [proposal.status for proposal in proposals] == ["invalid", "invalid", "ready", "missing"]
    assert proposals[3].warnings[0].code == "record_missing"
    assert enrichment.apply([proposals[3]])[0].status == "missing"


def test_apply_can_route_through_an_injected_commit_callback(repo, tmp_path):
    path = _media_file(tmp_path)
    repo.upsert(ClipRecordModel(path=str(path), movie_title=""))
    enrichment = ClipEnrichment(repo, probe=lambda _path: {})
    proposal = enrichment.propose([{"src": str(path), "overrides": {"title": "Callback Title"}}])[0]
    calls = []

    def commit(record, fields, expected):
        calls.append((record.record_id, dict(fields), expected))
        return repo.update_checked(record.path, expected, {"movie_title": fields["title"]})

    result = enrichment.apply([proposal], commit=commit)[0]

    assert result.status == "applied"
    assert calls == [(proposal.record_id, {"title": "Callback Title"}, proposal.record_revision)]
    assert repo.get_by_path(str(path)).movie_title == "Callback Title"


@pytest.mark.parametrize(
    ("validator", "value", "expected"),
    [
        (normalize_title, None, ""),
        (validate_year, 2024, "2024"),
        (validate_resolution, "1080P", "1080p"),
        (validate_media_format, "Dolby Vision", "DoVi"),
        (validate_media_format, "dovi", "DoVi"),
        (validate_media_format, "HDR10+", "HDR10+"),
        (validate_duration, "04:53", "04:53"),
        (validate_duration, "1:04:53", "1:04:53"),
        (validate_content_type, "MOVIE", "movie"),
        (validate_media_type, "TV", "tv"),
        (validate_tmdb_id, "42", 42),
        (validate_tmdb_id, None, None),
        (validate_source, "webdl", "WEB-DL"),
        (normalize_scene, "  Climax ", "Climax"),
    ],
)
def test_validators_accept_and_canonicalise(validator, value, expected):
    assert validator(value) == expected


@pytest.mark.parametrize(
    ("validator", "value"),
    [
        (validate_year, "24"),
        (validate_year, "9999"),
        (validate_resolution, "4k"),
        (validate_media_format, "HDR11"),
        (validate_duration, "1:2:3"),
        (validate_content_type, "series"),
        (validate_media_type, "film"),
        (validate_tmdb_id, 0),
        (validate_tmdb_id, -5),
        (validate_tmdb_id, True),
        (validate_tmdb_id, "not-an-id"),
    ],
)
def test_validators_reject_out_of_contract_values(validator, value):
    with pytest.raises(EnrichmentValidationError):
        validator(value)

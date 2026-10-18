"""Tests for actress_resolver.ActressResolver: the single name -> code rulebook."""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from actress_resolver import ActressResolver, ResolvedActress
from database.actress_repo import ActressModel, ActressRepository
from database.clip_repo import CastMember, ClipRecorder, ClipRepository
from database.connection import AppDatabase
from rename_engine import RenameEngine, match_heroines


@pytest.fixture
def codebook():
    return {
        "Deepika Padukone": {"aliases": ["dp", "deepika"], "code": "HN1"},
        "Alia Bhatt": {"aliases": ["alia", "ab"], "code": "HN2"},
    }


class StubCache:
    """Minimal tmdb_cache double: name -> tmdb_id."""

    def __init__(self, mapping=None, explode=False):
        self.mapping = mapping or {}
        self.explode = explode
        self.calls = []

    def find_by_name(self, name):
        self.calls.append(name)
        if self.explode:
            raise RuntimeError("db gone")
        tid = self.mapping.get(name.strip().lower())
        return {"tmdb_id": tid, "name": name.strip()} if tid else None


class StubRepo:
    """Minimal actress_repo double."""

    def __init__(self, codebook):
        self._codebook = codebook
        self.derivations = 0

    def count(self):
        return len(self._codebook)

    def as_codebook_dict(self):
        self.derivations += 1
        return {k: dict(v) for k, v in self._codebook.items()}


# --- resolution order ------------------------------------------------------


def test_exact_then_alias_then_fuzzy(codebook):
    r = ActressResolver(codebook=codebook)
    assert r.code_for("Deepika Padukone") == "HN1"  # exact
    assert r.code_for("dp") == "HN1"  # alias
    assert r.code_for("deepika padukon") == "HN1"  # fuzzy typo
    assert r.code_for("Nobody Xyz") is None  # no match


def test_alias_beats_fuzzy(codebook):
    # "alia" is an exact alias of Alia Bhatt; it must not fuzzy-match Deepika.
    assert ActressResolver(codebook=codebook).code_for("alia") == "HN2"


def test_tmdb_cache_first(codebook):
    cache = StubCache({"zendaya": 505710})
    book = dict(codebook)
    book["Zendaya Legacy"] = {"aliases": ["zendaya"], "code": "HN99"}
    r = ActressResolver(codebook=book, tmdb_cache=cache)
    hit = r.resolve("zendaya")
    assert hit == ResolvedActress(code="TMDB505710", canonical_name="zendaya", tmdb_person_id=505710)


def test_broken_cache_falls_through_to_codebook(codebook):
    r = ActressResolver(codebook=codebook, tmdb_cache=StubCache(explode=True))
    assert r.code_for("Deepika Padukone") == "HN1"


def test_resolve_returns_identity(codebook):
    book = {"Rashmika Mandanna": {"code": "HN26", "aliases": [], "tmdb_id": 1723113}}
    hit = ActressResolver(codebook=book).resolve("rashmika mandanna")
    assert hit == ResolvedActress(code="HN26", canonical_name="Rashmika Mandanna", tmdb_person_id=1723113)


def test_alias_collision_first_wins():
    book = {
        "First Person": {"code": "HN1", "aliases": ["sam"]},
        "Second Person": {"code": "HN2", "aliases": ["sam"]},
    }
    assert ActressResolver(codebook=book).code_for("sam") == "HN1"


# --- codes_for: the match_heroines contract ---------------------------------


def test_codes_for_dedupes_sorts_and_skips_blanks(codebook):
    r = ActressResolver(codebook=codebook)
    assert r.codes_for(["Alia Bhatt", "Deepika Padukone", "dp", "", "  "]) == ["HN1", "HN2"]


def test_codes_for_no_data_initials_fallback():
    r = ActressResolver(codebook={})
    assert r.codes_for(["ab", "cd"]) == ["AB", "CD"]


def test_module_match_heroines_unchanged(codebook):
    # The public function keeps its signature and semantics.
    assert match_heroines(["Deepika Padukone"], codebook) == ["HN1"]
    assert match_heroines(["dp"], codebook) == ["HN1"]
    assert match_heroines(["deepika padukon"], codebook) == ["HN1"]
    assert match_heroines(["Nobody Xyz"], codebook) == []
    assert match_heroines(["ab", "cd"], {}) == ["AB", "CD"]


def test_engine_match_heroines_uses_owned_resolver(codebook):
    engine = RenameEngine(heroine_data=dict(codebook))
    assert engine.match_heroines(["Alia Bhatt", "dp"]) == ["HN1", "HN2"]
    assert isinstance(engine.resolver, ActressResolver)


# --- index lifecycle ---------------------------------------------------------


def test_index_reused_across_lookups(codebook):
    r = ActressResolver(codebook=codebook)
    r.code_for("dp")
    first = r._index
    assert first is not None
    r.code_for("alia")
    r.codes_for(["Deepika Padukone", "Alia Bhatt"])
    assert r._index is first


def test_invalidate_after_in_place_mutation(codebook):
    book = dict(codebook)
    r = ActressResolver(codebook=book)
    assert r.code_for("dp") == "HN1"
    book["Deepika Padukone"]["code"] = "TMDB123"  # in-place, same size
    assert r.code_for("dp") == "HN1"  # stale until invalidated: the contract
    r.invalidate()
    assert r.code_for("dp") == "TMDB123"


def test_set_codebook_replacement(codebook):
    r = ActressResolver(codebook=codebook)
    assert r.code_for("dp") == "HN1"
    r.set_codebook({"Zendaya": {"code": "HN9", "aliases": []}})
    assert r.code_for("dp") is None
    assert r.code_for("Zendaya") == "HN9"


def test_engine_follows_heroine_data_replacement(codebook):
    engine = RenameEngine(heroine_data=dict(codebook))
    assert engine.match_heroines(["dp"]) == ["HN1"]
    engine.heroine_data = {"Zendaya": {"code": "HN9", "aliases": []}}
    assert engine.match_heroines(["dp"]) == []
    assert engine.match_heroines(["Zendaya"]) == ["HN9"]


def test_repo_derived_codebook_cached_by_count(codebook):
    repo = StubRepo(codebook)
    r = ActressResolver(actress_repo=repo)
    assert r.code_for("dp") == "HN1"
    assert r.code_for("alia") == "HN2"
    assert repo.derivations == 1  # derived once, reused
    r.invalidate()
    assert r.code_for("dp") == "HN1"
    assert repo.derivations == 2  # invalidate forces a re-read


# --- ClipRecorder: the record path gains TMDB + fuzzy ------------------------


@pytest.fixture
def temp_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = AppDatabase(os.path.join(tmpdir, "test.db"))
        yield db
        db.close()


class FakeClip:
    def __init__(self, filepath, heroines):
        self.filepath = filepath
        self.filename = os.path.basename(filepath)
        self.movie_name = "Some Movie"
        self.year = "2024"
        self.source = "WEB-DL"
        self.heroines = heroines
        self.scene_tag = ""
        self.media_info = {}


def test_recorder_cast_uses_tmdb_cache_first(temp_db):
    clip_repo = ClipRepository(temp_db)
    actress_repo = ActressRepository(temp_db)
    actress_repo.upsert(ActressModel(canonical_name="Zendaya Legacy", code="HN99", aliases=["zendaya"]))
    cache = StubCache({"zendaya": 505710})
    recorder = ClipRecorder(clip_repo, actress_repo, tmdb_cache=cache)
    record = recorder.record(FakeClip(os.path.abspath("z.mp4"), ["zendaya"]))
    assert record.cast == [CastMember(code="TMDB505710", name="zendaya", tmdb_person_id=505710)]


def test_recorder_cast_gains_fuzzy(temp_db):
    clip_repo = ClipRepository(temp_db)
    actress_repo = ActressRepository(temp_db)
    actress_repo.upsert(ActressModel(canonical_name="Deepika Padukone", code="HN1", tmdb_id=11))
    recorder = ClipRecorder(clip_repo, actress_repo)
    record = recorder.record(FakeClip(os.path.abspath("d.mp4"), ["deepika padukon"]))
    assert record.cast == [CastMember(code="HN1", name="Deepika Padukone", tmdb_person_id=11)]


def test_recorder_still_keeps_unresolved_visible(temp_db):
    clip_repo = ClipRepository(temp_db)
    actress_repo = ActressRepository(temp_db)
    actress_repo.upsert(ActressModel(canonical_name="Deepika Padukone", code="HN1"))
    recorder = ClipRecorder(clip_repo, actress_repo)
    record = recorder.record(FakeClip(os.path.abspath("n.mp4"), ["Nobody Known"]))
    assert record.cast == [CastMember(code="", name="Nobody Known", tmdb_person_id=None)]

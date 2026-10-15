"""Tests for tmdb.py: cache, resolver integration, API client (mocked)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import tmdb
from tmdb import TmdbCache, TmdbError, TmdbAuthError
from rename_engine import match_heroines, format_filename


# ------------------------------------------------------------------ cache ---


def _rec(tid=505710, name="Zendaya", aliases=None):
    return tmdb.person_record(
        tmdb_id=tid,
        name=name,
        aliases=aliases or ["zendaya", "Z"],
        profile_path="/abc.jpg",
        local_photo="/tmp/x.jpg",
        known_for="Dune, Euphoria",
        biography="bio",
        birthday="1996-09-01",
        place_of_birth="Oakland",
        popularity=42.0,
    )


def test_cache_save_and_find_by_name(tmp_path):
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec())
    hit = cache.find_by_name("Zendaya")
    assert hit and hit["tmdb_id"] == 505710
    assert hit["biography"] == "bio"
    assert hit["known_for"] == "Dune, Euphoria"
    cache.close()


def test_cache_find_by_alias_case_insensitive(tmp_path):
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec())
    assert cache.find_by_name("ZENDAYA")["tmdb_id"] == 505710
    assert cache.find_by_name("z")["tmdb_id"] == 505710
    assert cache.find_by_name("Nobody") is None
    cache.close()


def test_cache_search_prefix(tmp_path):
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec())
    cache.save(_rec(tid=1, name="Alia Bhatt", aliases=["alia"]))
    hits = cache.search_prefix("zen")
    assert [h["name"] for h in hits] == ["Zendaya"]
    assert cache.search_prefix("z") == []  # needs >= 2 chars
    cache.close()


def test_cache_find_by_id_and_overwrite(tmp_path):
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec())
    assert cache.find_by_id(505710)["name"] == "Zendaya"
    cache.save(_rec(name="Zendaya Maree"))
    assert cache.find_by_id(505710)["name"] == "Zendaya Maree"
    assert cache.find_by_id(999) is None
    cache.close()


# ------------------------------------------------------- resolver order ---

HEROINES = {
    "Deepika Padukone": {"aliases": ["dp"], "code": "HN1"},
    "Zendaya Legacy": {"aliases": ["zendaya"], "code": "HN99"},
}


def test_match_heroines_cache_beats_legacy(tmp_path):
    # Same name exists in legacy codebook AND cache -> cache (TMDB<id>) wins.
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec(aliases=["zendaya"]))
    assert match_heroines(["zendaya"], HEROINES, cache) == ["TMDB505710"]
    cache.close()


def test_match_heroines_cache_miss_falls_to_legacy(tmp_path):
    cache = TmdbCache(str(tmp_path / "c.db"))
    assert match_heroines(["Deepika Padukone"], HEROINES, cache) == ["HN1"]
    cache.close()


def test_match_heroines_mixed_sorted_concatenated(tmp_path):
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec())
    codes = match_heroines(["Zendaya", "Deepika Padukone"], HEROINES, cache)
    assert codes == ["HN1", "TMDB505710"]
    name = format_filename("Dune Part Two", 2024, "2160p", "NF", codes, "", ".mkv", "HDR")
    assert name == "Dune.Part.Two.2024.2160p.NF.HDR.HN1TMDB505710.mkv"
    cache.close()


def test_match_heroines_broken_cache_never_crashes(tmp_path):
    class BadCache:
        def find_by_name(self, _n):
            raise RuntimeError("db gone")

    assert match_heroines(["Deepika Padukone"], HEROINES, BadCache()) == ["HN1"]


# ------------------------------------------------------------------- urls ---


def test_urls():
    assert tmdb.search_url() == "https://api.themoviedb.org/3/search/person"
    assert tmdb.details_url(505710) == "https://api.themoviedb.org/3/person/505710"
    assert tmdb.photo_url("/abc.jpg") == "https://image.tmdb.org/t/p/w185/abc.jpg"
    assert tmdb.photo_url(None) is None
    assert tmdb.known_for_titles({"known_for": [{"title": "Dune"}, {"name": "Euphoria"}]}) == "Dune, Euphoria"


# ------------------------------------------------------------- api mock ---


class _Resp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


def _patch_get(monkeypatch, resp=None, exc=None):
    def fake_get(url, headers=None, params=None, timeout=None):
        assert headers["Authorization"].startswith("Bearer ")
        if exc:
            raise exc
        return resp

    monkeypatch.setattr(tmdb.requests, "get", fake_get)


def test_search_person_ok(monkeypatch):
    _patch_get(
        monkeypatch,
        _Resp(
            200,
            {
                "results": [
                    {"id": 505710, "name": "Zendaya", "profile_path": "/p.jpg", "known_for": [{"title": "Dune"}]}
                ]
            },
        ),
    )
    out = tmdb.search_person("zendaya", token="T")
    assert out[0]["id"] == 505710


def test_search_person_empty(monkeypatch):
    _patch_get(monkeypatch, _Resp(200, {"results": []}))
    assert tmdb.search_person("zzz-no-such", token="T") == []


def test_search_person_401(monkeypatch):
    _patch_get(monkeypatch, _Resp(401, {}, "unauthorized"))
    with pytest.raises(TmdbAuthError):
        tmdb.search_person("x", token="BAD")


def test_search_person_500(monkeypatch):
    _patch_get(monkeypatch, _Resp(500, {}, "boom"))
    with pytest.raises(TmdbError):
        tmdb.search_person("x", token="T")


def test_search_person_network_error(monkeypatch):
    import requests as rq

    _patch_get(monkeypatch, exc=rq.ConnectionError("down"))
    with pytest.raises(TmdbError):
        tmdb.search_person("x", token="T")


def test_search_person_no_token(monkeypatch):
    monkeypatch.setattr(tmdb, "get_token", lambda: None)
    with pytest.raises(TmdbError):
        tmdb.search_person("x", token=None)


def test_get_person_details_ok(monkeypatch):
    _patch_get(monkeypatch, _Resp(200, {"id": 505710, "name": "Zendaya", "also_known_as": ["Z"], "biography": "bio"}))
    d = tmdb.get_person_details(505710, token="T")
    assert d["name"] == "Zendaya"


def test_person_from_details_record():
    rec = tmdb.person_from_details(
        {
            "id": 1,
            "name": "A",
            "also_known_as": ["A2"],
            "biography": "b",
            "birthday": "2000-01-01",
            "place_of_birth": "X",
            "profile_path": "/p.jpg",
            "popularity": 3.5,
        },
        known_for="F1",
        local_photo="/tmp/p.jpg",
    )
    assert rec["tmdb_id"] == 1
    assert "A2" in rec["aliases"] and "A" in rec["aliases"]
    assert rec["local_photo"] == "/tmp/p.jpg"
    assert rec["known_for"] == "F1"
    assert rec["fetched_at"]


def test_download_photo_no_profile(tmp_path):
    assert tmdb.download_photo(None, str(tmp_path)) is None


# ---------------------------------------------------------------- keyring ---


def test_keyring_roundtrip_fake_backend(monkeypatch):
    store = {}

    class FakeKeyring:
        def get_password(self, s, a):
            return store.get((s, a))

        def set_password(self, s, a, v):
            store[(s, a)] = v

        def delete_password(self, s, a):
            store.pop((s, a), None)

    monkeypatch.setattr(tmdb, "keyring", FakeKeyring())
    assert tmdb.get_token() is None
    assert not tmdb.has_token()
    tmdb.set_token("  SECRET  ")
    assert tmdb.get_token() == "SECRET"  # stripped
    assert tmdb.has_token()
    assert store[("clip-renamer", "tmdb")] == "SECRET"
    tmdb.clear_token()
    assert not tmdb.has_token()


# ------------------------------------------------------------- query helpers ---


def test_parse_search_query():
    # Plain text name
    assert tmdb.parse_search_query("Margot Robbie") == {"type": "name", "value": "Margot Robbie"}
    assert tmdb.parse_search_query("  Ana de Armas  ") == {"type": "name", "value": "Ana de Armas"}
    assert tmdb.parse_search_query("") == {"type": "empty", "value": ""}

    # Direct TMDB person URLs
    url1 = "https://www.themoviedb.org/person/115440-sydney-sweeney"
    assert tmdb.parse_search_query(url1) == {"type": "id", "value": 115440}
    url2 = "http://themoviedb.org/person/234352"
    assert tmdb.parse_search_query(url2) == {"type": "id", "value": 234352}
    url3 = "themoviedb.org/person/999-someone?foo=bar"
    assert tmdb.parse_search_query(url3) == {"type": "id", "value": 999}

    # TMDB IDs and codes
    assert tmdb.parse_search_query("115440") == {"type": "id", "value": 115440}
    assert tmdb.parse_search_query("TMDB115440") == {"type": "id", "value": 115440}
    assert tmdb.parse_search_query("tmdb: 234352") == {"type": "id", "value": 234352}


def test_split_search_input():
    raw = "Sydney Sweeney, 115440\nhttps://www.themoviedb.org/person/234352, Sydney Sweeney"
    items = tmdb.split_search_input(raw)
    assert items == [
        "Sydney Sweeney",
        "115440",
        "https://www.themoviedb.org/person/234352",
    ]


def test_search_or_lookup_person_id(monkeypatch):
    _patch_get(
        monkeypatch,
        _Resp(
            200,
            {
                "id": 115440,
                "name": "Sydney Sweeney",
                "gender": 1,
                "also_known_as": ["Sydney"],
                "known_for_department": "Acting",
                "profile_path": "/syd.jpg",
            },
        ),
    )
    res = tmdb.search_or_lookup_person("115440", token="T", female_only=True)
    assert len(res) == 1
    assert res[0]["name"] == "Sydney Sweeney"
    assert res[0]["tmdb_id"] == 115440
    assert res[0]["source"] == "tmdb_direct"


def test_search_or_lookup_person_female_filter(monkeypatch):
    _patch_get(
        monkeypatch,
        _Resp(
            200,
            {
                "id": 999,
                "name": "John Doe",
                "gender": 2,  # male
                "also_known_as": [],
                "known_for_department": "Acting",
            },
        ),
    )
    # Female only -> filters out male
    res = tmdb.search_or_lookup_person("999", token="T", female_only=True)
    assert len(res) == 0

    # Female only disabled -> allows
    res2 = tmdb.search_or_lookup_person("999", token="T", female_only=False)
    assert len(res2) == 1
    assert res2[0]["name"] == "John Doe"


# --------------------------------------------- Cloudflare Worker Tests ---


def test_worker_proxy_urls(monkeypatch):
    monkeypatch.setattr(tmdb, "get_proxy_url", lambda: "https://my-worker.workers.dev")
    assert tmdb.search_url() == "https://my-worker.workers.dev/api/search"
    assert tmdb.details_url(12345) == "https://my-worker.workers.dev/api/person/12345"
    assert tmdb.photo_url("/abc.jpg") == "https://my-worker.workers.dev/image/w185/abc.jpg"


def test_has_token_with_worker_proxy(monkeypatch):
    monkeypatch.setattr(tmdb, "get_token", lambda: None)
    monkeypatch.setattr(tmdb, "get_proxy_url", lambda: None)
    assert tmdb.has_token() is False

    monkeypatch.setattr(tmdb, "get_proxy_url", lambda: "https://my-worker.workers.dev")
    assert tmdb.has_token() is True


def test_verify_worker_ok(monkeypatch):
    def fake_get(url, **kwargs):
        assert url == "https://my-worker.workers.dev/health"
        return _Resp(200, {"status": "ok", "token_configured": True})

    monkeypatch.setattr(tmdb.requests, "get", fake_get)

    data = tmdb.verify_worker("https://my-worker.workers.dev")
    assert data["status"] == "ok"
    assert data["token_configured"] is True


def test_cache_multithreaded_concurrent_writes(tmp_path):
    import threading

    cache = tmdb.TmdbCache(str(tmp_path / "threads.db"))
    errors = []

    def worker_job(worker_id):
        try:
            rec = tmdb.person_record(
                tmdb_id=worker_id,
                name=f"Actress {worker_id}",
                aliases=[f"alias_{worker_id}"],
            )
            cache.save(rec)
            found = cache.find_by_id(worker_id)
            assert found is not None
            assert found["name"] == f"Actress {worker_id}"
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker_job, args=(i,)) for i in range(1, 11)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0, f"Thread errors encountered: {errors}"
    assert len(cache.all_records()) == 10
    cache.close()


def test_cache_movie_operations(tmp_path):
    cache = tmdb.TmdbCache(str(tmp_path / "movies.db"))
    movie_data = {
        "id": 693134,
        "title": "Pushpa: The Rise",
        "year": "2021",
        "media_type": "movie",
        "poster_path": "/pushpa.jpg",
        "overview": "A laborer rises through the red sandalwood syndicate.",
        "cast": [
            {"id": 100, "name": "Rashmika Mandanna", "character": "Srivalli", "order": 1},
            {"id": 101, "name": "Samantha Ruth Prabhu", "character": "Special Appearance", "order": 5},
        ],
    }
    cache.save_movie(movie_data)

    # Find by ID
    by_id = cache.find_movie_by_id(693134)
    assert by_id is not None
    assert by_id["title"] == "Pushpa: The Rise"
    assert by_id["year"] == "2021"
    assert len(by_id["cast"]) == 2
    assert by_id["cast"][0]["name"] == "Rashmika Mandanna"

    # Find by Title
    by_title = cache.find_movie_by_title("pushpa: the rise")
    assert by_title is not None
    assert by_title["id"] == 693134

    # Search cached movies
    search_hits = cache.search_cached_movies("push")
    assert len(search_hits) == 1
    assert search_hits[0]["id"] == 693134
    cache.close()


def test_search_media_and_credits_mocked(monkeypatch):
    def fake_request_json(url, token, params, timeout=None):
        if "credits" in url:
            return {
                "cast": [
                    {"id": 201, "name": "Lead Actor", "gender": 2, "order": 0},
                    {"id": 202, "name": "Rashmika Mandanna", "gender": 1, "order": 1},
                    {"id": 203, "name": "Samantha Ruth Prabhu", "gender": 1, "order": 3},
                ]
            }
        elif "search" in url:
            return {
                "results": [
                    {
                        "id": 693134,
                        "title": "Pushpa: The Rise",
                        "release_date": "2021-12-17",
                        "media_type": "movie",
                        "poster_path": "/poster.jpg",
                        "overview": "Story of Pushpa Raj",
                        "popularity": 95.5,
                    }
                ]
            }
        return {}

    monkeypatch.setattr(tmdb, "_request_json", fake_request_json)
    monkeypatch.setattr(tmdb, "get_token", lambda: "fake_token")

    # Search media
    results = tmdb.search_media("pushpa")
    assert len(results) == 1
    assert results[0]["id"] == 693134
    assert results[0]["title"] == "Pushpa: The Rise"
    assert results[0]["year"] == "2021"
    assert results[0]["media_type"] == "movie"

    # Get media credits (filtered for females)
    cast = tmdb.get_media_credits(693134, media_type="movie", female_only=True)
    assert len(cast) == 2
    assert cast[0]["name"] == "Rashmika Mandanna"
    assert cast[1]["name"] == "Samantha Ruth Prabhu"

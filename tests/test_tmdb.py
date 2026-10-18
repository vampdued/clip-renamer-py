"""Tests for tmdb.py: cache, resolver integration, API client (mocked)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import tmdb
from tmdb import TmdbCache, TmdbClient, TmdbError, TmdbAuthError
from database.actress_repo import ActressModel, ActressRepository
from database.connection import AppDatabase
from rename_engine import match_heroines, format_filename


def _client(tmp_path, **kwargs):
    """A TmdbClient isolated to tmp paths — the single public seam under test."""
    kwargs.setdefault("db_path", str(tmp_path / "t.db"))
    kwargs.setdefault("settings_path", str(tmp_path / "settings.json"))
    return TmdbClient(**kwargs)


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


@pytest.fixture
def heroine_repo(tmp_path):
    db = AppDatabase(str(tmp_path / "a.db"))
    repo = ActressRepository(db)
    for name, entry in HEROINES.items():
        repo.upsert(ActressModel(canonical_name=name, code=entry["code"], aliases=list(entry["aliases"])))
    yield repo
    db.close()


def test_match_heroines_cache_beats_legacy(tmp_path, heroine_repo):
    # Same name exists in legacy codebook AND cache -> cache (TMDB<id>) wins.
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec(aliases=["zendaya"]))
    assert match_heroines(["zendaya"], actress_repo=heroine_repo, tmdb_cache=cache) == ["TMDB505710"]
    cache.close()


def test_match_heroines_cache_miss_falls_to_legacy(tmp_path, heroine_repo):
    cache = TmdbCache(str(tmp_path / "c.db"))
    assert match_heroines(["Deepika Padukone"], actress_repo=heroine_repo, tmdb_cache=cache) == ["HN1"]
    cache.close()


def test_match_heroines_mixed_sorted_concatenated(tmp_path, heroine_repo):
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save(_rec())
    codes = match_heroines(["Zendaya", "Deepika Padukone"], actress_repo=heroine_repo, tmdb_cache=cache)
    assert codes == ["HN1", "TMDB505710"]
    name = format_filename("Dune Part Two", 2024, "2160p", "NF", codes, "", ".mkv", "HDR")
    assert name == "Dune.Part.Two.2024.2160p.NF.HDR.HN1TMDB505710.mkv"
    cache.close()


def test_match_heroines_broken_cache_never_crashes(tmp_path, heroine_repo):
    class BadCache:
        def find_by_name(self, _n):
            raise RuntimeError("db gone")

    assert match_heroines(["Deepika Padukone"], actress_repo=heroine_repo, tmdb_cache=BadCache()) == ["HN1"]


# ------------------------------------------------------------------- urls ---


def test_urls(tmp_path):
    client = _client(tmp_path)
    assert client.search_url() == "https://api.themoviedb.org/3/search/person"
    assert client.details_url(505710) == "https://api.themoviedb.org/3/person/505710"
    assert client.photo_url("/abc.jpg") == "https://image.tmdb.org/t/p/w185/abc.jpg"
    assert client.photo_url(None) is None
    assert tmdb.known_for_titles({"known_for": [{"title": "Dune"}, {"name": "Euphoria"}]}) == "Dune, Euphoria"
    client.close()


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


def test_search_person_ok(monkeypatch, tmp_path):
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
    client = _client(tmp_path)
    out = client.search_person("zendaya", token="T")
    assert out[0]["id"] == 505710
    client.close()


def test_search_person_empty(monkeypatch, tmp_path):
    _patch_get(monkeypatch, _Resp(200, {"results": []}))
    client = _client(tmp_path)
    assert client.search_person("zzz-no-such", token="T") == []
    client.close()


def test_search_person_401(monkeypatch, tmp_path):
    _patch_get(monkeypatch, _Resp(401, {}, "unauthorized"))
    client = _client(tmp_path)
    with pytest.raises(TmdbAuthError):
        client.search_person("x", token="BAD")
    client.close()


def test_search_person_500(monkeypatch, tmp_path):
    _patch_get(monkeypatch, _Resp(500, {}, "boom"))
    client = _client(tmp_path)
    with pytest.raises(TmdbError):
        client.search_person("x", token="T")
    client.close()


def test_search_person_network_error(monkeypatch, tmp_path):
    import requests as rq

    _patch_get(monkeypatch, exc=rq.ConnectionError("down"))
    client = _client(tmp_path)
    with pytest.raises(TmdbError):
        client.search_person("x", token="T")
    client.close()


def test_search_person_no_token(monkeypatch, tmp_path):
    monkeypatch.setattr(tmdb, "_get_token", lambda: None)
    client = _client(tmp_path)
    with pytest.raises(TmdbError):
        client.search_person("x", token=None)
    client.close()


def test_get_person_details_ok(monkeypatch, tmp_path):
    _patch_get(monkeypatch, _Resp(200, {"id": 505710, "name": "Zendaya", "also_known_as": ["Z"], "biography": "bio"}))
    client = _client(tmp_path)
    d = client.get_person_details(505710, token="T")
    assert d["name"] == "Zendaya"
    client.close()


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
    client = _client(tmp_path, photo_dir=str(tmp_path / "photos"))
    assert client.download_photo(None) is None
    client.close()


# ---------------------------------------------------------------- keyring ---


def test_keyring_roundtrip_fake_backend(monkeypatch, tmp_path):
    store = {}

    class FakeKeyring:
        def get_password(self, s, a):
            return store.get((s, a))

        def set_password(self, s, a, v):
            store[(s, a)] = v

        def delete_password(self, s, a):
            store.pop((s, a), None)

    monkeypatch.setattr(tmdb, "keyring", FakeKeyring())
    client = _client(tmp_path)
    assert client.get_token() is None
    assert not client.has_token()
    client.set_token("  SECRET  ")
    assert client.get_token() == "SECRET"  # stripped
    assert client.has_token()
    assert store[("clip-renamer", "tmdb")] == "SECRET"
    client.clear_token()
    assert not client.has_token()
    client.close()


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


def test_search_or_lookup_person_id(monkeypatch, tmp_path):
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
    client = _client(tmp_path)
    res = client.search_or_lookup("115440", token="T", female_only=True)
    assert len(res) == 1
    assert res[0]["name"] == "Sydney Sweeney"
    assert res[0]["tmdb_id"] == 115440
    assert res[0]["source"] == "tmdb_direct"
    client.close()


def test_search_or_lookup_person_female_filter(monkeypatch, tmp_path):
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
    client = _client(tmp_path)
    # Female only -> filters out male
    res = client.search_or_lookup("999", token="T", female_only=True)
    assert len(res) == 0

    # Female only disabled -> allows
    res2 = client.search_or_lookup("999", token="T", female_only=False)
    assert len(res2) == 1
    assert res2[0]["name"] == "John Doe"
    client.close()


# --------------------------------------------- Cloudflare Worker Tests ---


def test_worker_proxy_urls(tmp_path):
    client = _client(tmp_path, proxy_url="https://my-worker.workers.dev")
    assert client.search_url() == "https://my-worker.workers.dev/api/search"
    assert client.details_url(12345) == "https://my-worker.workers.dev/api/person/12345"
    assert client.photo_url("/abc.jpg") == "https://my-worker.workers.dev/image/w185/abc.jpg"
    client.close()


def test_explicit_proxy_beats_settings_file(tmp_path, monkeypatch):
    """The client's explicit proxy override wins over the settings file.

    This is the seam-unification fix: previously the module-level functions
    re-read the settings file and silently ignored the client's override.
    """
    from settings_store import get_settings_store

    settings_path = str(tmp_path / "settings.json")
    get_settings_store(settings_path).set("tmdb_proxy_url", "https://settings-file.workers.dev")

    client = TmdbClient(
        db_path=str(tmp_path / "t.db"),
        settings_path=settings_path,
        proxy_url="https://explicit.workers.dev",
    )
    assert client.get_proxy_url() == "https://explicit.workers.dev"
    assert client.search_url() == "https://explicit.workers.dev/api/search"

    plain = TmdbClient(db_path=str(tmp_path / "t2.db"), settings_path=settings_path)
    assert plain.get_proxy_url() == "https://settings-file.workers.dev"
    assert plain.search_url() == "https://settings-file.workers.dev/api/search"
    client.close()
    plain.close()


def test_has_token_with_worker_proxy(monkeypatch, tmp_path):
    monkeypatch.setattr(tmdb, "_get_token", lambda: None)
    client = _client(tmp_path)
    assert client.has_token() is False
    client.close()

    proxied = _client(tmp_path, proxy_url="https://my-worker.workers.dev")
    assert proxied.has_token() is True
    proxied.close()


def test_verify_worker_ok(monkeypatch, tmp_path):
    def fake_get(url, **kwargs):
        assert url == "https://my-worker.workers.dev/health"
        return _Resp(200, {"status": "ok", "token_configured": True})

    monkeypatch.setattr(tmdb.requests, "get", fake_get)

    client = _client(tmp_path)
    data = client.verify_worker("https://my-worker.workers.dev")
    assert data["status"] == "ok"
    assert data["token_configured"] is True
    client.close()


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


def test_search_media_and_credits_mocked(monkeypatch, tmp_path):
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
    monkeypatch.setattr(tmdb, "_get_token", lambda: "fake_token")

    client = _client(tmp_path)

    # Search media
    results = client.search_media("pushpa")
    assert len(results) == 1
    assert results[0]["id"] == 693134
    assert results[0]["title"] == "Pushpa: The Rise"
    assert results[0]["year"] == "2021"
    assert results[0]["media_type"] == "movie"

    # Get media credits (filtered for females)
    cast = client.get_media_credits(693134, media_type="movie", female_only=True)
    assert len(cast) == 2
    assert cast[0]["name"] == "Rashmika Mandanna"
    assert cast[1]["name"] == "Samantha Ruth Prabhu"
    client.close()


# ------------------------------------------------- deep client seam ---


def test_client_init_and_cache(tmp_path):
    client = _client(tmp_path, proxy_url="https://worker.test", photo_dir=str(tmp_path / "photos"))

    assert client.get_proxy_url() == "https://worker.test"
    assert client.has_token() is True
    assert client.search_url() == "https://worker.test/api/search"
    assert client.details_url(42) == "https://worker.test/api/person/42"
    assert client.photo_url("/pic.jpg") == "https://worker.test/image/w185/pic.jpg"

    # Cache operations through the client's guarded seam
    rec = tmdb.person_record(tmdb_id=42, name="Kriti Sanon", aliases=["kriti"])
    client.cache.save(rec)

    assert client.find_by_id(42)["name"] == "Kriti Sanon"
    assert client.find_by_name("kriti")["tmdb_id"] == 42
    assert len(client.search_prefix("kri")) == 1
    assert len(client.all_records()) == 1

    client.close()


def test_enrich_person_cache_hit_bypasses_network(tmp_path, monkeypatch):
    client = _client(tmp_path)

    rec = tmdb.person_record(tmdb_id=101, name="Pooja Hegde", known_for="Radhe Shyam")
    client.cache.save(rec)

    def explode(*args, **kwargs):
        raise AssertionError("Network should not be contacted on cache hit")

    monkeypatch.setattr(client, "get_person_details", explode)

    result = client.enrich_person(101)
    assert result is not None
    assert result["tmdb_id"] == 101
    assert result["name"] == "Pooja Hegde"
    assert result["known_for"] == "Radhe Shyam"
    client.close()


def test_enrich_person_cache_miss_populates_cache_and_photo(tmp_path, monkeypatch):
    client = _client(tmp_path, proxy_url="https://worker.test", photo_dir=str(tmp_path / "photos"))

    details_payload = {
        "id": 202,
        "name": "Rashmika Mandanna",
        "also_known_as": ["National Crush"],
        "profile_path": "/rashmika.jpg",
        "biography": "Indian actress",
        "birthday": "1996-04-05",
        "place_of_birth": "Virajpet, India",
        "popularity": 88.5,
    }

    monkeypatch.setattr(client, "get_person_details", lambda tid: details_payload)

    # Fake photo download
    def fake_download(profile_path, photo_dir=None, tmdb_id=None, is_thumb=False):
        os.makedirs(photo_dir or client.photo_dir, exist_ok=True)
        path = os.path.join(photo_dir or client.photo_dir, f"tmdb_{tmdb_id}.jpg")
        with open(path, "wb") as f:
            f.write(b"fake_jpg")
        return path

    monkeypatch.setattr(client, "download_photo", fake_download)

    assert client.find_by_id(202) is None

    enriched = client.enrich_person(202, known_for="Pushpa")
    assert enriched is not None
    assert enriched["tmdb_id"] == 202
    assert enriched["name"] == "Rashmika Mandanna"
    assert "National Crush" in enriched["aliases"]
    assert enriched["known_for"] == "Pushpa"
    assert enriched["local_photo"] is not None
    assert os.path.exists(enriched["local_photo"])

    # Verify it is now in cache
    cached = client.find_by_id(202)
    assert cached is not None
    assert cached["name"] == "Rashmika Mandanna"
    client.close()


def test_enrich_person_graceful_on_network_failure(tmp_path, monkeypatch):
    client = _client(tmp_path, proxy_url="https://worker.test")

    def fail_get(tid):
        raise tmdb.TmdbNetworkError("Connection refused")

    monkeypatch.setattr(client, "get_person_details", fail_get)

    # strict=False (default) should return None without raising
    result = client.enrich_person(999, strict=False)
    assert result is None

    # strict=True should raise TmdbNetworkError
    with pytest.raises(tmdb.TmdbNetworkError):
        client.enrich_person(999, strict=True)

    client.close()

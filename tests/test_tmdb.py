"""Tests for tmdb.py: cache, resolver integration, API client (mocked)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import tmdb
from tmdb import TmdbCache, TmdbClient, TmdbError, TmdbAuthError, TmdbWorkerConfigError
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


def test_cache_name_index_refreshes_after_replacing_record(tmp_path):
    cache = TmdbCache(str(tmp_path / "c.db"))
    cache.save({"tmdb_id": 1, "name": "First Name", "aliases": ["Old Alias"]})
    assert cache.find_by_name("old alias")["tmdb_id"] == 1

    cache.save({"tmdb_id": 1, "name": "New Name", "aliases": ["New Alias"]})

    assert cache.find_by_name("old alias") is None
    assert cache.find_by_name("new alias")["tmdb_id"] == 1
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


def test_search_person_typo_fallback_finds_pooja_hegde(monkeypatch, tmp_path):
    """A misspelled surname can still resolve via a bounded token fallback."""
    calls = []

    def fake_search(query, token=None, page=1, proxy_url=None):
        calls.append(query)
        if query.casefold() == "pooja hedge":
            # TMDB's literal result is a different Pooja.
            return [{"id": 1, "name": "Pooja Bhatt", "gender": 1, "popularity": 20.0}]
        if query.casefold() == "pooja":
            return [{"id": 2, "name": "Pooja Hegde", "gender": 1, "popularity": 10.0}]
        return []

    monkeypatch.setattr(tmdb, "_search_person", fake_search)
    client = _client(tmp_path)
    results = client.search_person("pooja hedge", token="T")

    assert results[0]["name"] == "Pooja Hegde"
    assert results[0]["_match_kind"] == "close"
    assert calls == ["pooja hedge", "hedge", "pooja"]
    assert len(calls) <= 1 + tmdb._MAX_PERSON_FALLBACK_SEARCHES
    client.close()


def test_search_person_typo_fallback_prefers_cached_name(monkeypatch, tmp_path):
    """A cached canonical name is corrected locally before token probing."""
    calls = []

    def fake_search(query, token=None, page=1, proxy_url=None):
        calls.append(query)
        if query.casefold() == "Pooja Hegde".casefold():
            return [{"id": 2, "name": "Pooja Hegde", "gender": 1, "popularity": 10.0}]
        return []

    monkeypatch.setattr(tmdb, "_search_person", fake_search)
    client = _client(tmp_path)
    client.cache.save(tmdb.person_record(tmdb_id=2, name="Pooja Hegde", aliases=["pooja"]))

    results = client.search_person("pooja hedge", token="T")

    assert results[0]["name"] == "Pooja Hegde"
    assert calls == ["pooja hedge", "Pooja Hegde"]
    client.close()


def test_search_or_lookup_typo_result_is_flagged_and_first(monkeypatch, tmp_path):
    def fake_search(query, token=None, page=1, proxy_url=None):
        if query.casefold() == "pooja hedge":
            return [{"id": 1, "name": "Pooja Bhatt", "gender": 1, "popularity": 20.0}]
        if query.casefold() == "pooja":
            return [{"id": 2, "name": "Pooja Hegde", "gender": 1, "popularity": 10.0}]
        return []

    monkeypatch.setattr(tmdb, "_search_person", fake_search)
    client = _client(tmp_path)
    results = client.search_or_lookup("pooja hedge", token="T", indian_preference=False)

    assert results[0]["name"] == "Pooja Hegde"
    assert results[0]["match_kind"] == "close"
    assert all(r["name"] != "Pooja Bhatt" for r in results)
    client.close()


def test_search_or_lookup_unknown_gender_only_when_female_results_sparse(monkeypatch, tmp_path):
    def fake_many_females(query, token=None, page=1, proxy_url=None):
        return [
            {"id": 1, "name": "Actress One", "gender": 1},
            {"id": 2, "name": "Actress Two", "gender": 1},
            {"id": 3, "name": "Actress Three", "gender": 1},
            {"id": 4, "name": "Actress Unknown", "gender": 0},
            {"id": 5, "name": "Actor Male", "gender": 2},
        ]

    monkeypatch.setattr(tmdb, "_search_person", fake_many_females)
    client = _client(tmp_path)
    results = client.search_or_lookup("actress", token="T", female_only=True)

    assert {r["name"] for r in results} == {"Actress One", "Actress Two", "Actress Three"}

    def fake_sparse_females(query, token=None, page=1, proxy_url=None):
        return [
            {"id": 1, "name": "Actress One", "gender": 1},
            {"id": 4, "name": "Actress Unknown", "gender": 0},
            {"id": 5, "name": "Actor Male", "gender": 2},
        ]

    monkeypatch.setattr(tmdb, "_search_person", fake_sparse_females)
    sparse = client.search_or_lookup("actress", token="T", female_only=True)
    assert [r["name"] for r in sparse] == ["Actress One", "Actress Unknown"]
    client.close()


def test_search_or_lookup_surfaces_auth_errors(monkeypatch, tmp_path):
    def fail_search(query, token=None, page=1, proxy_url=None):
        raise tmdb.TmdbAuthError("bad token")

    monkeypatch.setattr(tmdb, "_search_person", fail_search)
    client = _client(tmp_path)
    with pytest.raises(tmdb.TmdbAuthError):
        client.search_or_lookup("pooja hedge", token="BAD")
    client.close()


def test_search_or_lookup_id_surfaces_auth_errors(monkeypatch, tmp_path):
    def fail_details(tid, token=None, proxy_url=None):
        raise tmdb.TmdbAuthError("bad token")

    monkeypatch.setattr(tmdb, "_get_person_details", fail_details)
    client = _client(tmp_path)
    with pytest.raises(tmdb.TmdbAuthError):
        client.search_or_lookup("123", token="BAD")
    client.close()


def test_request_json_retries_transient_status_once(monkeypatch, tmp_path):
    calls = []
    responses = [
        _Resp(503, {"status_message": "temporarily unavailable"}),
        _Resp(200, {"results": [{"id": 505710, "name": "Zendaya"}]}),
    ]

    def fake_get(url, **kwargs):
        calls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    monkeypatch.setattr(tmdb.time, "sleep", lambda _seconds: None)
    client = _client(tmp_path)
    results = client.search_person("zendaya", token="T")

    assert results[0]["name"] == "Zendaya"
    assert len(calls) == 2
    client.close()


def test_request_json_does_not_retry_auth_failure(monkeypatch, tmp_path):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _Resp(401, {}, "unauthorized")

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    client = _client(tmp_path)
    with pytest.raises(tmdb.TmdbAuthError):
        client.search_person("zendaya", token="BAD")
    assert len(calls) == 1
    client.close()


def test_request_json_does_not_retry_not_found(monkeypatch, tmp_path):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _Resp(404, {"status_message": "not found"})

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    client = _client(tmp_path)
    with pytest.raises(TmdbError):
        client.search_person("zendaya", token="T")
    assert len(calls) == 1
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
    assert client.search_url() == "https://my-worker.workers.dev/proxy/search/person"
    assert client.details_url(12345) == "https://my-worker.workers.dev/proxy/person/12345"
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
    assert client.search_url() == "https://explicit.workers.dev/proxy/search/person"

    plain = TmdbClient(db_path=str(tmp_path / "t2.db"), settings_path=settings_path)
    assert plain.get_proxy_url() == "https://settings-file.workers.dev"
    assert plain.search_url() == "https://settings-file.workers.dev/proxy/search/person"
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

    client = _client(tmp_path, proxy_url="https://my-worker.workers.dev")
    client._worker_health = {"token_configured": False}
    data = client.verify_worker("https://my-worker.workers.dev")
    assert data["status"] == "ok"
    assert data["token_configured"] is True
    assert client._worker_health == data
    client.close()


def test_gateway_person_search_uses_raw_tmdb_payload(tmp_path, monkeypatch):
    payload = {
        "page": 1,
        "results": [
            {
                "id": 225312,
                "name": "Samantha Ruth Prabhu",
                "gender": 1,
                "profile_path": "/samantha.jpg",
                "known_for": [{"title": "Pushpa: The Rise", "original_language": "te", "origin_country": ["IN"]}],
                "popularity": 9.5,
            }
        ],
        "total_pages": 1,
        "total_results": 1,
    }
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _Resp(200, payload)

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    monkeypatch.setattr(tmdb, "_get_token", lambda: None)

    client = _client(tmp_path, proxy_url="https://worker.test")
    results = client.search_or_lookup("samantha", indian_preference=True)

    assert [r["name"] for r in results] == ["Samantha Ruth Prabhu"]
    assert results[0]["tmdb_id"] == 225312
    assert results[0]["is_indian"] is True
    assert calls[0][0] == "https://worker.test/proxy/search/person"
    assert "Authorization" not in calls[0][1]["headers"]
    client.close()


def test_gateway_person_details_and_enrich(tmp_path, monkeypatch):
    details = {
        "id": 123,
        "name": "Rashmika Mandanna",
        "also_known_as": ["National Crush"],
        "profile_path": None,
        "biography": "Indian actress",
        "birthday": "1996-04-05",
        "place_of_birth": "Virajpet, India",
        "popularity": 88.5,
    }
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _Resp(200, details)

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    monkeypatch.setattr(tmdb, "_get_token", lambda: None)

    client = _client(tmp_path, proxy_url="https://worker.test")
    record = client.enrich_person(123, strict=True)

    assert record is not None
    assert record["tmdb_id"] == 123
    assert record["name"] == "Rashmika Mandanna"
    assert "National Crush" in record["aliases"]
    assert calls[0][0] == "https://worker.test/proxy/person/123"
    assert "Authorization" not in calls[0][1]["headers"]
    client.close()


def test_gateway_media_search_and_credits(tmp_path, monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith("/proxy/search/movie"):
            return _Resp(
                200,
                {
                    "results": [
                        {
                            "id": 693134,
                            "title": "Pushpa: The Rise",
                            "release_date": "2021-12-17",
                            "media_type": "movie",
                            "poster_path": "/p.jpg",
                            "overview": "x",
                            "popularity": 1.0,
                        }
                    ]
                },
            )
        if url.endswith("/proxy/movie/693134/credits"):
            return _Resp(
                200,
                {"cast": [{"id": 202, "name": "Rashmika Mandanna", "gender": 1, "order": 1}]},
            )
        raise AssertionError(url)

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    monkeypatch.setattr(tmdb, "_get_token", lambda: None)
    client = _client(tmp_path, proxy_url="https://worker.test")

    movies = client.search_media("pushpa", media_type="movie")
    assert movies[0]["id"] == 693134
    assert movies[0]["title"] == "Pushpa: The Rise"

    cast = client.get_media_credits(693134, media_type="movie")
    assert [c["name"] for c in cast] == ["Rashmika Mandanna"]
    assert calls[0][0] == "https://worker.test/proxy/search/movie"
    assert calls[1][0] == "https://worker.test/proxy/movie/693134/credits"
    client.close()


def test_worker_never_receives_local_token(tmp_path, monkeypatch):
    seen = []

    def fake_get(url, **kwargs):
        seen.append((url, kwargs))
        return _Resp(200, {"results": []})

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    monkeypatch.setattr(tmdb, "_get_token", lambda: "local-token")
    monkeypatch.setattr(tmdb, "_verify_worker", lambda url, timeout=None: {"token_configured": True})

    client = _client(tmp_path, proxy_url="https://worker.test")
    client.search_person("samantha")

    assert seen[-1][0] == "https://worker.test/proxy/search/person"
    assert "Authorization" not in seen[-1][1]["headers"]
    client.close()


def test_worker_without_secret_falls_back_to_direct(tmp_path, monkeypatch):
    seen = []

    def fake_get(url, **kwargs):
        seen.append((url, kwargs))
        return _Resp(200, {"results": []})

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    monkeypatch.setattr(tmdb, "_get_token", lambda: "local-token")
    monkeypatch.setattr(tmdb, "_verify_worker", lambda url, timeout=None: {"token_configured": False})

    client = _client(tmp_path, proxy_url="https://worker.test")
    client.search_person("samantha")

    assert seen[-1][0] == "https://api.themoviedb.org/3/search/person"
    assert seen[-1][1]["headers"]["Authorization"] == "Bearer local-token"
    client.close()


def test_proxy_url_scheme_is_normalized(tmp_path):
    from settings_store import get_settings_store

    client = _client(tmp_path)
    client.set_proxy_url("my-worker.workers.dev/")

    assert client.get_proxy_url() == "https://my-worker.workers.dev"
    assert client.search_url() == "https://my-worker.workers.dev/proxy/search/person"
    stored = get_settings_store(str(tmp_path / "settings.json")).get("tmdb_proxy_url")
    assert stored == "https://my-worker.workers.dev"

    client.set_proxy_url("localhost:8787")
    assert client.get_proxy_url() == "https://localhost:8787"

    with pytest.raises(TmdbError):
        client.set_proxy_url("ftp://not-a-web-url")
    assert client.get_proxy_url() == "https://localhost:8787"
    client.close()


def test_worker_missing_secret_without_local_token_raises_actionable_error(tmp_path, monkeypatch):
    def fake_get(url, **kwargs):
        return _Resp(503, {"error": "TMDB_TOKEN secret is not configured in Cloudflare."})

    monkeypatch.setattr(tmdb, "_http_get", fake_get)
    monkeypatch.setattr(tmdb, "_get_token", lambda: None)

    client = _client(tmp_path, proxy_url="https://worker.test")
    with pytest.raises(TmdbWorkerConfigError, match="Worker has no TMDB_TOKEN"):
        client.search_person("samantha")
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
    def fake_request_json(url, token, params, timeout=None, via_proxy=False):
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
    assert client.search_url() == "https://worker.test/proxy/search/person"
    assert client.details_url(42) == "https://worker.test/proxy/person/42"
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

"""Tests for deep TmdbClient module: initialization, caching, enrichment, and error resilience."""
import json
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import tmdb
from tmdb import TmdbClient, TmdbCache, TmdbError, TmdbAuthError


class _MockResponse:
    def __init__(self, status_code=200, payload=None, content=b""):
        self.status_code = status_code
        self._payload = payload or {}
        self.content = content

    def json(self):
        return self._payload


def test_client_init_and_cache(tmp_path):
    db_file = str(tmp_path / "test_client.db")
    photo_folder = str(tmp_path / "photos")
    client = TmdbClient(db_path=db_file, photo_dir=photo_folder, proxy_url="https://worker.test")

    assert client.get_proxy_url() == "https://worker.test"
    assert client.has_token() is True
    assert client.search_url() == "https://worker.test/api/search"
    assert client.details_url(42) == "https://worker.test/api/person/42"
    assert client.photo_url("/pic.jpg") == "https://worker.test/image/w185/pic.jpg"

    # Cache operations
    rec = tmdb.person_record(tmdb_id=42, name="Kriti Sanon", aliases=["kriti"])
    client.cache.save(rec)

    assert client.find_by_id(42)["name"] == "Kriti Sanon"
    assert client.find_by_name("kriti")["tmdb_id"] == 42
    assert len(client.search_prefix("kri")) == 1
    assert len(client.all_records()) == 1

    client.close()


def test_enrich_person_cache_hit_bypasses_network(tmp_path, monkeypatch):
    db_file = str(tmp_path / "test_hit.db")
    client = TmdbClient(db_path=db_file)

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
    db_file = str(tmp_path / "test_miss.db")
    photo_dir = str(tmp_path / "photos")
    client = TmdbClient(db_path=db_file, photo_dir=photo_dir, proxy_url="https://worker.test")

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
    db_file = str(tmp_path / "test_fail.db")
    client = TmdbClient(db_path=db_file, proxy_url="https://worker.test")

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


def test_module_enrich_person_integration(tmp_path, monkeypatch):
    custom_client = TmdbClient(
        db_path=str(tmp_path / "mod_test.db"),
        photo_dir=str(tmp_path / "mod_photos"),
        proxy_url="https://worker.test",
    )
    rec = tmdb.person_record(tmdb_id=303, name="Kiara Advani")
    custom_client.cache.save(rec)

    # Pass explicit client to module-level helper
    res = tmdb.enrich_person(303, client=custom_client)
    assert res is not None
    assert res["name"] == "Kiara Advani"
    custom_client.close()

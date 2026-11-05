"""Tests for deep SettingsStore module: typing, persistence, unknown-key preservation, and corrupt file recovery."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from settings_store import AppConfig, SettingsStore


def test_default_config():
    cfg = AppConfig()
    assert cfg.theme == "dark"
    assert cfg.collision_strategy == "ask"
    assert cfg.generate_nfo is True
    assert cfg.sidebar_visible is True
    assert cfg.sidebar_expanded is True
    assert cfg.active_sidebar_tab == "inspector"
    assert cfg.drawer_width == 380
    assert cfg.tmdb_proxy_url is None
    assert cfg.active_template_preset == "Canonical (Default)"
    assert cfg.custom_naming_presets == {}
    assert cfg.extra == {}


def test_sidebar_drawer_settings_roundtrip(tmp_path):
    settings_file = str(tmp_path / "settings.json")
    store = SettingsStore(settings_file)

    cfg = AppConfig(
        sidebar_expanded=False,
        active_sidebar_tab="mkv_props",
        drawer_width=450,
    )
    assert store.save(cfg) is True

    store2 = SettingsStore(settings_file)
    loaded = store2.load()
    assert loaded.sidebar_expanded is False
    assert loaded.sidebar_visible is False  # Synced
    assert loaded.active_sidebar_tab == "mkv_props"
    assert loaded.drawer_width == 450


def test_save_load_roundtrip(tmp_path):
    settings_file = str(tmp_path / "settings.json")
    store = SettingsStore(settings_file)

    cfg = AppConfig(
        theme="dark",
        collision_strategy="suffix",
        generate_nfo=False,
        sidebar_visible=False,
        tmdb_proxy_url="https://worker.test",
        column_widths=[100, 200, 300],
        active_template_preset="Plex Movie Library",
        custom_naming_presets={"My Custom": "{movie} ({year})/{movie}{ext}"},
    )
    assert store.save(cfg) is True
    assert os.path.exists(settings_file)

    store2 = SettingsStore(settings_file)
    loaded = store2.load()
    assert loaded.theme == "dark"
    assert loaded.collision_strategy == "suffix"
    assert loaded.generate_nfo is False
    assert loaded.sidebar_visible is False
    assert loaded.tmdb_proxy_url == "https://worker.test"
    assert loaded.column_widths == [100, 200, 300]
    assert loaded.active_template_preset == "Plex Movie Library"
    assert loaded.custom_naming_presets == {"My Custom": "{movie} ({year})/{movie}{ext}"}


def test_unknown_key_preservation(tmp_path):
    settings_file = str(tmp_path / "settings.json")
    # Simulate an external tool / TMDB / plugin adding extra keys
    initial_data = {
        "theme": "light",
        "tmdb_proxy_url": "https://edge.worker.dev",
        "custom_plugin_mode": True,
        "external_api_key": "abc-123",
    }
    with open(settings_file, "w", encoding="utf-8") as f:
        json.dump(initial_data, f)

    store = SettingsStore(settings_file)
    loaded = store.load()
    assert loaded.tmdb_proxy_url == "https://edge.worker.dev"
    assert loaded.extra.get("custom_plugin_mode") is True
    assert loaded.extra.get("external_api_key") == "abc-123"

    # Now modify only UI fields and save
    loaded.theme = "dracula"
    loaded.win_geometry = "b64data"
    store.save(loaded)

    # Reload from disk and verify extra keys are intact
    with open(settings_file, "r", encoding="utf-8") as f:
        reloaded = json.load(f)

    assert reloaded["theme"] == "dracula"
    assert reloaded["tmdb_proxy_url"] == "https://edge.worker.dev"
    assert reloaded["custom_plugin_mode"] is True
    assert reloaded["external_api_key"] == "abc-123"


def test_corrupt_recovery_creates_backup(tmp_path):
    settings_file = str(tmp_path / "corrupt.json")
    with open(settings_file, "w", encoding="utf-8") as f:
        f.write("{this is not valid json; broken truncated content")

    store = SettingsStore(settings_file)
    loaded = store.load()

    # Must return clean defaults without raising
    assert loaded.theme == "dark"
    assert loaded.collision_strategy == "ask"

    # Must have created .bak backup file
    bak_file = f"{settings_file}.bak"
    assert os.path.exists(bak_file)
    with open(bak_file, "r", encoding="utf-8") as bf:
        assert "this is not valid json" in bf.read()


def test_get_set_update(tmp_path):
    settings_file = str(tmp_path / "live.json")
    store = SettingsStore(settings_file)

    assert store.get("theme") == "dark"
    assert store.get("nonexistent", "fallback") == "fallback"

    store.set("theme", "nord")
    assert store.get("theme") == "nord"

    store.update(collision_strategy="overwrite", custom_flag=42)
    assert store.get("collision_strategy") == "overwrite"
    assert store.get("custom_flag") == 42

    # Verify persisted to disk
    store_check = SettingsStore(settings_file)
    assert store_check.get("theme") == "nord"
    assert store_check.get("collision_strategy") == "overwrite"
    assert store_check.get("custom_flag") == 42


def test_library_catalogue_path_roundtrip(tmp_path):
    """#23: the library catalogue path persists across restarts."""
    settings_file = str(tmp_path / "settings.json")
    store = SettingsStore(settings_file)

    assert AppConfig().library_catalogue_path is None

    cfg = AppConfig(library_catalogue_path="D:/v-fap/data/catalogue.sqlite")
    assert store.save(cfg) is True

    loaded = SettingsStore(settings_file).load()
    assert loaded.library_catalogue_path == "D:/v-fap/data/catalogue.sqlite"

    # Clearing the path persists as unconfigured, not as a stale value.
    store.update(library_catalogue_path=None)
    assert SettingsStore(settings_file).load().library_catalogue_path is None


def test_movie_search_mode_default_and_validation(tmp_path):
    assert AppConfig().movie_search_mode == "hybrid"

    # Invalid mode sanitizes to default
    invalid = AppConfig.from_dict({"movie_search_mode": "quantum"})
    assert invalid.movie_search_mode == "hybrid"

    # Valid modes persist
    settings_file = str(tmp_path / "settings.json")
    store = SettingsStore(settings_file)
    store.update(movie_search_mode="cache_only")

    loaded = SettingsStore(settings_file).load()
    assert loaded.movie_search_mode == "cache_only"

    store.update(movie_search_mode="live_only")
    assert SettingsStore(settings_file).load().movie_search_mode == "live_only"

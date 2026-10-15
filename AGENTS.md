# Workspace Conventions & Environment

## Tooling & Commands
Run all Python scripts, tools, and test suites with `uv run`:
- Run test suite: `uv run pytest`
- Run single test file: `uv run pytest tests/test_rename_engine.py`
- Launch application: `uv run rename_app.py`
- Build executable: `powershell ./build.ps1`

## Architecture Map (Deep Headless Modules)
Keep business logic headless and decoupled from Qt GUI:
- `rename_engine.py`: Canonical `VideoFile`, filename formatting, Windows reserved names protection, collision handling (`ask`, `skip`, `suffix`, `overwrite`), Kodi `.nfo` generation, and batch undo.
- `media_utils.py`: `MediaInspector` encapsulating `ffprobe`/`ffmpeg` detection, HDR classification (`HDR10+`, `DoVi`), resolution categorization, and `probe_media()`.
- `tmdb.py`: `TmdbClient` managing OS keyring tokens, Cloudflare Worker proxy, SQLite `tmdb_cache.db`, photo downloads, and `enrich_person()`.
- `settings_store.py`: `SettingsStore` managing typed `AppConfig`, atomic write-replace (`.tmp` -> `os.replace`), corrupt file recovery (`.bak`), and unknown-key preservation.
- `database/`: `AppDatabase` (SQLite WAL mode, transactions, versioned migrations via `MigrationEngine`), `ActressRepository` (CRUD, alias lookup, prefix search, tags, favorites), `HistoryRepository` (batch recording, item linking, undo state), and `LegacyDataMigrator` (auto-import from `heroine_codes.json`, `rename_history.json`, and `tmdb_cache.db` with `.bak` safety backups).
- `rename_app.py`: PySide6 GUI controller. Delegates all planning, probing, caching, and persistence to the above modules.

## Preserved Files
- Do not stage, overwrite, or revert `heroine_codes.json` changes made by manual or test runs without explicit user authorization.

# Workspace Conventions & Environment

## Tooling & Commands
Run all Python scripts, tools, and test suites with `uv run`:
- Run linter: `uv run ruff check .`
- Run code formatter: `uv run ruff format`
- Run full test suite: `uv run pytest`
- Run fast unit tests: `uv run pytest tests/test_rename_engine.py tests/test_template_engine.py tests/test_database.py`
- Run controller tests: `uv run pytest tests/test_controllers.py`
- Launch application: `uv run rename_app.py`
- Build executable: `powershell ./build.ps1`

## Architecture Map (Deep Headless Modules & UI Packages)
Keep business logic headless and decoupled from Qt GUI:
- `rename_engine.py`: Canonical `VideoFile`, filename formatting, Windows reserved names protection, collision handling (`ask`, `skip`, `suffix`, `overwrite`), Kodi `.nfo` generation, and batch undo.
- `template_engine.py`: `TemplateEngine` pattern tokenizer, tag modifiers (`:upper`, `:lower`, `:dots`, `:dash`), smart separator cleaner, and subfolder routing.
- `media_utils.py`: `MediaInspector` encapsulating `ffprobe`/`ffmpeg` detection, HDR classification (`HDR10+`, `DoVi`), resolution categorization, and `probe_media()`.
- `tmdb.py`: `TmdbClient` managing OS keyring tokens, Cloudflare Worker proxy, SQLite `tmdb_cache.db`, photo downloads, and `enrich_person()`.
- `settings_store.py`: `SettingsStore` managing typed `AppConfig`, atomic write-replace (`.tmp` -> `os.replace`), corrupt file recovery (`.bak`), and unknown-key preservation.
- `database/`: `AppDatabase` (SQLite WAL mode, transactions, versioned migrations via `MigrationEngine`), `ActressRepository` (CRUD, alias lookup, prefix search, tags, favorites), `HistoryRepository` (batch recording, item linking, undo state), and `LegacyDataMigrator` (auto-import from `heroine_codes.json`, `rename_history.json`, and `tmdb_cache.db` with `.bak` safety backups).
- `ui/`: Presentation layer package:
  - `ui/controllers/`: Application controllers decoupling table operations (`clip_table_controller.py`: semantic natural sorting, cluster selection, column visibility menus) and background probing (`probe_queue.py`).
  - `ui/dialogs/`: Modal workflows (`actress_manager_dialog`, `template_dialog`, `history_dialog`, `dry_run_dialog`, `progress_dialog`, `summary_dialog`, `tmdb_import_dialog`, `tmdb_token_dialog`).
  - `ui/widgets/`: Specialized input controls, background workers, and view delegates (`completer_edit`, `probe_worker`, `tmdb_widgets`, `tmdb_worker`, `modern_widgets`).
  - `ui/theme/`: Studio stylesheets and SVG vector icon registry (`modern_themes`, `modern_icons`).
  - `ui/inspector_panel.py`: `ClipInspectorPanel` encapsulating sidebar forms, thumbnail play triggers, metadata pills, and syntax-highlighted live filename preview.
- `design_system/`: Modular PySide6 design tokens and LCD-calibrated components (`DSTableWidget`, `DSButton`, `DSLineEdit`, `DSSearchInput`, `DSCard`, `DSBadge`, `DSMenu`).
- `rename_app.py`: PySide6 GUI window delegating planning, probing, caching, persistence, and presentation to the above packages.

## Architectural References & Root Facades
- **Terminology & Domain Models:** Consult [`GLOSSARY.md`](GLOSSARY.md) for domain concepts (*Movie Enrichment*, *Cast Bridge*, *Quick-Add Cast Chips*, *Semantic Natural Sorting*, *Cluster Selection*).
- **Architecture Decisions:** Consult [`docs/adr/`](docs/adr/) for ADR records (ADR 0001 through 0004).
- **Root Facades:** Root UI files (e.g. `actress_manager_dialog.py`, `template_dialog.py`, `tmdb_widgets.py`, `modern_widgets.py`) are legacy 1-line re-export shims. Always make UI modifications directly in canonical implementations under `ui/`.

## Preserved Files
- Do not stage, overwrite, or revert `heroine_codes.json` changes made by manual or test runs without explicit user authorization.

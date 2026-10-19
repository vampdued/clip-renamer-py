# Workspace Conventions & Environment

## Tooling & Commands
Run all Python scripts, tools, and test suites with `uv run`:
- Run linter: `uv run ruff check .`
- Run code formatter: `uv run ruff format`
- Run full test suite: `uv run pytest`
- Run fast unit tests: `uv run pytest tests/test_rename_engine.py tests/test_template_engine.py tests/test_database.py`
- Run controller tests: `uv run pytest tests/test_controllers.py`
- Launch application: `uv run rename_app.py`
- Build executable: `uv run --extra dev python scripts/build_exe.py` → PyInstaller onedir at `dist/ClipRenamer/ClipRenamer.exe` (ffmpeg/ffprobe are not bundled; they must be on PATH)

## Architecture Map (Deep Headless Modules & UI Packages)
Keep business logic headless and decoupled from Qt GUI:
- `rename_engine.py`: Canonical `VideoFile`, filename formatting, Windows reserved names protection, collision handling (`ask`, `skip`, `suffix`, `overwrite`), `RenamePlan` construction plus the single plan executor (`execute_plan`), Kodi `.nfo` generation, and batch undo.
- `template_engine.py`: `TemplateEngine` pattern tokenizer, tag modifiers (`:upper`, `:lower`, `:dots`, `:dash`), smart separator cleaner, and subfolder routing.
- `media_utils.py`: `MediaInspector` encapsulating `ffprobe`/`ffmpeg` detection, HDR classification (`HDR10+`, `DoVi`), resolution categorization, and `probe_media()`.
- `tmdb.py`: `TmdbClient` managing OS keyring tokens, Cloudflare Worker proxy, SQLite `tmdb_cache.db`, photo downloads, and `enrich_person()`.
- `actress_resolver.py`: `ActressResolver` — the single rulebook for performer name -> Actress Code (TMDB cache first, then codebook exact/alias, then difflib fuzzy 0.75) with a built-once, invalidatable index; serves both `RenameEngine.match_heroines` and `ClipRecorder._resolve_cast`.
- `settings_store.py`: `SettingsStore` managing typed `AppConfig`, atomic write-replace (`.tmp` -> `os.replace`), corrupt file recovery (`.bak`), and unknown-key preservation.
- `project_store.py`: Headless `.crproj` project files — schema (`schema_version`, `app_version`, `saved_at`), atomic save/load, clip <-> `VideoFile` mapping, and pure restore helpers (rename-following via history, relink candidate matching, recent-projects list).
- `data_directory.py`: `DataDirectory` — resolves and owns the single directory for every durable artefact (databases, settings, thumbnails, logs); legacy artefact collection and portable-mode detection.
- `database/`: `AppDatabase` (SQLite WAL mode, transactions, versioned migrations via `MigrationEngine`), `ActressRepository` (CRUD, alias lookup, prefix search, tags, favorites; the single source of truth for actress data, seeded from `database/seed.py` on empty tables), `HistoryRepository` (batch recording, item linking, undo state), `ActivityRepository` (append-only feed of CLI/MCP mutations for the GUI's live view), and `LegacyDataMigrator` (first-run actress seeding on empty tables; no flat-file migration remains).
- `control_plane.py`: Headless control plane — the single implementation behind `cli/` and `clip_mcp/` (plan/execute/undo/probe/resolve/enrich/history/templates/codebook as JSON, plan JSON contract with verbatim execute, confirmation-gated mutations, `--read-only` mode, activity-event recording). No Qt.
- `cli/`: argparse frontend (`uv run python -m cli`); JSON on stdout, JSON errors on stderr, exit 0/2/1.
- `clip_mcp/`: MCP server over stdio (`uv run python -m clip_mcp`, official `mcp` SDK `MCPServer`); 10 tools as thin wrappers over `control_plane`, per-file progress on execute.
- `ui/`: Presentation layer package:
  - `ui/controllers/`: Application controllers decoupling table operations (`clip_table_controller.py`: semantic natural sorting, cluster selection, column visibility menus), Cast Bridge choreography (`movie_enrichment.py`: cache-first search, candidate/auto-apply, credits, bulk clip updates), background probing (`probe_queue.py`), and project files (`project_session.py`: active project, per-project `QLockFile`, debounced autosave).
- `ui/seq_worker.py`: the single seq-guarded QRunnable background-task pattern (stale results rejected by sequence counter).
  - `ui/dialogs/`: Modal workflows (`actress_manager_dialog`, `template_dialog`, `history_dialog`, `dry_run_dialog`, `relink_dialog`, `progress_dialog`, `summary_dialog`, `tmdb_import_dialog`, `tmdb_token_dialog`).
  - `ui/widgets/`: Specialized input controls, background workers, and view delegates (`completer_edit`, `tmdb_widgets`, `tmdb_worker`, `modern_widgets`).
  - `ui/inspector_panel.py`: `ClipInspectorPanel` — the clip-edit seam: `bind(clips)` picks single/bulk/empty mode and flags mixed values, `collect()`/`ClipEdit` is the single field→clip mapping, and `editsApplied`/`formChanged` carry edits out to the window. Also owns the metadata pills, cast chips, and syntax-highlighted live preview.
- `design_system/`: Modular PySide6 design tokens and LCD-calibrated components (`DSTableWidget`, `DSButton`, `DSLineEdit`, `DSSearchInput`, `DSCard`, `DSBadge`, `DSMenu`).
- `rename_app.py`: PySide6 GUI window delegating planning, probing, caching, persistence, and presentation to the above packages.

## Architectural References
- **Terminology & Domain Models:** Consult [`GLOSSARY.md`](GLOSSARY.md) for domain concepts (*Movie Enrichment*, *Cast Bridge*, *Quick-Add Cast Chips*, *Semantic Natural Sorting*, *Cluster Selection*, *Radius Role-Map*, *Junction Hairline*).
- **Architecture Decisions:** Consult [`docs/adr/`](docs/adr/) for ADR records (ADR 0001 through 0007).
- **Canonical UI Modules:** All UI code lives under `ui/` (`ui/dialogs/`, `ui/widgets/`, `ui/controllers/`, `ui/inspector_panel.py`) plus `design_system/`; the legacy root re-export shims were retired in Stage 5 of the UI redesign — import canonical modules directly.

## Preserved Files
- (Removed 2026-10-18: the `heroine_codes.json` preservation rule died with the file — the actress database is the single source of truth now.)

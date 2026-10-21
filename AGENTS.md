# Workspace Conventions & Environment

## Tooling & Commands
Run all Python scripts, tools, and test suites with `uv run`:
- Pre-push gate — mirrors the CI "Lint, Format & Test" job (`.github/workflows/ci.yml`), in order: `uv run ruff check .` → `uv run ruff format --check .` → `uv run pytest`, plus the Worker Gateway Tests job: `cd cloudflare-worker && node --test worker.test.js`
- Run fast unit tests: `uv run pytest tests/test_rename_engine.py tests/test_template_engine.py tests/test_database.py tests/test_undo_stack.py tests/test_history_undo_state.py`
- Run controller tests: `uv run pytest tests/test_controllers.py`
- Run Worker gateway tests: `cd cloudflare-worker; node --test worker.test.js` (Node 20+, no npm install required)
- Launch application: `uv run rename_app.py`
- Build executable: `uv run --extra dev python scripts/build_exe.py` → PyInstaller onedir at `dist/ClipRenamer/ClipRenamer.exe` (ffmpeg/ffprobe are not bundled; they must be on PATH). Release checklist: `docs/build-and-smoke.md`.

## Architecture Map (Deep Headless Modules & UI Packages)
Keep business logic headless and decoupled from Qt GUI:
- `rename_engine.py`: Canonical `VideoFile`, filename formatting, Windows reserved names protection, collision handling (`ask`, `skip`, `suffix`, `overwrite`), `RenamePlan` construction plus the single plan executor (`execute_plan`, which records each item's NFO path), Kodi `.nfo` generation, and batch undo/re-apply (`undo_batch` / `reapply_batch`).
- `template_engine.py`: `TemplateEngine` pattern tokenizer, tag modifiers (`:upper`, `:lower`, `:dots`, `:dash`), smart separator cleaner, and subfolder routing.
- `source_tags.py`: The Source tag vocabulary — canonical Platform and Standard tokens (Indian platforms first), the alias map (`webdl` → `WEB-DL`, `bd.remux` → `BDREMUX`), `normalize_source()`, and the inspector pick-list groups; `rename_engine.VideoFile.source` canonicalises through it on every assignment.
- `media_utils.py`: `MediaInspector` encapsulating `ffprobe`/`ffmpeg` detection, HDR classification (`HDR10+`, `DoVi`), resolution categorization, and `probe_media()`.
- `tmdb.py`: `TmdbClient` managing OS keyring tokens, the Cloudflare Worker gateway, SQLite `tmdb_cache.db`, photo downloads, typo-tolerant person search (bounded fuzzy/cache correction with a `close match` flag), and `enrich_person()`.
- `cloudflare-worker/worker.js`: Transparent TMDB gateway (`/proxy/*` API mirror, `/image/*` portrait proxy, `/health`); injects `TMDB_TOKEN`, edge-caches responses, and deliberately contains no ranking/filtering logic. All TMDB business logic stays in `tmdb.py`.
- `actress_resolver.py`: `ActressResolver` — the single rulebook for performer name -> Actress Code (TMDB cache first, then codebook exact/alias, then difflib fuzzy 0.75) with a built-once, invalidatable index; serves both `RenameEngine.match_heroines` and `ClipRecorder._resolve_cast`.
- `settings_store.py`: `SettingsStore` managing typed `AppConfig`, atomic write-replace (`.tmp` -> `os.replace`), corrupt file recovery (`.bak`), and unknown-key preservation.
- `project_store.py`: Headless `.crproj` project files — schema (`schema_version`, `app_version`, `saved_at`, plus the recovery sidecar's `session_path` identity), atomic save/load, clip <-> `VideoFile` mapping, and pure restore helpers (rename-following via history, relink candidate matching, recent-projects list).
- `data_directory.py`: `DataDirectory` — resolves and owns the single directory for every durable artefact (databases, settings, thumbnails, logs); legacy artefact collection and portable-mode detection.
- `undo_stack.py`: Headless `UndoStack` — the session command stack behind Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z (push/undo/redo/drop/clear, 100-command cap, labels, changed callback, exception-safe replay); cleared on project switch. No Qt.
- `database/`: `AppDatabase` (SQLite WAL mode, transactions, migrations applied by name via `MigrationEngine` so divergent branch numbering is safe; per-item undo state), `ActressRepository` (CRUD, alias lookup, prefix search, tags, favorites; the single source of truth for actress data, seeded from `database/seed.py` on empty tables), `HistoryRepository` (batch recording, item linking, per-item undo state with batch sealing as a rollup, batch undo/re-apply of files and NFOs), `ActivityRepository` (append-only feed of CLI/MCP mutations for the GUI's live view), and `LegacyDataMigrator` (first-run actress seeding on empty tables; no flat-file migration remains).
- `control_plane.py`: Headless control plane — the single implementation behind `cli/` and `clip_mcp/` (plan/execute/undo/probe/resolve/enrich/history/templates/codebook as JSON, plan JSON contract with verbatim execute, confirmation-gated mutations, `--read-only` mode, activity-event recording). No Qt.
- `cli/`: argparse frontend (`uv run python -m cli`); JSON on stdout, JSON errors on stderr, exit 0/2/1.
- `clip_mcp/`: MCP server over stdio (`uv run python -m clip_mcp`, official `mcp` SDK `MCPServer`); 10 tools as thin wrappers over `control_plane`, per-file progress on execute. Client config: `opencode.json` (OpenCode) and `.agents/mcp_config.json` (Google Antigravity); shared workflow skill: `.agents/skills/clip-renamer-mcp/SKILL.md`; setup and usage: `docs/mcp-setup.md`, `docs/mcp-usage-guide.md`.
- `ui/`: Presentation layer package:
  - `ui/controllers/`: Application controllers decoupling table operations (`clip_table_controller.py`: semantic natural sorting, cluster selection, column visibility menus, cell-edit commit and pre-removal signals for undo capture), Cast Bridge choreography (`movie_enrichment.py`: cache-first search, candidate/auto-apply, credits, bulk clip updates), background probing (`probe_queue.py`), project files (`project_session.py`: active project, per-project `QLockFile`, dirty tracking, explicit saves only, crash-recovery sidecar), and session history (`undo_commands.py`: `ClipFieldsCommand` / `ClipsCommand` / `RenameBatchCommand`).
- `ui/seq_worker.py`: the single seq-guarded QRunnable background-task pattern (stale results rejected by sequence counter).
  - `ui/dialogs/`: Modal workflows (`actress_manager_dialog`, `template_dialog`, `history_dialog`, `dry_run_dialog`, `relink_dialog`, `progress_dialog`, `summary_dialog`, `tmdb_import_dialog`, `tmdb_token_dialog`).
  - `ui/widgets/`: Specialized input controls, background workers, and view delegates (`completer_edit`, `tmdb_widgets`, `tmdb_worker`, `modern_widgets`).
  - `ui/inspector_panel.py`: `ClipInspectorPanel` — the clip-edit seam: `bind(clips)` picks single/bulk/empty mode and flags mixed values, `collect()`/`ClipEdit` is the single field→clip mapping, and `editsApplied`/`formChanged` carry edits out to the window. Also owns the metadata pills, cast chips, and syntax-highlighted live preview.
- `design_system/`: Modular PySide6 design tokens and LCD-calibrated components (`DSTableWidget`, `DSButton`, `DSLineEdit`, `DSSearchInput`, `DSCard`, `DSBadge`, `DSMenu`).
- `rename_app.py`: PySide6 GUI window delegating planning, probing, caching, persistence, and presentation to the above packages.

## Architectural References
- **Terminology & Domain Models:** Consult [`GLOSSARY.md`](GLOSSARY.md) for domain concepts (*Movie Enrichment*, *Cast Bridge*, *Quick-Add Cast Chips*, *Semantic Natural Sorting*, *Cluster Selection*, *Radius Role-Map*, *Junction Hairline*).
- **Architecture Decisions:** Consult [`docs/adr/`](docs/adr/) for ADR records.
- **MCP:** Consult [`docs/mcp-setup.md`](docs/mcp-setup.md) for OpenCode, Antigravity, and Claude Desktop configuration; [`docs/mcp-usage-guide.md`](docs/mcp-usage-guide.md) for tool examples and the safety model; [`.agents/skills/clip-renamer-mcp/SKILL.md`](.agents/skills/clip-renamer-mcp/SKILL.md) for the agent workflow contract.
- **Canonical UI Modules:** All UI code lives under `ui/` (`ui/dialogs/`, `ui/widgets/`, `ui/controllers/`, `ui/inspector_panel.py`) plus `design_system/`; the legacy root re-export shims were retired in Stage 5 of the UI redesign — import canonical modules directly.

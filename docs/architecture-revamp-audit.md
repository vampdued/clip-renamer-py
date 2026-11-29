# Clip Renamer — Clean-Slate Architectural Audit & Revamp Blueprint

**Date:** 2026-11-30  
**Scope:** Full-repository architectural audit and clean-slate redesign (`clip-renamer-py` v0.11.1, ~45K production Python LOC)  
**Target Profile:** Single-user Windows desktop app (PySide6) + optional local AI/MCP copilot, scaling cleanly to 5,000–10,000+ clips  
**Design Vocabulary:** Built on deep-module design (**module**, **interface**, **implementation**, **depth**, **seam**, **adapter**, **leverage**, **locality**) and `docs/GLOSSARY.md`.  
**Constraint Check:** Zero source code edited. Durable Clip IDs (`cr_` + 10 Crockford Base32 chars) are preserved across filenames and SQLite; V.FaP Library Publisher and Spotlight Command Palette are scheduled for full removal.

---

## Executive Summary

Clip Renamer has outgrown its incremental layering. What began as a desktop media renamer now carries **~45,000 lines of production Python** across 70+ files, dominated by four structural sinks:

1. **A 5,642-line GUI god module (`rename_app.py`)** synchronizing four mutable copies of clip state (`VideoFile`, `QTableWidget`, `ClipInspectorPanel`, `UndoStack`) via ad-hoc `blockSignals` flags.
2. **A 6,034-line circularly coupled control-plane triangle** (`control_plane.py` 4,010L + `registry.py` 1,595L + `dispatcher.py` 429L) with `exec()`-generated MCP functions, an unadopted `allowlist.json` subsystem, and a hand-written 190-line CLI `if/elif` dispatcher that `registry.py` failed to eliminate.
3. **A 2,264-line Live-GUI Bridge** (`instance_registry.py`, raw TCP `snapshot_transport.py`, 3 Qt thread-hop signal bridges, and 1-second SQLite `activity_events` polling) built to synchronize multi-instance processes in a single-user desktop app.
4. **Dual persistence & three-scoped undo** (`.crproj` JSON snapshots + `ClipMetadataReconciler` + `RelinkDialog` + `UndoStack` + `rename_batches` + `data_edit_history`), creating silent overwrites, false `CONFLICT` states, and N+1 scaling cliffs at 5,000+ clips.

By applying the **deletion test** and consolidating shallow pass-throughs into **deep modules**, this blueprint cuts production code by **~60–65% (~15K–17K target LOC)** while making the app faster at 10,000 clips, strictly type-checked (`basedpyright`), and far easier for both humans and local AI copilots to operate.

---

## 1. Current-State Diagnosis

### 1.1 Structural Flaws & Coupling Hotspots

| Hotspot | Files & LOC | Structural Flaw (Deep-Module Lens) |
|---|---|---|
| **GUI God Module** | `rename_app.py` (5,642L), `ui/controllers/clip_table_controller.py` (1,274L), `ui/inspector_panel.py` (983L) | `ClipRenamerApp` (~140 methods) mixes 11 concerns (bootstrap, settings, menus, `UndoStack`, probe queue, 1s activity polling, TCP snapshot server, dialog launchers, inspector sync, `.crproj` lifecycle, shutdown). State is mirrored across 4 surfaces with zero locality. |
| **Control-Plane Triangle** | `control_plane.py` (4,010L), `registry.py` (1,595L), `dispatcher.py` (429L) | Circular dependency: `registry.py` imports all 34 `op_*` from `control_plane.py`; `dispatcher.py` imports both; `control_plane.op_clip_enrich` (L2935) lazy-imports `dispatcher`. `registry.py` is a shallow transcription table (960L of copied specs + `exec()` MCP codegen at L1418) that still leaves a 190-line manual `if/elif` dispatch in `cli/__main__.py:225–415`. `dispatcher.py` enforces an unadopted `allowlist.json` (never called in production) and duplicates `_require_writable()`. |
| **Four Clip Vocabularies** | `rename_engine.py:61`, `database/clip_repo.py`, `control_plane.py:828`, `clip_enrichment.py:225` | Clip fields are represented 4 ways: `VideoFile` (`movie_name`, `cast: list[str]`), `ClipRecordModel` (`movie_title`, `cast: list[CastMember]`), Plan JSON (`movie`, `scene_tag` — `plan_from_dict` drops `tmdb_movie_id`, `media_type`, `duration`, `record_revision`), and 3 duplicated field-mapping tables (`ENRICHMENT_FIELDS`, `_CLIP_EDIT_FIELDS`, `CLIP_FIELDS`). |
| **Divergent Preview Formatters** | `rename_engine.py:287`, `template_engine.py:228` | Two independent formatters coexist and disagree: legacy `format_filename` emits `"HN0"` for empty cast and `"SRC"` for empty source (`rename_engine.py:308–312`), while `TemplateEngine.render` omits blanks. `WINDOWS_RESERVED_NAMES` is copy-pasted with conflicting sanitization (`_FILE` suffix vs `_` prefix). Both **silently mint a fresh random `clip_id`** on preview when empty (`template_engine.py:266`, `rename_engine.py:445`). |
| **Dual Persistence & Reconciler Drift** | `project_store.py` (569L), `clip_metadata_reconciler.py` (295L), `ui/controllers/project_session.py` (346L), `ui/dialogs/relink_dialog.py` (161L) | Working sets live in `.crproj` JSON while durable records live in SQLite `clip_records`. Recovery runs a 2s debounced `os.fsync()` + 5,000 `os.path.getsize()`/`os.path.exists()` syscalls on the Qt main thread (`project_store.py:360–388`). |
| **Three-Scoped Undo Desync** | `undo_stack.py` (151L), `ui/controllers/undo_commands.py` (135L), `database/history_repo.py` (782L), `database/activity_repo.py` (186L) | In-memory `UndoStack`, SQLite `rename_batches`/`rename_items`, and SQLite `data_edit_history` operate independently and collide on rollback. |
| **Over-Engineered Live-GUI Bridge** | `instance_registry.py` (290L), `snapshot_transport.py` (524L), `rename_app.py` (~1,033L bridge/poll), `control_plane.py` (231L) | ~2,264 LOC of multi-instance beacons, 5-verb raw TCP server, 3 Qt thread-hop bridges (`_ScreenshotBridge`, `_ActivationBridge`, `_WorkingSetBridge`), and 1s SQLite polling — all for a single-user desktop app that already enforces single-instance per Data Directory. |
| **Overlapping & Dead UIs** | `spotlight_palette.py` (1,794L), `actress_manager_dialog.py` (1,474L), `tmdb_import_dialog.py` (726L), `tmdb_widgets.py` (584L), `completer_edit.py` (119L), `wireframe_panels.py` (209L), `design_system/gallery.py` (804L) | 82% of `tmdb_widgets.py` (`TmdbHeroineEdit`, `TmdbMoviePopup`) and 100% of `completer_edit.py` are dead code. `SpotlightSearchPalette` is eagerly instantiated at startup (`rename_app.py:1090`), defeating its lazy property. TMDB actress search/import is duplicated across 3 dialogs. |

### 1.2 Concrete State-Sync Bugs, Races & Data-Loss Traps Found in Code

1. **`blockSignals` clobbering & missing `try...finally` (`clip_table_controller.py`)**: 12 call sites hardcode `self.table.blockSignals(False)` instead of restoring the previous blocked state; 6 blocks in `ClipTableController`, 5 in `SpotlightSearchPalette`, and `_refresh_preset_combo` (`rename_app.py:3735`) lack `try...finally` — an exception leaves the widget permanently deaf to signals.
2. **Undo snapshot list aliasing (`rename_app.py:2024`)**: `_apply_clip_fields` only copies lists when `name == "heroines"`, but the canonical field key is `"cast"` (`EDIT_FIELD_LABELS` L405). `video.cast` aliases the exact `list` object stored inside `ClipFieldsCommand` on `UndoStack`.
3. **Non-empty merge resurrects cleared fields (`clip_metadata_reconciler.py:250–256`, `clip_repo.py:901, 945–955`)**: Both `hydrate()` and `ClipRecorder.record()` skip empty strings/lists, so clearing `cast`, `scene_tag`, `source`, or `year` silently restores the stale DB value.
4. **Decrementing `revision` causes dead-end `CONFLICT` (`clip_repo.py:483`)**: `undo_checked()` sets `revision = restore_revision` (decrementing it). Any `.crproj` saved before the undo now has `project_revision > record_revision`, locking the clip in `RevisionState.CONFLICT`.
5. **External `data_edit` undo leaves stale `UndoStack` (`rename_app.py:2380+`)**: `_poll_apply_undo_stack()` only drops `RenameBatchCommand`, ignoring external `data_edit_history` undos. Subsequent Ctrl+Z either silently eats a keystroke or hits `RevisionMismatchError` and desyncs the table from SQLite (`rename_app.py:1827–1834`).
6. **Relink runs before `clip_id` path-following & multi-select aliasing (`rename_app.py:4932–4964`, `relink_dialog.py:111–113`)**: `RelinkDialog` fires before `_reconcile_project_videos()` can follow `clip_id -> record.path`; removed clips are still reconciled; `locate_selected()` assigns one picked file to *every* selected row while preserving stale `clip_id`s.
7. **Worker races & unawaited shutdowns**:
   - `MediaProbeQueue._on_worker_finished` (`probe_queue.py:245–253`): cancelling pops `_active_tokens[norm]`, causing queued `finished` signals to see `token=None` → `is_cancelled=False` and still emit `probe_completed`. `ClipRenamerApp.shutdown()` (`rename_app.py:5366`) waits on `QThreadPool.globalInstance()`, **never** `probe_queue._pool`.
   - `TmdbEnrichmentWorker` (`ui/tmdb_worker.py:50–134`) shares the GUI's SQLite connection across threads; closing `prog_dialog` (`actress_manager_dialog.py:1110–1143`) exits without calling `worker.cancel()` or `worker.wait()`.
   - `TmdbClient._network_target()` (`tmdb.py:1619–1628`) races with `set_proxy_url()` (no lock on `_worker_health`); `_download_photo()` (`tmdb.py:1229`) uses Python's salted `hash(profile_path)` when `tmdb_id` is falsy.
   - `MovieEnrichment.apply_movie()` (`movie_enrichment.py:125–146`) mutates `VideoFile` directly, bypassing `UndoStack` and `control_plane`.
8. **Control-plane & CLI/MCP bugs**:
   - `@no_data_dir_access` bypassed on CLI for `working-set-list` / `working-set-update` (`cli/__main__.py:480` hardcodes only `gui-snapshot`/`gui-screenshot`).
   - `op_execute` (`control_plane.py:1144`) escalates a single `"overwrite"` answer into `force_overwrite_different_clip = True` for the rest of the batch.
   - `plan_batch` (`rename_engine.py:481, 513`) tracks `proposed` basename rather than `normcase(dst_path)` — false `duplicate-name` across directories, missed case-collisions on Windows.
   - `McpSetupDialog` (`ui/dialogs/mcp_setup_dialog.py`) never passes `self._data_dir_path` to `_McpVerifyWorker` or `run_mcp_setup`, breaking Portable Mode verification.
   - Duplicate `Ctrl+K` / `Ctrl+Shift+K` registration (`rename_app.py:934` vs `L1358`) causes Qt `Ambiguous shortcut overload`.
9. **SQLite transaction & migration defects (`database/connection.py`, `database/schema.py`)**:
   - Depth-0 `BEGIN` is deferred under WAL (risks immediate `SQLITE_BUSY` on read-then-write contention instead of honoring `busy_timeout`).
   - Nested savepoint rollback never calls `RELEASE SAVEPOINT`.
   - `_ensure_connected()` runs `SELECT 1` before *every* SQL call.
   - `MigrationEngine` uses `conn.executescript()` inside `with conn:`, which implicitly commits outside the Python transaction.

### 1.3 Scalability Cliffs at 5,000–10,000 Clips

- **UI Grid**: `QTableWidget` allocates $10N$ `QTableWidgetItem`s (100,000 C++ objects at 10k clips); `add_videos` emits `clips_mutated` $N$ times; `remove_selected_clips` is $O(K \cdot N)$; `update_probe_result` and `apply_renamed_operations` are $O(N^2)$ linear scans; `apply_sorting` rewrites all $10N$ cells; `invert_selection` fires $O(N)$ `itemSelectionChanged` signals; `FilePresenceWorker` emits 5,000 individual cross-thread signals.
- **Core Planning**: `plan_batch()` runs `SELECT COUNT(*)` per clip *and* per cast member (40,000 queries at 10k clips × 3 cast), `difflib.get_close_matches` $O(M)$ per unmatched name, and 10,000 individual `get_by_path()` queries.
- **SQLite & History**: `HistoryRepository.get_all_batches(limit=1000)` runs 1 + 1,000 N+1 queries on every undo/poll tick; `mark_items_undone()` hits `SQLITE_MAX_VARIABLE_NUMBER` on large batches; `ClipRecorder.record()` commits once per row (5,000 WAL commits); `query_records()` runs double leading-wildcard `LIKE '%token%'` scans across 6 columns; `TmdbCache.search_prefix()` loads the entire `tmdb_person` table per keystroke; `seed.py` (1,104L, 47.8 KB with hardcoded `C:\Users\VampDued\...` paths) is eagerly imported on every launch.

---

## 2. App-Wide Feature Disposition Table (Keep / Merge / Cut)

| Feature / Module | Current Files (LOC) | Verdict | Target Action & Rationale |
|---|---|---|---|
| **V.FaP Library Publisher** | `library_publisher.py` (827), `publish_preflight_dialog.py` (193), `LibraryConnectionView` in `database_dialog.py` (~190), `op_clip_publish` & backfill publish branch (~175), `library_catalogue_path` setting | **CUT** | Confirmed bloat. Delete all V.FaP SQLite projection, preflight modal, auto-publish hooks, CLI/MCP publish ops, and `content_type` column. **Keep `clip_identity.py` (`cr_...` IDs) intact.** |
| **Spotlight Command Palette** | `ui/dialogs/spotlight_palette.py` (1,794), `rename_app.py` shortcuts & handlers (~70) | **CUT** | Confirmed bloat. Delete file, duplicate `Ctrl+K`/`Ctrl+Shift+K` bindings, and eager startup instantiation in `rename_app.py:1090`. |
| **Op Registry & Dispatcher + Allowlist** | `registry.py` (1,595), `dispatcher.py` (429), `docs/allowlist.md` | **CUT / REPLACE** | Fails deletion test. Delete `allowlist.json` subsystem (unadopted) and 960L manual transcription table + `exec()` MCP codegen. Replace with ~120L typed `@command` decorator directly on core use-cases. |
| **Live-GUI TCP Bridge & Instance Registry** | `instance_registry.py` (290), `snapshot_transport.py` (524), `rename_app.py` bridges/poll (~1,033), `control_plane.py` bridge (~231) | **CUT / REPLACE** | Over-engineered for single-user desktop. Replace with DB-backed workspaces + 20-line `PRAGMA data_version` 1s check + 30-line `QLocalServer` activation pipe. |
| **`.crproj` Project Store, Reconciler & Sidecar** | `project_store.py` (569), `clip_metadata_reconciler.py` (295), `ui/controllers/project_session.py` (346) | **CUT / REPLACE** | Replaced by SQLite `workspaces` + `workspace_clips` tables (WAL-safe, zero drift, zero 2s main-thread `fsync`). Optionally retain a tiny JSON export/import helper (~80L) only if sharing lists is desired. |
| **Dual Undo Stack & `activity_events`** | `undo_stack.py` (151), `undo_commands.py` (135), `database/activity_repo.py` (186), `control_plane.py` data-undo (~750) | **MERGE** | Unify into one persistent `CommandJournal` in SQLite (`journal_entries` + `rename_items.undo_state`) with strictly monotonic `revision`. |
| **Dead & Vaporware UI Widgets** | `ui/widgets/completer_edit.py` (119), `ui/wireframe_panels.py` (209), `design_system/components/activity_strip.py` (116), `TmdbHeroineEdit`+`TmdbMoviePopup` in `tmdb_widgets.py` (476), `CollapsibleSection` in `modern_widgets.py` (60), `database/migration.py` (50) | **CUT** | Dead or flag-gated (`CLIP_RENAMER_SHOW_WIREFRAMES`) code with zero production callers. Move `CastChipsBar` (108L) into `cast_chips_input.py`. |
| **Style Gallery (in runtime package)** | `design_system/gallery.py` (804) | **MOVE** | Move out of runtime `design_system/` package into `tools/style_gallery.py` so it is dev-only and never shipped in wheels/builds. |
| **Overlapping DB & TMDB Dialogs** | `database_dialog.py` (352), `clip_database_dialog.py` (1,091), `actress_manager_dialog.py` (1,474), `tmdb_import_dialog.py` (726) | **MERGE** | Consolidate into one `LibraryDialog` (~700L) with 2 tabs: *Clips* (FTS5 search, bulk stage, inline edit) and *Cast & TMDB* (unified codebook + inline TMDB search/import, deleting duplicated cards/workers). |
| **5 Ad-Hoc Background Workers** | `probe_queue.py` (262), `tmdb_worker.py` (201), `seq_worker.py` (64), `presence_worker.py` (62), `movie_enrichment.py` (188), dialog `QThread`s | **MERGE** | Unify into one bounded `TaskRunner` (~200L) with generation tokens, chunked signals, worker-local DB handles, and deterministic `shutdown()`. |
| **Core Engines & Control Plane** | `control_plane.py` (4,010), `rename_engine.py` (933), `clip_enrichment.py` (1,054), `actress_resolver.py` (241), `template_engine.py` (318) | **MERGE / DEEPEN** | Consolidate into 5 deep headless modules behind `ClipRenamerCore`: `workspace.py`, `renamer.py`, `catalog.py`, `enrichment.py`, `media.py`. Drop legacy `format_filename()` and duplicate field tables. |
| **Clip Identity (`cr_...`)** | `clip_identity.py` (183) | **KEEP** | Pure, zero-dependency, well-designed primitive. Retain verbatim as the immutable primary join key across filenames and SQLite. |
| **Source Tag Vocabulary** | `source_tags.py` (155) | **KEEP** | Deep, pure vocabulary module. Keep as-is and enforce inside `Clip` domain model. |
| **Media Inspector** | `media_utils.py` (405) | **KEEP / SIMPLIFY** | Keep core `ffprobe`/`ffmpeg` logic; fix thumbnail cache key `(path, size, mtime)` and adaptive seek for short clips. |
| **TMDB Client & Cloudflare Worker** | `tmdb.py` (1,875), `cloudflare-worker/worker.js` (217) | **KEEP / SIMPLIFY** | Keep `worker.js` as-is (clean, tested). Refactor `tmdb.py` (~900L): merge `tmdb_cache.db` into main SQLite DB, add thread-safety locks, fix `hash()` photo filenames, inject HTTP/Worker adapter at seam. |
| **Design System Core** | `design_system/tokens.py` (281), `styles.py` (1,520), `icons.py` (376), `brand.py` (99), `font_config.py` (120), core `components/` | **KEEP / TRIM** | High leverage (zero inline `.setStyleSheet()` bypasses). Trim 3 dead QSS selectors, 11 unused icons, and dead helper exports. |
| **Main Window & Inspector** | `rename_app.py` (5,642), `clip_table_controller.py` (1,274), `inspector_panel.py` (983) | **REWRITE (SLIM)** | Replace `QTableWidget` + `ClipTableController` with `QTableView` + `ClipTableModel` (~280L) + proxy model. Slim `MainWindow` to ~400L shell and `ClipInspectorPanel` to ~350L stateless bound form. |
| **Focused Utility Dialogs** | `dry_run_dialog.py`, `summary_dialog.py`, `template_dialog.py`, `tmdb_token_dialog.py`, `history_dialog.py`, `relink_dialog.py`, `about_dialog.py`, `mcp_setup_dialog.py` | **KEEP / SIMPLIFY** | Keep lean; route `history_dialog.py` to `CommandJournal`, fix `relink_dialog.py` single-row locate, fix `mcp_setup_dialog.py` `data_dir` forwarding, unify worker usage. |
| **CLI, MCP Server & Setup** | `cli/__main__.py` (495), `clip_mcp/server.py` (356), `cli/mcp_setup.py` (613), `clip_renamer_cli.py` (41) | **KEEP / SIMPLIFY** | Collapse 4 CLI/setup entrypoints into 1 (`clip_renamer/cli.py`); auto-bind `@command` ops (zero manual `if/elif`); simplify `mcp_server.py` (~180L) with no `instance_id` ceremony. |
| **Settings, Data Dir & Packaging** | `settings_store.py` (237), `data_directory.py` (445), `database/seed.py` (1,104), `packaging/*` | **KEEP / SIMPLIFY** | Drop `library_catalogue_path` & duplicate `sidebar_expanded`; extract `seed.py` into lazy-loaded `assets/seed_actresses.json` (strip developer paths); drop unused `--onefile` build branch. |

---

## 3. Architectural Decision Records (Options, Trade-offs & Recommendations)

### DR-1: Single Source of Truth & Core State Model

**Problem:** Clip state is split across 4 mutable structures (`VideoFile`, `QTableWidget`, `ClipInspectorPanel`, `UndoStack`) plus SQLite `clip_records` and `.crproj` JSON, with two divergent filename formatters and ad-hoc `blockSignals` suppression.

| Option | Summary | Trade-offs |
|---|---|---|
| **A. Patch `VideoFile` + Signals** | Keep `VideoFile` + `ClipRecordModel`; add observer callbacks to sync `QTableWidget` and `ClipInspectorPanel`. | Low initial churn, but preserves 4 vocabularies, `QTableWidget` cell duplication, and split-brain drift between memory and SQLite. |
| **B. Direct `QSqlTableModel`** | Bind `QTableView` directly to SQLite rows via Qt SQL models. | Eliminates Python cache, but couples UI paints to SQLite I/O locks, cannot cleanly represent derived rename previews/statuses, and weakens Python static typing. |
| **C. Centralized `WorkspaceStore` (Recommended)** | One deep in-process module owning canonical `Clip` records (`dict[ClipId, Clip]`), `path_key -> clip_id` index, active workspace ordering, and pure derived `PreviewRow` cache — backed write-through by SQLite. | Requires rewriting table/inspector bindings, but delivers **100% locality**: every surface reads the same immutable `Clip` snapshot and derived preview, and every mutation enters one `dispatch` seam. |

**Recommendation — Option C (`WorkspaceStore`):**
- Define one immutable `@dataclass(frozen=True, slots=True) class Clip` keyed by `clip_id: str` (`cr_...`). Normalize `source` (`source_tags.normalize_source`) and validate `year`, `resolution`, `media_format`, `duration` inside `Clip` construction so invariants hold across every caller.
- `WorkspaceStore` owns the active workspace's `clip_ids: list[str]`, `clips: dict[str, Clip]`, `by_path: dict[str, str]`, and `previews: dict[str, PreviewEntry]` (recomputed purely via `TemplateEngine` — **never** minting random IDs on preview; un-minted clips display a deterministic `<pending-id>` placeholder or mint on stage into SQLite).
- **Dependency category:** `local-substitutable` (tested directly through `WorkspaceStore`'s interface against an in-memory SQLite database `:memory:`).

---

### DR-2: Centralized Application Core & Command Seam

**Problem:** `control_plane.py` (4,010L), `registry.py` (1,595L), and `dispatcher.py` (429L) form a 6,034-line circularly dependent triangle with `exec()` MCP codegen, an unused allowlist, and a GUI that bypasses the plane for rename execution.

> **ADR Conflict:** Reopens **ADR-0014** (single-file `control_plane.py` + GUI direct-engine exception). Worth reopening because clean-slate design lets GUI, CLI, and MCP share one deep `ClipRenamerCore` facade, guaranteeing parity by construction rather than by test (`test_execute_parity.py`).

| Option | Summary | Trade-offs |
|---|---|---|
| **A. Keep `control_plane` + `registry` + `dispatcher`** | Trim V.FaP ops and clean up types inside the existing 3-file triangle. | Preserves 6,000L of ceremony, `exec()` codegen, 3-way sync drift, and GUI bypass. |
| **B. 34 One-Class-Per-Op Files** | Split each `op_*` into its own Command class/file. | Fails deletion test: 34 shallow wrappers with fragmented locality and boilerplate wiring. |
| **C. 5 Deep Domain Modules + `ClipRenamerCore` + `@command` Decorator (Recommended)** | Consolidate into 5 cohesive headless modules behind one `ClipRenamerCore` facade; tag ~15 high-level commands with a lightweight `@command` decorator that drives CLI and MCP via `inspect.signature`. | Smallest interface surface, zero `exec()`, zero `allowlist.json`, zero manual CLI `if/elif` table, and GUI/CLI/MCP execute the exact same code path. |

**Recommendation — Option C (`ClipRenamerCore` + 5 Deep Domain Modules):**
- **5 internal deep modules:** `workspace.py` (clips + workspaces + journal), `renamer.py` (unified `TemplateEngine` + bulk `RenamePlanner` + `RenameExecutor` + NFO), `catalog.py` (`ActressCatalog` + `ActressResolver`), `enrichment.py` (`TmdbClient` + `ClipEnrichment` with one shared field validator table), and `media.py` (`MediaInspector`).
- **Delete** `registry.py`, `dispatcher.py`, `allowlist.json`, and legacy `rename_engine.format_filename()`.
- **One `@command(name, mutates=False, confirm=False)` seam (~120L):** inspects typed dataclasses/parameters via `typing.get_type_hints` to bind both CLI subcommands and MCP tools directly — no 190-line `if/elif`, no `exec()`, and one write/confirm gate enforced at the facade.
- **External seams:** Only two real ports exist (each justified by 2 adapters: prod + test fake): `TmdbTransport` (`HttpTmdbAdapter` / `WorkerGatewayAdapter` vs `FakeTmdbAdapter`) and `MediaProber` (`FfprobeAdapter` vs `FakeMediaAdapter`). Everything else is `in-process` or `local-substitutable` (SQLite `:memory:` + `tmp_path`).

---

### DR-3: Persistence, Workspaces & Unified Undo/History

**Problem:** `.crproj` JSON files, `ClipMetadataReconciler`, `RelinkDialog`, 2s `recovery.crproj` main-thread `fsync`s, and three separate undo scopes (`UndoStack`, `rename_batches`, `data_edit_history`) cause silent field resurrection, false `CONFLICT` dead-ends, and N+1 scaling failures.

> **ADR Conflict:** Reopens **ADR-0007**, **ADR-0009**, **ADR-0017**, and **ADR-0018**. Worth reopening because unifying workspaces and undo inside SQLite eliminates ~1,300 lines of reconciliation/recovery code AND allows MCP/CLI to read and edit named workspaces directly.

| Option | Summary | Trade-offs |
|---|---|---|
| **A. Fix `.crproj` + Keep 3 Undo Scopes** | Offload recovery writes, fix reconciler ordering, make `revision` monotonic. | Fixes immediate bugs, but preserves dual persistence (JSON vs SQLite) and 3 colliding undo stacks forever. |
| **B. Stateless Folder-Only (Drop Projects)** | Remove workspaces; always scan folders into SQLite. | Simplest code, but loses named multi-folder clip batches and per-workspace naming recipes. |
| **C. Single SQLite DB with `workspaces` + Persistent `CommandJournal` (Recommended)** | Store workspaces (`workspaces`, `workspace_clips`), clips, actresses, TMDB cache, and unified undo (`journal_entries`) in one WAL SQLite DB. | Eliminates `ProjectStore`, `ProjectSession`, `ClipMetadataReconciler`, crash-recovery sidecars, and `UndoStack` desyncs; gives CLI/MCP native workspace access. |

**Recommendation — Option C (Unified SQLite DB + `CommandJournal`):**
- **One SQLite database (`clip_renamer.db`)** in Data Directory (absorbing `tmdb_cache.db` as `tmdb_movies` / `tmdb_people` tables). `settings.json` stays atomic JSON for global UI/app preferences (preserving ADR-0001).
- **Clean-slate SQLite schema (10 tight tables + 1 FTS5 virtual table):**
  - `clips` (PK `clip_id` `cr_...`, `UNIQUE(path_key)`, `original_path`, `original_basename`, `movie_title`, `year`, `tmdb_movie_id`, `media_type`, `resolution`, `media_format`, `duration`, `source`, `scene_tag`, `size_bytes`, `mtime`, `missing`, `revision` strictly monotonic, `updated_at`, `last_seen_at`)
  - `clip_cast` (`clip_id` FK, `actress_code`, `position`) — normalized join table (kills `cast_json` LIKE scans!)
  - `clips_fts` (FTS5 over `movie_title`, `filename`, `scene_tag`, `clip_id`, `cast_names`) — instant search at 10k+ clips
  - `workspaces` (`id`, `name` UNIQUE, `recipe_json`, `view_json`, `is_active`, `updated_at`)
  - `workspace_clips` (`workspace_id` FK, `clip_id` FK, `position`)
  - `actresses` + `actress_aliases` (`actress_id` FK, `alias COLLATE NOCASE`, indexed — kills full-table `json.loads` scans!)
  - `tmdb_movies` + `tmdb_people` (indexed prefix search — kills `tmdb_cache.db` second DB and full-table scans)
  - `journal_entries` (`id`, `workspace_id`, `group_id`, `kind` [`clip_edit`|`workspace_clips`|`rename_batch`|`catalog_edit`], `actor`, `summary`, `payload_json`, `state` [`applied`|`partial`|`undone`], `created_at`, `undone_at`)
  - `rename_items` (`id`, `journal_id` FK, `clip_id`, `src_path`, `dst_path`, `nfo_path`, `undo_state` [`applied`|`undone`], `status`)
- **Connection hygiene:** `BEGIN IMMEDIATE` on write transactions, proper `RELEASE SAVEPOINT` on nested rollback, remove per-call `SELECT 1`, single-transaction migrations using explicit `conn.execute()` (never `executescript()`).
- **Missing files:** Keep a lean ~100L `RelinkDialog` (single-row locate or folder-match by filename+size, clearing/updating `clip_id` safely) invoked only when a staged clip's `current_path` is missing on disk.

---

### DR-4: PySide6 UI Architecture, Workers & Design System

**Problem:** `rename_app.py` (5,642L) + `ClipTableController` (1,274L) drives a `QTableWidget` that breaks down at thousands of clips, relies on fragile `blockSignals`, duplicates TMDB/Cast UI across 4 dialogs, and runs 5 inconsistent background worker patterns with shutdown races.

| Option | Summary | Trade-offs |
|---|---|---|
| **A. Refactor `QTableWidget` + `ClipTableController`** | Split `rename_app.py` into controllers while keeping `QTableWidget`. | Still allocates $10N$ `QTableWidgetItem`s, requires `blockSignals` synchronization, and stalls on sorts/imports at 5k+ clips. |
| **B. QML / WebView UI** | Rewrite UI in QML or embedded Chromium. | Massive rewrite cost; throws away working, zero-bypass `design_system/` QSS. |
| **C. `QTableView` + `ClipTableModel` + Decomposed Shell + Unified `TaskRunner` (Recommended)** | True Qt Model/View bound to `WorkspaceStore`, slim `MainWindow` (~400L), consolidated `LibraryDialog`, and one `TaskRunner`. | Scales smoothly to 10,000+ clips (<15ms sort/filter/paint), zero `blockSignals`, zero worker shutdown leaks, preserves `design_system/`. |

**Recommendation — Option C (True Model/View + Unified `TaskRunner`):**
- **Model/View (`ui/models/clip_table_model.py`, ~280L):** `ClipTableModel(QAbstractTableModel)` reads directly from `WorkspaceStore`. Inline edits call `store.edit_clips(...)` inside `setData()`, never mutating widgets. `ClipFilterSortProxyModel(QSortFilterProxyModel)` handles semantic typed sorting (via `Qt.UserRole`) and debounced (120ms) text filtering with zero row rewrites.
- **Unidirectional Flow:** `User Action / Inline Edit / Inspector Apply` → `ClipRenamerCore` command → `WorkspaceStore` commits SQLite + emits `StoreChanged(clip_ids)` → `ClipTableModel` emits targeted `dataChanged` + `ClipInspectorPanel.bind(selected_clips)` refreshes from immutable `Clip`s.
- **UI Consolidation:**
  - Delete `spotlight_palette.py` (1,794L), `publish_preflight_dialog.py` (193L), dead `tmdb_widgets.py` classes (476L), `completer_edit.py` (119L), `wireframe_panels.py` (209L), `activity_strip.py` (116L).
  - Merge `database_dialog.py`, `clip_database_dialog.py`, `actress_manager_dialog.py`, and `tmdb_import_dialog.py` (3,643L combined) into one `LibraryDialog` (~700L) with 2 tabs (*Clips* and *Cast & TMDB*).
  - Keep `design_system/` (move `gallery.py` to `tools/style_gallery.py`, prune 3 dead QSS selectors and 11 unused icons).
- **Unified `TaskRunner` (`ui/task_runner.py`, ~200L):** One private bounded `QThreadPool` (max 4 workers) with monotonic `generation` IDs per task lane (`probe`, `tmdb_search`, `tmdb_credits`, `presence`), cooperative cancellation checked *before* emitting signals (fixing `MediaProbeQueue`'s stale-result race), chunked batch progress signals (fixing `FilePresenceWorker`'s 5,000-signal flood), worker-local read-only SQLite handles (fixing `TmdbEnrichmentWorker`'s cross-thread DB bug), and `shutdown(timeout_ms=3000)` awaited in `closeEvent`.

---

### DR-5: Local AI/MCP & Live-GUI Bridge

**Problem:** ~2,264 LOC of multi-instance registry beacons, a 5-verb raw TCP server, 3 Qt thread-hop signal bridges, and 1-second `activity_events` polling exist solely to coordinate a local MCP server with a single-user Windows desktop window.

> **ADR Conflict:** Reopens **ADR-0015** (activity feed as cross-process seam) and **ADR-0016** (TCP snapshot observation). Worth reopening because SQLite-backed workspaces (DR-3) eliminate the need for an in-memory working-set TCP bridge altogether.

| Option | Summary | Trade-offs |
|---|---|---|
| **A. Keep `instance_registry` + TCP `snapshot_transport` + 1s `activity_events`** | Retain multi-instance targeting and 5-verb TCP bridge. | ~2,264 LOC of complexity, thread-hop modal deadlocks, `instance_id` parameter noise on every MCP tool, split-brain `gui.copilot_update` trap. |
| **B. Embedded MCP Server inside GUI Process** | Run MCP stdio/SSE inside the PySide6 process. | Breaks headless CLI/MCP use when GUI is closed; couples AI client lifecycle to desktop window lifecycle. |
| **C. Single-Instance SQLite-First + `PRAGMA data_version` Refresh + `QLocalServer` Activation (Recommended)** | MCP/CLI reads & writes the active workspace directly in SQLite via `ClipRenamerCore`; GUI detects external commits via O(1) `PRAGMA data_version` (1s timer) and reloads only changed rows. | Cuts ~2,100 LOC, eliminates all TCP sockets/tokens/thread-hops/instance registries, lets MCP work identically whether GUI is open or closed, and keeps GUI Ctrl+Z in sync automatically via `CommandJournal`. |

**Recommendation — Option C (SQLite-First + `PRAGMA data_version`):**
- **Delete** `instance_registry.py` (290L), `snapshot_transport.py` (524L), `database/activity_repo.py` (186L), all `instance_id` MCP/CLI params, and all 3 Qt thread-hop bridges.
- **How MCP sees the live workspace:** Because `workspaces` and `workspace_clips` live in SQLite (DR-3), MCP calls `workspace.list`, `workspace.edit`, `rename.plan`, `rename.execute`, `journal.undo` directly through `ClipRenamerCore`. Zero `gui_busy` modal errors, zero stale-snapshot drift.
- **How GUI stays live:** A 20-line `QTimer(1000ms)` executes `PRAGMA data_version` (SQLite's built-in O(1) in-memory integer that increments whenever *another* connection commits to WAL). On change, `WorkspaceStore.sync_external_changes()` fetches rows with `revision > last_revision` and reloads the active workspace/journal in <5ms.
- **Single-instance focus:** Keep `QLockFile(<data_dir>/gui.lock)` + a 30-line `QLocalServer`/`QLocalSocket` (Windows Named Pipe) that sends `"activate"` to raise the existing window on second launch.

---

### DR-6: Scalability, Lifecycle, Error Handling & Static Type Safety

**Problem:** Zero static type checking (`pyright`/`mypy` absent), minimal Ruff rules (`E, F, W`), O(N²)/N+1 bottlenecks across planning and DB queries, and fragile startup/shutdown ordering.

| Area | Committed Target Standard |
|---|---|
| **10,000-Clip Scaling** | `QTableView` virtualized rendering; bulk `IN` queries chunked at ≤500; single-transaction `executemany` batch writes; `ActressResolver` batch snapshot (1 query per `plan_batch`, not 40,000); `normcase(dst_path)` collision map; FTS5 search; `(path, size, mtime)` thumbnail cache + adaptive seek `min(5.0, duration * 0.25)`; lazy-loaded `assets/seed_actresses.json` (developer paths stripped). |
| **Startup / Shutdown Lifecycle** | Explicit `AppLifecycle` module: `startup()` (DataDir → Settings → `AppDatabase` + atomic migrations → `ClipRenamerCore` → `ThemeManager` → `MainWindow` → `QLocalServer`) and `shutdown()` (stop `data_version` timer → `TaskRunner.shutdown(3000ms)` → flush `SettingsStore` → `AppDatabase.close()` → close `QLocalServer` → release `QLockFile`). |
| **Error Handling** | Typed `ClipRenamerError` hierarchy (`ValidationError`, `ConflictError`, `NotFoundError`, `ConfirmationRequiredError`, `ExternalServiceError`) raised by `core/` and rendered consistently at each adapter seam (JSON envelope + exit code 1/2 in CLI, structured error in MCP, non-blocking toast/dialog in GUI). No silent `except Exception: pass` in write paths. |
| **Static Type Safety & CI** | Add **`basedpyright`** (`typeCheckingMode = "strict"` for `clip_renamer/core/` and `clip_renamer/storage/`, `"standard"` for `ui/`), expand **Ruff** (`select = ["E", "F", "W", "I", "B", "UP", "SIM", "RUF"]`), unify `[dependency-groups].dev`, add `pytest-cov` (≥85% line coverage gate on `core/`), and keep `QT_QPA_PLATFORM=offscreen`. |

---

## 4. Target Architecture Blueprint

### 4.1 Package & Module Map (~15K–17K Target LOC, down from ~45K)

```text
clip_renamer/
├── __init__.py
├── version.py
├── domain/                         # Pure in-process value types & vocabularies (0 I/O, 0 Qt)
│   ├── clip.py                     # Immutable Clip, RenamePlan, RenamePlanItem, PreviewEntry, ValidationError
│   ├── identity.py                 # Clip ID (cr_ + 10 Crockford Base32) — preserved from clip_identity.py
│   ├── source_tags.py              # Canonical release/platform vocabulary — preserved from source_tags.py
│   └── template.py                 # Pure TemplateEngine (single formatter, Filename Budget, Windows safety)
│
├── storage/                        # Local-substitutable persistence (0 Qt)
│   ├── data_dir.py                 # Data Directory resolver + Portable Mode marker
│   ├── settings.py                 # Typed AppConfig + shared atomic JSON writer (no V.FaP keys)
│   ├── db.py                       # AppDatabase (WAL, BEGIN IMMEDIATE, atomic migrations, PRAGMA data_version)
│   ├── repositories.py             # ClipRepo (FTS5 + normalized clip_cast), WorkspaceRepo, ActressRepo (alias table), JournalRepo, TmdbCacheRepo
│   └── assets/seed_actresses.json  # Lazy-loaded seed codebook (sanitized, no hardcoded developer paths)
│
├── core/                           # Deep domain modules + single command seam (0 Qt)
│   ├── facade.py                   # ClipRenamerCore + @command decorator (~15 typed commands)
│   ├── workspace.py                # WorkspaceStore (single source of truth, derived preview cache, sync_external_changes)
│   ├── renamer.py                  # RenamePlanner (bulk prefetch, normcase collisions) + RenameExecutor (transactional + NFO)
│   ├── catalog.py                  # ActressCatalog + ActressResolver (snapshot-able for batch planning)
│   ├── enrichment.py               # TmdbClient (locked, injected TmdbTransport) + ClipEnrichment (shared field validators)
│   ├── media.py                    # MediaInspector (ffprobe/ffmpeg, mtime-keyed thumbnails, adaptive seek)
│   └── errors.py                   # Typed ClipRenamerError hierarchy
│
├── adapters/                       # Thin external & user-facing adapters
│   ├── tmdb_http.py                # Direct TMDB + Cloudflare Worker gateway adapter (keyring token)
│   ├── cli.py                      # Single CLI entrypoint auto-bound from @command + mcp-setup
│   ├── mcp_server.py               # Thin MCP stdio server auto-bound from @command (~180L, no instance_id)
│   └── mcp_setup.py                # Client config installer (Claude/Cursor/OpenCode/VS Code) + stdio verifier
│
├── design_system/                  # Trimmed Studio QSS & tokens (gallery moved to tools/)
│   ├── tokens.py, styles.py, icons.py, brand.py, font_config.py
│   └── components/                 # button.py, card.py, dialog.py, input.py, menu.py, table.py, tabs.py, flow_layout.py
│
└── ui/                             # Thin PySide6 presentation layer
    ├── app.py                      # AppLifecycle + single-instance QLocalServer + main() (~180L)
    ├── main_window.py              # Slim QMainWindow shell + menus + 1s PRAGMA data_version timer (~400L)
    ├── task_runner.py              # Unified bounded QThreadPool + generation tokens + chunked signals (~200L)
    ├── models/
    │   └── clip_table_model.py     # QAbstractTableModel + ClipFilterSortProxyModel (~280L)
    ├── panels/
    │   ├── inspector_panel.py      # Stateless bound ClipInspectorPanel (~350L)
    │   └── cast_chips_input.py     # CastChipsInput + CastChipsBar (merged) (~450L)
    └── dialogs/
        ├── library_dialog.py       # Unified 2-tab LibraryDialog (Clips + Cast & TMDB) (~700L)
        ├── history_dialog.py       # Journal viewer (Undo / Re-apply) (~350L)
        ├── relink_dialog.py        # Lean missing-file relinker (~120L)
        ├── dry_run_dialog.py, summary_dialog.py, template_dialog.py, tmdb_token_dialog.py, mcp_setup_dialog.py, about_dialog.py
```

### 4.2 Dependency Rules (Enforced via Ruff / Import-Linter)

1. `domain/` imports **nothing** from the repo (stdlib only).
2. `storage/` imports only `domain/` and stdlib (`sqlite3`).
3. `core/` imports `domain/`, `storage/`, and abstract `Protocol` ports (`TmdbTransport`, `MediaProber`). **Zero `PySide6` imports anywhere in `domain/`, `storage/`, or `core/`.**
4. `adapters/` (`cli`, `mcp_server`, `tmdb_http`) and `ui/` import only `core/facade.py` (`ClipRenamerCore`), `domain/`, and `storage/data_dir.py`. Neither `ui/` nor `adapters/` ever writes to SQLite repositories directly.
5. `design_system/` imports only `PySide6` and stdlib (zero `core/` or `domain/` imports).

### 4.3 Unidirectional Data Flow & Single-Source-of-Truth Contract

```text
  [GUI: QTableView / Inspector]       [CLI: clip-renamer]       [MCP: Local Copilot]
                │                              │                          │
                └──────────────────────────────┴──────────────────────────┘
                                               │  @command(typed request)
                                               ▼
                             ┌───────────────────────────────────┐
                             │         ClipRenamerCore           │  ← Single seam (validation, confirm gate)
                             │  WorkspaceStore · RenamePlanner   │
                             │  ActressCatalog · ClipEnrichment  │
                             └─────────────────┬─────────────────┘
                                               │  BEGIN IMMEDIATE (atomic)
                                               ▼
                             ┌───────────────────────────────────┐
                             │   clip_renamer.db (SQLite WAL)    │  ← Single source of truth
                             │  clips · clip_cast · clips_fts    │
                             │  workspaces · journal_entries     │
                             │  actresses · tmdb_movies/people   │
                             └─────────────────┬─────────────────┘
                                               │
                 ┌─────────────────────────────┴─────────────────────────────┐
                 ▼ (in-process)                                              ▼ (cross-process, 1s)
   WorkspaceStore emits StoreChanged(ids)                      PRAGMA data_version changed?
                 │                                                           │
                 ▼                                                           ▼
   ClipTableModel.dataChanged + Inspector.bind()         WorkspaceStore.sync_external_changes()
```

- **Contract:** No UI widget stores authoritative clip data. `ClipTableModel` renders from `WorkspaceStore.clips[id]` and `WorkspaceStore.previews[id]`. Background `TaskRunner` jobs (probe, TMDB) return pure result payloads to the main thread, which submits them through `ClipRenamerCore` so DB, store, and UI update atomically.

---

## 5. Phased Execution Roadmap

Each phase leaves the repository buildable, green on tests, and strictly verified before moving to the next phase.

### Phase 0 — Tooling Baseline & Confirmed Bloat Removal
- **Scope:**
  - Add `basedpyright` + expanded `ruff` rules (`I, B, UP, SIM, RUF`) + `pytest-cov` to `pyproject.toml` and CI.
  - Delete **V.FaP Library Publisher** (`library_publisher.py`, `publish_preflight_dialog.py`, `LibraryConnectionView`, `op_clip_publish`, backfill publish branch, `library_catalogue_path` setting, `test_library_publisher.py`). Verify `clip_identity.py` (`cr_...`) tests stay 100% green.
  - Delete **Spotlight Command Palette** (`spotlight_palette.py`, `Ctrl+K`/`Ctrl+Shift+K` wiring, `test_spotlight_palette.py`).
  - Delete dead/vaporware modules (`completer_edit.py`, `wireframe_panels.py`, `activity_strip.py`, dead `TmdbHeroineEdit`/`TmdbMoviePopup`, `database/migration.py`); move `design_system/gallery.py` → `tools/style_gallery.py`.
- **Exit Criteria & Verification Gate:**
  - ~4,500+ LOC deleted; zero references to `library_publisher`, `spotlight_palette`, or `CLIP_RENAMER_SHOW_WIREFRAMES` in `rg`.
  - Full `pytest` suite green; `ruff check` passes.

### Phase 1 — Clean-Slate Domain & Unified SQLite Storage Layer
- **Scope:**
  - Create `clip_renamer/domain/` (`clip.py`, `identity.py`, `source_tags.py`, `template.py` — single formatter, no legacy `format_filename`, deterministic preview without random ID minting).
  - Create `clip_renamer/storage/` (`db.py` with `BEGIN IMMEDIATE`, fixed savepoints, no `SELECT 1`, atomic migrations; `repositories.py` with `clips`, `clip_cast`, `clips_fts`, `workspaces`, `workspace_clips`, `actresses`, `actress_aliases`, `tmdb_movies`, `tmdb_people`, `journal_entries`, `rename_items`).
  - Extract `database/seed.py` → lazy-loaded `storage/assets/seed_actresses.json` (strip hardcoded developer paths).
- **Exit Criteria & Verification Gate:**
  - `basedpyright` strict passes with 0 errors on `domain/` and `storage/`.
  - Benchmark test: 10,000 clips inserted, FTS5-searched, and batch-fetched in **<200ms** on `:memory:` / WAL SQLite.

### Phase 2 — Deep Application Core (`ClipRenamerCore`) & Unified `CommandJournal`
- **Scope:**
  - Build `core/workspace.py` (`WorkspaceStore`), `core/renamer.py` (bulk-prefetched `RenamePlanner`, `normcase(dst_path)` collision map, atomic `RenameExecutor`), `core/catalog.py`, `core/enrichment.py` (locked `TmdbClient` + `TmdbTransport` port + shared field validators), `core/media.py` (`(path, size, mtime)` thumbnails + adaptive seek).
  - Build `core/facade.py` (`ClipRenamerCore` + `@command` decorator for ~15 commands) replacing `control_plane.py`, `registry.py`, `dispatcher.py`, `project_store.py`, `clip_metadata_reconciler.py`, and `undo_stack.py`.
- **Exit Criteria & Verification Gate:**
  - `basedpyright` strict passes with 0 errors on `core/`.
  - Interface-level test suite (`tests/core/`) achieves ≥85% coverage; 10,000-clip `plan_batch()` completes in **<500ms** with O(1) SQLite queries; cross-seam undo/redo tests pass on `CommandJournal`.

### Phase 3 — Slim CLI, MCP Server & Removal of Live-GUI TCP Bridge
- **Scope:**
  - Replace `cli/__main__.py` and `clip_mcp/server.py` with thin `@command`-bound `adapters/cli.py` and `adapters/mcp_server.py`.
  - Fix `adapters/mcp_setup.py` JSONC parser edge cases and `data_dir` forwarding.
  - Delete `instance_registry.py`, `snapshot_transport.py`, `database/activity_repo.py`, `control_plane.py`, `registry.py`, `dispatcher.py`.
- **Exit Criteria & Verification Gate:**
  - `clip-renamer --help` and MCP `tools/list` auto-generate from `@command` with zero `exec()` and zero manual `if/elif`.
  - Subprocess CLI & MCP stdio integration tests pass against a live WAL SQLite DB, verifying `PRAGMA data_version` increments on every external write.

### Phase 4 — PySide6 Model/View Migration & `MainWindow` Decomposition
- **Scope:**
  - Implement `ui/models/clip_table_model.py` (`QAbstractTableModel` + `ClipFilterSortProxyModel`), `ui/task_runner.py` (unified bounded worker pool), `ui/panels/inspector_panel.py`, `ui/panels/cast_chips_input.py`, `ui/main_window.py` (~400L), and `ui/app.py` (`AppLifecycle` + `QLocalServer` single-instance activation + 1s `PRAGMA data_version` refresh).
  - Delete old `rename_app.py` (5,642L), `clip_table_controller.py` (1,274L), `probe_queue.py`, `tmdb_worker.py`, `seq_worker.py`, `presence_worker.py`, `movie_enrichment.py`, `project_session.py`.
- **Exit Criteria & Verification Gate:**
  - Zero `blockSignals` hacks on table/inspector sync; zero `QTableWidget` in main grid.
  - Offscreen Qt test suite: load 10,000 clips into `ClipTableModel`, sort, filter, edit, undo/redo, and cleanly shut down with 0 leaked threads or `RuntimeError`s.
  - Visual screenshot diff via `tools/capture_ui_screenshots.py` in Studio Light & Studio Dark confirms design-system parity.

### Phase 5 — Dialog Consolidation, Packaging & Final Hardening
- **Scope:**
  - Consolidate `database_dialog.py`, `clip_database_dialog.py`, `actress_manager_dialog.py`, and `tmdb_import_dialog.py` into unified `ui/dialogs/library_dialog.py` (2 tabs: *Clips*, *Cast & TMDB*).
  - Wire `history_dialog.py` to `CommandJournal`, `relink_dialog.py` to single-row safe relink, and `mcp_setup_dialog.py` with active `data_dir`.
  - Update `packaging/clip_renamer.spec` and `build_exe.py` (drop unused `--onefile` branch) and refresh `docs/GLOSSARY.md` + ADRs (superseding ADR-0007/0009/0014/0015/0016/0017/0018).
- **Exit Criteria & Verification Gate:**
  - Full `basedpyright`, `ruff`, `pytest` (with `QT_QPA_PLATFORM=offscreen`), `worker.test.js`, and Windows `onedir` PyInstaller smoke test all green.
  - Production Python LOC reduced to ≤18,000 with zero headless-core `PySide6` imports (`test_headless_imports.py`).


---

## 6. Approval Record & Implementation-Ready Specs

**Status:** Approved (`2026-11-30`) — All six decision records (**DR-1** through **DR-6**) and the execution order (**Phase 0 bloat removal → DR-3 + DR-1 keystone → DR-2 core → DR-5 bridge removal → DR-4 UI Model/View**) are approved for implementation.

### 6.1 Phase 0 Exact Deletion & Move Manifest

**Delete files (confirmed bloat + dead/vaporware code):**
- `library_publisher.py` (827L)
- `ui/dialogs/publish_preflight_dialog.py` (193L)
- `tests/test_library_publisher.py` (1,514L)
- `ui/dialogs/spotlight_palette.py` (1,794L)
- `tests/test_spotlight_palette.py` (527L)
- `ui/widgets/completer_edit.py` (119L)
- `ui/wireframe_panels.py` (209L)
- `design_system/components/activity_strip.py` (116L)
- `tests/test_activity_strip.py` (88L)
- `database/migration.py` (50L) — inline `ensure_seed_actresses(db)` at the 2 call sites

**Trim inside existing files (Phase 0):**
- `control_plane.py`: remove `import library_publisher`, `_publish_one`, `op_clip_publish`, and the `publish`/`library_path` branch of `op_clip_backfill` (keep Clip ID minting & rename backfill).
- `registry.py`: remove `clip_publish` entry and `--publish`/`--library` args on `clip_backfill`.
- `settings_store.py`: remove `AppConfig.library_catalogue_path` and duplicate `sidebar_expanded`.
- `rename_app.py`: remove `_open_spotlight_search`, `_open_spotlight_actresses`, duplicate `Ctrl+K`/`Ctrl+Shift+K` bindings, `choose_library_catalogue`, `clear_library_catalogue`, `_auto_publish_after_rename`, `_finish_auto_publish`, and `CLIP_RENAMER_SHOW_WIREFRAMES` branches.
- `ui/dialogs/database_dialog.py`: remove `LibraryConnectionView` (Tab 2) and `libraryPathChanged` signal.
- `ui/dialogs/clip_database_dialog.py`: remove `publish_selected()` and publish button wiring.
- `ui/widgets/tmdb_widgets.py`: delete dead `TmdbHeroineEdit`, `TmdbMoviePopup`, `_JobSignals`, `_TmdbSearchJob`; move active `CastChipsBar` (108L) into `ui/widgets/cast_chips_input.py` and delete `tmdb_widgets.py`.
- `ui/widgets/modern_widgets.py`: delete unused `CollapsibleSection`.

**Move (dev-only out of runtime package):**
- `design_system/gallery.py` → `tools/style_gallery.py` (update import in `tools/capture_ui_screenshots.py`).

### 6.2 Phase 0 `pyproject.toml` Tooling Baseline

```toml
[dependency-groups]
dev = [
    "PySide6",
    "mcp>=2.3.0",
    "pytest",
    "pytest-xdist>=3.8.0",
    "pytest-cov>=5.0.0",
    "ruff>=0.17.0",
    "basedpyright>=1.22.0",
    "pyinstaller",
]

[tool.ruff.lint]
select = ["E", "F", "W", "I", "B", "UP", "SIM", "RUF"]
ignore = ["E501"]

[tool.basedpyright]
pythonVersion = "3.10"
typeCheckingMode = "standard"
executionEnvironments = [
    { root = "clip_renamer/domain", typeCheckingMode = "strict" },
    { root = "clip_renamer/storage", typeCheckingMode = "strict" },
    { root = "clip_renamer/core", typeCheckingMode = "strict" },
]
```

### 6.3 Phase 1 Clean-Slate SQLite Schema (`clip_renamer.db`, WAL + `BEGIN IMMEDIATE`)

```sql
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 30000;

CREATE TABLE schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    applied_at TEXT NOT NULL
);

CREATE TABLE clips (
    clip_id           TEXT PRIMARY KEY,              -- cr_ + 10 Crockford Base32 chars (immutable)
    path_key          TEXT NOT NULL UNIQUE,          -- normcase(normpath(current_path))
    current_path      TEXT NOT NULL,
    original_path     TEXT NOT NULL,
    original_basename TEXT NOT NULL,
    filename          TEXT NOT NULL,
    movie_title       TEXT NOT NULL DEFAULT '',
    year              INTEGER,
    tmdb_movie_id     INTEGER,
    media_type        TEXT NOT NULL DEFAULT '',      -- 'movie' | 'tv' | ''
    resolution        TEXT NOT NULL DEFAULT '',
    media_format      TEXT NOT NULL DEFAULT '',      -- 'DOVI' | 'HDR10+' | 'HDR10' | 'HLG' | 'SDR' | ''
    duration_sec      REAL,
    source            TEXT NOT NULL DEFAULT '',      -- canonicalized via source_tags.normalize_source
    scene_tag         TEXT NOT NULL DEFAULT '',
    size_bytes        INTEGER,
    mtime             REAL,
    missing           INTEGER NOT NULL DEFAULT 0,
    revision          INTEGER NOT NULL DEFAULT 1,    -- strictly monotonic, never decremented
    updated_at        TEXT NOT NULL,
    last_seen_at      TEXT NOT NULL
);

CREATE TABLE clip_cast (
    clip_id      TEXT NOT NULL REFERENCES clips(clip_id) ON DELETE CASCADE,
    actress_code TEXT NOT NULL,
    position     INTEGER NOT NULL,
    PRIMARY KEY (clip_id, actress_code)
);

CREATE VIRTUAL TABLE clips_fts USING fts5(
    clip_id UNINDEXED,
    movie_title,
    filename,
    scene_tag,
    cast_names,
    tokenize = 'unicode61'
);

CREATE TABLE workspaces (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    recipe_json TEXT NOT NULL,
    view_json   TEXT NOT NULL DEFAULT '{}',
    is_active   INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL
);

CREATE TABLE workspace_clips (
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    clip_id      TEXT NOT NULL REFERENCES clips(clip_id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,
    PRIMARY KEY (workspace_id, clip_id)
);

CREATE TABLE actresses (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    code           TEXT NOT NULL UNIQUE COLLATE NOCASE,
    tmdb_id        INTEGER UNIQUE,
    imdb_id        TEXT,
    known_for      TEXT NOT NULL DEFAULT '',
    biography      TEXT NOT NULL DEFAULT '',
    birthday       TEXT NOT NULL DEFAULT '',
    place_of_birth TEXT NOT NULL DEFAULT '',
    profile_path   TEXT NOT NULL DEFAULT '',
    local_photo    TEXT NOT NULL DEFAULT '',
    popularity     REAL NOT NULL DEFAULT 0.0,
    is_favorite    INTEGER NOT NULL DEFAULT 0,
    tags_json      TEXT NOT NULL DEFAULT '[]',
    revision       INTEGER NOT NULL DEFAULT 1,
    updated_at     TEXT NOT NULL
);

CREATE TABLE actress_aliases (
    actress_id INTEGER NOT NULL REFERENCES actresses(id) ON DELETE CASCADE,
    alias      TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (actress_id, alias)
);

CREATE TABLE tmdb_movies (
    tmdb_id      INTEGER NOT NULL,
    media_type   TEXT NOT NULL,
    title        TEXT NOT NULL COLLATE NOCASE,
    year         INTEGER,
    poster_path  TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    cached_at    TEXT NOT NULL,
    PRIMARY KEY (tmdb_id, media_type)
);

CREATE TABLE tmdb_people (
    tmdb_id      INTEGER PRIMARY KEY,
    name         TEXT NOT NULL COLLATE NOCASE,
    profile_path TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    cached_at    TEXT NOT NULL
);

CREATE TABLE journal_entries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER REFERENCES workspaces(id) ON DELETE SET NULL,
    group_id     TEXT,
    kind         TEXT NOT NULL,                      -- 'clip_edit' | 'workspace_clips' | 'rename_batch' | 'catalog_edit'
    actor        TEXT NOT NULL,                      -- 'gui' | 'cli' | 'mcp'
    summary      TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    state        TEXT NOT NULL DEFAULT 'applied',    -- 'applied' | 'partial' | 'undone'
    created_at   TEXT NOT NULL,
    undone_at    TEXT
);

CREATE TABLE rename_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    journal_id INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
    clip_id    TEXT NOT NULL,
    src_path   TEXT NOT NULL,
    dst_path   TEXT NOT NULL,
    nfo_path   TEXT,
    undo_state TEXT NOT NULL DEFAULT 'applied',      -- 'applied' | 'undone'
    status     TEXT NOT NULL
);

CREATE INDEX idx_clips_movie          ON clips(tmdb_movie_id);
CREATE INDEX idx_clips_updated        ON clips(updated_at);
CREATE INDEX idx_clips_last_seen      ON clips(last_seen_at);
CREATE INDEX idx_clip_cast_code       ON clip_cast(actress_code);
CREATE INDEX idx_workspace_clips_pos  ON workspace_clips(workspace_id, position);
CREATE INDEX idx_actress_aliases_name ON actress_aliases(alias);
CREATE INDEX idx_tmdb_movies_title    ON tmdb_movies(title);
CREATE INDEX idx_tmdb_people_name     ON tmdb_people(name);
CREATE INDEX idx_journal_workspace    ON journal_entries(workspace_id, id DESC);
CREATE INDEX idx_journal_group        ON journal_entries(group_id);
CREATE INDEX idx_rename_items_journal ON rename_items(journal_id);
CREATE INDEX idx_rename_items_clip    ON rename_items(clip_id);
```

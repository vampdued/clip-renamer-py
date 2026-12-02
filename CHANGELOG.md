# Changelog

All notable changes to **Clip Renamer** are documented in this file.

## [2.1.0] — 2026-12-02

### Added
- **Data Backup & Restore (`core/exchange.py`, `storage/db.py`, `backup.create`, `backup.restore`):** Added lossless `.zip` backups capturing a hot-consistent `clip_renamer.db` via SQLite's online backup API, `settings.json`, `manifest.json`, and optional cached media (`tmdb_photos/`, `thumbnails/`) while keeping TMDB credentials excluded. Restore validates archive paths and `PRAGMA quick_check`, saves `.pre_restore.bak` safety copies, swaps state atomically, and reloads the active workspace.
- **Portable Exchange Export & Import (`core/exchange.py`, `exchange.export`, `exchange.import`):** Added schema-versioned JSON bundles (for `actresses`, `clips`, `templates`, and `workspaces`, including inline `cast_resolved` on clips for zero-join external reuse and `seed_actresses.json` list compatibility) plus read-only CSV export for `actresses` and `clips`. Import supports `dry_run` previews, atomic single-transaction commits, and explicit conflict modes (`merge`/`skip`/`overwrite` for Cast, `skip_conflicts`/`fill_missing`/`overwrite_by_id` for Clips, non-destructive handling for Templates & Workspaces).
- **Desktop Export / Import / Backup UI (`ui/dialogs/exchange_dialogs.py`, `ui/dialogs/library_dialog.py`, `ui/main_window.py`):** Added **File → Export Data…**, **Import Data…**, **Backup Data…**, and **Restore Backup…** plus contextual **Export** and **Import** actions on both tabs of **Clip & Cast Library**.
- **Domain Documentation (`docs/GLOSSARY.md`, `docs/adr/0020-data-backup-and-portable-exchange.md`):** Documented **Data Backup** and **Portable Exchange** terminology and architectural trade-offs.

## [2.0.1] — 2026-11-30

### Added
- **Independent `Platform` & `Standard` Fields (`domain/`, `storage/`, `core/`, `ui/`):** Split overloaded `source` into `platform` (`YT`, `JHS`, `NF`, `AMZN`, etc.) and `standard` (`WEB-DL`, `WEBRip`, `BluRay`, etc.) across `Clip`, `TemplateEngine`, SQLite `clips`/`clips_fts` with `v2_platform_standard` migration, CLI/MCP `clips.edit`, 10-column main grid, Inspector side-by-side pickers, and `TemplateDialog`.
- **In-App Update Checker & Verified Windows Updater (`core/updater.py`, `adapters/updater_http.py`, `ui/dialogs/update_dialog.py`):** Added 24h silent GitHub Releases checks (`Help → Check for Updates…`, `About`, status bar pill, and `clip-renamer update-check`), strict `SHA256SUMS.txt` verification, silent Inno Setup upgrades (`/SP- /SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS`), rollback-safe portable updates preserving `portable.txt` and `data/`, version skipping, and unsaved-edit / active-task restart guardrails.
- **Redesigned Clip & Cast Library (`clip_renamer/ui/dialogs/library_dialog.py`):** Added borderless tabs, single-line middle-elided `LibraryTable` with column sorting, live `Clips` filtering, full `Cast & TMDB` CRUD (`New Cast`, inline `Edit` preserving TMDB IDs, `Delete` confirmation), and multi-gender `TmdbMatchPickerDialog` candidate selection.
- **Clip Inspector `File & Media` Card (`clip_renamer/ui/panels/inspector_panel.py`):** Added scrollable inspector layout, middle-elided filename header, flat borderless `ClipIdBadge`, rename status pill, duration/size/folder summary, and **Play Clip** / **Open Folder** actions (plus `QUICK SHORTCUTS` and `SELECTION SUMMARY` states).
- **Maximized Startup Persistence (`settings.py`, `app.py`, `main_window.py`):** Enabled `window_maximized = True` by default with `normalGeometry()` and `isMaximized()` persistence on exit.

### Changed
- **VMAX Max Blue Buttons & Antialiased 125%-DPI Borders (`design_system/`):** Switched primary/commit accent fill to VMAX Max Blue (`#2F5BFF`) with `#FFFFFF` labels/icons, added physical-pixel-snapped `smooth_border.py` `QPainter` borders for `DSButton`, `DSToolButton`, `DSLineEdit`, `DSComboBox`, `DSFrame`, and `DSPillLabel`, and shipped the centralized UX copy overhaul via `clip_renamer/ui/copy_format.py`.

## [2.0.0] — 2026-11-30

### Architecture
- **Clean-Slate Deep-Module Architecture (`clip_renamer/`):** Replaced the v1 multi-module layout with clean `domain/`, `storage/`, `core/`, `adapters/`, `design_system/`, and `ui/` layers (`ClipRenamerCore` facade with `@command`-driven auto-bound CLI and MCP tools).
- **SQLite Workspaces & Operation Journal (`clip_renamer/storage/`):** Replaced `projects.json` / `.instance_lock` / shadow migrations with WAL-mode SQLite workspaces, FTS5 clip search, durable undo/redo operation journaling, and non-destructive `.v1.bak` backup of legacy pre-v2 databases.
- **Standalone PyInstaller v2 Bundle (`packaging/`):** Updated `ClipRenamer.exe` (`clip_renamer/ui/app.py`), `clip-renamer.exe` (`clip_renamer/adapters/cli.py`), and `clip-renamer-mcp.exe` (`clip_renamer/adapters/mcp_server.py`) with bundled `seed_actresses.json` and design-system assets.

### UI & Design System
- **QAbstractTableModel Main Workspace & Inspector (`clip_renamer/ui/`):** Added drag-and-drop empty state, `DSSearchInput` filter bar, selection-count badge chip, Junction Hairline splitter geometry, color-coded media badges (`1080p`/`2160p`/`HDR10`/`HDR10+`/`DOVI`/`SDR`), bordered monospace `#FilenamePreviewCard`, and zero instance-level `setStyleSheet()` calls outside `clip_renamer/design_system/styles.py`.
- **Unified Studio Light & Studio Dark Dialogs:** Updated `LibraryDialog`, `DryRunDialog`, `HistoryDialog`, `TemplateDialog`, `McpSetupDialog`, `TmdbTokenDialog`, and `AboutDialog`.

## [0.11.1] — 2026-11-29

### Added
- **Windows Inno Setup 6 Installer (`packaging/installer.iss`, `packaging/build_exe.py --installer`):** Builds `ClipRenamer-<version>-setup.exe` over the standard non-portable `--onedir` bundle with per-user `%LOCALAPPDATA%\Programs\ClipRenamer` default (`PrivilegesRequired=lowest` with elevation dialog override), opt-out User `PATH` registration (exact `;`-delimited segment checks), Start Menu / optional Desktop shortcuts, `CloseApplications=yes` in-place upgrades, and full preservation of `%APPDATA%\ClipRenamer` on uninstall.
- **Automated Release Installer Asset (`.github/workflows/release.yml`):** Tag-triggered `v*` releases now compile and publish `ClipRenamer-<version>-setup.exe` alongside both zips, the Python wheel, and a complete `SHA256SUMS.txt`.

### Fixed
- **Installer Portable Mode Guardrail & Checksum Merging (`packaging/build_exe.py`):** Refuses `--installer` when combined with `--portable` or when `portable.txt` is present in `dist/ClipRenamer/`, and updates `_write_checksums()` to merge/refresh entries in `dist/SHA256SUMS.txt` without clobbering earlier artifacts.

## [0.11.0] — 2026-11-29

### Added
- **Unified Dual-EXE Windows Bundle & Hatchling Wheel (`clip_renamer_cli.py`, `packaging/`):** Added a unified `clip-renamer` CLI/MCP entrypoint (`clip-renamer mcp`, `clip-renamer <verb>`) and bundled both `ClipRenamer.exe` (GUI) and `clip-renamer.exe` (console CLI/MCP) in the shared PyInstaller `--onedir` `COLLECT`, with optional `[gui]` and `[mcp]` wheel extras so headless installs never pull `PySide6`.
- **AI / MCP Setup Dialog & Tools Actions (`ui/dialogs/mcp_setup_dialog.py`, `rename_app.py`):** Added **Tools > AI / MCP Setup…** with one-click client configuration and stdio handshake verification, **Tools > Recheck FFmpeg / FFprobe**, **Tools > Open Data Folder**, and **Open Data Folder** plus full Data Directory display in `AboutDialog`.
- **Configurable FFmpeg/FFprobe Paths (`settings_store.py`, `rename_app.py`):** Added optional `ffmpeg_path` / `ffprobe_path` settings support for custom media tool locations.

### Changed
- **Standardized Library Terminology (`ui/dialogs/clip_database_dialog.py`, `ui/dialogs/database_dialog.py`, `rename_app.py`):** Replaced `"V.FaP"` UI copy with `"Publish to Library..."`, `"Library Status"`, and `"external library catalogue"` labels across the Database Manager and Library Catalogue menus.
- **Portable Marker Gating (`packaging/build_exe.py`):** Standard `--onedir` builds now default to `%APPDATA%` (no `portable.txt`); `portable.txt` is emitted only when `--portable` is passed.

### Fixed
- **Frozen `mcp-setup` Root & Cold-Start Timeout (`cli/mcp_setup.py`):** Fixed `get_repo_root()` resolving inside `_internal` when frozen, prioritized installed global/workspace targets cleanly, and raised default `verify_stdio_connection` timeout to support cold frozen Windows startup.
- **CLI JSON Error Contract & Windows Process/Data Robustness (`cli/__main__.py`, `data_directory.py`, `instance_registry.py`, `dispatcher.py`, `media_utils.py`):** Enforced JSON `usage` error emission + exit code `2` on invalid CLI flags/JSON, ensured `generate_thumbnail` captures subprocess output cleanly, and hardened Windows instance-liveness, portable fallback, and dispatcher error reporting.

## [0.10.0] — 2026-11-20

### Added
- **UI Screenshot Suite (`tools/capture_ui_screenshots.py`):** Captures 19 major views, open menus/dropdowns, and dialogs in both Studio Light and Studio Dark modes as compressed JPGs with a side-by-side `index.html` contact sheet.
- **Release Packaging (`packaging/build_exe.py` & `packaging/clip_renamer.spec`):** Fast-startup `--onedir` default build with aggressive Qt module/DLL/translation pruning, compressed release `.zip` packaging, `--portable` marker support, optional `--onefile` / `--upx` flags, and `SHA256SUMS.txt` generation.
- **Repository Hygiene:** Organized assets (`assets/icons/`, `assets/brand-kit/`), documentation (`docs/`), and packaging (`packaging/`); added MIT `LICENSE`.

### Changed
- **Canonical `cast` Terminology & API:** Standardized user-facing copy and internal APIs from `heroines` / `match_heroines` / `HeroineChipsInput` / `--heroines` / `{heroines}` to `cast` / `match_cast` / `CastChipsInput` / `--cast` / `{cast}` across engine, CLI, MCP, UI, and tests.
- **Design System & Accessibility:** Enforced WCAG AA (4.5:1) contrast on muted text and dark-mode destructive fills, added `setAccessibleName()` and `setBuddy()` semantics, removed all 36 inline `setStyleSheet()` overrides outside `design_system/`, removed keyboard `NoFocus` traps, and enforced a 12 px typography floor.
- **Home & Dialog Polish:** Removed redundant inspector toggles and ambiguous toolbar icons, moved template management into the Template dropdown, gated unfinished wireframe drawer tabs behind `CLIP_RENAMER_SHOW_WIREFRAMES=1`, enforced single-line middle-elided table rows, fixed 125% Windows DPI clipping in `AboutDialog`, unified Database Manager footers, and paired Dry-Run status labels with icons.

### Fixed
- **SQLite JSON Null Hardening:** Hardened all JSON deserialization and serialization paths across `database/clip_repo.py`, `database/actress_repo.py`, `database/activity_repo.py`, `database/history_repo.py`, and `tmdb.py` so literal JSON `"null"` never triggers `TypeError: 'NoneType' object is not iterable`.

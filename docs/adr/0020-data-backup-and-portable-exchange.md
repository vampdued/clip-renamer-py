# ADR-0020: Data Backup and Portable Exchange

Date: 2026-12-02
Status: accepted

## Context

All durable Clip Renamer v2 state lives in a single **Data Directory** (`clip_renamer.db` in SQLite WAL mode, `settings.json`, `thumbnails/`, and `tmdb_photos/`), with TMDB credentials stored separately in the OS keyring. Users need both point-in-time disaster recovery and a way to reuse or share **Cast**, **Clip**, **Template**, and **Workspace** data with other machines or external applications without coupling external consumers to SQLite WAL internals or local filesystem paths.

## Decision

We separate persistence transfer into two distinct mechanisms exposed via `ClipRenamerCore` `@command`s (shared identically by GUI, CLI, and MCP):

1. **Data Backup (`backup.create`, `backup.restore`):**
   - Produces a `.zip` archive containing a hot-consistent `clip_renamer.db` captured via SQLite's online `Connection.backup()` API, `settings.json`, and a `manifest.json` (`schema_version`, `app_version`, `created_at`, `includes_media`).
   - `tmdb_photos/` and `thumbnails/` are excluded by default (`include_media=False`), and TMDB credentials are never included.
   - Restore is confirm-gated (`confirm=True`), validates `manifest.json` and SQLite integrity (`PRAGMA quick_check`), saves `.pre_restore.bak` safety copies of the current DB and settings, swaps files atomically, and reloads `ClipRenamerCore` state without merging rows.

2. **Portable Exchange (`exchange.export`, `exchange.import`):**
   - Uses a schema-versioned JSON envelope (`schema_version`, `exported_at`, `app_version`, plus selectable `actresses`, `clips`, `templates`, `workspaces`) for lossless round-trip export/import, plus read-only CSV export for `actresses` and `clips`.
   - `actresses` records match the `seed_actresses.json` field shape so seed files remain directly importable.
   - Exported `clips` include both canonical `cast` codes and inline `cast_resolved` (`[{code, canonical_name, tmdb_id}]`) alongside `clip_id`, `filename`, `size_bytes`, and `mtime` so external apps can consume exports without joining SQLite tables.
   - Import is confirm-gated when `dry_run=False`, executes inside a single atomic SQLite transaction (outside `CommandJournal`), enforces identity-preserving conflict resolution (`actresses`: `tmdb_id` → `code` → `canonical_name` with `merge`/`skip`/`overwrite`; `clips`: `skip_conflicts`/`overwrite_by_id`/`fill_missing` flagging `(path_key, clip_id)` collisions and marking absent local paths `missing=True`), and handles templates/workspaces non-destructively by default.

## Considered Options

- **Single unified backup/export format:** Rejected because exact DB snapshots cannot cleanly merge across machines with conflicting `path_key`s, while selective JSON cannot losslessly replace WAL state, TMDB caches, and undo history.
- **CSV import in addition to CSV export:** Rejected because nested collections (`aliases`, `cast`, `tags`, `recipe`) are lossy in flat CSV; CSV stays read-only export for spreadsheets and scripts.
- **Including `journal_entries` and `tmdb_movies`/`tmdb_people` in Portable Exchange:** Rejected because rename undo paths are machine-local and TMDB caches are re-fetchable; both remain covered by **Data Backup**.

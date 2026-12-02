# Domain Glossary — Clip Renamer Pro

This document defines the authoritative vocabulary for the Clip Renamer domain. Use these terms consistently in code, tests, documentation, and design discussions.

---

## Core Domain Concepts

### 1. Clip (`VideoFile`)
An individual video asset on disk undergoing identification and renaming.
- **Attributes:** `filepath`, `filename`, `movie_name`, `year`, `resolution`, `source`, `heroines`, `scene_tag`, `media_info`, `ext`.
- **Lifecycle:** Loaded ➔ Probed (`MediaProbe`) ➔ Staged in Table ➔ Planned (`RenamePlanItem`) ➔ Executed ➔ Projected into a **Clip Record**.
- **Original Basename (`original_basename_no_ext`):** The clip's basename at import time, retained as the "From Filename" scene-tag source. Path changes — rename, undo/re-apply, rename-following — never alter it. A **Relink** to a different backing file is the one deliberate exception and resets it to the replacement's basename.
  _Avoid_: current basename, previous filename.
- **Source Tag:** The clip's release marker — where it came from (`JHS`, `ZEE5`, `AMZN`) or how it was produced (`WEB-DL`, `WEBRip`, `BDREMUX`, `HDTV`). One canonical token; free text stays legal. `source_tags.normalize_source` maps known spellings (`webdl`, `bd.remux`, `jiohotstar`) to their canonical form and upper-cases everything else, and `VideoFile.source` applies it on every assignment. The **Clip Inspector Panel** offers the same vocabulary as a grouped pick-list (*Platforms*, *Standards*, *In this project*).
  _Avoid_: source name, quality, release type, provider.

### 2. Actress / Heroine (`ActressModel`)
A performer or talent associated with a clip.
- **Code:** A unique identifier used in canonical filenames. Either a legacy codebook shorthand (e.g. `HN7`, `HN26`) or a verified TMDB identifier (e.g. `TMDB53975`).
- **Identity Record:** Canonical name, aliases, TMDB person ID, birthday/age, biography, photo path, tags, and favorite status.

### 3. Naming Template (`TemplateEngine`)
A structured pattern string defining the destination filename and folder hierarchy.
- **Tokens:** `{movie}`, `{year}`, `{resolution}` (`{res}`), `{source}`, `{cast}`, `{scene}` (`{scene_tag}`), `{media_format}` (`{format}`), `{duration}`, `{ext}`.
- **Modifiers:** Syntax `:modifier` controlling token formatting:
  - `:dot` — converts spaces/underscores to dots (`"War 2"` ➔ `"War.2"`).
  - `:space` — converts dots/underscores to spaces (`"War.2"` ➔ `"War 2"`).
  - `:clean` — removes illegal filesystem characters (`<>:"/\\|?*`).
  - `:upper` / `:lower` / `:title` — casing control.
- **Preset Profile:** A named, persistent configuration storing a template pattern (e.g., *Canonical (Default)*, *Plex Movie Library*, *Jellyfin Scene Collection*).
- **Filename Budget:** The filename space reserved for identity before any length truncation — thirteen characters for the **Clip ID**, plus its leading dot and the extension. The human-readable portion is shortened first, a collision suffix is inserted before the ID, and if the ID and extension cannot fit, the item is skipped as path-too-long rather than renamed without identity. Every future filename token must account for this reservation.
  _Avoid_: name limit, truncation rule, MAX_PATH rule.

### 4. Rename Plan (`RenamePlan`)
A dry-run simulation of all pending filesystem modifications across candidate clips before any disk operations occur.
- **Item Status:** `unchanged`, `will-rename`, `exists` (collision), `missing` (source absent — a Kept-Missing Clip), `duplicate-name`.
- **Pending Items:** Every item whose status is neither `unchanged` nor `missing` — exactly the set execution acts on, so a preview and its run can never disagree about what counts as "to rename".
- **Execution Interface:** A plan is the only way into execution. The dry-run dialog displays the same `RenamePlan` object it then commits, and the plan is never re-derived from the table.
  _Avoid_: plan rows, plan dict, rename payload.
- **Collision Strategies:**
  - `ask`: Prompts user interactively on collision.
  - `skip`: Omits colliding destination files from the batch.
  - `suffix`: Appends incrementing numerical suffixes `(1)`, `(2)`.
  - `overwrite`: Replaces existing target files directly.

### 5. Media Probe (`MediaInspector`)
Asynchronous technical inspection of video streams via `ffprobe`/`ffmpeg`.
- **Extracted Metadata:** Native dimensions (`width`, `height`), duration in seconds, container format, and HDR classification (`DOVI`, `HDR10+`, `HDR10`, `HLG`, `SDR`).

### 6. Persistence & Repositories (`database/`, `settings_store.py`)
- **`AppDatabase`:** Thread-safe SQLite connection managing schema migrations (`MigrationEngine`) in WAL mode.
- **`ActressRepository`:** CRUD and prefix/alias search for actresses.
- **`HistoryRepository`:** Transactional batch recording and item-level undo state tracking.
- **`SettingsStore`:** Typed `AppConfig` persistence with atomic file writes (`.tmp` ➔ `os.replace`), automatic backup recovery, and preservation of unknown keys across distinct subsystems.
- **Clip ID:** The durable, opaque identity a clip carries across renames — `cr_` followed by ten lowercase Crockford Base32 characters (`0-9`, `a-h`, `j-k`, `m-n`, `p-t`, `v-z`), thirteen characters in total. It is minted once, when the clip first gets a **Clip Record**, and never re-minted by rename, undo, re-apply, relink, or re-resolution. In a renamed filename it is the last dot-separated token of the stem; that token exists to link a file back to its record, not to recover metadata by parsing. The database is authoritative.
  _Avoid_: filename id, TMDB id, cast code, content hash.
- **Clip Record:** The durable, current-state projection of a Clip — stored under its current path and carrying its immutable **Clip ID** as the durable key. It holds the resolved identity (movie, year, TMDB movie id and media type, resolution, media format, duration, source, scene tag, **Clip Cast Assignment**), the provenance (original path and filename, current filename), and the file stats `size_bytes` and `mtime`. One record per clip, updated in place — a rename rekeys the same row rather than inserting a second one, and undo/re-apply preserve the ID. Distinct from a rename event, which records that a file moved.
  _Avoid_: history entry, metadata row, media item.
- **Clip Cast Assignment:** The performers belonging to one specific trimmed clip, held as Actress Codes. A clip's assignment is a subset of the cast of the Movie it was taken from; it is never inferred wholesale from that cast.
  _Avoid_: cast list, actress tags, cast array.
- **Library Store:** V.FaP's catalogue database (`catalogue.sqlite`), the consumer-side projection of Clip Records. Clip Renamer is the producer: it mints Clip IDs, owns the authoritative record, and publishes idempotently when a catalogue path is configured. V.FaP is the consumer: it stores and serves the library but never mints an ID or renames a file. No third database exists; the operational database remains authoritative and the library can be rebuilt by republishing.
  _Avoid_: library DB, media server database, second database.
- **Canonical Copy:** The oldest-seen scene for a physical clip when more than one copy shares a `(size_bytes, mtime)` signature. The canonical scene keeps its Clip ID and remains the reference; later copies are marked **Duplicate Pending** and point at it with `duplicate_of`. Canonical status is a review anchor, not a merge — nothing is deleted or folded together.
  _Avoid_: master file, primary record, winner.
- **Duplicate Pending:** A library scene flagged `duplicate_pending` because its file matches an older scene's size and modification time but carries a different Clip ID. It names the **Canonical Copy** in `duplicate_of`; both IDs, rows, and files survive until a human resolves the duplicate. Publication never overwrites identity to make a duplicate disappear.
  _Avoid_: duplicate (unqualified), merged conflict, copy (unqualified).
- **Data Directory:** The single directory owning every durable artefact — Clip Records, the actress database (the Codebook, seeded from `database/seed.py`), the Movie Enrichment cache, settings, thumbnails, and logs — so no component depends on the working directory. It is either the per-user default location or, in **Portable Mode**, a directory the user chooses to keep beside the application.
  _Avoid_: data folder, app data path, config dir.
- **Portable Mode:** A Data Directory chosen by the user to travel with the application, so the whole installation can be moved or carried as one unit. Credentials are not part of it.
  _Avoid_: portable install, green build.
- **Data Backup:** A lossless, point-in-time disaster-recovery snapshot of the **Data Directory** (database, settings, and optionally cached media) used to restore Clip Renamer's exact state without merging; credentials remain excluded.
  _Avoid_: export, dump, sync archive.
- **Portable Exchange:** A schema-versioned transfer representation of selected domain data (such as **Actress / Heroine** records, **Clip Records**, and naming configurations) designed for selective sharing, merging across instances, or reuse by external applications.
  _Avoid_: database backup, raw DB copy, dump.
- **Stale Clip Record:** A Clip Record whose file has not been seen since an earlier scan, typically because it was moved or renamed outside the application. It is kept, not deleted, so a consumer can age it out on its own terms.
  _Avoid_: missing file, orphaned entry.
- **Project (`.crproj`):** The durable, user-named snapshot of a working session — the **Working Set** with its committed metadata, plus the **Recipe** and the **View State** (filter text, sort column and order). Written only by an explicit save; stored atomically by `project_store.ProjectStore` and guarded by a per-project lock; the last five appear in *Recent Projects*.
  _Avoid_: session file, workspace, save file.
- **Working Set:** The clips currently staged in the table for the next batch, as opposed to the whole library. A Project persists it; the Clip Records remain the per-clip current-state contract.
  _Avoid_: file list, batch queue.
- **Recipe:** The project-owned naming decisions — template preset and pattern, collision strategy, NFO generation, include-media-format — applied when a project opens and captured on save, without touching global settings.
  _Avoid_: project settings, naming config.
- **Untitled Session:** The blank session every launch starts with — no file, no lock, nothing on disk. It stays untitled until *Save Project As…*; Ctrl+S on it routes through Save As.
  _Avoid_: default project, temp session, scratch file.
- **Dirty Project:** A session whose working set has diverged from its file — clips added, removed, or edited, renames applied, recipe changed. Shown as `name *` in the title; guarded by the Save / Don't Save / Cancel prompt and backed by the **Recovery Sidecar**. Browsing (filter, search, sort, columns) and probe results never make a project dirty.
  _Avoid_: modified flag, unsaved state.
- **Recovery Sidecar:** `recovery.crproj` in the Data Directory — a debounced snapshot kept while a session is dirty, holding the session's identity so a recovered named project comes back as itself. It never replaces a project file and is deleted on a clean close or the moment the state is saved or abandoned; after an unclean exit the next launch offers *Recover* / *Discard*.
  _Avoid_: autosave file, crash file, backup.
- **Kept-Missing Clip:** A clip whose file was not found when a project opened and the user chose to keep it listed. It plans as `missing` (never pending) and is never probed, so it cannot hold a rename batch hostage.
  _Avoid_: broken row, dead entry.
- **Relink:** Resolving missing clips on project load — first **Rename-Following** (chaining the stored path through `src → dst` history entries recorded after `saved_at`, case-insensitively, to a fixpoint), then an explicit dialog offering *Locate*, *Remove from project*, or *Keep as missing*; folder search matches by filename plus the stored `file_size`. Relink decisions are load-time resolutions, never undoable edits.
  _Avoid_: repair, fix paths, re-import.

### 7. Presentation & Worker Controllers (`ui/controllers/`)
- **`ClipTableController`:** A UI presentation controller that encapsulates clip table row lifecycle, selection states, cell mutation validation, and search filtering.
  _Avoid_: Table helper, table manager.
- **`MediaProbeQueue`:** A bounded, cancellable background queue that schedules and throttles asynchronous media inspection jobs to prevent process exhaustion.
  _Avoid_: Probe thread, probe pool.
- **`ProjectSession`:** The Qt-side owner of the active **Project** — its `QLockFile`, its `ProjectStore`, its **Dirty Project** state, and the **Recovery Sidecar** — bound to a snapshot provider supplied by the window. It writes a project file only through an explicit save; switching projects releases the old lock and consumes the sidecar.
  _Avoid_: project manager, file controller, save handler.
- **`Semantic Sorting`:** Ordering table rows by domain-typed values (numeric resolution, seconds of duration, integer year, natural filename ordering) rather than raw string comparisons.
  _Avoid_: Table sort, alphabetical sort.
- **`Contextual Cluster Selection`:** Selecting all clips in the table sharing a common parent folder or movie title via right-click context menu.
  _Avoid_: Grouping tree, nested rows.
- **`Column Visibility Profile`:** User preference set controlling which optional table columns are displayed or hidden in the main table.
  _Avoid_: Column config.
- **`Clip Edit`:** The set of editable clip field values (movie, year, source, heroines, scene tag) held detached from both the form and the clip. The **Clip Inspector Panel** produces one from the form and applies it to clips, so the field-to-clip mapping lives in exactly one place; a bulk apply treats a blank field as "keep each clip's own value".
  _Avoid_: form data, field dict, edit payload.
- **`Clip Inspector Bind`:** Handing a selection to the **Clip Inspector Panel**, which then decides single/bulk/empty mode, shows shared values, flags mixed ones, and renders the focused clip's metadata and cast.
  _Avoid_: refresh, populate, sync form.

### 8. TMDB Enrichment & Cast Bridging (`tmdb.py`, `ui/widgets/tmdb_widgets.py`)
- **`Movie Enrichment`:** On-demand API lookup resolving a raw or parsed movie title into its canonical TMDB title, release year, poster art, and TMDB Movie ID.
  _Avoid_: Movie scraping, auto-movie rename.
- **`Cast Bridge`:** The automatic surfacing of a movie's verified female cast members from TMDB movie credits directly into the clip inspector's Heroine input as priority suggestions.
  _Avoid_: Actress importer, cast scraper.
- **`Typo-Tolerant Person Search`:** Client-side person search that retries a weak literal TMDB query against cached/codebook names and distinctive name tokens, then ranks candidates by composite full-string/token similarity.
  _Avoid_: TMDB fuzzy search, approximate query.
- **`Worker Gateway`:** The self-hosted Cloudflare Worker proxy (`cloudflare-worker/`) that fronts TMDB API calls: it owns the TMDB credential server-side (the local token is never forwarded through it), serves `/proxy/*`, `/image/*`, and `/health`, and the client falls back to direct TMDB only when the Worker reports no secret configured.
  _Avoid_: TMDB proxy, API middleman.
- **`Close Match`:** A person-search result recovered by **Typo-Tolerant Person Search** rather than an exact/prefix name match; it is ranked normally but visibly flagged so the user still confirms the choice.
  _Avoid_: fuzzy hit, autocorrected actress.
- **`TMDB External Link`:** A direct web link component in the inspector allowing one-click browser navigation to the verified movie's TMDB page (`themoviedb.org/movie/<id>`).
  _Avoid_: Movie link, TMDB URL button.
- **`Quick-Add Cast Chips`:** Interactive UI pill buttons displaying the top-billed female performers for a synced film, allowing one-click toggling of an actress into a specific trimmed clip's `heroines` field.
  _Avoid_: Actress tags, cast pills.

### 9. Design System & Presentation Language (`design_system/`)
- **`Design System`:** The authoritative package owning UI tokens, the compiled application stylesheet, the shared components, and the icon registry. _Avoid_: theme kit, widget library, style folder.
- **`Design Token`:** A named, theme-aware value (color, spacing, radius, type size) compiled into the application stylesheet; UI code references tokens rather than raw values. _Avoid_: color constant, style variable.
- **`Studio Theme`:** The application's visual identity, shipped as *Studio Light* (default) and *Studio Dark* — calm LCD-calibrated surfaces with soft tinted selections. _Avoid_: skin, color scheme, day/night mode.
- **`Media Badge`:** A color-coded chip classifying a clip's technical attributes — `4K`/`1080p`/`720p` resolution and `HDR10`/`DoVi`/`SDR` format. _Avoid_: tag, label.
- **`Commit Accent`:** Alias of the primary Brand Blue (`#4C8DFF`) accent reserved for the single final commit action per view (renaming, applying); kept as a semantic token alongside `ACCENT_PRIMARY`. _Avoid_: emerald, green.
- **`Command Bar`:** The main window's top action strip: add/select/remove, search, template selection, and inspector toggle. _Avoid_: toolbar, header bar.
- **`Clip Inspector Panel`:** The main window's sidebar surface for editing the focused clip — or bulk-editing the selection — with a live output-filename preview. _Avoid_: sidebar, properties pane.
- **`Style Gallery`:** The standalone visual catalog of tokens, components, and an application-shell mock rendered in both Studio themes; the reference rendering for UI reviews. _Avoid_: showcase, demo app.
- **`Radius Role-Map`:** The single rule assigning every corner radius to a role — 6px controls/chips, 8px surfaces/popups, 14px tag chips only, 4px micro sub-controls, 0 on data grids. _Avoid_: ad-hoc pixel radii, capsule buttons, per-screen rounding.
- **`Junction Hairline`:** The single divider line at a shared pane edge (clip table | inspector, hub table | drawer, splitter seams). Owned by the leading pane's border; the splitter handle stays transparent at rest and trailing panes drop their `border-left`. _Avoid_: seam, double border, stacked dividers.

### 10. Session History & Undo (`undo_stack.py`, `ui/controllers/undo_commands.py`)
- **`Session Command Stack`:** The single, session-scoped history behind Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z, capped at 100 commands and cleared on every project switch. Headless (`undo_stack.UndoStack`): commands are pushed, undone, redone, dropped, or cleared, and a failed replay restores its command instead of losing it. Only **Undoable Changes** are recorded; view state is not. _Avoid_: global history, undo log, revert queue.
- **`Undoable Change`:** A recorded working-set change — a field edit (table cell, inspector Apply, bulk apply, Quick-Add Cast Chips), a clip add/removal/clear, or a rename batch — carried by a command object that knows how to play it backwards and forwards. Load-time rebuilds (project open, relink, refresh) are never undoable. _Avoid_: edit event, action, transaction.
- **`Per-Item Undo State`:** `rename_items.undo_state` (`applied` | `undone`) — whether a specific renamed file currently sits at its original path or its renamed path. It is the per-item truth for batch rollback; `rename_batches.is_undone` is only a **rollup** that seals a batch when every successful item is undone, with `undone_at` set on seal and NULL on unseal. _Avoid_: batch flag, undone bit.
- **`Re-apply`:** The redo counterpart of a batch undo — `RenameEngine.reapply_batch` moves a batch's undone items (and their recorded NFOs) back to their renamed paths, un-sealing the rollup. Offered for the last batch via Ctrl+Y and for any batch from the History dialog behind a confirmation, since the files may have changed since the undo. _Avoid_: redo rename, re-run batch.
- **`External Batch Adoption`:** A rename batch executed outside the window (CLI / MCP) joining the **Session Command Stack** through the one-second activity-feed poll, so Ctrl+Z reverts the same batch the GUI never ran; an external undo of that batch drops the matching commands from both stack branches. _Avoid_: import, sync, mirror.
### 11. MCP Live-GUI Integration (`control_plane.py`, `clip_mcp/`, `cli/`)
- **`Instance Registry`:** `<default_root>/instances/` — under the per-user *default* root, deliberately not any process's Data Directory, so GUIs on different data dirs (and an MCP on a third) all see the same registry — holds one JSON file per live GUI (`pid`, `data_dir`, `started_at`, `snapshot_port`, `snapshot_token`). Stale entries are reaped by Windows-correct PID liveness via the shared `project_store._pid_alive` probe (the registry's `is_pid_alive` adapts its epoch-seconds `started_at` to FILETIME ticks): `ctypes` `OpenProcess` + `STILL_ACTIVE` exit code + process creation-time match, with access-denied counting as alive — never `waitpid`/`tasklist`, never a bare PID (Windows recycles PIDs). _Avoid_: process list, window tracker.
- **`GUI Snapshot` (`gui.snapshot`):** Read-only view of the live window's in-memory state — current selection, open dialogs, staged-but-unsaved edits, probe-queue progress — served over loopback TCP (`127.0.0.1`, ephemeral port, token). Observation only; no code path may mutate anything, and it never drives the UI. _Avoid_: screen scrape, UI driver.
- **`Activity Feed` (`activity_events`, schema v4):** The unified append-only log both agents and the GUI read. Columns: `actor` (`user` vs agent label), `instance_id`, `operation`, human-readable `summary`, and structured `affected_json` (`paths` / `codebook_ids` / `templates`, or `moves: [{old, new}]` for renames). WAL + `busy_timeout`, pruned amortized (every 500th row, PK-bound). _Avoid_: event bus, message queue.
- **`Revision` (`expected_revision`):** The optimistic-concurrency token for data edits — an explicit integer (or SHA-256 content hash for JSON-backed data), never a bare timestamp. Edits refuse on mismatch and echo current values for retry. _Avoid_: timestamp check, version number.
- **`Live Rescan`:** The GUI's 1s activity poll detects feed events from *other instances* (`event.instance_id != self.instance_id`) and re-probes/refreshes only the affected paths via the controller's public interface. Rows with staged user edits get a "stale" badge + "reload row" toast instead of being stomped. _Avoid_: full reload, blind auto-refresh.
- **`Data Edit` (`clip.edit`, `codebook.edit`, `template.edit`/`template.add`):** Confirm-gated (`confirm:true`/`--yes`), revision-checked mutations with inverse ops recorded for undo. Edits and adds only — hard deletes are blocked at the op layer in v1, and settings are read-only to agents. Every edit emits an activity event so the GUI toasts and refreshes the affected surface. _Avoid_: direct write, remote edit.
- **Op Registry (`registry.py`):** The table-driven authoring surface for the control plane — one entry per op (34), generating the CLI parsers (36) and MCP tool specs (29 + `execute` = 30 tools). Masks: `codebook_delete` and the group undo/redo ops generate nothing on CLI/MCP; `undo_data_edit` is reachable only via `undo` + `kind`. _Avoid_: hand-written CLI/MCP shells.
- **Dispatcher (`dispatcher.py`):** The single authorize funnel for GUI/CLI/MCP op calls — gate precedence authorize > read-only > confirm, with nested calls inheriting the ambient context. _Avoid_: direct `op_*` calls from frontend code.
- **Allowlist (`allowlist.json` in the Data Directory):** The dispatcher's authorize hook. Absent = not adopted = passes everything; present-but-corrupt denies all calls; the permissive-default generator is manual only, never auto-invoked; entries support optional `"effect": "deny"` (reads are denied only when explicitly listed as denied). _Avoid_: blocklist, permissions file.
- **Grouped History Undo:** One bulk data edit = one History step. Schema v10 `data_edit_history.undo_group_id` groups the per-record rows; the History dialog collapses a group to one row (`"{actor}: {N} edits (grouped)"`), undone newest-first via the masked GUI-only `op_undo_data_edit_group` (redo companion exists, no GUI caller yet). Single-member groups render as plain singles. _Avoid_: N-step bulk undo, per-row History undo.

### 12. Clip Database Manager & V.FaP Integration (`ui/dialogs/clip_database_dialog.py`, `library_publisher.py`)
- **`Clip Database Manager` (`ClipDatabaseDialog`):** The master-detail inspection and maintenance window for historical **Clip Records** stored in `clip_renamer.db`. Provides tokenized multi-field search, pagination, viewport-prioritized file presence probing, dirty-state tracked record editing, and publishing triggers into V.FaP's Library Store. _Avoid_: archive viewer, db browser.
- **`Preflight Conflict Simulation` (`inspect_publish_conflicts`):** A read-only SQLite transaction (`file:{path}?mode=ro`) simulating candidate publications against V.FaP's `catalogue.sqlite` without executing writes. Categorizes candidates into ready (`create_title_and_scene`, `link_existing_title`), adoptions (`adopt_legacy`), hard conflicts (`conflict_skip`), and duplicate signatures (`duplicate_pending`). _Avoid_: dry-run publish, pre-check.
- **`Staging Bridge` (`stage_database_clips`):** The transition mechanism transferring archived records from the Database Manager into the active rename table. Deduplicates candidates against the in-memory working set by Clip ID and normalized path, instantiates `VideoFile` items hydrated via `ClipMetadataReconciler`, and pushes a `ClipsCommand` to the Session Command Stack. _Avoid_: import clips, copy to table.

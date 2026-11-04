# Clip Database Manager (Operational Archive & Library Management Hub)

*   **Author:** Clip Renamer Core Team
*   **Status:** Approved Design (Post-Review Remediated)
*   **Date:** 2026-10-27

--------------------------------------------------------------------------------

## Overview

Clip Renamer maintains an authoritative operational SQLite database (`clip_renamer.db`), specifically tracking every video clip ever identified, planned, or renamed in its `clip_records` table. Each record holds an immutable **Clip ID** (`cr_...`), resolved metadata, media format, duration, source tags, cast codes, and integer revision counters.

Currently, this database is only accessible through the ephemeral working set (staged files in the main window) or headless interfaces (CLI / MCP commands such as `clips.list`, `clip.get`, `clip.edit`, and `clip.publish`).

The **Clip Database Manager** introduces an interactive, master-detail management hub accessible from the GUI's **Tools** menu (`Ctrl+Shift+D`). It gives users direct visibility and control over their entire clip archive across all past sessions and disconnected drives. It establishes visual parity with the headless control plane while enforcing core architectural invariants:
- **Strictly record-only**: edits metadata and catalogue projections without moving or renaming files on disk.
- **Optimistic concurrency control**: enforces explicit integer revisions (`expected_revision`) via `update_checked()`.
- **Asynchronous, non-blocking presence detection**: dynamically checks local/network file availability for visible viewport items without freezing the UI thread.
- **Decoupled library projection**: keeps `ClipRepository` strictly focused on `clip_records`, handling V.FaP `catalogue.sqlite` preflight simulation and writes through `library_publisher.py`.

## The Problem

1. **Database Opacity in the GUI**: The desktop GUI operates almost entirely on a "file-first" mental model. When files are renamed or cleared from the table, their durable records in `clip_records` become completely invisible to the user.
2. **Missing Bulk / Rebuilding Publishing Seams**: The GUI only publishes to V.FaP's `catalogue.sqlite` incrementally when a rename batch executes. There is no user-facing mechanism in the GUI to view publication status, diagnose conflicts, publish previously renamed clips, or rebuild the V.FaP catalogue.
3. **Cold Storage / Offline Media Blind Spot**: Users with large multi-terabyte collections distributed across external drives or network shares cannot view, search, or tag clips unless the drive is currently connected and loaded into the rename queue.
4. **Metadata Maintenance Barrier**: Correcting an actress code, movie title, or scene tag on an existing clip previously required using CLI commands or MCP tools.

## Goals

*   **G1: Archive Visibility**: Provide a searchable, filterable, and sortable table of all historical `clip_records` in a dedicated `ClipDatabaseDialog`.
*   **G2: Asynchronous Availability Detection**: Display visual presence indicators (Online / Offline / Checking) without blocking or freezing the PySide6 UI thread on sleeping drives or unmounted network shares.
*   **G3: Revision-Checked In-Place Metadata Correction**: Allow users to edit movie titles, years, performer cast codes, source tags, and scene tags in-place using optimistic concurrency checks (`update_checked`) coordinated with automatic undo logging in `data_edit_history`.
*   **G4: V.FaP Preflight Simulation & Bulk Publishing**: Provide visual publication status tags (`Published`, `Unpublished`, `Conflict`), a read-only pre-publish conflict review modal (`inspect_publish_conflicts()`), and selected/bulk publishing to `catalogue.sqlite`.
*   **G5: Seamless Staging Bridge**: Allow users to select archived records and click **"Stage into Rename Table"** to bring them into the main window for template-based physical file renaming on disk, complete with deduplication and hydration.

## Non-Goals

*   **NG1: No Direct Disk File Renaming inside Manager**: The dialog is strictly **record-only**. It updates database metadata and V.FaP library records, but never moves or renames physical files on disk. (Physical renames must be executed via the main staging table).
*   **NG2: No Cross-Database SQL Queries**: `ClipRepository` will not query or join against V.FaP's `catalogue.sqlite`. V.FaP state resolution is handled at the presentation/coordinator layer.
*   **NG3: No Synchronous Filesystem Scans in Queries**: `ClipRepository.query_records()` will never perform synchronous `os.path.exists()` calls during query execution.
*   **NG4: No V.FaP Web Player State Management**: The dialog does not view, edit, or reset V.FaP-specific tables like `seen_state`, authentication logs, or artwork caches.
*   **NG5: No Raw SQL or Direct Schema Management**: The dialog provides domain-specific workflows; it does not offer a generic SQLite query runner or table designer.

## Open Questions

*   **Q1: Pagination Threshold**: 100 rows per page with page stepper navigation (`Page X of Y`), supplemented by total count badge.
*   **Q2: Presence Cache Invalidation**: Memory cache mapping `clip_id -> bool` is retained during the dialog session and invalidated on explicit "Refresh" button click. **Deviation (live at `fb27657`): `reload_data` does not clear `presence_cache` and the probe skips cached ids, so Refresh currently never re-probes cached rows — Q2 is not implemented.**

## Critical User Journeys (CUJs)

### CUJ 1: Inspecting and Publishing Previously Renamed Clips to V.FaP

*   **Given**: The user has renamed 50 clips across several sessions, but V.FaP was disconnected at the time so `catalogue.sqlite` was not updated.
*   **When**: The user opens `Tools -> Clip Database Manager...`, clicks the `Unpublished to V.FaP` filter, selects all matching clips, and clicks `Publish Selected to V.FaP...`.
*   **Then**: The preflight conflict sheet appears showing 50 ready to publish (0 conflicts). The user confirms, the background worker publishes them, and their badges immediately update to `Published` with V.FaP scene IDs displayed in the detail drawer.

### CUJ 2: Correcting Performer Cast on an Archived Record

*   **Given**: A clip was renamed previously with missing cast info (e.g. `Pooja Hegde` was not tagged).
*   **When**: The user searches for the movie title in the database manager, selects the clip, adds `Pooja Hegde` (`TMDB587753`) in the detail drawer, and clicks `Save Changes`.
*   **Then**: The change is committed with `expected_revision`, serialized cleanly into `cast_json`, an undo entry is logged in `data_edit_history`, the activity feed logs the edit, and if the file is currently loaded in the main window's rename queue, its row re-hydrates automatically.

### CUJ 3: Re-Staging Archived Clips for Physical Renaming

*   **Given**: The user changed their canonical naming template from `{movie:dot}` to `{movie:space}` and wants to rename 10 older clips.
*   **When**: The user filters by Movie in the Database Manager, selects the 10 online clips, and clicks `Stage into Rename Table`.
*   **Then**: The dialog accepts and closes, the main window gains focus, and the 10 clips appear in the main window's rename table (deduplicated and hydrated via `ClipMetadataReconciler`) ready for dry-run evaluation.

--------------------------------------------------------------------------------

## Technical Plan (Architecture)

### Architectural Overview

```mermaid
flowchart TD
    subgraph UI["Presentation Layer (PySide6)"]
        MainWindow["rename_app.py (MainWindow)"]
        ManagerDlg["ui/dialogs/clip_database_dialog.py\n(ClipDatabaseDialog - Master/Detail)"]
        PreflightDlg["ui/dialogs/publish_preflight_dialog.py\n(PublishPreflightDialog)"]
        PresenceWorker["ui/controllers/presence_worker.py\n(FilePresenceWorker - QThreadPool)"]
        PlaneSave["control_plane.op_clip_edit\n(via dispatcher.dispatch, gui_context)"]
    end

    subgraph Core["Headless Business Logic"]
        ClipRepo["database/clip_repo.py\n(query_records, update_checked)"]
        Publisher["library_publisher.py\n(inspect_publish_conflicts, publish_clip_record)"]
        HistoryRepo["database/history_repo.py\n(record_data_edit)"]
        ActivityRepo["database/activity_repo.py\n(record)"]
        Reconciler["clip_metadata_reconciler.py\n(hydrate)"]
    end

    subgraph Storage["SQLite Storage Layer"]
        AppDB[("clip_renamer.db\n(clip_records, data_edit_history)")]
        VFapDB[("catalogue.sqlite\n(V.FaP Library Store)")]
    end

    MainWindow -->|"Tools -> Clip Database Manager (Ctrl+Shift+D)"| ManagerDlg
    ManagerDlg -->|"Paginated query"| ClipRepo
    ClipRepo --> AppDB
    ManagerDlg -->|"Async Viewport Batches"| PresenceWorker
    PresenceWorker -->|"File exists? (SMB/Local)"| FileSystem[Local / Network Drives]
    ManagerDlg -->|"Stage Selected (Hydrate via Reconciler)"| Reconciler
    Reconciler --> MainWindow
    ManagerDlg -->|"Preflight Check (mode=ro)"| Publisher
    Publisher -->|"Read-only simulation"| VFapDB
    Publisher -->|"Preflight Report"| PreflightDlg
    PreflightDlg -->|"Confirmed Write"| Publisher
    Publisher -->|"Best-effort write"| VFapDB
    ManagerDlg -->|"Save Changes (dispatch)"| PlaneSave
    PlaneSave -->|"update_checked (Revisioned)"| ClipRepo
    PlaneSave -->|"Undo inverse payload + activity"| HistoryRepo
```

### Component Details

#### 1. Repository Query API (`database/clip_repo.py`)
Enhance `ClipRepository` to support structured pagination, multi-field search, and sorting strictly within `clip_renamer.db`:
```python
_ALLOWED_SORT_COLUMNS = frozenset({"updated_at", "movie_title", "filename", "clip_id", "year"})


@dataclass
class ClipQueryFilter:
    search_text: Optional[str] = None
    movie_title: Optional[str] = None
    year: Optional[str] = None
    media_format: Optional[str] = None
    source: Optional[str] = None
    sort_by: str = "updated_at"  # strictly validated against _ALLOWED_SORT_COLUMNS
    sort_order: str = "desc"  # strictly "asc" or "desc"
    limit: int = 100
    offset: int = 0


class ClipRepository:
    def query_records(self, filter_spec: ClipQueryFilter) -> Tuple[List[ClipRecordModel], int]:
        """Returns (page_records, total_count) matching the filter criteria strictly within clip_records."""
```
- **Security & Determinism**:
  - `sort_by` is validated against `_ALLOWED_SORT_COLUMNS`; fallback to `"updated_at"`.
  - Secondary sort key `rowid DESC` is appended to guarantee deterministic pagination.
  - Search tokens escape SQLite wildcards (`\`, `%`, `_`).
- **No Cross-Database Inversion**: `online_status` and `v_fap_status` are excluded from the repository SQL query to keep query times $<35\text{ ms}$ and prevent coupling to external databases.

#### 2. Presentation Layer (`ui/dialogs/clip_database_dialog.py`)
A master-detail dialog adhering strictly to the `design_system/` tokens:
- **Base Class**: `DSDialog`, preferred size `1240x760` (min `920x520`, per `responsive-dialog-geometry.md`).
- **Master Section (Left Pane, ~70% width)**:
  - **Toolbar**: `DSSearchInput` with debounced text changed signal (300ms), refresh button, pagination stepper (`Page X of Y`).
  - **Filter Pill Bar**: Segmented toggle buttons (`All Clips`, `Online Only`, `Missing / Offline`, `Unpublished to V.FaP`, `Conflicts`). Client-side filters apply over cached presence and publication statuses.
  - **Table View**: Custom `DSTableWidget` or `QTableView` displaying:
    - Status icon column: Neutral gray (`Checking...`) initially $\to$ Emerald (`Online`) or Rose (`Offline`).
    - Monospace Clip ID (`cr_...`) with hover copy button.
    - Movie title and year.
    - Scene tag.
    - Performer codes (`heroines`).
    - Resolution and media format badges.
    - V.FaP publication badge (`Published`, `Unpublished`, `Conflict`).
- **Detail Drawer (Right Pane, ~30% width, collapsible `QSplitter`)**:
  - **Single Selection Mode**:
    - Displays full paths, file size, timestamps, duration, and TMDB URL link.
    - Editable inputs: Movie Title (`DSLineEdit`), Year, Performer Chips (`CompleterEdit` with actress codebook completion), Scene Tag, Source dropdown (`source_tags.normalize_source()`).
    - Dirty-state tracking: Warns before switching rows if unsaved changes exist.
    - `Save Changes` button commits via `op_clip_edit` through the dispatcher (see §5).
  - **Multi-Selection Mode**:
    - Switches drawer to read-only batch summary: count of selected items, aggregate file size, total duration.
    - Primary action buttons: `Stage Selected into Rename Table` and `Publish Selected to V.FaP...`.

#### 3. Asynchronous File Presence Engine (`ui/controllers/presence_worker.py`)
- **Module Placement**: Implemented in `ui/controllers/presence_worker.py` (decoupling domain presence queueing from `ui/seq_worker.py`).
- **Worker Pipeline**:
  - The dialog maintains a thread-safe memory cache: `Dict[str, bool]` mapping `clip_id` to file presence.
  - When records load or scroll into view, visible rows in the table viewport are enqueued first.
  - A background `FilePresenceWorker` (`QRunnable` submitted to `QThreadPool.globalInstance()`) processes queue items in chunks of 50.
  - Signal `presence_updated(clip_id, is_online)` maps by `clip_id` (not row index) to prevent misplacement during sorting/filtering.
  - Status dot icons dynamically update without re-rendering entire rows.

#### 4. V.FaP Preflight Conflict Engine (`library_publisher.py` & `ui/dialogs/publish_preflight_dialog.py`)
Before executing writes to V.FaP's `catalogue.sqlite`:
- **Read-Only Engine (`library_publisher.py`)**:
  ```python
  @dataclass
  class PreflightCandidate:
      record: ClipRecordModel
      action: Literal["create_title_and_scene", "link_existing_title", "adopt_legacy", "conflict_skip"]
      duplicate_pending: bool = False
      conflict_reason: Optional[str] = None
      existing_scene_id: Optional[int] = None


  @dataclass
  class PublishPreflightReport:
      candidates: List[PreflightCandidate]
      total_ready: int
      total_conflicts: int
      total_adoptions: int


  def inspect_publish_conflicts(records: List[ClipRecordModel], library_path: str) -> PublishPreflightReport:
      """Performs read-only simulation of V.FaP catalogue upsert using sqlite3 mode=ro."""
  ```
  - Connects strictly using `file:{library_path}?mode=ro` with `uri=True` to guarantee zero writes at the SQLite engine level.
  - Separates the core `action` from the orthogonal `duplicate_pending` boolean.
- **Preflight Review Dialog (`PublishPreflightDialog`)**:
  - Shows breakdown summary before committing:
    - 🟢 Ready to Publish (New / Updated)
    - 🟡 Legacy Scenes Adopting Clip ID
    - 🔴 Hard Conflicts (Skipped: target path already carries another Clip ID)
    - 🟣 Duplicate File Signatures (`duplicate_pending`)
  - User confirms with an explicit "Proceed with Publication" button, which then calls `publish_record_best_effort()` in a background worker thread.

#### 5. Optimistic Concurrency & Plane Save (`op_clip_edit`)
- Saves route through the control plane, not a GUI coordinator (Phase 1c; `ui/controllers/clip_edit_coordinator.py` was deleted):
  ```python
  dispatch(
      plane,
      op_clip_edit,
      ctx=gui_context(instance_id),  # actor "user", surface "gui", confirmed=True
      _op_id="clip_edit",
      src=record.path,
      expected_revision=record.revision,
      fields=fields,  # agent field names: title/year/cast/source/scene/...
      confirmed=True,
  )
  ```
- **Serialization**: `fields["cast"]` is a list of performer names/codes; the plane serializes it to `cast_json` and calls `update_checked()` revision-checked.
- **Source Normalization**: The dialog passes `source` through `source_tags.normalize_source()` before dispatch.
- **Undo Integration**: `op_clip_edit` records the inverse payload to `data_edit_history` (`kind="data_edit"`), ensuring Ctrl+Z compatibility.
- **Activity & Working Set Broadcast**: The plane records an activity event; the GUI's live dispatch refreshes the main table (stale badge + reload toast when the row has staged edits).

#### 6. Staging Bridge Contract (`rename_app.py`)
- When the user clicks `Stage into Rename Table`:
  1. The dialog validates that selected clips are physically online (warning if offline).
  2. For each selected record, checks if `clip_id` or normalized `path` is already in the main window's `clip_table_controller`. If present, selects that row instead of inserting a duplicate.
  3. New clips are instantiated as `VideoFile(record.path)` and hydrated using `ClipMetadataReconciler.hydrate(video, record)`.
  4. The dialog closes (`QDialog.Accepted`), the main window gains focus, and the table highlights the newly staged rows.

--------------------------------------------------------------------------------

## Alternatives Considered

### Alternative A: Tabbed View Switcher Inside the Main Window

*   **Description**: Add a tab bar or mode switch at the top of the main window (`Rename Queue` vs. `Archive Database`), swapping the central table between active files and database records.
*   **Pros**:
    *   Avoids opening a separate top-level modal dialog.
    *   Keeps all visual elements inside a single window container.
*   **Cons**:
    *   Entangles active project session tracking (`project_session.py`, `.crproj` saves, and crash recovery sidecars) with the static database archive.
    *   Creates user ambiguity between ephemeral files staged for renaming and durable records in SQLite.
    *   Complicates drag-and-drop mechanics (dropping files while in "Database Archive" mode would require complex routing).
*   **Reason for Rejection**: Violates the decoupled design of the application. An independent modal dialog (`DSDialog`) cleanly isolates database maintenance and avoids regressions in the active rename engine.

---

### Alternative B: Direct Filesystem Renaming Inside the Database Manager

*   **Description**: Allow users to edit naming templates and physically rename video files on disk directly from within the Database Manager table.
*   **Pros**:
    *   One-stop shop to fix metadata and disk filenames simultaneously.
*   **Cons**:
    *   Duplicates the complex dry-run, collision strategy (`skip`, `suffix`, `overwrite`), and path length checking logic of `RenameEngine` inside the dialog.
    *   Increases the blast radius of user error: editing a field could silently trigger destructive file movements on disk.
*   **Reason for Rejection**: The Database Manager must remain strictly **record-only**. The **"Stage into Rename Table"** button provides a clean bridge: selecting records transfers them to the main window where the existing dry-run, template evaluation, and rename pipeline handles them safely.

---

### Alternative C: Synchronous Disk Presence Verification on Load

*   **Description**: Execute `os.path.exists()` for every row during SQLite query execution before populating the table.
*   **Pros**:
    *   Simpler implementation without background threads, worker queues, or async signal handling.
*   **Cons**:
    *   Catastrophic latency risk on cold-storage drives, sleeping external USB HDDs, or unmounted network SMB shares. A single offline network path can block Windows I/O for 20–30 seconds, causing the GUI to hang and trigger OS "Not Responding" prompts.
*   **Reason for Rejection**: Unacceptable user experience. Asynchronous, viewport-prioritized background probing via `QThreadPool` guarantees 60fps responsiveness regardless of drive state.

--------------------------------------------------------------------------------

## Non-Functional Requirements

### Performance & Responsiveness
*   **Database Query Budget**: `ClipRepository.query_records()` must return a 100-record page with total count in $< 35\text{ ms}$ on databases with up to $50{,}000$ records.
*   **UI Thread Invariant**: The main PySide6 thread must never perform synchronous disk I/O (`os.path.exists`) or ffprobe analysis.
*   **Memory Footprint**: Dialog memory consumption must remain bounded by limiting in-memory row allocations through pagination and clearing background worker queues when the dialog closes.

### Reliability & Data Integrity
*   **Optimistic Concurrency**: Any metadata update must pass `expected_revision`. Stale edits caused by background MCP mutations are rejected cleanly with `StaleRevisionError` and never overwrite newer data.
*   **Non-Destructive V.FaP Publishing**: Publishing will never overwrite a scene in `catalogue.sqlite` if the path is owned by a different Clip ID. Hard conflicts are detected and skipped.
*   **Full Undo Audit**: Every metadata field update committed in the manager records an inverse payload to `data_edit_history`, making all changes reversible via the History dialog or MCP.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Target Files to Create/Modify

#### 1. `database/clip_repo.py` (Modify)
*   **Type / Scope**: Database Repository Layer (Operational SQLite backend)
*   **Rationale**: Support structured filtering, tokenized search, sorting, and offset-based pagination strictly within `clip_records`.
*   **Proposed Changes**:
    *   Define `_ALLOWED_SORT_COLUMNS = frozenset({"updated_at", "movie_title", "filename", "clip_id", "year"})`.
    *   Introduce `ClipQueryFilter` dataclass (excluding `online_status` and `v_fap_status`).
    *   Implement `query_records(filter_spec: ClipQueryFilter) -> Tuple[List[ClipRecordModel], int]`.
    *   Validate `sort_by` against whitelist; enforce `asc`/`desc`; append `rowid DESC` for determinism.
    *   Escape wildcards (`\`, `%`, `_`) in search tokens.
    *   Execute an efficient `COUNT(*)` companion query for pagination.

---

#### 2. `library_publisher.py` (Modify)
*   **Type / Scope**: Headless Business Logic (V.FaP Catalogue Projection)
*   **Rationale**: Provide a dry-run preflight inspection to detect and categorize potential conflicts before writing to `catalogue.sqlite`.
*   **Proposed Changes**:
    *   Introduce `PreflightCandidate` dataclass with separated `action` enum and `duplicate_pending: bool`.
    *   Introduce `PublishPreflightReport` dataclass aggregating candidate lists, total ready count, conflict count, and legacy adoption count.
    *   Implement `inspect_publish_conflicts(records: List[ClipRecordModel], library_path: str) -> PublishPreflightReport`.
    *   Open connection using `file:{library_path}?mode=ro` with `uri=True` to guarantee zero writes at SQLite engine level.

---

#### 3. `ui/controllers/presence_worker.py` (Create)
*   **Type / Scope**: Presentation Layer Controller
*   **Rationale**: Asynchronously check file availability on disk in batches without blocking the UI thread or bloating `ui/seq_worker.py`.
*   **Proposed Changes**:
    *   Implement `FilePresenceWorker(QRunnable)` processing 50-item batches.
    *   Emit signal `presence_updated(clip_id, is_online)`.

---

#### 4. Plane save path — `op_clip_edit` via `dispatcher.dispatch` (no coordinator file)
*   **Type / Scope**: Control-plane operation, called from the dialog with `gui_context` (actor `"user"`).
*   **Rationale**: Phase 1c deleted `ui/controllers/clip_edit_coordinator.py`; the dialog dispatches `op_clip_edit` (`src`, `expected_revision`, `fields`, `confirmed=True`), and the plane owns revision checking, `cast_json` serialization, `data_edit_history` undo capture, and the activity event.

---

#### 5. `ui/dialogs/publish_preflight_dialog.py` (Create)
*   **Type / Scope**: UI Presentation Layer (PySide6 Modal Dialog)
*   **Rationale**: Modal summary sheet displaying pre-publish conflict breakdown before committing writes.
*   **Proposed Changes**:
    *   Subclass `DSDialog` to render summary counters and candidate table.
    *   Provide explicit `Proceed with Publication` and `Cancel` buttons.

---

#### 6. `ui/dialogs/clip_database_dialog.py` (Create)
*   **Type / Scope**: UI Presentation Layer (Master-Detail Dialog)
*   **Rationale**: User-facing database browser, inspector drawer, search/filter controls, and publishing triggers.
*   **Proposed Changes**:
    *   Subclass `DSDialog` (`ClipDatabaseDialog`), preferred size `1240x760`, minimum `920x520`.
    *   Left Master Pane: `DSSearchInput` (300ms debounce), filter pills, `DSTableWidget`, pagination stepper.
    *   Right Detail Drawer: single-selection editable form with dirty-state checking; multi-selection bulk summary.
    *   Integrates `FilePresenceWorker` (prioritizing visible viewport rows) and the `op_clip_edit` plane save path.
    *   `Stage into Rename Table` closes dialog and hands off clips to main window.

---

#### 7. `ui/dialogs/__init__.py` (Modify)
*   **Type / Scope**: UI Module Index
*   **Proposed Changes**:
    *   Export `ClipDatabaseDialog` and `PublishPreflightDialog`.

---

#### 8. `rename_app.py` (Modify)
*   **Type / Scope**: Main Window Presentation Controller
*   **Rationale**: Wires menu actions, global shortcut (`Ctrl+Shift+D`), and staging bridge.
*   **Proposed Changes**:
    *   Add `Tools -> Clip Database Manager...` menu action.
    *   Implement `stage_database_clips(records: List[ClipRecordModel])`:
        *   Deduplicates against active working set by `clip_id` and normalized path.
        *   Instantiates `VideoFile` and hydrates via `ClipMetadataReconciler.hydrate(video, record)`.
        *   Appends to table and brings main window to front.

---

#### 9. `tests/test_database.py` (Modify)
*   **Type / Scope**: Automated Unit Tests
*   **Proposed Changes**:
    *   Test `query_records()` multi-field search, token wildcard escaping, sort column whitelist enforcement, and offset/limit pagination boundaries.

---

#### 10. `tests/test_library_publisher.py` (Modify)
*   **Type / Scope**: Automated Unit Tests
*   **Proposed Changes**:
    *   Test `inspect_publish_conflicts()` with read-only connection mode, fresh titles, updated scenes, legacy adoptions, and hard conflicts.

---

#### 11. `tests/test_clip_database_dialog.py` (Create)
*   **Type / Scope**: Automated GUI Component Tests
*   **Proposed Changes**:
    *   Test dialog creation, layout tokens, and splitter initial state.
    *   Test search filter debouncing, detail drawer population, dirty-state warning, and staging bridge.
    *   Inject local `QThreadPool` and drain via `waitForDone()` on fixture teardown.

---

#### 12. `GLOSSARY.md` (Modify)
*   **Type / Scope**: Domain Documentation
*   **Proposed Changes**:
    *   Add definitions for **Clip Database Manager**, **Preflight Conflict Simulation**, and **Staging Bridge**.

---

### Verification Plan

*   **1. Static Analysis & Linting**:
    *   `uv run ruff check .`
    *   `uv run ruff format --check .`
*   **2. Unit & Integration Test Suite**:
    *   `uv run pytest tests/test_database.py tests/test_library_publisher.py`
    *   `uv run pytest tests/test_clip_database_dialog.py`
*   **3. Fast Regression Gate**:
    *   `uv run pytest tests/test_rename_engine.py tests/test_template_engine.py tests/test_controllers.py`
*   **4. Manual Acceptance Verification**:
    *   Launch GUI: `uv run rename_app.py`.
    *   Press `Ctrl+Shift+D` to open the Clip Database Manager.
    *   Verify master table loads the 3 recently renamed `Aravinda Sametha` clips with green `Online` dots and `Published` badges.
    *   Select a clip, edit its Scene Tag in the detail drawer, click `Save Changes`, and verify the table updates immediately.
    *   Click `Stage into Rename Table` and verify the clip appears in the main window ready for planning.

--------------------------------------------------------------------------------

*Drafted with EGM*

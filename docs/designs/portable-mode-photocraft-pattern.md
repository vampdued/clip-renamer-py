# PhotoCraft-Style Portable Mode (`portable.txt` & `ClipRenamerData/`)

*   **Author:** Clip Renamer Core Team & Antigravity
*   **Status:** Approved
*   **Date:** 2026-11-07

--------------------------------------------------------------------------------

## Overview

This feature redesigns Clip Renamer's portable runtime storage architecture by adopting PhotoCraft's battle-tested storage model. 

It standardizes on a human-readable, self-documenting `portable.txt` marker file (while maintaining backwards-compatibility with `clip-renamer.portable`), encapsulates all application state inside a dedicated `ClipRenamerData/` subfolder beside the executable, implements a proactive writeability canary probe that gracefully falls back to `%APPDATA%\ClipRenamer` with an actionable prompt if portable media is read-only, automatically migrates legacy loose root files into `ClipRenamerData/` on first launch, and automatically generates `portable.txt` during `scripts/build_exe.py --onedir` builds.

---

## The Problem

Clip Renamer previously supported portable mode by checking for an empty `clip-renamer.portable` marker file beside the application executable. While functional for single-folder execution, this legacy implementation suffers from four core defects:

1. **Root Directory Clutter & Binary Contamination:** When `clip-renamer.portable` is detected, `resolve_data_dir()` sets the executable's containing directory directly as the `DataDirectory` root. As a consequence, runtime databases (`clip_renamer.db`, `tmdb_cache.db`), temporary SQLite WAL/SHM index files, settings (`settings.json`), logs (`app.log`), lockfiles (`gui.lock`), and cache directories (`thumbnails/`, `projects/`, `plans/`) are dumped loosely into the root directory alongside application binaries (`ClipRenamer.exe`, PySide6 DLLs, and Python runtime files).
2. **Upgrade Hazards & Data Loss Risk:** When users download a new release zip and unpack it over their existing portable folder to upgrade, they risk accidentally overwriting or deleting their operational database, codebook, and settings while attempting to replace application binaries.
3. **Windows File Extension Confusion:** Under default Windows Explorer settings, "Hide extensions for known file types" is enabled. Non-technical users attempting to create a marker file named `clip-renamer.portable` frequently end up creating `clip-renamer.portable.txt` without realizing it, which silently fails to activate portable mode.
4. **Startup Crashes on Read-Only Media:** If the application is launched from a write-protected USB thumb drive, an optical disc (CD/DVD), or a protected system directory (such as `C:\Program Files` without administrative elevation), attempting to initialize SQLite databases, write logs, or acquire `QLockFile` locks fails immediately with unhandled `OSError` and `sqlite3.OperationalError` exceptions, causing the application to crash on startup.

---

## Goals

*   **G1 — Human-Readable Marker (`portable.txt`):** Standardize on `portable.txt` as the primary portable marker, pre-populated with a self-documenting guide explaining how portable mode functions and how deleting the file reverts to standard `%APPDATA%` storage.
*   **G2 — Backwards-Compatible Marker Alias:** Retain recognition of `clip-renamer.portable` so existing installations and scripts continue to operate without breaking.
*   **G3 — Dedicated State Subfolder (`ClipRenamerData/`):** Encapsulate all persistent databases, settings, caches, projects, and logs inside a dedicated `ClipRenamerData/` directory beside the executable, maintaining strict separation between application binaries and user data.
*   **G4 — Proactive Writeability Canary:** Execute a lightweight writeability probe (`_test_directory_writable()`) before initializing logging, SQLite, or lockfiles to detect write-protected media or insufficient permissions.
*   **G5 — Graceful Fallback with User Control:** When portable storage cannot be written, gracefully redirect `root` to standard per-user storage (`%APPDATA%\ClipRenamer` on Windows) while tagging the `DataDirectory` with `mode="fallback"`. In interactive GUI mode, surface a modal alert offering `[ Continue to App ]` or `[ Quit ]`; in headless CLI/MCP modes, log a warning to `stderr` without blocking execution.
*   **G6 — Atomic Legacy Root Migration:** Automatically migrate existing loose databases, settings, and cache directories from the application root into `ClipRenamerData/` on first start, ensuring database files (`db`, `-wal`, `-shm`) are handled as an atomic tuple.
*   **G7 — Automated Packaging:** Update `scripts/build_exe.py` so running with `--onedir` automatically emits `dist/ClipRenamer/portable.txt`.

---

## Non-Goals

*   **Non-Goal 1 — Keyring Credential Portability:** TMDB bearer tokens remain securely stored in the host machine's OS Keyring (Windows Credential Manager / DPAPI), preventing plaintext credential theft if a portable USB drive is lost or stolen.
*   **Non-Goal 2 — Bidirectional Cross-Directory Sync:** The application does not merge or synchronize data between `ClipRenamerData/` and `%APPDATA%\ClipRenamer`; it operates strictly out of the active data directory.
*   **Non-Goal 3 — Changing Default Build Mode in Phase 1:** `scripts/build_exe.py` continues to default to `--onefile` until the release pipeline officially transitions to onedir.

---

## Open Questions

*   **Question 1 (Fallback Modal Actionability):** When read-only fallback occurs in the GUI, should the dialog provide a "Quit" option in addition to "Continue"?  
    *Resolution:* Yes. Providing an explicit `[ Quit ]` button enables users running from a read-only USB who do not want their changes left on the host PC's `%APPDATA%` to safely abort.
*   **Question 2 (Migration Notification):** How should the user be informed when existing loose files are migrated into `ClipRenamerData/`?  
    *Resolution:* Silent migration with an informational log entry and a subtle, transient status bar notification (*"Legacy portable files moved into ClipRenamerData/"*) to avoid interrupting startup with modal dialogs.

---

## Critical User Journeys (CUJs)

### CUJ 1: Out-of-the-Box Portable Execution
*   **Given**: A user downloads an unzipped `--onedir` build containing `ClipRenamer.exe` and `portable.txt`.
*   **When**: The user runs `ClipRenamer.exe`.
*   **Then**: The app detects `portable.txt`, verifies writeability, creates `ClipRenamerData/` beside the executable, and initializes all databases, settings, and logs within that subfolder. The application root remains clean.

### CUJ 2: Launching from Write-Protected USB Media
*   **Given**: A user launches `ClipRenamer.exe` from a read-only USB flash drive where `portable.txt` is present.
*   **When**: The startup sequence executes the canary write probe against `ClipRenamerData/`.
*   **Then**: The probe catches write refusal; the core tags `DataDirectory` as `mode="fallback"` and points `root` to `%APPDATA%\ClipRenamer`. The GUI displays a modal dialog explaining that portable storage is write-protected and gives the choice to `[ Continue to App ]` (using `%APPDATA%`) or `[ Quit ]`.

### CUJ 3: Upgrading Existing Portable Installation
*   **Given**: An existing portable install has `clip_renamer.db`, `settings.json`, and `thumbnails/` loose in the application root directory alongside `clip-renamer.portable`.
*   **When**: The user runs the updated application executable.
*   **Then**: `resolve_data_dir()` resolves `ClipRenamerData/`. `migrate_legacy_data()` automatically moves the loose database tuple, settings, and directories into `ClipRenamerData/`. The application opens with all history and settings intact.

### CUJ 4: Reverting to Standard Host Storage
*   **Given**: A user has been running in portable mode and wishes to switch back to standard Windows user profile storage.
*   **When**: The user deletes or renames `portable.txt` and relaunches `ClipRenamer.exe`.
*   **Then**: The app detects no portable marker and resolves to `%APPDATA%\ClipRenamer`.

--------------------------------------------------------------------------------

## Technical Plan (Architecture)

### 1. Architectural Invariant: Headless Core & Presentation Decoupling

In strict compliance with Clip Renamer's architecture, `data_directory.py` is a deep headless module that must **never** import PySide6, Qt GUI classes, or display modal dialogs. 

Resolution, write probing, and fallback redirection are handled purely within headless Python. When fallback occurs, `DataDirectory` captures the operational context via immutable dataclass attributes (`mode`, `fallback_reason`, `original_target`). The application entrypoint (`rename_app.py`) evaluates these attributes and manages interactive dialog presentation, while headless surfaces (`cli/` and `clip_mcp/`) log warning telemetry without blocking execution.

```mermaid
graph TD
    subgraph HeadlessCore["Headless Core (data_directory.py)"]
        Resolve["resolve_data_dir()"]
        CheckMarkers{"portable.txt or<br/>clip-renamer.portable?"}
        ProbeWrite{"_test_directory_writable()<br/>(Canary Probe)"}
        ReturnPortable["DataDirectory(mode='portable',<br/>root=ClipRenamerData)"]
        ReturnFallback["DataDirectory(mode='fallback',<br/>root=%APPDATA%,<br/>original_target=ClipRenamerData)"]
        ReturnDefault["DataDirectory(mode='default',<br/>root=%APPDATA%)"]

        Resolve --> CheckMarkers
        CheckMarkers -- Yes --> ProbeWrite
        CheckMarkers -- No --> ReturnDefault
        ProbeWrite -- Writable --> ReturnPortable
        ProbeWrite -- Read-Only / Error --> ReturnFallback
    end

    subgraph Consumers["Application Surfaces"]
        GUI["rename_app.py (PySide6 GUI)"]
        CLI["cli/__main__.py (Argparse CLI)"]
        MCP["clip_mcp/server.py (MCP Server)"]

        ReturnPortable --> GUI
        ReturnPortable --> CLI
        ReturnPortable --> MCP

        ReturnFallback --> GUI
        ReturnFallback --> CLI
        ReturnFallback --> MCP

        GUI -.->|mode == 'fallback'| FallbackDialog["QMessageBox.warning Prompt:<br/>[ Continue to App ] or [ Quit ]"]
        CLI -.->|mode == 'fallback'| StderrLog["Log Warning to stderr"]
        MCP -.->|mode == 'fallback'| StructuredLog["Log Warning via Logger"]
    end
```

---

### 2. Enhanced DataDirectory Model

`DataDirectory` is extended to carry explicit mode provenance without modifying its core contract:

```python
@dataclass(frozen=True)
class DataDirectory:
    """The single directory owning every durable artefact."""

    root: Path
    mode: str = "default"  # "default" | "portable" | "flag" | "env" | "fallback"
    fallback_reason: Optional[str] = None
    original_target: Optional[Path] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(os.path.abspath(os.path.expanduser(str(self.root)))))
        if self.original_target is not None:
            object.__setattr__(
                self,
                "original_target",
                Path(os.path.abspath(os.path.expanduser(str(self.original_target)))),
            )
```

---

### 3. Resolution Pipeline & Marker Precedence

The resolution logic in `resolve_data_dir()` follows a deterministic 4-stage pipeline:

1. **CLI Flag Overrides:**
   - `--data-dir <path>` or `--data-dir=<path>`
   - Returns `DataDirectory(explicit_path, mode="flag")`.
2. **Environment Variable Override:**
   - `CLIP_RENAMER_DATA_DIR`
   - Returns `DataDirectory(env_path, mode="env")`.
3. **Portable Marker Detection:**
   - Evaluates `app_dir / "portable.txt"`, followed by legacy `app_dir / "clip-renamer.portable"`.
   - If either file exists:
     - Candidate path is `app_dir / "ClipRenamerData"`.
     - Executes canary write probe `_test_directory_writable(candidate)`.
     - If **writable**: Returns `DataDirectory(candidate, mode="portable")`.
     - If **not writable**: Logs warning and returns:
       ```python
       DataDirectory(
           root=default_root(environment),
           mode="fallback",
           fallback_reason="read_only_storage",
           original_target=candidate,
       )
       ```
4. **Per-User Default Storage:**
   - Windows: `%APPDATA%\ClipRenamer`
   - macOS: `~/Library/Application Support/ClipRenamer`
   - Linux: `~/.local/share/clip-renamer`
   - Returns `DataDirectory(default_root, mode="default")`.

---

### 4. Reliable Canary Writeability Probe on Windows

Standard POSIX `os.access(path, os.W_OK)` is notoriously unreliable on Windows when dealing with volume write-protection (read-only USB drives), optical media (CD/DVD), or ACL inheritance restrictions; it frequently returns `True` even when writes will fail with `PermissionError: [WinError 5] Access is denied`.

The canary probe performs a live filesystem trial:
```python
def _test_directory_writable(target: Path) -> bool:
    """Test whether target directory can be created and written to."""
    try:
        target.mkdir(parents=True, exist_ok=True)
        test_file = target / f".write_test_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        test_file.write_text("probe", encoding="utf-8")
        test_file.unlink()
        return True
    except (OSError, PermissionError):
        return False
```
This guarantees an authentic write test under actual OS and filesystem ACL enforcement without lingering test artefacts.

---

### 5. Atomic Legacy Migration to `ClipRenamerData/`

Existing portable installations contain database and settings files sitting directly in `application_dir()`. `migrate_legacy_data()` is hardened with two critical improvements:

1. **Expanded Target Vocabulary:**
   `LEGACY_ARTEFACTS` is updated to include all modern application artefacts:
   - Databases & WAL/SHM: `clip_renamer.db`, `clip_renamer.db-wal`, `clip_renamer.db-shm`, `tmdb_cache.db`, `tmdb_cache.db-wal`, `tmdb_cache.db-shm`.
   - Settings & Security: `settings.json`, `allowlist.json`.
   - Logs & Histories: `app.log`, `rename_history.json`.
   - Directories: `thumbnails/`, `.thumbnails/`, `tmdb_photos/`, `projects/`, `plans/`.
2. **Atomic SQLite Tuple Handling:**
   Moving `clip_renamer.db` while `clip_renamer.db-wal` or `clip_renamer.db-shm` are active must be atomic. If any component in the database tuple fails to move or is locked by another process, the entire database migration is skipped for that invocation to prevent database corruption.
3. **Parent-Child Collision Prevention:**
   Because `target.root` is `application_dir() / "ClipRenamerData"`, `legacy_search_dirs()` ensures that `target.root` is never recursively traversed as a source directory.

---

### 6. Interactive Fallback Prompt in `rename_app.py`

When `data_dir.mode == "fallback"`, the GUI displays a modal dialog immediately before showing the main window:

```text
+-------------------------------------------------------------------+
|  Portable Storage Write-Protected                                 |
+-------------------------------------------------------------------+
|  Clip Renamer cannot write to your portable data folder:          |
|  D:\Tools\ClipRenamer\ClipRenamerData                             |
|                                                                   |
|  The location is read-only or write-protected.                    |
|                                                                   |
|  To prevent data loss, you can continue using standard local      |
|  storage at:                                                      |
|  C:\Users\VampDued\AppData\Roaming\ClipRenamer                    |
|                                                                   |
|  Note: Changes made in this session will NOT be saved to your     |
|  portable drive.                                                  |
|                                                                   |
|                   [ Continue to App ]   [ Quit ]                  |
+-------------------------------------------------------------------+
```
- Clicking **`Continue to App`**: Proceeds with startup using `%APPDATA%\ClipRenamer`.
- Clicking **`Quit`**: Calls `sys.exit(0)`, terminating immediately without writing any files or registry entries to the host PC.

---

### 7. Packaging Automation (`scripts/build_exe.py`)

In `scripts/build_exe.py`, when `--onedir` mode is selected:
1. PyInstaller completes directory bundling into `dist/ClipRenamer/`.
2. The script writes `dist/ClipRenamer/portable.txt` containing the standardized documentation header:
   ```text
   Clip Renamer portable mode

   While this file sits next to ClipRenamer.exe, Clip Renamer keeps its operational
   database, settings, TMDB offline cache, poster artwork, thumbnails, logs, and
   projects in the ClipRenamerData folder beside it, and writes nothing to %APPDATA%
   or %LOCALAPPDATA%. Copy the whole folder to move Clip Renamer with its data.

   Delete this file to use the normal per-user folder instead: %APPDATA%\ClipRenamer.
   If ClipRenamerData cannot be written (for example on a read-only drive or protected
   location), Clip Renamer warns you and falls back to %APPDATA%\ClipRenamer instead.
   ```
3. Logs confirmation: `Generated portable mode marker: dist/ClipRenamer/portable.txt`.

--------------------------------------------------------------------------------

## Alternatives Considered

### Alternative 1: Retain Loose State in Application Root (Status Quo)

*   **Description**: Continue the legacy approach of setting the application binary directory itself as `DataDirectory` whenever portable mode is active, dumping databases, settings, and logs beside `ClipRenamer.exe`.
*   **Pros**:
    *   Requires no directory redirection or new subfolder creation.
    *   Existing portable installations require no migration logic.
*   **Cons**:
    *   Pollutes the application root with ~15 files and subdirectories intermingled with DLLs, Python libraries, and executable binaries.
    *   Upgrading the application (unzipping a newer release over the existing folder) creates severe data loss hazards, as users risk accidentally deleting their database and settings while trying to replace application binaries.
*   **Reason for Rejection**: Mixing binary executables with dynamic user data violates fundamental separation of concerns and creates persistent data loss risks during application updates.

---

### Alternative 2: Fail Closed on Read-Only Media (No Fallback)

*   **Description**: When portable storage cannot be created or written to (e.g. read-only flash drive, burned optical disc, or un-elevated `Program Files`), display an unrecoverable error dialog and terminate immediately without falling back to `%APPDATA%`.
*   **Pros**:
    *   Guarantees zero writes to the host machine's `%APPDATA%` under any circumstance.
    *   Completely eliminates accidental host storage pollution.
*   **Cons**:
    *   Completely breaks usability when running from read-only media or locked-down corporate workstations. Users who simply want to inspect files, format filenames, or preview rename plans are locked out.
*   **Reason for Rejection**: Complete execution failure is unnecessarily punitive when an interactive modal prompt can empower the user to consciously decide between proceeding with local host storage or safely quitting.

---

### Alternative 3: Silent Automatic Fallback to `%APPDATA%` (No User Prompt)

*   **Description**: When portable storage is read-only, automatically redirect to `%APPDATA%\ClipRenamer` without prompting, writing an informational entry to `app.log`.
*   **Pros**:
    *   Eliminates modal startup interruptions.
    *   The application always opens smoothly regardless of media write permissions.
*   **Cons**:
    *   Creates a dangerous cognitive trap. Users believe their database records, rename histories, and settings are being saved to their portable flash drive, only to discover later that all their work was left behind on a foreign machine's `%APPDATA%`.
    *   Causes unintended privacy and data leakage on shared or public computers.
*   **Reason for Rejection**: Silent storage redirection creates phantom data loss and privacy violations. User confirmation before writing to host storage is non-negotiable.

---

### Alternative 4: Storing Plaintext Credentials in `ClipRenamerData/`

*   **Description**: Write the user's TMDB API bearer token into `ClipRenamerData/settings.json` or a `credentials.json` sidecar to achieve 100% cross-machine credential portability.
*   **Pros**:
    *   Maximum zero-configuration convenience: moving the USB drive to a new computer never prompts for a TMDB token.
*   **Cons**:
    *   Severe security vulnerability. If the portable drive is lost, misplaced, or borrowed, the user's TMDB API token is exposed in plaintext.
*   **Reason for Rejection**: Violates the core credential isolation rule established in `AGENTS.md` and `tmdb.py`. Operating system keyrings (DPAPI / Windows Credential Manager) must remain the sole authority for token storage, requiring a one-time entry per physical machine.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### 1. File Touchpoint Matrix

| File Path | Action | Rationale |
|---|---|---|
| `data_directory.py` | Modify | Core headless module: introduce `PORTABLE_MARKER_TXT` and `PORTABLE_DATA_DIRNAME`, update `DataDirectory` dataclass with `mode` and fallback metadata, implement canary probe `_test_directory_writable()`, update `resolve_data_dir()`, expand `LEGACY_ARTEFACTS`, and enforce atomic SQLite tuple migration in `migrate_legacy_data()`. |
| `rename_app.py` | Modify | Presentation layer: detect `data_dir.mode == "fallback"` in `main()` / startup sequence, present interactive modal prompt (`[ Continue to App ]` / `[ Quit ]`), display storage mode indicator in GUI, and surface subtle status bar toast when legacy root files are migrated. |
| `cli/__main__.py` | Modify | Headless CLI: ensure fallback warning is logged to `sys.stderr` when `data_dir.mode == "fallback"` without corrupting JSON standard output. |
| `clip_mcp/server.py` | Modify | MCP server: ensure fallback warning is logged strictly via `logger.warning` when `data_dir.mode == "fallback"`, protecting stdio JSON-RPC transport. |
| `scripts/build_exe.py` | Modify | Build tooling: automatically emit `dist/ClipRenamer/portable.txt` with standardized self-documenting header when `--onedir` packaging is invoked. |
| `docs/build-and-smoke.md` | Modify | Documentation: update build notes and smoke test instructions to reflect automated `portable.txt` generation and `ClipRenamerData/` subfolder structure. |
| `tests/test_data_directory.py` | Modify | Automated tests: add unit test coverage for `portable.txt` resolution, legacy marker compatibility, writeability canary probing, read-only fallback, and atomic SQLite tuple migration. |

---

### 2. Step-by-Step Implementation Sequence

#### Step 1: Headless Core Updates (`data_directory.py`)
- Define new constants:
  - `PORTABLE_MARKER_TXT = "portable.txt"`
  - `LEGACY_PORTABLE_MARKER = "clip-renamer.portable"`
  - `PORTABLE_DATA_DIRNAME = "ClipRenamerData"`
- Update `DataDirectory` dataclass:
  - Add attributes: `mode: str = "default"`, `fallback_reason: Optional[str] = None`, `original_target: Optional[Path] = None`.
  - Normalise `original_target` in `__post_init__` when present.
- Author canary writeability probe:
  - `def _test_directory_writable(target: Path) -> bool:`
  - Safely attempts directory creation (`target.mkdir(parents=True, exist_ok=True)`), writes a temporary canary file (`.write_test_<pid>_<uuid>`), unlinks it, and catches `(OSError, PermissionError)`.
- Update `resolve_data_dir()`:
  - Check `(directory / PORTABLE_MARKER_TXT).exists()` or `(directory / LEGACY_PORTABLE_MARKER).exists()`.
  - If present:
    - Candidate target = `directory / PORTABLE_DATA_DIRNAME`.
    - If `_test_directory_writable(candidate)` is `True`: return `DataDirectory(candidate, mode="portable")`.
    - Else: log warning, return `DataDirectory(default_root(environment), mode="fallback", fallback_reason="read_only_storage", original_target=candidate)`.
- Expand `LEGACY_ARTEFACTS`:
  - Include: `"thumbnails"`, `"projects"`, `"plans"`, `"allowlist.json"`, `"recovery.crproj"`, `"tmdb_cache.db-wal"`, `"tmdb_cache.db-shm"`.
- Harden `migrate_legacy_data()`:
  - Group `clip_renamer.db`, `clip_renamer.db-wal`, and `clip_renamer.db-shm` as an atomic tuple.
  - If any member is locked or fails to move, log a warning and skip the entire database tuple.
  - Return moved path list.

#### Step 2: Presentation Layer & Interactive Fallback (`rename_app.py`)
- In `rename_app.py` startup sequence:
  - Inspect `data_dir.mode`.
  - If `data_dir.mode == "fallback"`:
    - Construct `QMessageBox` warning dialog:
      - Title: `"Portable Storage Write-Protected"`
      - Text: Detailed explanation indicating `data_dir.original_target` is read-only, and that running will use `%APPDATA%\ClipRenamer`.
      - Buttons: `QMessageBox.StandardButton.Ok` (labeled `"Continue to App"`) and `QMessageBox.StandardButton.Cancel` (labeled `"Quit"`).
    - If user clicks `"Quit"`: execute `sys.exit(0)` immediately.
- In `setup_ui()` / `statusBar()`:
  - If `data_dir.mode == "fallback"`: show transient warning in status bar.
  - If `migrated_files`: show transient notification: `f"Migrated {len(migrated_files)} legacy files into ClipRenamerData/"`.
  - In Help > About dialog: display the active storage mode (`Portable` vs `Default` vs `Fallback`) and resolved directory path.

#### Step 3: Headless CLI & MCP Integration (`cli/`, `clip_mcp/`)
- In `cli/__main__.py`:
  - When initializing control plane, if `data_dir.mode == "fallback"`, write warning banner to `sys.stderr` so script pipelines are informed without breaking stdout JSON parser.
- In `clip_mcp/server.py`:
  - Log warning via `logger.warning()` when `data_dir.mode == "fallback"`, ensuring stdio JSON-RPC stream remains clean.

#### Step 4: Packaging Automation (`scripts/build_exe.py`)
- In `scripts/build_exe.py`:
  - When `build_mode == "onedir"`:
    - Target `dist/ClipRenamer/portable.txt`.
    - Write standardized multi-line documentation text explaining portable mode mechanics and how to revert.
    - Print status: `Generated portable mode marker: dist/ClipRenamer/portable.txt`.
- In `docs/build-and-smoke.md`:
  - Update Section 1 release note to clarify that `--onedir` builds automatically include `portable.txt`.
  - Update smoke testing checklist to verify `ClipRenamerData/` creation.

#### Step 5: Test Suite Verification (`tests/test_data_directory.py`)
- Author unit tests in `tests/test_data_directory.py`:
  - `test_resolve_data_dir_portable_txt`: Verifies `portable.txt` resolves to `ClipRenamerData/` with `mode="portable"`.
  - `test_resolve_data_dir_legacy_portable_marker`: Verifies `clip-renamer.portable` resolves to `ClipRenamerData/`.
  - `test_resolve_data_dir_marker_precedence`: Verifies `portable.txt` takes precedence if both exist.
  - `test_canary_write_probe_detects_readonly`: Mocks write failure; asserts fallback to `default_root()` with `mode="fallback"`.
  - `test_migrate_legacy_data_moves_root_files_to_subfolder`: Creates dummy root artefacts; verifies clean migration into `ClipRenamerData/` and unlinking from root.
  - `test_migrate_legacy_data_atomic_sqlite_tuple`: Verifies WAL/SHM files are handled atomically with the main database.
- Execute validation commands:
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run pytest tests/test_data_directory.py`
  - `uv run pytest tests/test_layout.py tests/test_settings_store.py`





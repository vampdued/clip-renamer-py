# PhotoCraft-Style Portable Mode (`portable.txt` & `ClipRenamerData/`)

*   **Author:** Clip Renamer Core Team & Antigravity
*   **Status:** Approved
*   **Date:** 2026-11-07

---

## Overview

This feature redesigns Clip Renamer's portable runtime storage architecture by adopting PhotoCraft's storage model.

The model introduces a self-documenting `portable.txt` marker file beside the executable while retaining compatibility with legacy `clip-renamer.portable`. Persistent state is isolated in a `ClipRenamerData/` subfolder. If portable storage is read-only, a writeability test redirects storage to `%APPDATA%\ClipRenamer` and prompts the user before writing any files. On initial launch, existing root files migrate to `ClipRenamerData/`. Directory builds (`scripts/build_exe.py --onedir`) generate `portable.txt` automatically.

---

## The Problem

Clip Renamer previously supported portable mode by checking for an empty `clip-renamer.portable` marker file beside the application executable. While functional for single-folder execution, this legacy implementation exhibits four limitations:

1. **Intermingled Binaries and State:** When `clip-renamer.portable` is detected, `resolve_data_dir()` sets the executable's containing directory directly as the `DataDirectory` root. Consequently, runtime databases (`clip_renamer.db`, `tmdb_cache.db`), temporary SQLite WAL/SHM files, settings (`settings.json`), logs (`app.log`), lockfiles (`gui.lock`), and cache directories (`thumbnails/`, `projects/`, `plans/`) are stored in the root directory alongside application binaries (`ClipRenamer.exe`, PySide6 DLLs, and Python runtime files).
2. **Upgrade Hazards & Data Loss Risk:** When users download a new release archive and unpack it over their existing portable folder to upgrade, they risk accidentally overwriting or deleting their operational database, codebook, and settings while attempting to replace application binaries.
3. **Windows File Extension Confusion:** Under default Windows Explorer settings, "Hide extensions for known file types" is enabled. Users attempting to create a marker file named `clip-renamer.portable` frequently create `clip-renamer.portable.txt`, which fails to activate portable mode.
4. **Startup Crashes on Read-Only Media:** If the application is launched from a write-protected USB drive, an optical disc (CD/DVD), or a protected system directory (such as `C:\Program Files` without administrative elevation), attempting to initialize SQLite databases, write logs, or acquire `QLockFile` locks fails immediately with unhandled `OSError` and `sqlite3.OperationalError` exceptions, causing the application to crash on startup.

---

## Goals

*   **G1 — Self-Documenting Marker (`portable.txt`):** Standardize on `portable.txt` as the primary portable marker, pre-populated with a self-documenting guide explaining how portable mode functions and how deleting the file reverts to standard `%APPDATA%` storage.
*   **G2 — Backwards-Compatible Marker Alias:** Retain recognition of `clip-renamer.portable` to maintain compatibility with existing installations and scripts.
*   **G3 — Dedicated State Subfolder (`ClipRenamerData/`):** Encapsulate all persistent databases, settings, caches, projects, and logs inside a dedicated `ClipRenamerData/` directory beside the executable, maintaining strict separation between application binaries and user data.
*   **G4 — Writeability Probe:** Execute a lightweight writeability probe (`_test_directory_writable()`) before initializing logging, SQLite, or lockfiles to detect write-protected media or insufficient permissions.
*   **G5 — Graceful Fallback with User Consent:** When portable storage cannot be written, redirect `root` to standard per-user storage (`%APPDATA%\ClipRenamer` on Windows) while tagging the `DataDirectory` with `mode="fallback"`. In interactive GUI mode, surface a modal alert offering `[ Continue to App ]` or `[ Quit ]` before touching host storage; in headless CLI and MCP modes, fail closed with an explicit error to prevent unconfirmed state leakage onto host storage.
*   **G6 — Atomic Legacy Root Migration:** Automatically migrate existing loose databases, settings, and cache directories from the application root into `ClipRenamerData/` on first start, ensuring database files (`db`, `-wal`, `-shm`) are handled as an atomic tuple with pre-flight lock checks and rollback on failure.
*   **G7 — Automated Packaging:** Update `scripts/build_exe.py` so running with `--onedir` automatically emits `dist/ClipRenamer/portable.txt`.

---

## Non-Goals

*   **Non-Goal 1 — Keyring Credential Portability:** TMDB bearer tokens remain securely stored in the host machine's OS Keyring (Windows Credential Manager / DPAPI), preventing plaintext credential exposure on removable media.
*   **Non-Goal 2 — Bidirectional Cross-Directory Sync:** The application does not synchronize data between `ClipRenamerData/` and `%APPDATA%\ClipRenamer`; it operates strictly out of the active data directory.
*   **Non-Goal 3 — Changing Default Build Mode in Phase 1:** `scripts/build_exe.py` continues to default to `--onefile` until the release pipeline transitions to onedir.

---

## Open Questions

*   **Question 1 (Fallback Dialog Options):** When read-only fallback occurs in the GUI, should the dialog provide a "Quit" option in addition to "Continue"?  
    *Resolution:* Yes. Providing an explicit `[ Quit ]` button enables users running from a read-only USB who do not want their changes left on the host PC's `%APPDATA%` to safely abort.
*   **Question 2 (Migration Notification):** How should the user be informed when existing loose files are migrated into `ClipRenamerData/`?  
    *Resolution:* Silent migration with an informational log entry and a transient status bar message (*"Legacy portable files moved into ClipRenamerData/"*) to avoid interrupting startup with modal dialogs.

---

## Critical User Journeys (CUJs)

### CUJ 1: Initial Portable Execution
*   **Given**: A user extracts a `--onedir` build archive containing `ClipRenamer.exe` and `portable.txt`.
*   **When**: The user runs `ClipRenamer.exe`.
*   **Then**: The app detects `portable.txt`, verifies writeability, creates `ClipRenamerData/` beside the executable, and initializes all databases, settings, and logs within that subfolder. No application state is written to the root directory or host `%APPDATA%`.

### CUJ 2: Launching from Write-Protected USB Media
*   **Given**: A user launches `ClipRenamer.exe` from a read-only USB drive where `portable.txt` is present.
*   **When**: The startup sequence constructs `QApplication` in memory and executes the write probe against `ClipRenamerData/`.
*   **Then**: The write probe fails; `DataDirectory` is tagged as `mode="fallback"` with `root` pointing to `%APPDATA%\ClipRenamer`. Before calling `.ensure()`, creating lockfiles, or running legacy migration, the GUI displays a modal dialog giving the choice to `[ Continue to App ]` or `[ Quit ]`.
    - If `[ Quit ]`: Terminates immediately (`sys.exit(0)`) with zero files written to host `%APPDATA%`.
    - If `[ Continue to App ]`: Proceeds using `%APPDATA%\ClipRenamer`, skipping legacy migration to prevent partial cross-volume file moves.

### CUJ 3: Upgrading Existing Portable Installation
*   **Given**: An existing portable install has `clip_renamer.db`, `settings.json`, and `thumbnails/` located in the root directory alongside `clip-renamer.portable`.
*   **When**: The user runs the updated application executable.
*   **Then**: `resolve_data_dir()` resolves `ClipRenamerData/`. `migrate_legacy_data()` verifies file locks and moves the loose database tuple, settings, and directories into `ClipRenamerData/`. The application opens with history and configuration preserved.

### CUJ 4: Reverting to Standard Host Storage
*   **Given**: A user has been running in portable mode and wishes to switch back to standard Windows user profile storage.
*   **When**: The user deletes or renames `portable.txt` and relaunches `ClipRenamer.exe`.
*   **Then**: The app detects no portable marker and resolves to `%APPDATA%\ClipRenamer`.

---

## Architecture

### 1. Architectural Invariant: Headless Core & Presentation Decoupling

`data_directory.py` is a headless module and must not import PySide6, Qt GUI classes, or display modal dialogs.

Path resolution, write probing, and fallback redirection are handled purely within headless Python. When fallback occurs, `DataDirectory` captures the operational context via immutable dataclass attributes (`mode`, `original_target`). The application entrypoint (`rename_app.py`) evaluates these attributes and manages interactive dialog presentation, while headless surfaces (`cli/` and `clip_mcp/`) fail closed on unwritable portable storage to prevent unconfirmed data leakage.

```mermaid
flowchart TD
    subgraph HeadlessCore["Headless Core (data_directory.py)"]
        Resolve["resolve_data_dir()"]
        CheckMarkers{"portable.txt or clip-renamer.portable?"}
        ProbeWrite{"_test_directory_writable() (Write Probe)"}
        ReturnPortable["DataDirectory(mode='portable', root=ClipRenamerData)"]
        ReturnFallback["DataDirectory(mode='fallback', root=%APPDATA%, original_target=ClipRenamerData)"]
        ReturnDefault["DataDirectory(mode='default', root=%APPDATA%)"]

        Resolve --> CheckMarkers
        CheckMarkers -->|Yes| ProbeWrite
        CheckMarkers -->|No| ReturnDefault
        ProbeWrite -->|Writable| ReturnPortable
        ProbeWrite -->|"Read-Only / Error"| ReturnFallback
    end

    subgraph Consumers["Application Surfaces"]
        GUI["rename_app.py (PySide6 GUI)"]
        CLI["cli/__main__.py (Argparse CLI)"]
        MCP["clip_mcp/server.py (MCP Server)"]
        FallbackDialog["QMessageBox Prompt: [ Continue to App ] or [ Quit ]"]
        CLIError["Exit Code 2 (Safety Refusal)"]
        MCPError["Refuse Request (Safety Error)"]
    end

    ReturnPortable --> GUI
    ReturnPortable --> CLI
    ReturnPortable --> MCP

    ReturnFallback --> GUI
    ReturnFallback --> CLI
    ReturnFallback --> MCP

    GUI -.->|mode == 'fallback'| FallbackDialog
    CLI -.->|mode == 'fallback'| CLIError
    MCP -.->|mode == 'fallback'| MCPError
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

The resolution logic in `resolve_data_dir()` follows a four-stage sequence:

1. **CLI Flag Overrides:**
   - `--data-dir <path>` or `--data-dir=<path>`
   - Returns `DataDirectory(explicit_path, mode="flag")`.
2. **Environment Variable Override:**
   - `CLIP_RENAMER_DATA_DIR`
   - Returns `DataDirectory(env_path, mode="env")`.
3. **Portable Marker Detection:**
   - Evaluates `(app_dir / "portable.txt").is_file()`, followed by legacy `(app_dir / "clip-renamer.portable").is_file()`.
   - If either file exists:
     - Candidate path is `app_dir / "ClipRenamerData"`.
     - Executes writeability probe `_test_directory_writable(candidate)`.
     - If **writable**: Returns `DataDirectory(candidate, mode="portable")`.
     - If **not writable**: Logs warning and returns:
       ```python
       DataDirectory(
           root=default_root(environment),
           mode="fallback",
           original_target=candidate,
       )
       ```
4. **Per-User Default Storage:**
   - Windows: `%APPDATA%\ClipRenamer`
   - macOS: `~/Library/Application Support/ClipRenamer`
   - Linux: `~/.local/share/clip-renamer`
   - Returns `DataDirectory(default_root, mode="default")`.

`PORTABLE_MARKER = "clip-renamer.portable"` is retained as a compatibility alias.

---

### 4. Reliable Writeability Probe on Windows

Standard POSIX `os.access(path, os.W_OK)` does not reliably report Windows write permissions on write-protected volumes, optical media, or restricted ACLs; it frequently returns `True` when subsequent write calls raise `PermissionError`.

The write probe performs a live filesystem trial with safe cleanup handling:

```python
def _test_directory_writable(target: Path) -> bool:
    """Test whether target directory can be created and written to."""
    test_file: Optional[Path] = None
    try:
        target.mkdir(parents=True, exist_ok=True)
        test_file = target / f".write_test_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        test_file.write_text("probe", encoding="utf-8")
        return True
    except (OSError, PermissionError):
        return False
    finally:
        if test_file is not None and test_file.exists():
            try:
                test_file.unlink(missing_ok=True)
            except OSError:
                # On Windows, real-time antivirus scanners may hold a transient read lock;
                # inability to immediately unlink does not negate verified write capability.
                pass
```

This validates write permissions against filesystem ACLs and removes test files upon completion.

---

### 5. Atomic Legacy Migration to `ClipRenamerData/`

Existing portable installations contain database and settings files sitting directly in `application_dir()`. `migrate_legacy_data()` incorporates three critical safety enhancements:

1. **Expanded Target Artefacts:**
   `LEGACY_ARTEFACTS` is updated to include all application artefacts:
   - Databases & WAL/SHM: `clip_renamer.db`, `clip_renamer.db-wal`, `clip_renamer.db-shm`, `tmdb_cache.db`, `tmdb_cache.db-wal`, `tmdb_cache.db-shm`.
   - Settings & Security: `settings.json`, `allowlist.json`.
   - Logs & Histories: `app.log`, `rename_history.json`.
   - Directories: `thumbnails/`, `.thumbnails/`, `tmdb_photos/`, `projects/`, `plans/`.
2. **Atomic SQLite Tuple Handling & Rollback:**
   Moving SQLite databases in WAL mode requires moving `.db`, `.db-wal`, and `.db-shm` together. `migrate_legacy_data()` enforces atomic tuple handling for both `clip_renamer.db` and `tmdb_cache.db`:
   - If any member of a database tuple already exists in `target.root`, the entire tuple is skipped.
   - **Pre-flight accessibility check:** Before moving any file in a database tuple, the system verifies that all existing members can be opened for read-write (`open(src, "r+b")`). If any member is locked, the entire tuple is skipped.
   - **Rollback on partial move failure:** If an error occurs while moving any member of a tuple, all already-moved members of that tuple are immediately moved back to the source directory before logging the warning.
3. **Fallback Mode Isolation:**
   When `data_dir.mode == "fallback"`, `migrate_legacy_data()` is **skipped entirely**. This prevents cross-volume file copies from read-only media that would fail on source deletion and leave desynchronized duplicate files on the host PC.

---

### 6. Interactive Fallback Prompt in `rename_app.py`

When launching the GUI and `data_dir.mode == "fallback"`, `rename_app.py:main` strictly follows this startup sequence:

1. **Construct `QApplication` in Memory:**
   `app = QApplication(_qt_argv([program] + args))` is constructed before inspecting fallback or creating any widgets.
2. **Pre-Consent Modal Prompt:**
   If `data_dir.mode == "fallback"`, the application immediately displays a modal `QMessageBox` before calling `data_dir.ensure()`, acquiring single-instance locks, or running legacy migrations:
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
   |  %APPDATA%\ClipRenamer                                            |
   |                                                                   |
   |  Note: Changes made in this session will NOT be saved to your     |
   |  portable drive.                                                  |
   |                                                                   |
   |                   [ Continue to App ]   [ Quit ]                  |
   +-------------------------------------------------------------------+
   ```
   Button setup uses standard roles:
   ```python
   box.addButton("Continue to App", QMessageBox.ButtonRole.AcceptRole)
   box.addButton("Quit", QMessageBox.ButtonRole.RejectRole)
   ```
3. **Execution Decision:**
   - **Quit:** Calls `sys.exit(0)` immediately. No directory is created on `%APPDATA%`, no lockfile is written, and no files are moved.
   - **Continue to App:** Calls `data_dir.ensure()`, acquires `gui.lock`, skips legacy migration, and opens the main window.
4. **Headless / Offscreen Safety:**
   If `os.environ.get("QT_QPA_PLATFORM") == "offscreen"`, modal dialog execution is bypassed to prevent blocking test suites.

---

### 7. Packaging Automation (`scripts/build_exe.py`)

In `scripts/build_exe.py`, when `--onedir` mode is selected:
1. PyInstaller completes directory bundling into `dist/ClipRenamer/`.
2. The script writes `dist/ClipRenamer/portable.txt` using the canonical `PORTABLE_TEXT_CONTENT` constant defined in `data_directory.py`:
   ```text
   Clip Renamer portable mode

   While this file sits next to ClipRenamer.exe, Clip Renamer keeps its operational
   database, settings, TMDB offline cache, poster artwork, thumbnails, logs, and
   projects in the ClipRenamerData folder beside it, and writes nothing to %APPDATA%.
   Copy the whole folder to move Clip Renamer with its data.

   Delete this file to use the normal per-user folder instead: %APPDATA%\ClipRenamer.
   If ClipRenamerData cannot be written (for example on a read-only drive or protected
   location), Clip Renamer warns you and falls back to %APPDATA%\ClipRenamer instead.
   ```
3. Scopes instance registration: When `data_dir.mode == "portable"`, `instance_registry.py` scopes instance records to `data_dir.file("instances")` rather than `default_root() / "instances"`.
4. Logs confirmation: `Generated portable mode marker: dist/ClipRenamer/portable.txt`.

---

## Alternatives Considered

### Alternative 1: Retain Loose State in Application Root (Status Quo)

*   **Description**: Continue setting the application binary directory itself as `DataDirectory` whenever portable mode is active, storing databases, settings, and logs beside `ClipRenamer.exe`.
*   **Pros**:
    *   Requires no directory redirection or new subfolder creation.
    *   Existing portable installations require no migration logic.
*   **Cons**:
    *   Populates the root directory with runtime files intermingled with DLLs, Python libraries, and executable binaries.
    *   Upgrading the application creates data loss hazards, as users risk accidentally deleting their database and settings while attempting to replace application binaries.
*   **Reason for Rejection**: Intermingling binary executables with dynamic user data violates separation of concerns and creates data loss risks during application updates.

---

### Alternative 2: Fail Closed on Read-Only Media (No Fallback)

*   **Description**: When portable storage cannot be created or written to, terminate immediately without falling back to `%APPDATA%`.
*   **Pros**:
    *   Guarantees zero writes to host storage under any circumstance.
*   **Cons**:
    *   Prevents execution on read-only media or restricted environments, blocking legitimate read-only inspection workflows (probing media or previewing rename plans).
*   **Reason for Rejection**: Immediate termination prevents legitimate read-only inspection workflows. Presenting an interactive prompt allows the user to choose host storage fallback or terminate execution.

---

### Alternative 3: Silent Automatic Fallback to `%APPDATA%` (No User Prompt)

*   **Description**: When portable storage is read-only, automatically redirect to `%APPDATA%\ClipRenamer` without prompting.
*   **Pros**:
    *   Eliminates modal startup interruptions.
*   **Cons**:
    *   Misleads users regarding data location: records and settings are stored on the host system rather than the portable drive.
    *   Leaves state on shared or public workstations.
*   **Reason for Rejection**: Silent storage redirection risks leaving sensitive state on host machines without explicit user consent.

---

### Alternative 4: Storing Plaintext Credentials in `ClipRenamerData/`

*   **Description**: Write the TMDB API bearer token to `ClipRenamerData/settings.json` or a `credentials.json` sidecar to support cross-machine portability.
*   **Pros**:
    *   Eliminates per-machine token entry when moving portable storage.
*   **Cons**:
    *   Security risk: stores bearer tokens in plaintext on removable media.
*   **Reason for Rejection**: Operating system keyrings (DPAPI / Windows Credential Manager) must remain the sole authority for token storage, requiring a one-time entry per physical machine.

---

## Detailed Implementation Plan

### 1. File Touchpoint Matrix

| File Path | Action | Rationale |
|---|---|---|
| `data_directory.py` | Modify | Core headless module: introduce `PORTABLE_MARKER_TXT`, `LEGACY_PORTABLE_MARKER`, `PORTABLE_DATA_DIRNAME`, and canonical `PORTABLE_TEXT_CONTENT`; update `DataDirectory` dataclass with `mode` and `original_target`; implement robust canary probe `_test_directory_writable()`; update `resolve_data_dir()`; expand `LEGACY_ARTEFACTS`; enforce atomic SQLite tuple migration with pre-flight check and rollback in `migrate_legacy_data()`. |
| `instance_registry.py` | Modify | Scope instance registration directory to `data_dir.file("instances")` when `data_dir.mode == "portable"`. |
| `rename_app.py` | Modify | Presentation layer: restructure `main()` to initialize `QApplication` first, evaluate fallback status before `.ensure()` or lock acquisition, present modal `QMessageBox` (`[ Continue to App ]` / `[ Quit ]`), pass `migrated_count` to `ClipRenamerApp`, and show transient status bar notification. |
| `ui/dialogs/about_dialog.py` | Modify | Update `AboutDialog.__init__` to accept `storage_mode: str` and `data_dir_path: str`, adding key-value rows to the info card. |
| `cli/__main__.py` | Modify | Headless CLI: fail closed with exit code 2 and structured JSON error on `sys.stderr` when `data_dir.mode == "fallback"`. |
| `clip_mcp/server.py` | Modify | MCP server: import `logging`, initialize `logger = logging.getLogger(__name__)`, and refuse mutating requests with error when `data_dir.mode == "fallback"`. |
| `scripts/build_exe.py` | Modify | Build tooling: automatically emit `dist/ClipRenamer/portable.txt` using `PORTABLE_TEXT_CONTENT` when `--onedir` packaging is invoked. |
| `docs/build-and-smoke.md` | Modify | Documentation: update build notes and smoke test instructions to reflect automated `portable.txt` generation and `ClipRenamerData/` subfolder structure. |
| `tests/test_data_directory.py` | Modify | Automated tests: update `test_marker_beside_application_means_portable` to assert `ClipRenamerData/`; add tests for `portable.txt` resolution, legacy marker compatibility, writeability probe robustness, read-only fallback, and atomic SQLite tuple migration. |

---

### 2. Step-by-Step Implementation Sequence

#### Step 1: Headless Core Updates (`data_directory.py`, `instance_registry.py`)
- In `data_directory.py`:
  - Add `import uuid`.
  - Define new constants:
    - `PORTABLE_MARKER_TXT = "portable.txt"`
    - `LEGACY_PORTABLE_MARKER = "clip-renamer.portable"`
    - `PORTABLE_MARKER = LEGACY_PORTABLE_MARKER`  # Retain backward-compatible alias
    - `PORTABLE_DATA_DIRNAME = "ClipRenamerData"`
    - `PORTABLE_TEXT_CONTENT = "..."`  # Canonical documentation header
  - Update `DataDirectory` dataclass:
    - Attributes: `mode: str = "default"`, `original_target: Optional[Path] = None`.
  - Author robust writeability probe:
    - `_test_directory_writable(target: Path) -> bool` with `try...finally` block and nested `try: test_file.unlink(missing_ok=True) except OSError: pass`.
  - Update `resolve_data_dir()`:
    - Check `(directory / PORTABLE_MARKER_TXT).is_file()` or `(directory / LEGACY_PORTABLE_MARKER).is_file()`.
    - If present: candidate target = `directory / PORTABLE_DATA_DIRNAME`.
    - If `_test_directory_writable(candidate)` is `True`: return `DataDirectory(candidate, mode="portable")`.
    - Else: return `DataDirectory(default_root(environment), mode="fallback", original_target=candidate)`.
    - Pass `mode="flag"` for `_path_from_argv` and `mode="env"` for `ENV_OVERRIDE`.
  - Expand `LEGACY_ARTEFACTS`:
    - Include: `"thumbnails"`, `"projects"`, `"plans"`, `"allowlist.json"`, `"recovery.crproj"`, `"tmdb_cache.db-wal"`, `"tmdb_cache.db-shm"`.
  - Harden `migrate_legacy_data()`:
    - If `target.mode == "fallback"`, return `[]` immediately (never migrate across volumes).
    - Group database tuples: `("clip_renamer.db", "clip_renamer.db-wal", "clip_renamer.db-shm")` and `("tmdb_cache.db", "tmdb_cache.db-wal", "tmdb_cache.db-shm")`.
    - Perform pre-flight accessibility check on all tuple members (`open(..., "r+b")`).
    - If any member fails during sequential move, roll back already-moved members to source.
- In `instance_registry.py`:
  - Scope `registry_dir` to `data_dir.file("instances")` when `data_dir.mode == "portable"`.

#### Step 2: Presentation Layer & Interactive Fallback (`rename_app.py`, `ui/dialogs/about_dialog.py`)
- In `rename_app.py`:
  - Sequence `main()`:
    1. Resolve `data_dir = resolve_data_dir(argv=args)`.
    2. Construct in-memory `app = QApplication(_qt_argv([program] + args))`.
    3. If `data_dir.mode == "fallback"` and `os.environ.get("QT_QPA_PLATFORM") != "offscreen"`:
       - Construct `QMessageBox` with buttons `"Continue to App"` (AcceptRole) and `"Quit"` (RejectRole).
       - If rejected (`Quit`): `return 0` immediately (zero host disk writes).
    4. Call `data_dir.ensure()`.
    5. Acquire `gui_lock = acquire_single_instance_lock(data_dir)`.
    6. If `data_dir.mode != "fallback"`, call `moved = migrate_legacy_data(data_dir, legacy_search_dirs())`.
    7. Pass `migrated_count=len(moved)` to `ClipRenamerApp`.
  - In `ClipRenamerApp`:
    - Accept `migrated_count: int = 0` in `__init__`.
    - In `create_status_bar()`: if `migrated_count > 0`, call `self.statusBar().showMessage(f"Migrated {migrated_count} legacy files into ClipRenamerData/", 5000)`.
    - In `show_about_dialog()`: pass `storage_mode` and `data_dir_path` to `AboutDialog`.
- In `ui/dialogs/about_dialog.py`:
  - Update `AboutDialog.__init__` to accept `storage_mode: str = "Default"` and `data_dir_path: str = ""`.
  - Add `Storage Mode` and `Data Directory` rows to the information grid.

#### Step 3: Headless CLI & MCP Integration (`cli/`, `clip_mcp/`)
- In `cli/__main__.py`:
  - In `main()`: If `cp.data_dir.mode == "fallback"`, emit JSON error to `sys.stderr` (`{"error": {"code": "safety", "message": "Portable data directory is read-only. Fallback to host storage refused."}}`) and exit with code 2.
- In `clip_mcp/server.py`:
  - Add `import logging` and `logger = logging.getLogger(__name__)`.
  - If `data_dir.mode == "fallback"`, log an error and refuse mutation operations.

#### Step 4: Packaging Automation (`scripts/build_exe.py`)
- In `scripts/build_exe.py`:
  - Import `PORTABLE_TEXT_CONTENT` from `data_directory`.
  - When `build_mode == "onedir"`:
    - Target `dist/ClipRenamer/portable.txt`.
    - Write `PORTABLE_TEXT_CONTENT`.
    - Print: `Generated portable mode marker: dist/ClipRenamer/portable.txt`.
- In `docs/build-and-smoke.md`:
  - Update build notes and smoke test instructions to reflect automated `portable.txt` generation and `ClipRenamerData/` subfolder structure.

#### Step 5: Test Suite Alignment & Verification (`tests/test_data_directory.py`)
- In `tests/test_data_directory.py`:
  - Update `test_marker_beside_application_means_portable` to assert `resolved.root == app_dir / "ClipRenamerData"` and `resolved.mode == "portable"`.
  - Add unit tests:
    - `test_resolve_data_dir_portable_txt`: Verifies `portable.txt` resolves to `ClipRenamerData/` with `mode="portable"`.
    - `test_resolve_data_dir_legacy_portable_marker`: Verifies `clip-renamer.portable` resolves to `ClipRenamerData/`.
    - `test_writeability_probe_robustness`: Verifies nested sharing violation handling.
    - `test_read_only_fallback_triggers`: Verifies fallback to `default_root()` with `mode="fallback"`.
    - `test_migrate_legacy_data_atomic_sqlite_tuples`: Verifies pre-flight check and rollback for database tuples.
    - `test_migrate_legacy_data_skipped_on_fallback`: Verifies migration is bypassed when `mode == "fallback"`.
- Run validation suite:
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run pytest tests/test_data_directory.py`
  - `uv run pytest tests/test_layout.py tests/test_settings_store.py`

# PhotoCraft-Style Portable Mode (`portable.txt` & `ClipRenamerData/`)

*   **Author:** Clip Renamer Core Team & Antigravity
*   **Status:** Draft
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

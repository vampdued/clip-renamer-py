# PhotoCraft-Style Portable Mode (`portable.txt` & `ClipRenamerData/`)

* **Author:** Clip Renamer Core Team & Antigravity
* **Date:** 2026-11-07

## Overview

This feature modernizes Clip Renamer's portable runtime architecture by adopting PhotoCraft's battle-tested storage model. 

It replaces the legacy, extensionless `clip-renamer.portable` marker file with a human-readable, self-documenting `portable.txt` marker, encapsulates all runtime state inside a dedicated `ClipRenamerData/` subfolder beside the executable, implements a proactive writeability probe that gracefully falls back to `%APPDATA%\ClipRenamer` if portable storage is read-only, automatically migrates loose root artefacts from existing portable setups on first start, and automatically packages `portable.txt` during `scripts/build_exe.py --onedir` builds.

---

## Analysis

### 1. Root Directory Isolation (`ClipRenamerData/`)
In the legacy implementation, placing `clip-renamer.portable` beside `ClipRenamer.exe` causes `resolve_data_dir()` to set the application's root directory as the data root. As a consequence, persistent databases (`clip_renamer.db`, `tmdb_cache.db`), WAL/SHM indexes, settings, logs, and cache folders are dumped directly beside the application binaries (`ClipRenamer.exe`, PySide6 dynamic libraries, Python runtime). 

Encapsulating state inside a dedicated `ClipRenamerData/` subfolder achieves two essential architectural invariants:
- **Clean Separation of Concerns:** Binaries and user data never mix, preventing accidental deletion of user databases when updating or replacing unzipped application binaries.
- **Single-Folder Portability:** Users can copy or back up their entire data footprint simply by copying `ClipRenamerData/`.

### 2. Ergonomics & Windows Extension Safety (`portable.txt`)
Under default Windows Explorer configurations, known file extensions are hidden. Non-technical users attempting to create `clip-renamer.portable` frequently generate `clip-renamer.portable.txt` by accident, which silently fails to activate portable mode. 

By standardizing on `portable.txt`:
- The file is standard text and double-clicks immediately into Notepad.
- The marker file self-documents its behavior with a built-in guide explaining how portable mode functions and how deleting the file reverts to standard `%APPDATA%` storage.
- Full backwards compatibility is preserved by continuing to accept `clip-renamer.portable` as an alias.

### 3. Read-Only Storage Detection & Defensive Fallback
When launching from write-protected flash drives, optical media (CD/DVD), or a protected system directory (`C:\Program Files` without elevation), attempting to create or open SQLite databases or lockfiles in the application directory raises unhandled `PermissionError` / `OSError` crashes.

The new architecture introduces a reliable canary write probe (`_test_directory_writable()`) on startup. If `ClipRenamerData/` cannot be written:
- **Headless Core (`data_directory.py`):** Remains strictly decoupled from Qt. It tags the resolved `DataDirectory` with `mode="fallback"`, records the `original_target`, and points `root` to `%APPDATA%\ClipRenamer`.
- **Presentation Layer (`rename_app.py`):** In interactive GUI mode, detects `mode == "fallback"` and surfaces a clear alert prompt allowing the user to either continue running with temporary host storage or safely quit without leaving unsaved data.
- **Headless Surfaces (CLI/MCP):** Log a warning to `stderr` or logger without interactive interruption.

### 4. Seamless Legacy Artefact Migration
Users upgrading from previous portable builds will already have loose databases and folders sitting in the application root. `migrate_legacy_data()` is updated to sweep loose files from `application_dir()` into `ClipRenamerData/` on first launch. SQLite database files (`db`, `-wal`, `-shm`) are handled as an atomic tuple to prevent database corruption mid-migration.

### 5. Packaging Automation
`scripts/build_exe.py` is updated so that `--onedir` builds automatically write `dist/ClipRenamer/portable.txt` with default documentation, providing zero-configuration portable distribution out of the box.

---

## Goals vs. Non-Goals

### In-Scope Goals:
* **G1 — Human-Readable Marker:** Recognize `portable.txt` as the primary portable marker, with full backwards-compatible support for `clip-renamer.portable`.
* **G2 — Subfolder Isolation:** Store all runtime state in `ClipRenamerData/` beside the executable when portable mode is active.
* **G3 — Proactive Writeability Canary:** Test writeability of `ClipRenamerData/` at startup to detect read-only drives or permission restrictions before SQLite or log initialization.
* **G4 — Safe Fallback to `%APPDATA%`:** Fall back to `%APPDATA%\ClipRenamer` if the portable target is read-only, with an actionable GUI prompt (Continue or Quit) and headless logging.
* **G5 — Automatic Legacy Migration:** Migrate existing loose artefacts in the application root into `ClipRenamerData/` on first launch.
* **G6 — Build Automation:** Automatically generate `portable.txt` in `scripts/build_exe.py --onedir`.

### Out-of-Scope Non-Goals:
* **Non-Goal 1 — Keyring Token Portability:** TMDB bearer tokens remain securely managed by the OS Credential Keyring, avoiding plain-text credential leaks on portable drives.
* **Non-Goal 2 — Multi-Directory Sync:** The application does not synchronize state between portable storage and `%APPDATA%`; it operates exclusively out of the chosen data directory.
* **Non-Goal 3 — Changing Default Build Mode in Phase 1:** `scripts/build_exe.py` continues to default to `--onefile` until explicitly changed in the release pipeline.

---

## Key Decisions & Staging for Next Steps

1. **Resolution Precedence:**
   - `--data-dir <path>` (Highest)
   - `CLIP_RENAMER_DATA_DIR`
   - `portable.txt` / `clip-renamer.portable` -> `ClipRenamerData/` (with fallback to default if read-only)
   - `%APPDATA%\ClipRenamer` (Default)
2. **Fallback Prompt in GUI:**
   - Offer `[ Continue to App ]` and `[ Quit ]` buttons so users on read-only drives can safely abort without leaving residual data on the host machine.
3. **Migration Notification:**
   - Silent migration with an informational log entry and a subtle status bar message on startup.


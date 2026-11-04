# Single-Instance Live GUI Copilot & Universal MCP Setup

> **Historical design artifact (2026-10-30) — do not follow as spec.** The live-GUI copilot has since been built and changed: the as-built surface is documented in `docs/mcp-live-gui.md`, `docs/mcp-setup.md`, and `docs/mcp-usage-guide.md`. In particular, `working_set.get` was dropped (see `consolidated_review_report.md` TASK-M2) and the registry/dispatcher (`registry.py`, `dispatcher.py`) now govern the CLI/MCP surface.

* **Author:** Antigravity & User
* **Date:** 2026-10-30

## Overview

A unified configuration and bidirectional copilot architecture connecting Clip Renamer Pro's desktop GUI and its Model Context Protocol (MCP) server. It enables AI coding assistants (Antigravity, Claude Desktop, Cursor, OpenCode, VS Code) to configure themselves automatically and act as real-time desktop co-pilots: users drag video files into the GUI table, ask the agent via MCP to enrich movies or resolve actresses, visually verify the live-updated table and syntax preview in the GUI, and either rename manually or direct the agent to execute the rename.

## Analysis

The multi-lens Goldfish stress-test verified the core copilot workflow and identified several critical technical constraints:

### 1. Scope Single-Instance Enforcement Per Data Directory
* Enforcing a single global OS-level instance breaks multi-library setups (e.g. separate data directories for personal vs. archive libraries).
* **Rule**: Scope single-instance execution per `data_dir` root using the existing `_pid_alive` and `instance_registry` checks. When an instance is launched for a directory already open in another window, the secondary launch activates the existing window (`activateWindow()` / `raise_()`) and exits with code 0. Different data directories can run concurrently.

### 2. Qt Main-Thread Marshalling (Blocker Guard)
* In PySide6, UI components (`DSTableWidget`), model items, and `UndoStack` commands are strictly not thread-safe.
* The loopback TCP listener runs on background daemon threads. Mutating GUI table rows or command stacks directly from the socket thread causes segmentation faults or UI corruption.
* **Rule**: All `working_set.update` mutations received by the socket listener must be marshalled to the Qt main thread via queued event dispatch (`QMetaObject.invokeMethod` or Qt custom events) before touching table controllers or the undo stack.
* **Modal Dialog Guard**: If the GUI is displaying a modal dialog (`QMessageBox`, `QFileDialog`), socket threads waiting for main-thread completion must time out after 2000ms and return a clean structured error (`{"error": {"code": "gui_busy", "message": "GUI is currently displaying a modal dialog"}}`) instead of deadlocking.

### 3. Dedicated `working_set.*` Tools vs. Silent Headless Mutation
* Magically redirecting existing headless database tools (`clip.edit`, `clip.enrich`) to in-memory GUI tables when a window is open creates non-deterministic side effects for automated background scripts.
* **Rule**: Keep existing headless tools deterministic. Expose explicit copilot tools:
  * `working_set.list`: Returns rows loaded in the active GUI table (path, clip_id, movie, year, cast, source, dirty status).
  * `working_set.get`: Returns detailed metadata for one or more clips in the active working set.
  * `working_set.update`: Pushes field updates (`title`, `year`, `cast`, `source`, `scene`) to specified clips in the GUI table.
* **Auto-targeting**: When exactly 1 GUI instance is active, `working_set.*` automatically binds to it without requiring `instance_id`. When 0 instances are active, it returns an actionable error directing the user to open the GUI or use headless `clip.*` tools.

### 4. Human-in-the-Loop Conflict Protection & Atomic Undo
* **Focused Field Protection**: If a user is actively typing into an inspector field, the field being edited (`widget.hasFocus()`) is preserved; non-conflicting fields (e.g. cast chips, technical tags) apply automatically.
* **Atomic Session Undo**: Agent batch updates push a single unified `ClipFieldsCommand` onto the GUI's `UndoStack`. Pressing `Ctrl+Z` once reverts the entire agent batch cleanly.
* **Project Dirty & Sidecar Recovery**: Agent updates trigger `project_session.mark_dirty()` and re-arm the 2-second crash-recovery sidecar timer so in-memory agent work is never lost on sudden exit.

### 5. Universal MCP Setup Installer (`cli mcp-setup`)
* Implements a modular `ClientAdapter` registry to auto-detect and configure installed AI clients:
  * Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`)
  * Cursor (`~/.cursor/mcp.json`)
  * OpenCode (`opencode.json`)
  * Google Antigravity (`.agents/mcp_config.json`)
  * VS Code (`.vscode/mcp.json`)
* **Non-destructive merger**: Reads existing JSON configs, inserts or updates the `"clip-renamer"` entry, and preserves all other third-party servers.
* **Absolute path canonicalization**: Injects absolute paths to `uv` and the repository root to prevent relative path / cwd failures in IDE spawners.
* **Self-Test Probe**: Optional `--verify` flag runs a headless stdio handshake (`initialize` and `tools/list`) to prove connection health.

## Goals vs. Non-Goals

### In-Scope Goals
* **Single-Instance Per Data Directory**: Single-process lock per data directory with window focus activation on duplicate launch.
* **Dedicated Working-Set MCP Tools**: `working_set.list`, `working_set.get`, and `working_set.update` with implicit auto-targeting of the live GUI instance.
* **Queued Main-Thread Marshalling**: Thread-safe socket $\leftrightarrow$ GUI bridge with bounded modal timeout.
* **Field-Level Focus Protection**: Guard active user typing during agent pushes.
* **Atomic Session Undo**: Single `Ctrl+Z` reversal of agent batch mutations via `ClipFieldsCommand`.
* **Universal Client Config Installer**: `cli mcp-setup` command with auto-detection, non-destructive JSON merge, absolute path resolution, and handshake self-test.

### Out-of-Scope Non-Goals
* Modifying existing headless tool contracts (`clip.edit`, `clip.enrich`, `execute`).
* Remote or networked multi-user MCP hosting (strictly local stdio / localhost).
* Overwriting non-Clip-Renamer entries in user IDE configs.

## Key Decisions & Staging for Next Steps

* **Stage 1 (Single-Instance Lock & Activation)**: Implement `data_dir`-scoped instance locking in `project_session.py` / `rename_app.py` with window focus activation.
* **Stage 2 (Universal Client Config Installer)**: Implement `cli/mcp_setup.py` with modular adapters for Claude Desktop, Cursor, OpenCode, Antigravity, and VS Code, plus stdio verification.
* **Stage 3 (Bidirectional Working-Set Transport)**: Add `working_set.get` and `working_set.update` endpoints in `snapshot_transport.py` with queued Qt main-thread marshalling, atomic undo, and focus protection.
* **Stage 4 (MCP Server Working-Set Tools)**: Expose `working_set.list`, `working_set.get`, and `working_set.update` in `clip_mcp/server.py` with implicit single-GUI binding.

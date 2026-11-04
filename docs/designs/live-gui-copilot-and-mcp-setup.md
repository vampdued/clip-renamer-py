# Single-Instance Live GUI Copilot & Universal MCP Setup

* **Author:** Antigravity & User
* **Status:** Draft
* **Date:** 2026-10-30

--------------------------------------------------------------------------------

## Overview

Clip Renamer Pro is a desktop batch video renaming application featuring TMDB metadata enrichment, local actress codebooks, and custom naming templates. Alongside its PySide6 desktop GUI, it provides a headless control plane and a Model Context Protocol (MCP) server over stdio.

Currently, MCP mutations execute purely headlessly against disk and SQLite records. When a user has video clips loaded in the desktop GUI table, the in-memory working set does not receive agent updates, preventing real-time visual verification. Furthermore, configuring MCP clients across divergent AI developer tools (Antigravity, Claude Desktop, Cursor, OpenCode, VS Code) requires manual JSON editing that is prone to path errors.

This design introduces a live table synchronization architecture:
1. **Single-Instance GUI Enforcement (Per Data Directory)**: Guarantees deterministic 0-or-1 GUI routing per media library using atomic `QLockFile` exclusivity and existing `instance_registry.py` metadata, eliminating multi-instance window collisions.
2. **Bidirectional In-Memory Working-Set Sync**: Dedicated `working_set.list` and `working_set.update` MCP tools that route through `control_plane.py` to auto-bind to the active GUI window, allowing agents to inspect loaded clips and push metadata updates straight into the table with Qt main-thread event safety.
3. **Session Undo Integration (`Ctrl+Z`)**: Agent batch mutations dispatch as unified `ClipFieldsCommand` transactions on the GUI's `UndoStack`, making copilot edits reversible with a single keystroke.
4. **Universal Client Installer (`cli mcp-setup`)**: Automatically detects installed AI client configurations, non-destructively inserts absolute executable/repo paths, strips JSONC comments/trailing commas, creates `.bak` sidecars, and verifies stdio connection health.

---

## The Problem

### 1. The Headless vs. GUI Disconnect
When organizing video clips, users frequently want a pair-programming workflow: load 50 clips into the GUI table, ask an AI assistant via MCP to *"enrich these movies and resolve performer codes"*, review the syntax-highlighted filename previews in the GUI, and either adjust tricky rows manually or approve the rename. Today, if an agent calls `clip.edit` or `clip.enrich`, those updates write directly to the SQLite database on disk. The active GUI table remains untouched because it holds its working set in memory. The user must manually reload or re-open the project, breaking the interactive loop.

### 2. Multi-Instance Ambiguity
If multiple GUI instances run simultaneously on the same library, an agent cannot know which window or working set the human is inspecting. Previous designs required the agent to query `instances.list`, parse process ports, and pass explicit `instance_id` tokens to every tool call. This created friction and fragile routing.

### 3. Client Setup Complexity & Path Brittleness
Connecting AI developer environments (Claude Desktop, Cursor, OpenCode, VS Code, Antigravity) to `clip_mcp` requires locating configuration files in `%APPDATA%`, `~/.cursor`, or workspace roots. Relative paths (`cwd: "."`, `uv run python`) frequently fail in IDE subprocess environments where the working directory is not the repository root or `PATH` does not include `uv`.

---

## Goals

* **G-1: Deterministic Single-Instance Routing**: Scope single-instance execution per `data_dir` root using atomic `QLockFile`. A second launch for an already-open data directory activates and focuses the existing window (`showNormal()`, `raise_()`, `activateWindow()`) via local loopback IPC and exits cleanly with code 0.
* **G-2: Dedicated Working-Set MCP Seam**: Expose `working_set.list` and `working_set.update` on the MCP server. When exactly one GUI session is active, these tools automatically bind to its live working set without requiring an explicit `instance_id`.
* **G-3: Thread-Safe Qt Main-Thread Marshalling**: All socket-received working-set mutations must marshal to the Qt main thread via queued events before modifying table controllers or models. Bounded deadline with monotonic deadline verification prevents socket deadlocks during modal dialogs or background stalls: the server-side deadline is 5.0s (`snapshot_transport.py` `_handle`), while the `send_working_set_update` client times out at 2000ms — so a GUI application between 2s and 5s can land after the client has timed out; the slot drops work only past the 5.0s server deadline.
* **G-4: Atomic Session Undo Safety**: Agent batch updates to the GUI working set create an atomic `ClipFieldsCommand` on the GUI's `UndoStack`, allowing the user to press `Ctrl+Z` to revert the entire agent operation in a single step.
* **G-5: In-Flight User Focus Protection**: If a user is actively editing a clip in `ClipInspectorPanel`, that clip is preserved from overwrites, and non-conflicting table rows apply cleanly.
* **G-6: Universal Client Config Command**: Implement `uv run python -m cli mcp-setup` supporting Claude Desktop, Cursor, OpenCode, Antigravity, and VS Code, with non-destructive JSON/JSONC merging, `.bak` backup creation, absolute path canonicalization, and an automated `--verify` handshake test.

---

## Non-Goals

* **NG-1: Modifying Existing Headless Tools**: Headless tools (`plan`, `execute`, `undo`, `clip.edit`, `clip.enrich`) remain deterministic against persistent SQLite storage.
* **NG-2: Multi-User or Remote Network Hosting**: The MCP server and GUI loopback transport remain strictly local (stdio and `127.0.0.1` ephemeral sockets). No remote or cloud-hosted multi-tenant protocol is introduced.
* **NG-3: Overwriting Third-Party Configurations**: `cli mcp-setup` will never overwrite, delete, or re-order other MCP servers configured in user client JSON files.
* **NG-4: Replacing SQLite Activity Polling**: The 1-second GUI polling against `ActivityRepository` remains intact for external CLI mutations and multi-process notifications; working-set transport is strictly for in-memory table synchronization.

---

## Open Questions

* **OQ-1: Stale Instance Recovery**: If the GUI process terminates abnormally (e.g. `SIGKILL` or OS power loss), how does the next GUI launch or MCP call handle the stale lockfile and orphaned registration entry?  
  *(Resolution: `QLockFile` detects process termination automatically across platforms. If loopback socket connection to the registered port fails after 1000ms, the secondary process reaps the orphaned registry file, unlocks the stale lockfile, and claims the primary instance).*
* **OQ-2: Multi-Directory Concurrency**: Should launching Clip Renamer with two distinct `--data-dir` paths run two separate instances?  
  *(Resolution: Yes. Scoping single-instance per `data_dir` allows concurrent usage across distinct media libraries while preventing duplicate windows for the same library).*

---

## Critical User Journeys (CUJs)

### CUJ 1: Interactive Table Enrichment Copilot
* **Given**: A user has Clip Renamer Pro open with 25 video files dragged into the table. The files have messy dotted stems (e.g., `Varisu.2023.1080p.mp4`).
* **When**: The user prompts their AI assistant in chat: *"Enrich the movies and performers for the clips currently loaded in the GUI."*
* **Then**: The agent calls `working_set.list` to retrieve the loaded paths, runs resolution/enrichment, and pushes updates via `working_set.update`. The GUI table immediately updates its Movie, Year, Heroines, and New Name preview columns on the main thread, the status bar shows *"Copilot updated 25 clips"*, and the user can press `Ctrl+Z` to revert the entire batch if desired.

### CUJ 2: Automated AI Client Configuration
* **Given**: A developer installs Clip Renamer Pro and wants to use it from Claude Desktop and Cursor.
* **When**: The developer runs `uv run python -m cli mcp-setup`.
* **Then**: The CLI detects installed config paths (`%APPDATA%\Claude\claude_desktop_config.json` and `~/.cursor/mcp.json`), non-destructively merges the `clip-renamer` server block with absolute paths to `uv` and the repository root, creates `.bak` backups, executes a `--verify` stdio handshake probe, and prints `✓ Claude Desktop configured` and `✓ Cursor configured`.

### CUJ 3: Duplicate GUI Launch Window Activation
* **Given**: Clip Renamer Pro is already running and minimized or hidden behind other desktop windows.
* **When**: The user clicks the desktop shortcut or runs `uv run rename_app.py` again.
* **Then**: The secondary process detects the running instance for that `data_dir`, sends an activation signal over the local IPC channel, the primary window raises and focuses on screen, and the secondary process exits immediately with code 0 without creating duplicate locks.

---

## Technical Plan (Architecture)

### 1. System Architecture Overview

```mermaid
flowchart TD
    subgraph Clients["AI Developer Clients"]
        Agent["AI Assistant (Claude, Cursor, Antigravity, OpenCode, VS Code)"]
    end

    subgraph MCP["MCP Subsystem"]
        MCPServer["clip_mcp Server (stdio)"]
    end

    subgraph Core["Core Headless Engines"]
        ControlPlane["control_plane.py (op_working_set_list, op_working_set_update)"]
        InstanceRegistry["instance_registry.py"]
        AppDB[("SQLite WAL Database")]
    end

    subgraph GUI["Desktop GUI Process (Single-Instance via QLockFile)"]
        SnapshotServer["Loopback Transport Listener (127.0.0.1:port)"]
        WorkingSetBridge["_WorkingSetBridge (Qt Main-Thread Signal)"]
        TableController["ClipTableController & DSTableWidget"]
        UndoStack["Session UndoStack (Ctrl+Z)"]
        Inspector["ClipInspectorPanel"]
        ProjectSession["ProjectSession & Crash Sidecar"]
    end

    Agent <-->|JSON-RPC via stdio| MCPServer
    MCPServer -->|Thin Delegation| ControlPlane
    ControlPlane <--> AppDB
    ControlPlane -->|Resolve Active Session| InstanceRegistry

    ControlPlane -->|Loopback TCP: Two-Line Framing| SnapshotServer
    SnapshotServer -->|Auth Verified & Callback| WorkingSetBridge
    WorkingSetBridge -->|Queued Slot with Monotonic Deadline| TableController
    TableController -->|Push Atomic ClipFieldsCommand| UndoStack
    TableController -->|Preserve Focused Clip| Inspector
    TableController -->|Mark Dirty & Arm Sidecar| ProjectSession
```

### 2. Single-Instance Enforcement & Window Activation

Exclusivity is scoped strictly to each unique `data_dir`:

1. **Lock Acquisition via `QLockFile`**:
   - On startup in `rename_app.py`, before constructing `ClipRenamerApp`, the application instantiates:
     ```python
     lock = QLockFile(os.path.join(data_dir.root, "gui.lock"))
     ```
   - If `lock.tryLock(0)` succeeds, the process holds the lock for its lifetime. On normal exit, the lock is released.
2. **Secondary Launch Activation**:
   - If `lock.tryLock(0)` fails, a GUI process is already running for this `data_dir`.
   - The secondary process queries `instance_registry.list_instances()` and filters for an entry matching `os.path.abspath(inst["data_dir"]) == os.path.abspath(data_dir.root)`.
   - If a matching instance is found, it calls `instance_registry.get_instance(instance_id)` to retrieve the loopback port and authentication token.
   - It connects to `127.0.0.1:<port>` and transmits:
     ```text
     <auth_token> activate\n
     ```
   - The primary instance's `SnapshotServer` verifies the token, invokes the registered `on_activate` callback, which queues `main_window.showNormal()`, `main_window.raise_()`, and `main_window.activateWindow()` on the Qt main thread, and returns `{"status": "activated"}\n`.
   - The secondary process receives confirmation and exits immediately with code 0.
3. **Stale Lock Recovery**:
   - If the loopback connection fails (`ConnectionRefusedError` or 1000ms timeout), the previous GUI crashed without cleanly removing its lock.
   - The secondary process removes stale registry entries via `instance_registry.unregister_instance()`, unlocks `lock.removeStaleLockFile()`, acquires the lock as primary, and boots the GUI.

### 3. Bidirectional Working-Set Transport Protocol

`snapshot_transport.py` remains 100% headless stdlib. It is extended to support authenticated activation and working-set operations alongside `snapshot` and `screenshot`.

#### A. Request Protocol & Two-Line Framing
To prevent exceeding `MAX_TOKEN_LINE_BYTES = 256` during batch updates containing 25–50 clips, commands with JSON payloads use a robust two-line framing protocol:

* **Header-Only Commands** (`activate`, `working_set_list`):
  ```text
  <auth_token> activate\n
  <auth_token> working_set_list [optional_json_args]\n
  ```
* **Payload-Bearing Commands** (`working_set_update`):
  ```text
  <auth_token> working_set_update\n
  <json_payload>\n
  ```
  The header line verifies authentication before any payload bytes are consumed. The payload line is read with a bounded 2 MiB limit using `_read_line`.

#### B. Payload Schemas

* **`working_set_list` Input** (Optional):
  ```json
  {
    "paths": ["C:/videos/Varisu.2023.1080p.mp4"]
  }
  ```

* **`working_set_list` Output**:
  ```json
  {
    "instance_id": "pid-epoch",
    "project_path": "C:/path/to/project.crproj",
    "is_dirty": true,
    "total_count": 25,
    "clips": [
      {
        "row_index": 0,
        "path": "C:/videos/Varisu.2023.1080p.mp4",
        "clip_id": "cr_1234567890",
        "movie": "Varisu",
        "year": "2023",
        "heroines": ["Rashmika Mandanna"],
        "source": "WEB-DL",
        "format": "AVC",
        "resolution": "1080p",
        "scene": "",
        "proposed_name": "Varisu.2023.1080p.WEB-DL.AVC.RM0.cr_1234567890.mp4"
      }
    ]
  }
  ```

* **`working_set_update` Input**:
  ```json
  {
    "updates": [
      {
        "clip_id": "cr_1234567890",
        "path": "C:/videos/Varisu.2023.1080p.mp4",
        "movie": "Varisu",
        "year": "2023",
        "heroines": ["Rashmika Mandanna"],
        "source": "WEB-DL",
        "scene": "Opening",
        "tmdb_movie_id": 998877,
        "media_type": "movie",
        "content_type": "movie"
      }
    ],
    "preserve_focused": true
  }
  ```

* **`working_set_update` Output**:
  ```json
  {
    "status": "success",
    "updated_count": 1,
    "preserved_conflicts": [],
    "unmatched_items": [],
    "undo_available": true
  }
  ```

### 4. Qt Main-Thread Event Marshalling & Focus Protection

1. **Headless Layer Boundary (`snapshot_transport.py` vs `rename_app.py`)**:
   `snapshot_transport.py` does not import PySide6. `SnapshotServer` accepts abstract Python callbacks:
   ```python
   # snapshot_transport.py
   server = SnapshotServer(
       get_working_set=provider_get_working_set,
       update_working_set=provider_update_working_set,
       on_activate=provider_on_activate,
   )
   ```
   In `rename_app.py`, `_WorkingSetBridge(QObject)` is instantiated alongside `_ScreenshotBridge` to marshal socket calls to the Qt event loop:
   ```python
   # rename_app.py
   class _WorkingSetBridge(QObject):
       update_requested = Signal(
           list, bool, float, object, object
       )  # updates, preserve_focused, deadline, holder, done event
   ```

2. **Main-Thread Concurrency & Deadlock Protection**:
   - The server thread in `snapshot_transport.py` `_handle` computes `deadline = time.monotonic() + 5.0` and passes it to the GUI bridge; the listener thread waits the remaining time to that deadline. The client (`send_working_set_update`) independently times out at 2000ms.
   - When the Qt main-thread slot executes:
     1. **Modal Dialog Rejection**: Checks `if QApplication.activeModalWidget() is not None:`. If a modal dialog is open, immediately sets error `code: "gui_busy"` and aborts.
     2. **Expiry Deadline Check**: Checks `if time.monotonic() > deadline:`. If the deadline expired while waiting in the event queue, aborts immediately without applying changes. This eliminates "ghost slot execution" after the server deadline has passed (note: the client times out earlier, at 2000ms, so application between 2s and 5s is not prevented by this check).

3. **Clip Matching & Atomic Undo Application**:
   - For each update dictionary, matches in `window.video_files` by `clip_id` first, falling back to normalized `path`. Unmatched items are recorded in `unmatched_items: List[str]`.
   - **Entity-Level Focus Protection**: If `preserve_focused=True` and `window.inspector_panel.is_editing_clip(video)` is true with uncommitted focus, the entire clip is skipped and recorded in `preserved_conflicts: List[str]`. This prevents Frankenstein partial updates across coupled fields (`movie`, `year`, `heroines`).
   - Maps input `"scene"` to `VideoFile.scene_tag`.
   - Converts valid updates to a changes list and delegates directly to existing `window._record_field_changes(changes, label=f"Copilot update ({len(applied)} clips)")`.
   - This encapsulates building `ClipFieldState` before/after snapshots, pushes an atomic `ClipFieldsCommand` onto `window.undo_stack`, refreshes table rows, marks the project dirty, and arms the recovery sidecar.
   - Dispatches an activity feed event to `ActivityRepository` with `actor="copilot"`.
   - Sets the synchronization `threading.Event`.

### 5. Universal Client Configuration Installer (`cli/mcp_setup.py`)

Rather than an over-engineered OOP class hierarchy, a clean declarative schema maps AI developer tools to their configuration paths and server block structures:

```python
CLIENT_SPECS = {
    "claude": {
        "display_name": "Claude Desktop",
        "windows": Path(os.environ.get("APPDATA", "")) / "Claude" / "claude_desktop_config.json",
        "darwin": Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",
        "linux": Path.home() / ".config" / "Claude" / "claude_desktop_config.json",
        "key_path": ("mcpServers",),
        "command_as_list": False,
    },
    "cursor": {
        "display_name": "Cursor",
        "windows": Path.home() / ".cursor" / "mcp.json",
        "darwin": Path.home() / ".cursor" / "mcp.json",
        "linux": Path.home() / ".cursor" / "mcp.json",
        "key_path": ("mcpServers",),
        "command_as_list": False,
    },
    "opencode": {
        "display_name": "OpenCode",
        "workspace_rel": Path("opencode.json"),
        "key_path": ("mcp", "servers"),
        "command_as_list": True,  # ["uv", "run", ...]
    },
    "antigravity": {
        "display_name": "Google Antigravity",
        "workspace_rel": Path(".agents") / "mcp_config.json",
        "key_path": ("mcpServers",),
        "command_as_list": False,
    },
    "vscode": {
        "display_name": "VS Code",
        "workspace_rel": Path(".vscode") / "mcp.json",
        "key_path": ("servers",),
        "command_as_list": False,
    },
}
```

#### Merge and Safety Guarantees:
1. **JSONC Parsing**: Strips `//` single-line comments, `/* */` block comments, and trailing commas before parsing to ensure standard JSON parsing never fails on VS Code or Cursor configs.
2. **Atomic Write & `.bak` Sidecar**: Writes updated configuration to `.tmp`, creates a `.bak` backup copy of the original file, and executes `os.replace` (matching `settings_store.py` conventions).
3. **Dynamic Path Canonicalization**: Resolves the exact absolute path of `uv` on the host machine using `shutil.which("uv")`.
4. **Automated Verification (`--verify`)**: Spawns `uv run --frozen python -m clip_mcp` over stdio, performs JSON-RPC `initialize` handshake, verifies `tools/list` response, and terminates the child process.

### 6. Control Plane Operations & MCP Tool Surface

Per `AGENTS.md`, `clip_mcp` tools are thin wrappers over `control_plane.py`:

1. **Control Plane Operations (`control_plane.py`)**:
   - `op_working_set_list(cp: ControlPlane, paths: Optional[List[str]] = None, instance_id: Optional[str] = None) -> Dict[str, Any]`
   - `op_working_set_update(cp: ControlPlane, updates: List[Dict[str, Any]], preserve_focused: bool = True, instance_id: Optional[str] = None) -> Dict[str, Any]`
   - Both operations are decorated with `@no_data_dir_access`.
   - Both reuse `_resolve_snapshot_entry(cp, instance_id)`:
     - Automatically matches live instances registered for `cp.data_dir.root`.
     - If exactly 1 instance exists, auto-targets it.
     - If 0 instances exist, or the given `instance_id` is unknown/stale, raises `NotFoundError` (code `"not_found"`).
     - If multiple instances exist without an explicit `instance_id`, raises `ControlPlaneError` (code `"ambiguous"`).

2. **MCP Tool Registration (`clip_mcp/server.py`)**:
   - `working_set.list(paths: Optional[List[str]] = None, instance_id: Optional[str] = None)`
   - `working_set.update(updates: List[Dict[str, Any]], preserve_focused: bool = True, instance_id: Optional[str] = None)`
   - Registered tools are generated from `registry.py` entries and route through `dispatcher.dispatch` to `op_working_set_list` / `op_working_set_update` (Phase 2/3 reroute; the ops themselves are unchanged).

---

## Risks & Mitigations

1. **GUI Abnormal Termination / Stale Registry State**:
   * *Risk*: The GUI process terminates via `SIGKILL`, crash, or power loss, leaving orphaned entries in `instance_registry` and an unreleased lockfile.
   * *Mitigation*: `QLockFile` automatically verifies process liveness via OS primitives. Secondary launches that fail loopback socket communication after a 1000ms timeout reap the orphaned registry entry, call `removeStaleLockFile()`, and claim primary ownership.
2. **Main-Thread Deadlock During Modal Dialogs**:
   * *Risk*: An agent sends `working_set.update` while the user is inside a modal dialog (e.g. `ActressManagerDialog`), causing nested event loops to dispatch mutations behind the modal.
   * *Mitigation*: The main-thread slot explicitly inspects `QApplication.activeModalWidget()`. If non-null, the slot immediately rejects the update with error `code: "gui_busy"`.
3. **Ghost Slot Execution on Socket Timeout**:
   * *Risk*: The client times out after 2000ms and returns an error, but the queued Qt slot later executes on an unblocked main thread.
   * *Mitigation*: The request carries a monotonic server deadline (`time.monotonic() + 5.0`, set in `snapshot_transport.py` `_handle`). If that deadline has passed when the slot executes, it drops the operation without modifying state. Note this does not prevent application between the client's 2000ms timeout and the 5.0s server deadline.
4. **Local Socket Security on Multi-User Hosts**:
   * *Risk*: Other local users on a shared OS could send unauthorized working-set mutations to the GUI port.
   * *Mitigation*: Every connection requires transmitting the 32-byte cryptographically secure hexadecimal token (`secrets.token_hex(32)`) generated per session, verified using constant-time comparison (`hmac.compare_digest`).
5. **Config File Corruption via JSONC Syntax**:
   * *Risk*: Rewriting IDE configuration files with non-standard syntax (comments or trailing commas) corrupts user developer settings.
   * *Mitigation*: Pre-processing removes comments and trailing commas before loading. Before saving, an atomic `.bak` copy is written to disk, and the merge updates only the designated `clip-renamer` key.

---

## Alternatives Considered

### Alternative 1: Global Single-Instance Lock Across the Entire OS
* **Pros**: Simpler single named mutex / lockfile (`Global\ClipRenamerLock`).
* **Cons**: Blocks users from running two separate Clip Renamer instances on distinct data directories (e.g. personal library on local SSD vs. archive library on external storage).
* **Reason for Rejection**: Scoping the single-instance lock per `data_dir` root prevents duplicate processes on the same library while allowing multiple libraries to operate concurrently.

### Alternative 2: Implicit Headless Mutation (Silent Table Overwrite in `clip.edit` / `clip.enrich`)
* **Pros**: Avoids adding new `working_set.*` tools to the MCP tool surface.
* **Cons**: Introduces non-deterministic behavior. Headless automated background tasks and batch scripts would silently mutate an open GUI user's in-flight unsaved session whenever a window happens to be open, instead of writing deterministically to SQLite.
* **Reason for Rejection**: A clean separation of concerns is essential. Headless tools (`clip.edit`, `clip.enrich`, `execute`) remain deterministic against persistent storage, while `working_set.*` tools explicitly target live in-memory GUI working sets.

### Alternative 3: Polling SQLite `activity_events` Instead of Live Socket Transport
* **Pros**: Avoids extending the socket transport protocol.
* **Cons**: Introduces a 1-second polling lag. Crucially, transient state (unsaved dropped video files in the table that have not been written to the database, uncommitted edits in inspector fields, and custom table row selections) does *not* exist in SQLite. Polling cannot push changes into in-memory table rows or hook into the GUI's session `UndoStack`.
* **Reason for Rejection**: Direct loopback socket transport with queued main-thread dispatch is required for sub-10ms latency, transient unsaved file support, and session `Ctrl+Z` undo integration.

### Alternative 4: Manual IDE Documentation Only
* **Pros**: Zero new CLI code to implement.
* **Cons**: Users frequently encounter path errors, mix up relative vs. absolute paths, or break JSON formatting when manually editing IDE configs.
* **Reason for Rejection**: An automated `cli mcp-setup` installer command with non-destructive merge and connection verification reduces onboarding friction and eliminates configuration support issues.

---

## Detailed Implementation Plan

The implementation proceeds in four sequential stages. Every file touched, created, or tested is enumerated below with its precise architectural rationale.

### Enumerated File Changes

| File Path | Action | Rationale |
| :--- | :--- | :--- |
| `rename_app.py` | **Modify** | Integrates `QLockFile` startup gate and secondary launch activation dispatch; implements `_WorkingSetBridge(QObject)` with monotonic deadline check and modal rejection; delegates updates to `_record_field_changes()`. |
| `snapshot_transport.py` | **Modify** | Keeps module 100% headless stdlib; adds two-line framing protocol for `working_set_update`; adds client helpers `fetch_working_set_list()` and `send_working_set_update()`. |
| `control_plane.py` | **Modify** | Implements `op_working_set_list()` and `op_working_set_update()` operations decorated with `@no_data_dir_access`; reuses `_resolve_snapshot_entry()`. |
| `clip_mcp/server.py` | **Modify** | Registers `working_set.list` and `working_set.update` tools as thin wrappers over `control_plane.py`. |
| `cli/mcp_setup.py` | **Create** | Implements declarative `CLIENT_SPECS`, JSONC comment/trailing-comma stripping, `.bak` backup, atomic write, and stdio handshake `--verify`. |
| `cli/__main__.py` | **Modify** | Registers `mcp-setup` subcommand in argparse router and delegates to `cli.mcp_setup.main()`. |
| `clip_mcp/__main__.py` | **Modify** | Adds `--install` alias command flag delegating directly to `mcp_setup`. |
| `ui/inspector_panel.py` | **Modify** | Adds `is_editing_clip(clip: VideoFile) -> bool` and `get_focused_field_name() -> Optional[str]` for clip-level focus protection. |
| `docs/mcp-setup.md` | **Modify** | Documents the one-line `uv run python -m cli mcp-setup` command, client detection paths, and verification options. |
| `docs/mcp-usage-guide.md` | **Modify** | Adds a dedicated "Live Desktop Copilot" workflow guide with examples for `working_set.list`, `working_set.update`, and session `Ctrl+Z` undo. |
| `tests/test_single_instance_lock.py` | **Create** | Unit tests for `QLockFile` mutual exclusion per `data_dir`, stale lockfile recovery, and loopback socket window activation. |
| `tests/test_mcp_setup.py` | **Create** | Unit tests for all declarative client specs, JSONC stripping, `.bak` sidecar creation, dry-run diffs, and handshake verification. |
| `tests/test_working_set_transport.py` | **Create** | Integration tests for two-line framing, large payload support (>256 bytes), modal dialog rejection (`gui_busy`), and deadline expiry cancellation. |
| `tests/test_working_set_undo.py` | **Create** | GUI regression tests verifying that copilot updates push atomic `ClipFieldsCommand` onto `UndoStack`, that `Ctrl+Z` reverts the batch, and that focus protection skips actively edited clips. |
| `tests/test_mcp_working_set_tools.py` | **Create** | MCP server tests for `working_set.list` and `working_set.update`, verifying auto-targeting of single live GUI instances and actionable error reporting when no GUI is running. |

---

### Step-by-Step Execution Sequence

#### Stage 1: Single-Instance Exclusivity & Window Activation
1. In `rename_app.py`:
   - Before initializing `ClipRenamerApp`, instantiate `lock = QLockFile(os.path.join(data_dir.root, "gui.lock"))`.
   - If `lock.tryLock(0)` returns false:
     - Query `instance_registry.list_instances()` and match `inst["data_dir"] == data_dir.root`.
     - If found, retrieve `instance_registry.get_instance(...)` for port and token, connect to `127.0.0.1:<port>`, and send `"<token> activate\n"`.
     - If socket acknowledges `{"status": "activated"}`, exit process immediately with code 0.
     - If connection fails or times out after 1000ms: call `instance_registry.unregister_instance()`, call `lock.removeStaleLockFile()`, acquire lock as primary, and continue startup.
   - Implement `handle_activation()` on `ClipRenamerApp`: calls `self.showNormal()`, `self.raise_()`, and `self.activateWindow()`.
2. In `snapshot_transport.py`:
   - Add `on_activate: Optional[Callable[[], bool]] = None` callback to `SnapshotServer.__init__`.
   - In request loop, parse `activate` line: verifies token, invokes `on_activate()`, and replies `{"status": "activated"}\n`.
3. Author and pass `tests/test_single_instance_lock.py`.

#### Stage 2: Universal Client Installer (`cli/mcp_setup.py`)
1. Create `cli/mcp_setup.py`:
   - Define declarative `CLIENT_SPECS` mapping `claude`, `cursor`, `opencode`, `antigravity`, and `vscode` to OS paths and server key paths.
   - Implement `strip_jsonc(text: str) -> str`: removes single-line `//` comments, block `/* */` comments, and trailing commas.
   - Implement `find_uv_executable() -> str`: calls `shutil.which("uv")` and canonicalizes to absolute path.
   - Implement `merge_config(client_key: str, repo_path: Path, dry_run: bool = False) -> MergeResult`: reads JSON/JSONC, creates `.bak` sidecar, merges server block, and writes atomically via `os.replace`.
   - Implement `verify_stdio_connection(command: str, args: List[str], cwd: Path) -> bool`: performs JSON-RPC `initialize` handshake and checks `tools/list` response.
2. Wire `mcp-setup` in `cli/__main__.py` and `--install` in `clip_mcp/__main__.py`.
3. Author and pass `tests/test_mcp_setup.py`.

#### Stage 3: Bidirectional Working-Set Transport & Undo Integration
1. In `snapshot_transport.py`:
   - Add `get_working_set: Optional[Callable[[Optional[List[str]]], Dict[str, Any]]] = None` and `update_working_set: Optional[Callable[[List[Dict[str, Any]], bool, float], Dict[str, Any]]] = None` callbacks to `SnapshotServer.__init__`.
   - Implement two-line request framing: parse `<token> working_set_update\n` header, then read body `<json_payload>\n` with 2 MiB bound.
   - Add client helper functions `fetch_working_set_list(host, port, token, paths=None, timeout_ms=...)` and `send_working_set_update(host, port, token, updates, preserve_focused=True, timeout_ms=2000)`.
2. In `ui/inspector_panel.py`:
   - Add `is_editing_clip(clip: VideoFile) -> bool` and `get_focused_field_name() -> Optional[str]`.
3. In `rename_app.py`:
   - Implement `_WorkingSetBridge(QObject)` with `update_requested = Signal(list, bool, float, object, object)` (updates, preserve_focused, deadline, holder, done event).
   - Wire `update_requested` slot on Qt main thread:
     - Check `if QApplication.activeModalWidget() is not None:` -> set error `gui_busy`.
     - Check `if time.monotonic() > deadline:` -> abort stale slot.
     - For each update, match in `video_files` by `clip_id` then path; record unmatched paths.
     - If `preserve_focused` and `inspector_panel.is_editing_clip(video)`: add to `preserved_conflicts` and skip clip.
     - Map `"scene"` to `scene_tag`, and support optional TMDB fields.
     - Delegate to `self._record_field_changes(changes, label=f"Copilot update ({len(applied)} clips)")`.
     - Update status bar: `"Copilot updated N clips via MCP"`.
     - Log activity event to `ActivityRepository` with `actor="copilot"`.
     - Set completion event.
4. Author and pass `tests/test_working_set_transport.py` and `tests/test_working_set_undo.py`.

#### Stage 4: Control Plane Operations & MCP Server Tools
1. In `control_plane.py`:
   - Implement `op_working_set_list(cp, paths=None, instance_id=None)` and `op_working_set_update(cp, updates, preserve_focused=True, instance_id=None)` decorated with `@no_data_dir_access`.
   - Reuse `_resolve_snapshot_entry(cp, instance_id)` to target active GUI session.
   - Call `snapshot_transport.fetch_working_set_list()` and `snapshot_transport.send_working_set_update()`.
2. In `clip_mcp/server.py`:
   - Register `working_set.list` and `working_set.update` delegating to control plane operations.
3. Update documentation in `docs/mcp-setup.md` and `docs/mcp-usage-guide.md`.
4. Author and pass `tests/test_mcp_working_set_tools.py`.
5. Run full pre-push test gate (`uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest`).

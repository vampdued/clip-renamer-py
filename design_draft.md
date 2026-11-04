# Single-Instance Live GUI Copilot & Universal MCP Setup

> **Historical design artifact (2026-10-30) — do not follow as spec.** The live-GUI copilot has since been built and changed: the as-built surface is documented in `docs/mcp-live-gui.md`, `docs/mcp-setup.md`, and `docs/mcp-usage-guide.md`. In particular, `working_set.get` was dropped (see `consolidated_review_report.md` TASK-M2) and the registry/dispatcher (`registry.py`, `dispatcher.py`) now govern the CLI/MCP surface.

* **Author:** Antigravity & User
* **Status:** Draft
* **Date:** 2026-10-30

--------------------------------------------------------------------------------

## Overview

Clip Renamer Pro is a desktop batch video renaming application featuring TMDB metadata enrichment, local actress codebooks, and custom naming templates. Alongside its PySide6 desktop GUI, it provides a headless control plane and a Model Context Protocol (MCP) server over stdio.

Currently, MCP mutations execute purely headlessly against disk and SQLite records. When a user has video clips loaded in the desktop GUI table, the in-memory working set does not receive agent updates, preventing real-time visual verification. Furthermore, configuring MCP clients across divergent AI developer tools (Antigravity, Claude Desktop, Cursor, OpenCode, VS Code) requires error-prone manual JSON editing.

This design introduces a unified live-copilot architecture:
1. **Single-Instance GUI Enforcement (Per Data Directory)**: Guarantees deterministic 0-or-1 GUI routing per library and eliminates multi-instance window conflicts.
2. **Bidirectional In-Memory Working-Set Sync**: Dedicated `working_set.list`, `working_set.get`, and `working_set.update` MCP tools that auto-bind to the active GUI window, allowing agents to inspect loaded clips and push metadata updates straight into the table with Qt main-thread event safety.
3. **Session Undo Integration (`Ctrl+Z`)**: Every agent batch mutation dispatches as a unified `ClipFieldsCommand` on the GUI's `UndoStack`, making agent edits instantly reversible with one keystroke.
4. **Universal Client Installer (`cli mcp-setup`)**: Automatically detects installed AI client configurations, non-destructively inserts absolute executable/repo paths, and verifies stdio connection health.

---

## The Problem

### 1. The Headless vs. GUI Disconnect
When organizing video clips, users frequently want a pair-programming workflow: load 50 clips into the GUI table, ask an AI assistant via MCP to *"enrich these movies and resolve performer codes"*, review the syntax-highlighted filename previews in the GUI, and either adjust tricky rows manually or approve the rename. Today, if an agent calls `clip.edit` or `clip.enrich`, those updates write directly to the SQLite database on disk. The active GUI table remains untouched because it holds its working set in memory. The user must manually reload or re-open the project, breaking the interactive loop.

### 2. Multi-Instance Ambiguity
If multiple GUI instances run simultaneously, an agent cannot know which window or working set the human is looking at. Previous designs required the agent to query `instances.list`, parse process ports, and pass explicit `instance_id` tokens to every tool call. This created friction and fragile routing.

### 3. Client Setup Complexity & Path Brittle-ness
Connecting AI developer environments (Claude Desktop, Cursor, OpenCode, VS Code, Antigravity) to `clip_mcp` requires manually locating configuration files in `%APPDATA%`, `~/.cursor`, or workspace roots. Relative paths (`cwd: "."`, `uv run python`) frequently fail in IDE subprocess environments where the working directory is not the repository root or `PATH` does not include `uv`.

---

## Goals

* **G-1: Deterministic Single-Instance Routing**: Scope single-instance execution per `data_dir` root. A second launch for an already-open data directory activates and focuses the existing window (`raise_()` / `activateWindow()`) and exits cleanly with code 0.
* **G-2: Dedicated Working-Set MCP Seam**: Expose `working_set.list`, `working_set.get`, and `working_set.update` on the MCP server. When exactly one GUI session is active, these tools automatically bind to its live working set without requiring an explicit `instance_id`.
* **G-3: Thread-Safe Qt Main-Thread Marshalling**: All socket-received working-set mutations must marshal to the Qt main thread via queued events before modifying table controllers or models. Bounded 2000ms timeout prevents socket deadlocks during modal dialogs.
* **G-4: Atomic Session Undo Safety**: Agent batch updates to the GUI working set create an atomic `ClipFieldsCommand` on the GUI's `UndoStack`, allowing the user to press `Ctrl+Z` to revert the entire agent operation in a single step.
* **G-5: In-Flight User Focus Protection**: If a user is actively typing in a `ClipInspectorPanel` field, that focused field (`widget.hasFocus()`) is preserved; non-conflicting fields (cast chips, technical tags, source) apply automatically.
* **G-6: Universal Client Config Command**: Implement `uv run python -m cli mcp-setup` supporting Claude Desktop, Cursor, OpenCode, Antigravity, and VS Code, with non-destructive JSON merging, absolute path canonicalization, and an automated `--verify` handshake test.

---

## Non-Goals

* **NG-1: Modifying Existing Headless Tools**: Headless tools (`plan`, `execute`, `undo`, `clip.edit`, `clip.enrich`) remain 100% deterministic and continue to target persistent SQLite/disk state.
* **NG-2: Multi-User or Remote Network Hosting**: The MCP server and GUI loopback transport remain strictly local (stdio and `127.0.0.1` ephemeral sockets). No remote or cloud-hosted multi-tenant protocol is introduced.
* **NG-3: Overwriting Third-Party Configurations**: `cli mcp-setup` will never overwrite, delete, or re-order other MCP servers configured in user client JSON files.
* **NG-4: Replacing SQLite Activity Polling**: The 1-second GUI polling against `ActivityRepository` remains intact for external CLI mutations and multi-process notifications; working-set transport is strictly for in-memory table synchronization.

---

## Open Questions

* **OQ-1: Stale Instance Recovery**: If the GUI process terminates abnormally (e.g. `SIGKILL` or OS power loss), how does the next GUI launch or MCP call handle the stale lockfile and orphaned registration entry?
  *(Resolution: Verified via `project_store._pid_alive` combining PID check and `GetProcessTimes` creation timestamp validation).*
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
* **Then**: The CLI detects installed config paths (`%APPDATA%\Claude\claude_desktop_config.json` and `~/.cursor/mcp.json`), non-destructively merges the `clip-renamer` server block with absolute paths to `uv` and the repository root, executes a `--verify` stdio handshake probe, and prints `✓ Claude Desktop configured` and `✓ Cursor configured`.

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
        TargetRouter["Instance Router (Auto-bind 1:1)"]
    end

    subgraph Core["Core Headless Engines"]
        ControlPlane["control_plane.py"]
        AppDB[("SQLite WAL Database")]
    end

    subgraph GUI["Desktop GUI Process (Single-Instance per Data Dir)"]
        SnapshotServer["Loopback Transport Listener (127.0.0.1:port)"]
        EventBridge["Qt Main-Thread Event Bridge"]
        TableController["ClipTableController & DSTableWidget"]
        UndoStack["Session UndoStack (Ctrl+Z)"]
        Inspector["ClipInspectorPanel"]
        ProjectSession["ProjectSession & Crash Sidecar"]
    end

    Agent <-->|JSON-RPC via stdio| MCPServer
    MCPServer --> TargetRouter
    TargetRouter -->|Headless Ops: plan, execute, undo| ControlPlane
    ControlPlane <--> AppDB

    TargetRouter -->|Copilot Ops: working_set.*| SnapshotServer
    SnapshotServer -->|Auth Token Verified| EventBridge
    EventBridge -->|Queued Main-Thread Hop| TableController
    TableController -->|Push Atomic ClipFieldsCommand| UndoStack
    TableController -->|Preserve Focused Fields| Inspector
    TableController -->|Mark Dirty & Arm Sidecar| ProjectSession
```

### 2. Single-Instance Enforcement & Window Activation

`instance_manager.py` manages process exclusivity scoped to each unique `data_dir`:
1. **Lock Verification**:
   - On startup, the GUI computes `<data_dir>/instances/gui.lock`.
   - If the lockfile exists, it reads the recorded PID and process creation timestamp.
   - It runs `project_store._pid_alive(pid, creation_time)`. If the process is dead, the lock is cleaned up immediately.
   - If the process is alive:
     - It reads the instance registration file `<data_dir>/instances/<pid>-<epoch>.json` to find the ephemeral port and auth token.
     - It opens a socket to `127.0.0.1:<port>` and sends the request line:
       `"<token> activate\n"`
     - The running primary instance receives `activate`, calls `window.showNormal()`, `window.raise_()`, and `window.activateWindow()`.
     - The secondary launch process exits immediately with exit code 0.
2. **Lock Acquisition**:
   - If no alive process holds the lock, the new instance atomically writes `gui.lock` with its PID and creation timestamp, binds its loopback `SnapshotServer`, and registers in `instance_registry`.
   - On clean exit, the lockfile and registry file are unlinked.

### 3. Bidirectional Working-Set Transport Protocol

The loopback TCP listener in `snapshot_transport.py` is extended to support two new authenticated commands alongside `snapshot` and `screenshot`:

#### A. Request Line Protocol
```text
<auth_token> working_set_list\n
<auth_token> working_set_get <json_args>\n
<auth_token> working_set_update <json_args>\n
```

#### B. Payload Schemas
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
        "path": "C:/videos/Varisu.2023.1080p.mp4",
        "movie": "Varisu",
        "year": "2023",
        "heroines": ["Rashmika Mandanna"],
        "source": "WEB-DL",
        "scene": "Opening"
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
    "undo_available": true
  }
  ```

### 4. Qt Main-Thread Event Marshalling & Focus Protection

1. **Thread Hop Guarantee**:
   When `SnapshotServer` parses `working_set_update`, it initiates a queued call to the GUI window's receiver method using a thread-safe bridge:
   ```python
   # snapshot_transport.py
   class _WorkingSetBridge(QObject):
       update_requested = Signal(dict, object)  # payload, threading.Event
   ```
2. **Main-Thread Execution**:
   - The GUI main thread handles the slot:
     1. Matches each update item by normalized `path` against `window.video_files`.
     2. Collects previous field states (`before_state`) and new target values (`after_state`).
     3. Checks `ClipInspectorPanel`: if the user is currently editing field *F* (`widget.hasFocus()` is true) and `preserve_focused` is set, field *F* is excluded from `after_state` and recorded in `preserved_conflicts`.
     4. Instantiates a single `ClipFieldsCommand(before_state, after_state)` and executes it via `window.undo_stack.push(cmd)`.
     5. Calls `window.table_controller.refresh_rows()` and updates filename preview strings.
     6. Calls `window.project_session.mark_dirty()` and triggers crash-recovery sidecar re-arming.
     7. Updates window status bar with visual confirmation: `"Copilot updated N clips via MCP"`.
     8. Sets the synchronization `threading.Event`.
3. **Deadlock Bounded Timeout**:
   The socket handler waits on the event with a 2000ms timeout. If the main thread is blocked (e.g. open modal dialog), it times out and returns:
   ```json
   {"error": {"code": "gui_busy", "message": "GUI event loop is busy or showing a modal dialog"}}
   ```

### 5. Universal Client Configuration Installer (`cli/mcp_setup.py`)

A modular architecture handles client detection, parsing, and atomic updating:

```python
class ClientAdapter(ABC):
    @property
    @abstractmethod
    def client_id(self) -> str: ...
    @property
    @abstractmethod
    def display_name(self) -> str: ...
    @abstractmethod
    def get_config_path(self) -> Optional[Path]: ...
    @abstractmethod
    def is_installed(self) -> bool: ...
    @abstractmethod
    def merge_server(self, existing_json: dict, server_definition: dict) -> dict: ...
```

#### Supported Adapters:
* **Claude Desktop**: `%APPDATA%\Claude\claude_desktop_config.json` (Windows) / `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS).
* **Cursor**: `~/.cursor/mcp.json` or `%APPDATA%\Cursor\User\globalStorage\rooveterinaryinc.cursor\mcp.json`.
* **OpenCode**: `./opencode.json` in repo root.
* **Google Antigravity**: `./.agents/mcp_config.json`.
* **VS Code**: `./.vscode/mcp.json`.

#### Canonical Server Definition:
```json
{
  "command": "C:/path/to/uv.exe",
  "args": ["run", "--frozen", "python", "-m", "clip_mcp"],
  "cwd": "C:/Users/User/Documents/clip-renamer-py"
}
```

#### CLI Command Flags:
* `uv run python -m cli mcp-setup`: Auto-detects all installed clients, merges config, and runs handshake verification.
* `uv run python -m cli mcp-setup --client [claude|cursor|opencode|antigravity|vscode]`: Targets a specific client.
* `uv run python -m cli mcp-setup --dry-run`: Prints computed diffs without modifying files.
* `uv run python -m cli mcp-setup --verify`: Runs a live stdio handshake probe (`initialize` + `tools/list`) to confirm the server launches and responds.
* `uv run python -m cli mcp-setup --print-only`: Outputs the JSON snippet for manual copy-pasting.

### 6. MCP Server Tools Surface & Implicit Auto-Targeting

In `clip_mcp/server.py`, three new tools are registered:

1. `working_set.list(instance_id: Optional[str] = None)`
   * Returns current clips in the GUI table with dirty flags, paths, and metadata.
2. `working_set.get(paths: Optional[List[str]] = None, instance_id: Optional[str] = None)`
   * Returns full metadata models for matching clips in the GUI table.
3. `working_set.update(updates: List[Dict[str, Any]], preserve_focused: bool = True, instance_id: Optional[str] = None)`
   * Applies field updates to matching table rows, pushing an atomic `ClipFieldsCommand` onto the session undo stack.

#### Auto-Targeting Rulebook:
```python
def resolve_gui_instance(cp: ControlPlane, requested_id: Optional[str]) -> InstanceEntry:
    if requested_id:
        return instance_registry.get_instance(requested_id)

    # Auto-target live instances matching current data_dir
    active = instance_registry.list_instances(data_dir=cp.data_dir.root)
    if len(active) == 1:
        return active[0]
    elif len(active) == 0:
        raise ControlPlaneError(
            code="no_gui_instance",
            message="No active GUI instance found for this data directory. "
            "Open the GUI to use working_set tools, or use headless clip.* tools.",
        )
    else:
        # Multiple instances on different ports: pick most recently focused
        return max(active, key=lambda x: x.get("last_focus_time", 0))
```

---

## Alternatives Considered

### Alternative 1: Global Single-Instance Lock Across the Entire OS
* **Pros**: Simpler single named mutex / lockfile (`Global\ClipRenamerLock`).
* **Cons**: Blocks power users from running two separate Clip Renamer instances on distinct data directories (e.g. personal library on local SSD vs. archive library on external storage).
* **Reason for Rejection**: Scoping the single-instance lock per `data_dir` root is strictly superior: it prevents duplicate processes on the same directory while preserving the ability to run multiple libraries independently.

### Alternative 2: "Magic" Headless Mutation (Silent Table Overwrite in `clip.edit` / `clip.enrich`)
* **Pros**: Avoids adding new `working_set.*` tools to the MCP tool surface.
* **Cons**: Introduces non-deterministic behavior. Headless automated background tasks, batch scripts, and test suites would silently mutate an open GUI user's in-flight unsaved session whenever a window happens to be open, instead of writing deterministically to SQLite.
* **Reason for Rejection**: A crisp separation of concerns is essential. Headless tools (`clip.edit`, `clip.enrich`, `execute`) remain 100% deterministic against persistent storage, while `working_set.*` tools explicitly target live in-memory GUI working sets.

### Alternative 3: Polling SQLite `activity_events` Instead of Live Socket Transport
* **Pros**: Avoids extending the socket transport protocol.
* **Cons**: Introduces a 1-second polling lag. Crucially, transient state (unsaved dropped video files in the table that have not been written to the database, uncommitted edits in inspector fields, and custom table row selections) does *not* exist in SQLite. Polling cannot push changes into in-memory table rows or hook into the GUI's session `UndoStack`.
* **Reason for Rejection**: Direct loopback socket transport with queued main-thread dispatch is required for sub-10ms latency, transient unsaved file support, and session `Ctrl+Z` undo integration.

### Alternative 4: Manual IDE Documentation Only
* **Pros**: Zero new CLI code to implement.
* **Cons**: Users frequently encounter path errors, mix up relative vs. absolute paths, or break JSON formatting when manually editing IDE configs.
* **Reason for Rejection**: An automated `cli mcp-setup` installer command with non-destructive merge and connection verification drastically lowers onboarding friction and eliminates configuration support issues.

---

## Detailed Implementation Plan

The implementation proceeds in four sequential stages. Every file touched, created, or tested is enumerated below with its precise architectural rationale.

### Enumerated File Changes

| File Path | Action | Rationale |
| :--- | :--- | :--- |
| `instance_manager.py` | **Create** | Encapsulates `data_dir`-scoped single-instance locking (`gui.lock`), stale PID checks (`project_store._pid_alive`), and secondary launch activation socket calls. |
| `rename_app.py` | **Modify** | Integrates startup single-instance gate; implements `handle_activation()` window raise slot; implements `apply_working_set_update()` with atomic `ClipFieldsCommand` push and focus preservation; exposes `get_working_set_state()`. |
| `snapshot_transport.py` | **Modify** | Extends `SnapshotServer` request loop to handle authenticated `activate`, `working_set_list`, `working_set_get`, and `working_set_update` commands; introduces `_WorkingSetBridge` with bounded 2000ms modal timeout. |
| `cli/mcp_setup.py` | **Create** | Implements the modular `ClientAdapter` hierarchy (Claude Desktop, Cursor, OpenCode, Antigravity, VS Code), non-destructive JSON mergers, absolute `uv` path canonicalization, and stdio `--verify` handshake. |
| `cli/__main__.py` | **Modify** | Registers the `mcp-setup` subcommand in argparse router and delegates to `cli.mcp_setup.main()`. |
| `clip_mcp/server.py` | **Modify** | Registers new MCP tools `working_set.list`, `working_set.get`, and `working_set.update`; implements `resolve_gui_instance()` with implicit single-instance auto-binding and zero-instance refusal errors. |
| `clip_mcp/__main__.py` | **Modify** | Adds `--install` alias command flag delegating directly to `mcp_setup`. |
| `docs/mcp-setup.md` | **Modify** | Documents the one-line `uv run python -m cli mcp-setup` command, client detection paths, and verification options. |
| `docs/mcp-usage-guide.md` | **Modify** | Adds a dedicated "Live Desktop Copilot" workflow guide with examples for `working_set.list`, `working_set.update`, and session `Ctrl+Z` undo. |
| `tests/test_instance_manager.py` | **Create** | Unit tests for single-instance locking per `data_dir`, stale lockfile detection, and socket-driven window activation. |
| `tests/test_mcp_setup.py` | **Create** | Unit tests for all `ClientAdapter` implementations, non-destructive JSON merges, absolute path resolution, dry-run diffs, and handshake verification. |
| `tests/test_working_set_transport.py` | **Create** | Integration tests for `working_set_list`, `working_set_get`, and `working_set_update` loopback transport, verifying queued main-thread execution and modal timeout handling. |
| `tests/test_working_set_undo.py` | **Create** | GUI regression tests verifying that agent updates push atomic `ClipFieldsCommand` onto `UndoStack`, that `Ctrl+Z` reverts the entire batch, and that `project_session.mark_dirty()` is invoked. |
| `tests/test_mcp_working_set_tools.py` | **Create** | MCP server tests for `working_set.list`, `working_set.get`, and `working_set.update`, verifying auto-targeting of single live GUI instances and actionable error reporting when no GUI is running. |

---

### Step-by-Step Execution Sequence

#### Stage 1: Single-Instance Lock & Window Activation
1. Create `instance_manager.py`:
   - Define `acquire_gui_lock(data_dir: DataDirectory) -> Optional[InstanceLock]`.
   - On conflict, read instance registry port and auth token, connect to `127.0.0.1:<port>`, send `"<token> activate\n"`, and return `None` (indicating primary window was activated).
   - If lock is acquired, return `InstanceLock` context holding file handle and unlinking on exit.
2. In `rename_app.py`:
   - Call `acquire_gui_lock(data_dir)` before `ClipRenamerApp` construction. If `None`, exit process immediately with code 0.
   - Implement `handle_activation()` slot on `ClipRenamerApp` calling `self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized | Qt.WindowState.WindowActive)`, `self.show()`, `self.raise_()`, and `self.activateWindow()`.
3. In `snapshot_transport.py`:
   - Handle `activate` command line: invokes `window.handle_activation()` and returns `{"status": "activated"}`.
4. Author and pass `tests/test_instance_manager.py`.

#### Stage 2: Universal Client Installer (`cli/mcp_setup.py`)
1. Create `cli/mcp_setup.py`:
   - Define `ClientAdapter` abstract base class with methods: `client_id`, `display_name`, `get_config_path()`, `is_installed()`, `merge_server(config, server_def)`.
   - Implement `ClaudeDesktopAdapter`, `CursorAdapter`, `OpenCodeAdapter`, `AntigravityAdapter`, and `VSCodeAdapter`.
   - Implement `find_uv_executable() -> str` returning verified absolute path (`shutil.which("uv")`).
   - Implement `merge_config(adapter, repo_path, dry_run=False) -> MergeResult`.
   - Implement `verify_stdio_connection(command, args, cwd) -> bool`: spawns subprocess, transmits `{"jsonrpc": "2.0", "id": 1, "method": "initialize", ...}`, and asserts successful response.
2. Wire `mcp-setup` in `cli/__main__.py` and `--install` in `clip_mcp/__main__.py`.
3. Author and pass `tests/test_mcp_setup.py`.

#### Stage 3: Bidirectional Working-Set Transport in GUI
1. In `snapshot_transport.py`:
   - Add `_WorkingSetBridge(QObject)` with signals `get_requested(object, threading.Event)` and `update_requested(dict, object, threading.Event)`.
   - Implement socket command parsers for `working_set_list`, `working_set_get`, and `working_set_update`.
   - Add 2000ms bounded wait; on timeout, respond with JSON error `code: "gui_busy"`.
2. In `rename_app.py`:
   - Wire `get_requested` slot to read current `video_files` and return snapshot payload.
   - Wire `update_requested` slot:
     - Match files by normalized path.
     - Check `inspector_panel.hasFocus()`; if focused and `preserve_focused=True`, exclude focused field and add to `preserved_conflicts`.
     - Group before/after states into single `ClipFieldsCommand` and push to `self.undo_stack`.
     - Update table rows and preview stems; call `project_session.mark_dirty()`.
     - Update status bar: `"Copilot updated N clips via MCP"`.
     - Set completion event.
3. Author and pass `tests/test_working_set_transport.py` and `tests/test_working_set_undo.py`.

#### Stage 4: MCP Tools & Implicit GUI Auto-Binding
1. In `clip_mcp/server.py`:
   - Implement `resolve_gui_instance(cp, requested_id=None)`:
     - If `requested_id` provided, fetch via `instance_registry.get_instance`.
     - If omitted, query `instance_registry.list_instances(data_dir=cp.data_dir.root)`.
     - If exactly 1 instance, return it.
     - If 0 instances, raise `ControlPlaneError("no_gui_instance")`.
     - If >1 instances, return instance with latest focus time.
   - Register `working_set.list`: forwards via TCP transport to instance listener.
   - Register `working_set.get`: forwards query payload to instance listener.
   - Register `working_set.update`: forwards mutation payload to instance listener and echoes target data directory and instance ID.
2. Update documentation in `docs/mcp-setup.md` and `docs/mcp-usage-guide.md`.
3. Author and pass `tests/test_mcp_working_set_tools.py`.
4. Run full pre-push test gate (`ruff check`, `ruff format`, unit tests, worker tests).

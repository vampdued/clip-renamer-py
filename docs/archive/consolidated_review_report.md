# Consolidated Review Report: Single-Instance Live GUI Copilot & Universal MCP Setup

> **Historical design artifact (2026-10-30) — do not follow as spec.** The live-GUI copilot has since been built and changed: the as-built surface is documented in `docs/mcp-live-gui.md`, `docs/mcp-setup.md`, and `docs/mcp-usage-guide.md`. In particular, `working_set.get` was dropped (see TASK-M2 below) and the registry/dispatcher (`registry.py`, `dispatcher.py`) now govern the CLI/MCP surface.

**Target Document:** `docs/designs/live-gui-copilot-and-mcp-setup.md` (Lines 1–411)  
**Evaluation Standard:** Full EGM Goldfish Review Protocol (Preset 1: Consolidated Full Flow)  
**Auditing Stages Synthesized:**
- Stage 5: Initial Zoom Out Review (`zoom_out_report.md`) — `egm-zoom-out`
- Stage 6: Comprehension Test (`comprehension_report.md`) — `egm-comprehension`
- Stage 7: Critic Review (`critic_report.md`) — `egm-design`, `egm-structural`, `egm-style`
- Stage 8: Intermediate Zoom Out Review (`intermediate_zoom_out_report.md`) — `egm-zoom-out`
- Stage 9: Implementation Readiness Test (`implementation_readiness_report.md`) — `egm-implementation-readiness`, `egm-codebase-details`, `egm-style`

---

## 1. Executive Summary

The proposal to deliver a single-instance live GUI copilot with bidirectional in-memory working-set synchronization and an automated MCP client setup utility addresses a genuine user friction in Clip Renamer. However, an exhaustive audit across the five specialized Goldfish perspectives reveals critical architectural flaws, layer boundary breaches, and codebase integration gaps.

The primary issues are:
1. **Layer Boundary Invariant Violation**: Introducing PySide6 signals (`_WorkingSetBridge(QObject)`) into `snapshot_transport.py`, which is strictly documented as a stdlib-only module with no Qt dependencies to allow clean headless execution.
2. **Subsystem Sprawl & Lock Race Conditions**: Proposing a bespoke `instance_manager.py` with custom `gui.lock` files, manual PID verification, and TOCTOU race conditions, rather than leveraging the battle-tested, atomic `PySide6.QtCore.QLockFile` already used in `ui/controllers/project_session.py` and the existing `instance_registry.py`.
3. **Control Plane Bypass**: Hand-rolling loopback TCP socket connections and speculative `last_focus_time` sorting inside `clip_mcp/server.py`, bypassing the single control plane choke (`control_plane.py`) mandated by repository conventions.
4. **Main-Thread Concurrency Hazards**: A socket timeout returning `gui_busy` after 2000ms leaves stale queued slots in the Qt event loop that execute after the client has aborted, while nested modal dialog event loops fail to trigger the timeout.
5. **Transport Framing Limit**: Exceeding the 256-byte `MAX_TOKEN_LINE_BYTES` limit of `snapshot_transport.py` by placing multi-kilobyte batch update JSON payloads on the command line.
6. **Over-Engineered Setup Hierarchy**: Specifying an abstract class hierarchy (`ClientAdapter(ABC)` + 5 subclasses) to merge standard JSON dictionaries, while failing to address real syntax hazards like JSON with Comments (JSONC) and trailing commas.

By replacing custom primitives with existing codebase infrastructure (`QLockFile`, `instance_registry.py`, `control_plane._resolve_snapshot_entry`, and `rename_app._record_field_changes`), the design can be radically simplified while eliminating all identified failure modes.

---

## 2. Prioritized Consolidated Tasks

### 🔴 Blockers (Must resolve before implementation)

#### TASK-B1: Restore Headless Isolation in `snapshot_transport.py`
* **Finding References**: Stage 5 (F1), Stage 6 (F3), Stage 8 (F2), Stage 9 (F1)
* **Problem**: Placing `_WorkingSetBridge(QObject)` inside `snapshot_transport.py` violates the module's core invariant: *"Stdlib only (socket, threading, secrets, hmac, json) and no Qt"*. Importing PySide6 in this module breaks headless MCP/CLI usage and headless test execution.
* **Remediation**:
  1. Keep `snapshot_transport.py` 100% headless stdlib.
  2. Follow the established `_ScreenshotBridge` pattern: place `_WorkingSetBridge(QObject)` strictly in presentation-layer code (`rename_app.py`).
  3. Parameterize `SnapshotServer.__init__` with generic Python callbacks:
     - `get_working_set: Optional[Callable[[], Dict[str, Any]]] = None`
     - `update_working_set: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None`
     - `activate_window: Optional[Callable[[], Dict[str, Any]]] = None`

#### TASK-B2: Replace `instance_manager.py` with Built-in `QLockFile` and `instance_registry.py`
* **Finding References**: Stage 5 (F2), Stage 6 (F1, F2), Stage 7 (F3), Stage 8 (F1), Stage 9 (F7, F11)
* **Problem**: Creating a new module `instance_manager.py` introduces TOCTOU race conditions in lock creation, schema incompatibilities (FILETIME ticks vs epoch timestamps), and directory path conflicts (`<data_dir>/instances/` vs `<default_root>/instances/`).
* **Remediation**:
  1. Eliminate `instance_manager.py` and the custom lockfile format.
  2. In `rename_app.py` startup, instantiate `QLockFile(os.path.join(data_dir.root, "gui.lock"))`.
  3. If `lock.tryLock(0)` fails:
     - Query `instance_registry.list_instances()` and match entries where `os.path.abspath(inst["data_dir"]) == os.path.abspath(data_dir.root)`.
     - Read the primary instance's `snapshot_port` and `snapshot_token`, connect to `127.0.0.1:<port>`, send `"<token> activate\n"`, and exit with code 0 upon receiving `{"status": "activated"}`.
     - If the port is unresponsive after 1000ms (crashed process), unlock stale `QLockFile`, reap the stale registry entry, and acquire the lock as primary.

#### TASK-B3: Route Working-Set Operations Through `control_plane.py`
* **Finding References**: Stage 5 (F3), Stage 6 (F4, F5), Stage 7 (F4), Stage 8 (F2), Stage 9 (F2, F5)
* **Problem**: Hand-rolling socket connections and instance lookup in `clip_mcp/server.py` violates the repository rule that MCP tools are thin wrappers over `control_plane.py`. Furthermore, `list_instances()` takes zero arguments (passing `data_dir` raises `TypeError`), and sorting by non-existent `last_focus_time` contradicts single-instance exclusivity.
* **Remediation**:
  1. Add `control_plane.py` to `Enumerated File Changes`.
  2. Implement `op_working_set_list(cp, paths=None, instance_id=None)` and `op_working_set_update(cp, updates, preserve_focused=True, instance_id=None)` decorated with `@no_data_dir_access`.
  3. Reuse `control_plane._resolve_snapshot_entry(cp, instance_id)` directly: it already filters matching `data_dir` roots and handles single/multiple instance ambiguity errors.
  4. Keep `clip_mcp/server.py` strictly as a thin JSON-RPC wrapper delegating to `control_plane`.

#### TASK-B4: Fix `ClipFieldsCommand` Signature and Types
* **Finding References**: Stage 6 (F13), Stage 9 (F3)
* **Problem**: The plan specifies `ClipFieldsCommand(before_state, after_state)`. `ClipFieldsCommand` requires 4 mandatory arguments (`label`, `before: List[ClipFieldState]`, `after: List[ClipFieldState]`, `applier: Callable`), and will raise a runtime `TypeError`.
* **Remediation**:
  1. Update Stage 3 Step 2 to delegate directly to `self._record_field_changes(changes, label=f"Copilot update ({len(updates)} clips)")`, which already encapsulates building `ClipFieldState` lists, pushing onto `self.undo_stack`, and updating table state.

#### TASK-B5: Prevent Concurrency Hazards: Timeout Ghost Slots & Modal Dialog Bypass
* **Finding References**: Stage 7 (F2), Stage 8 (F5), Stage 9 (F4, F8)
* **Problem**: If the main thread times out after 2000ms, returning `gui_busy` to MCP, the queued Qt slot remains in the event queue and executes later ("ghost execution"). Additionally, modal dialogs (`QDialog.exec()`) run nested event loops and do not block signals, allowing mutations behind open dialogs.
* **Remediation**:
  1. Include a monotonic deadline (`deadline = time.monotonic() + 2.0`) in the cross-thread request object. If `time.monotonic() > deadline` when the main-thread slot executes, abort immediately without applying changes.
  2. Check `if QApplication.activeModalWidget() is not None:` at the start of the slot; if true, immediately reject the update with `gui_busy`.

#### TASK-B6: Add Mandatory "Risks & Mitigations" Section
* **Finding References**: Stage 7 (F1)
* **Problem**: The document fails standard compliance by omitting the mandatory `## Risks & Mitigations` section required by `feature-spec-standard.md`.
* **Remediation**:
  Insert `## Risks & Mitigations` covering:
  - Abnormal GUI exit / stale socket port cleanup.
  - Main-thread blocking and modal dialog rejection.
  - Multi-user local socket security (token authorization).
  - JSONC formatting corruption risks during client setup.

---

### 🟡 Majors (High architectural and usability impact)

#### TASK-M1: Fix Request Framing to Prevent 256-Byte Buffer Overflow
* **Finding References**: Stage 6 (F6), Stage 8 (F4)
* **Problem**: `snapshot_transport.py` enforces `MAX_TOKEN_LINE_BYTES = 256` per line. Placing batch update JSON payloads on the command line fails immediately for batches exceeding a few clips.
* **Remediation**:
  Adopt a two-line framing protocol for commands with payloads:
  - Line 1: `<auth_token> working_set_update\n` (under 256 bytes; authenticated before reading body).
  - Line 2: `<json_payload>\n` (read with a bounded payload limit, e.g. 2 MiB, via `_read_line`).

#### TASK-M2: Eliminate Redundant `working_set.get` Tool
* **Finding References**: Stage 5 (F5), Stage 6 (F7), Stage 7 (F8), Stage 8 (F4), Stage 9 (F9)
* **Problem**: The GUI working set is a small in-memory dataset (10–500 clips). `working_set_list` already returns full clip metadata. Adding `working_set.get` bloats the MCP surface and introduces an underspecified schema.
* **Remediation**:
  Eliminate `working_set.get`. Add an optional `paths: Optional[List[str]] = None` filter parameter to `working_set.list`.

#### TASK-M3: Simplify Client Setup to Declarative Data Table with JSONC Support
* **Finding References**: Stage 5 (F4), Stage 6 (F11), Stage 7 (F7), Stage 8 (F3)
* **Problem**: The `ClientAdapter(ABC)` class hierarchy introduces unnecessary OOP boilerplate. Standard `json.load()` crashes on VS Code and Cursor JSONC configs containing comments and trailing commas.
* **Remediation**:
  1. Replace the class hierarchy with a declarative dictionary mapping client keys to paths and server dictionary schemas.
  2. Implement comment and trailing-comma stripping before parsing JSONC.
  3. Ensure atomic file writes via `os.replace` with `.bak` sidecar preservation (matching `settings_store.py`).
  4. Support list command format for `opencode.json` (`command: ["uv", "run", ...]`).

#### TASK-M4: Entity-Level Focus Protection to Maintain Metadata Coherence
* **Finding References**: Stage 6 (F10), Stage 7 (F6), Stage 8 (F6), Stage 9 (F8)
* **Problem**: Selectively excluding focused fields (e.g. keeping user's movie title while updating cast and year from TMDB) creates corrupted, Frankenstein metadata entities.
* **Remediation**:
  1. Simplify focus protection to clip-level: if `preserve_focused=True` and a clip is actively bound in `ClipInspectorPanel` with uncommitted edits, skip updating that entire clip and return its path in `preserved_conflicts: List[str]`.
  2. Implement `ClipInspectorPanel.is_editing_clip(clip: VideoFile) -> bool` and `get_focused_field_name() -> Optional[str]`.

#### TASK-M5: Key Working Set Matching by `clip_id` First, with Path Fallback
* **Finding References**: Stage 7 (F5), Stage 9 (F10)
* **Problem**: Matching items strictly by path fails when files have undergone stem edits, and does not specify handling of unrecognized paths.
* **Remediation**:
  1. Update update schema to accept `clip_id: Optional[str]` alongside `path: str`.
  2. Match in `window.video_files` by `clip_id` first, then normalized path.
  3. Report unrecognized paths in an `unmatched_items: List[str]` list in the result payload.

#### TASK-M6: Specify Client-Side Socket Transport Helpers
* **Finding References**: Stage 9 (F6)
* **Problem**: The plan details server-side socket loop parsing but omits client-side transport helpers in `snapshot_transport.py`.
* **Remediation**:
  Define client functions:
  - `fetch_working_set_list(host, port, token, paths=None, timeout_ms=...) -> Dict[str, Any]`
  - `send_working_set_update(host, port, token, updates, preserve_focused=True, timeout_ms=2000) -> Dict[str, Any]`

#### TASK-M7: Reconcile Attribute Names in Update Payloads
* **Finding References**: Stage 6 (F8)
* **Problem**: Schema uses `"scene"`, whereas `VideoFile` uses `scene_tag` and inspector uses `"scene_tag"`.
* **Remediation**:
  Explicitly specify in the design that update dictionaries map `"scene"` to `scene_tag`, and support optional `tmdb_movie_id`, `media_type`, and `content_type`.

---

### 🟢 Nits (Refinements and Polish)

#### TASK-N1: Neutralize Promotional Phrasing & Fluff
* **Finding References**: Stage 7 (F9)
* **Remediation**: Replace "seamless", "100% deterministic", "strictly superior", and "Magic Headless Mutation" with precise technical terms.

#### TASK-N2: Standardize PySide Window Activation APIs
* **Finding References**: Stage 7 (F10), Stage 9 (F12)
* **Remediation**: Fix "Brittle-ness" to "Brittleness". Replace bitwise window state manipulation with `self.showNormal()`, `self.raise_()`, and `self.activateWindow()`.

#### TASK-N3: Clarify Dynamic Path Canonicalization in Client Setup
* **Finding References**: Stage 7 (F11)
* **Remediation**: Document dynamic path lookup via `shutil.which("uv")`, and document Linux config paths.

#### TASK-N4: Clarify Activity Feed Logging for Copilot Mutations
* **Finding References**: Stage 6 (F14)
* **Remediation**: Document whether `working_set.update` records an event in `ActivityRepository` (e.g. `actor="copilot"`).

---

## 3. Traceability Matrix

| Source Stage & Finding | Consolidated Task ID | Priority | Topic |
| :--- | :---: | :---: | :--- |
| **Stage 5 Finding 1** | **TASK-B1** | 🔴 Blocker | Headless isolation in `snapshot_transport.py` |
| **Stage 5 Finding 2** | **TASK-B2** | 🔴 Blocker | Subsystem sprawl: `instance_manager` vs `instance_registry` |
| **Stage 5 Finding 3** | **TASK-B3** | 🔴 Blocker | Control plane bypass & speculative heuristics |
| **Stage 5 Finding 4** | **TASK-M3** | 🟡 Major | OOP hierarchy vs declarative setup table |
| **Stage 5 Finding 5** | **TASK-M2** | 🟡 Major | Tool surface redundancy (`working_set.get`) |
| **Stage 5 Finding 6** | **TASK-N2** | 🟢 Nit | Altitude drops into implementation weeds |
| **Stage 6 Finding 1** | **TASK-B2** | 🔴 Blocker | Instance registration path contradictions |
| **Stage 6 Finding 2** | **TASK-B2** | 🔴 Blocker | Undefined `gui.lock` schema and FILETIME ticks |
| **Stage 6 Finding 3** | **TASK-B1** | 🔴 Blocker | Qt import in headless transport module |
| **Stage 6 Finding 4** | **TASK-B3** | 🔴 Blocker | Invalid `list_instances()` signature & `last_focus_time` |
| **Stage 6 Finding 5** | **TASK-B3** | 🔴 Blocker | Control plane bypass for working set ops |
| **Stage 6 Finding 6** | **TASK-M1** | 🟡 Major | 256-byte request line overflow |
| **Stage 6 Finding 7** | **TASK-M2** | 🟡 Major | Missing schemas for `working_set.get` |
| **Stage 6 Finding 8** | **TASK-M7** | 🟡 Major | Field naming discrepancies (`scene` vs `scene_tag`) |
| **Stage 6 Finding 9** | **TASK-B5** | 🔴 Blocker | Modal dialog event loop bypass |
| **Stage 6 Finding 10** | **TASK-M4** | 🟡 Major | Vague focus preservation scope & conflicts payload |
| **Stage 6 Finding 11** | **TASK-M3** | 🟡 Major | Incompatible client JSON schemas & JSONC support |
| **Stage 6 Finding 12** | **TASK-B4** | 🔴 Blocker | Non-existent `refresh_rows()` method |
| **Stage 6 Finding 13** | **TASK-B4** | 🔴 Blocker | Incomplete `ClipFieldsCommand` constructor |
| **Stage 6 Finding 14** | **TASK-N4** | 🟢 Nit | Unstated `ActivityRepository` logging |
| **Stage 7 Finding 1** | **TASK-B6** | 🔴 Blocker | Missing mandatory "Risks & Mitigations" section |
| **Stage 7 Finding 2** | **TASK-B5** | 🔴 Blocker | Uncoordinated main-thread timeout & ghost slot execution |
| **Stage 7 Finding 3** | **TASK-B2** | 🔴 Blocker | TOCTOU race condition in lock acquisition |
| **Stage 7 Finding 4** | **TASK-B3** | 🔴 Blocker | Multi-instance auto-targeting contradiction |
| **Stage 7 Finding 5** | **TASK-M5** | 🟡 Major | Path-only item matching ignoring `clip_id` |
| **Stage 7 Finding 6** | **TASK-M4** | 🟡 Major | Semantic coupling hazard in field-level focus preservation |
| **Stage 7 Finding 7** | **TASK-M3** | 🟡 Major | Config parser vulnerability on JSONC |
| **Stage 7 Finding 8** | **TASK-M2** | 🟡 Major | Command count inconsistency & missing `get` schema |
| **Stage 7 Finding 9** | **TASK-N1** | 🟢 Nit | Promotional language and hyperbole |
| **Stage 7 Finding 10** | **TASK-N2** | 🟢 Nit | Typo: "Brittle-ness" |
| **Stage 7 Finding 11** | **TASK-N3** | 🟢 Nit | Platform asymmetry in client setup paths |
| **Stage 8 Finding 1** | **TASK-B2** | 🔴 Blocker | Subsystem sprawl: `instance_manager` vs `QLockFile` |
| **Stage 8 Finding 2** | **TASK-B1, B3**| 🔴 Blocker | Layer boundaries & control plane choke |
| **Stage 8 Finding 3** | **TASK-M3** | 🟡 Major | ClientAdapter OOP hierarchy vs declarative dict |
| **Stage 8 Finding 4** | **TASK-M1, M2**| 🟡 Major | Framing limits & tool surface redundancy |
| **Stage 8 Finding 5** | **TASK-B5** | 🔴 Blocker | Deadlock & stale slot execution |
| **Stage 8 Finding 6** | **TASK-M4** | 🟡 Major | Focus protection entity coherence |
| **Stage 8 Finding 7** | **TASK-B4, N2**| 🟢 Nit | Implementation weeds & high-level helper reuse |
| **Stage 9 Finding 1** | **TASK-B1** | 🔴 Blocker | Qt invariant violation in `snapshot_transport.py` |
| **Stage 9 Finding 2** | **TASK-B3** | 🔴 Blocker | `list_instances()` parameter error & schema drift |
| **Stage 9 Finding 3** | **TASK-B4** | 🔴 Blocker | `ClipFieldsCommand` parameter crash |
| **Stage 9 Finding 4** | **TASK-B1** | 🔴 Blocker | Direct `window` coupling in `snapshot_transport.py` |
| **Stage 9 Finding 5** | **TASK-B3** | 🔴 Blocker | Omission of `control_plane.py` operation seam |
| **Stage 9 Finding 6** | **TASK-M6** | 🟡 Major | Missing client-side transport helpers |
| **Stage 9 Finding 7** | **TASK-B2** | 🔴 Blocker | Stale lock and socket connection recovery |
| **Stage 9 Finding 8** | **TASK-M4** | 🟡 Major | Vague in-flight focus widget checking |
| **Stage 9 Finding 9** | **TASK-M2** | 🟡 Major | Missing `working_set_get` schema |
| **Stage 9 Finding 10** | **TASK-M5** | 🟡 Major | Unmatched clip path handling |
| **Stage 9 Finding 11** | **TASK-B2** | 🔴 Blocker | Inconsistent lock path specification |
| **Stage 9 Finding 12** | **TASK-N2** | 🟢 Nit | Bitwise window state manipulation |

---

## 4. Concrete Remediation Plan for `docs/designs/live-gui-copilot-and-mcp-setup.md`

1. **Architecture & Scope Refinements (Lines 1–125)**:
   - Eliminate `instance_manager.py`. Mandate `QLockFile(data_dir.root / "gui.lock")` in `rename_app.py`.
   - Update architecture diagram to route MCP working-set tools through `control_plane.py` operations (`op_working_set_list`, `op_working_set_update`).
   - Remove promotional phrasing and fix typos ("Brittleness").

2. **Single-Instance Enforcement & Transport Protocol (Lines 126–206)**:
   - Document two-line request framing: Line 1 `<token> working_set_update\n`, Line 2 `<json_payload>\n`.
   - Drop `working_set.get`; add optional `paths` filter to `working_set_list`.
   - Update `working_set_update` schema: include `clip_id`, `unmatched_items: List[str]`, and map `"scene"` to `scene_tag`.

3. **Qt Thread Marshalling & Focus Protection (Lines 207–231)**:
   - Keep `snapshot_transport.py` stdlib-only. Move `_WorkingSetBridge(QObject)` to `rename_app.py`.
   - Add deadline check (`time.monotonic() > deadline`) in slot to prevent stale ghost execution on timeout.
   - Check `QApplication.activeModalWidget()` to immediately reject updates with `gui_busy`.
   - Simplify focus protection to clip-level skip returning `preserved_conflicts: List[str]`.

4. **Universal Client Installer (Lines 232–274)**:
   - Replace `ClientAdapter` class hierarchy with a declarative schema table.
   - Document JSONC comment/trailing-comma stripping and `.bak` sidecar creation before atomic write (`os.replace`).
   - Document dynamic `uv` path canonicalization via `shutil.which("uv")`.

5. **Mandatory Sections (Lines 306–332)**:
   - Insert `## Risks & Mitigations` covering process crashes, deadlocks, socket security, and JSONC parsing.

6. **Detailed Implementation Plan (Lines 333–411)**:
   - Update `Enumerated File Changes`: Remove `instance_manager.py`, add `control_plane.py`, update `rename_app.py`, `snapshot_transport.py`, `cli/mcp_setup.py`, and test files.
   - Stage 1: Implement `QLockFile` gate in `rename_app.py` with `instance_registry` activation dispatch.
   - Stage 2: Implement declarative `cli/mcp_setup.py`.
   - Stage 3: Implement transport two-line protocol and client helpers in `snapshot_transport.py`; implement `_WorkingSetBridge` and `_record_field_changes` delegation in `rename_app.py`.
   - Stage 4: Implement `op_working_set_list` / `op_working_set_update` in `control_plane.py` with `_resolve_snapshot_entry` reuse, and thin tool wrappers in `clip_mcp/server.py`.

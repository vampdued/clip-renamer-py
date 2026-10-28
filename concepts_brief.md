# Test Suite Performance & Runtime Optimization

* **Author:** Antigravity & User
* **Date:** 2026-10-28

## Overview

The Clip Renamer test suite currently runs serially and exhibits long execution times (roughly 2.5 minutes for a subset of 72 tests, and several minutes for the full suite), accompanied by occasional file-locking hangs on Windows during test teardown.

This brief establishes an architectural plan to reduce full test suite execution times to **under 25 seconds** by attacking three specific bottlenecks:
1. Releasing open file handles (SQLite connections and rotating log handlers) on window close to eliminate Windows `WinError 32` teardown delays.
2. Caching backend tool availability (`ffmpeg` and `ffprobe` process checks) so external binaries are inspected at most once per test process.
3. Adding multi-core parallel test execution via `pytest-xdist` with full process and offscreen Qt isolation.

## Analysis

Synthesized findings across architectural and operational review lenses identify the following mechanics:

### 1. Windows File Locking in Window Teardown (`egm-codebase-details`)
* **SQLite Connections Left Open**: `ClipRenamerApp.closeEvent()` does not close its `AppDatabase` connection (`self.db`). SQLite retains open operating system file handles for `clip_renamer.db`, `clip_renamer.db-wal`, and `clip_renamer.db-shm`.
* **Logging Handlers Retaining File Locks**: `configure_logging()` attaches a `RotatingFileHandler` to the global `clip_renamer` logger. Because logger handlers are process-global and never detached or closed when a test window shuts down, the active log file in `tmp_path` remains locked.
* **Impact**: When pytest attempts to clean up `tmp_path` at the end of each test, Windows raises `PermissionError: [WinError 32]`. Python's cleanup logic retries and sleeps, causing teardown delays of up to 5.86 seconds per test.
* **Resolution**: Introduce an explicit, idempotent `shutdown()` method on `ClipRenamerApp` (invoked in `closeEvent` and test fixtures) that stops `self._activity_timer`, clears `self.thread_pool`, closes `self.db`, and detaches and closes all file handlers from the logger.

### 2. Redundant Tool Availability Subprocesses (`egm-design`, `egm-codebase-details`)
* **Subprocess Spawning Overhead**: `MediaInspector.check_tools()` executes `subprocess.run(['ffmpeg', '-version'])` and `subprocess.run(['ffprobe', '-version'])` on every instantiation.
* **Cumulative Latency**: Across dozens of test fixtures, spawning CLI binaries on Windows consumes 70ms to 200ms per invocation, burning tens of seconds across the suite.
* **Immutability Invariant**: External system binaries on the system PATH do not change during the execution of a test suite.
* **Resolution**: Implement class-level caching in `MediaInspector` with a thread-safe double-checked lock and an explicit `reset_tool_cache()` hook for tests that specifically verify missing-tool behavior.

### 3. Single-Core Serial Bottleneck (`egm-zoom-out`)
* **Underutilized Hardware**: All 60+ test suites currently run sequentially in a single Python process.
* **Headless Qt Compatibility**: Because `tests/conftest.py` configures `QT_QPA_PLATFORM=offscreen`, PySide6 performs pure software rasterization without GUI display server contention.
* **Isolated State**: `pytest-xdist` spawns independent worker processes. Each process runs its own `conftest.py`, allocating an isolated temporary data directory (`_TEST_DATA_DIR = tempfile.mkdtemp(...)`) and binding loopback snapshot servers to ephemeral OS ports (port 0).
* **Resolution**: Add `pytest-xdist>=3.5.0` to `[project.optional-dependencies] dev` in `pyproject.toml`, and configure default execution options (`addopts = "-n auto"` or capped logical cores).

## Goals vs. Non-Goals

* **In-Scope Goals:**
  * Implement explicit resource disposal (`shutdown()` and logging handler closure) in `ClipRenamerApp`.
  * Eliminate `WinError 32` file locking errors and retry delays during pytest temporary directory teardown.
  * Memoize `MediaInspector.check_tools()` so tool availability is evaluated once per worker process.
  * Configure `pytest-xdist` parallel execution for local development and CI runs.
  * Reduce full test suite execution time from several minutes to under 25 seconds.

* **Out-of-Scope Non-Goals:**
  * Bypassing or disabling existing tests.
  * Altering production SQLite WAL mode configuration or persistence semantics.
  * Modifying headless domain module logic in `rename_engine.py`, `actress_resolver.py`, or `control_plane.py`.

## Key Decisions & Staging for Next Steps

### Key Decisions
1. **Resource Teardown Pattern**: `ClipRenamerApp` owns its database connection and logging handler cleanup via an explicit `shutdown()` method called during `closeEvent()` and fixture teardown.
2. **Tool Cache Invalidation**: `MediaInspector` uses class-level caching with a public `reset_tool_cache()` method to allow negative tests to override availability without monkeypatching private subprocess internals.
3. **Parallel Worker Configuration**: Use `pytest-xdist` with `dist = "loadfile"` or `-n auto` to distribute test files across CPU cores while keeping tests within the same file on a single worker for maximum setup reuse.

### Staging
* **Stage 1 (Resource Teardown)**: Update `rename_app.py` with `shutdown()` and log handler detachment; update `tests/conftest.py` to invoke shutdown on window fixtures. Verify zero `WinError 32` warnings.
* **Stage 2 (Tool Caching)**: Add memoization to `MediaInspector.check_tools()` in `media_utils.py` and verify missing-tool unit tests pass.
* **Stage 3 (Parallelization)**: Add `pytest-xdist` to `pyproject.toml`, test local parallel execution, and verify CI workflow compatibility.

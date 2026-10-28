# Test Suite Performance & Runtime Optimization

*   **Author:** Antigravity & User
*   **Status:** Approved
*   **Date:** 2026-10-28

--------------------------------------------------------------------------------

## Overview

Clip Renamer's automated test suite validates headless business logic, SQLite database transactions, TMDB caching, and PySide6 user interface controllers across 60+ test suites and several hundred assertions.

Currently, executing tests locally or in pre-push verification gates suffers from severe runtime inflation: a subset of 72 layout, UI, and controller tests requires roughly 2.5 minutes, and full suite execution extends into multiple minutes. This creates a sluggish developer feedback loop and inflates CI execution budgets.

This technical design document outlines the architectural fixes to resolve root bottlenecks—specifically eliminating teardown file-locking contention on Windows, memoizing immutable system binary checks, and enabling multi-core parallel execution with offscreen process isolation—to establish a sustained test execution target of under 25 seconds.

## The Problem

A profiling analysis of test suite runtimes using `--durations=10` revealed that test assertion execution is not the primary bottleneck (individual assertions typically complete in under 50 milliseconds). Instead, setup and teardown overhead consumes 2.7 to 5.8 seconds per test.

Three distinct issues cause this overhead:

1. **Windows File Locking & Teardown Delays (`WinError 32`)**:
   In `ClipRenamerApp`, `closeEvent` does not close the underlying `AppDatabase` connection (`self.db`) or detach file logging handlers configured in `configure_logging()`. On Windows, operating system file locks on SQLite files (`clip_renamer.db`, `clip_renamer.db-wal`, `clip_renamer.db-shm`) and `clip_renamer.log` prevent pytest's `tmp_path` fixture cleanup from removing temporary directories. The resulting `PermissionError: [WinError 32]` forces Python's `shutil.rmtree` into progressive retry/sleep loops and deferred finalizer sweeps, stalling teardown for up to 5.86 seconds per test.

2. **Repetitive Subprocess Tool Detection**:
   `MediaInspector.check_tools()` executes `subprocess.run(['ffmpeg', '-version'])` and `subprocess.run(['ffprobe', '-version'])` on every instantiation. Spawning external console binaries on Windows carries a 70ms to 200ms latency penalty. Running this check dozens of times across fixtures and background workers burns substantial wall-clock time re-verifying static system PATH binaries.

3. **Single-Threaded Serial Execution**:
   Tests run sequentially in a single process without parallelization. While PySide6 applications require thread isolation for GUI event loops, running separate worker processes with `QT_QPA_PLATFORM=offscreen` and unique temporary data directories allows full multi-core CPU scaling without display or state collisions.

## Goals

* **Sub-25 Second Full Suite Execution**: Achieve a full test suite runtime of under 25 seconds on modern multi-core development workstations.
* **Deterministic Teardown with Zero File Locks**: Ensure all database connections, file handles, timers, and worker threads are explicitly released upon window close, eliminating all `WinError 32` warnings during fixture cleanup.
* **Single Tool Check Per Worker**: Guarantee external binary checks (`ffmpeg` and `ffprobe`) execute at most once per test worker process, with explicit cache-invalidation hooks for negative test fixtures.
* **Safe Parallel Execution**: Enable multi-core test dispatch via `pytest-xdist` with total process, temporary directory, and offscreen display isolation.
* **Preserve Test Isolation**: Maintain 100% test independence; no worker process or test case may share SQLite database state, configuration files, or socket endpoints.

## Non-Goals

* **Deleting or Weakening Test Coverage**: Existing integration, controller, and UI coverage will remain completely intact.
* **Modifying Production Persistence Semantics**: SQLite WAL configuration, table schemas, migration numbering, and operational storage models will not be altered.
* **Mocking Out Core Business Logic**: Tests asserting on genuine database transactions, natural sorting, filename sanitization, and template parsing will continue executing real logic rather than artificial mocks.

## Open Questions

* **Worker Concurrency Limit**: On machines with 16 to 32 logical cores, should worker count be capped at `min(8, os.cpu_count())` or defaulted to `auto`? (Addressed in Technical Plan via `loadfile` distribution to balance CPU saturation and RAM footprint).
* **Negative Tool Availability Testing**: How will tests asserting missing-tool behavior (e.g. `test_media_utils.py`) safely bypass the tool memoization without polluting concurrent or subsequent tests? (Addressed via `MediaInspector.reset_tool_cache()` and scoped context manager).

## Critical User Journeys (CUJs)

### CUJ 1: Rapid Inner-Loop UI Testing
* **Given**: A developer makes modifications to a UI controller or widget (e.g., `rename_app.py` or `ui/inspector_panel.py`).
* **When**: The developer runs the targeted test suite (`uv run pytest tests/test_layout.py tests/test_live_rescan.py`).
* **Then**: The suite starts immediately without process startup delays, cleans up temporary directories instantaneously with zero file locks, and finishes in under 10 seconds.

### CUJ 2: Pre-Push Verification Gate
* **Given**: A developer prepares to push changes to origin and triggers the pre-push gate (`uv run pytest`).
* **When**: Pytest initializes with multi-core worker dispatch.
* **Then**: Test files are distributed across worker processes with offscreen Qt instances; the entire suite passes cleanly in under 25 seconds with no worker collisions.

--------------------------------------------------------------------------------

## Technical Plan (Architecture)

### 1. Deterministic Resource Teardown & File Handle Release

To resolve `WinError 32` file locking errors on Windows, `ClipRenamerApp` must implement an explicit, idempotent `shutdown()` method that cleanly decouples and closes all durable resources before widget destruction occurs.

```mermaid
sequenceDiagram
    autonumber
    participant Pytest as Pytest Teardown
    participant Fixture as conftest (clean_qt_widgets)
    participant App as ClipRenamerApp
    participant Timers as QTimer & Pools
    participant DB as AppDatabase (SQLite)
    participant Logger as RotatingFileHandler

    Pytest->>Fixture: End of test execution
    Fixture->>App: app.shutdown()
    App->>Timers: stop _activity_timer & probe_queue.cancel_all()
    App->>Timers: thread_pool.clear() & waitForDone(500)
    App->>DB: self.db.close() (WAL flushed, lock released)
    App->>Logger: handler.close() & logger.removeHandler(handler)
    Fixture->>App: app.close() & app.deleteLater()
    Fixture->>Pytest: processEvents() -> tmp_path cleanup succeeds instantly
```

#### Detailed Teardown Implementation Details:
* **`ClipRenamerApp.shutdown()`**:
  ```python
  def shutdown(self) -> None:
      """Idempotently release durable handles, timers, and threads."""
      if getattr(self, "_is_shut_down", False):
          return
      self._is_shut_down = True
      self._closing = True

      # 1. Stop background polling timers
      if hasattr(self, "_activity_timer") and self._activity_timer.isActive():
          self._activity_timer.stop()

      # 2. Cancel and drain pending probe queue workers
      if hasattr(self, "probe_queue"):
          self.probe_queue.cancel_all()
      if hasattr(self, "thread_pool"):
          self.thread_pool.clear()
          self.thread_pool.waitForDone(500)

      # 3. Close project session (releases QLockFile and recovery sidecar)
      session = getattr(self, "project_session", None)
      if session is not None:
          session.close()

      # 4. Close network and SQLite cache connections
      if getattr(self, "tmdb_client", None) is not None:
          self.tmdb_client.close()
      if getattr(self, "db", None) is not None:
          self.db.close()

      # 5. Detach and close file logging handlers
      self._close_logging_handlers()
  ```
* **`ClipRenamerApp._close_logging_handlers()`**:
  ```python
  def _close_logging_handlers(self) -> None:
      """Closes and removes file handlers from logger so Windows releases locks."""
      logger = logging.getLogger("clip_renamer")
      for handler in list(logger.handlers):
          if isinstance(handler, logging.FileHandler):
              handler.close()
              logger.removeHandler(handler)
  ```
* **`closeEvent()` Hook**:
  `closeEvent` invokes `self.shutdown()` after saving settings and performing dirty-session confirmation.
* **`tests/conftest.py` Integration**:
  The `clean_qt_widgets` autouse fixture iterates over all top-level widgets: if a widget exposes `shutdown()`, it invokes `shutdown()` prior to calling `close()` and `deleteLater()`.

---

### 2. Memoized Tool Detection Architecture (`MediaInspector`)

`MediaInspector.check_tools()` executes system binary checks that remain invariant across a single process invocation. Class-level memoization eliminates tens of seconds of redundant subprocess calls.

```mermaid
flowchart TD
    Start["check_tools(force_refresh=False)"] --> CheckCache{"_cached_tools is set?"}
    CheckCache -- Yes & !force_refresh --> ReturnCached["Return _cached_tools (0ms)"]
    CheckCache -- No or force_refresh --> AcquireLock["Acquire _cache_lock"]
    AcquireLock --> DoubleCheck{"Double check _cached_tools"}
    DoubleCheck -- Yes & !force_refresh --> ReleaseAndReturn["Release lock & Return _cached_tools"]
    DoubleCheck -- No or force_refresh --> ExecSubprocess["Execute ffmpeg -version & ffprobe -version"]
    ExecSubprocess --> SaveCache["Update _cached_tools"]
    SaveCache --> ReleaseLock["Release lock & Return ToolAvailability"]
```

#### Thread-Safe Memoization Design:
* **Class Attributes on `MediaInspector`**:
  * `_cached_tools: Optional[ToolAvailability] = None`
  * `_cache_lock: threading.Lock = threading.Lock()`
* **`MediaInspector.check_tools(self, force_refresh: bool = False) -> ToolAvailability`**:
  Uses double-checked locking to bypass the lock on subsequent reads.
* **Cache Invalidation Hook**:
  ```python
  @classmethod
  def reset_tool_cache(cls) -> None:
      """Reset the cached tool availability (for testing missing-tool workflows)."""
      with cls._cache_lock:
          cls._cached_tools = None
  ```
* **Scoped Context Manager for Negative Tests**:
  ```python
  @contextlib.contextmanager
  def mock_tool_availability(ffmpeg: bool = True, ffprobe: bool = True):
      with MediaInspector._cache_lock:
          old = MediaInspector._cached_tools
          MediaInspector._cached_tools = ToolAvailability(ffmpeg=ffmpeg, ffprobe=ffprobe)
      try:
          yield MediaInspector._cached_tools
      finally:
          with MediaInspector._cache_lock:
              MediaInspector._cached_tools = old
  ```

---

### 3. Parallel Execution via `pytest-xdist` with Process Isolation

```mermaid
graph TD
    Master["Pytest Master Process (CLI / CI)"] --> Dispatch["--dist=loadfile"]
    Dispatch --> W1["Worker Process 1 (PID 1010)"]
    Dispatch --> W2["Worker Process 2 (PID 1011)"]
    Dispatch --> W3["Worker Process 3 (PID 1012)"]
    Dispatch --> W4["Worker Process 4 (PID 1013)"]

    subgraph W1_Env ["Worker 1 Isolation"]
        W1 --> QApp1["QApplication(offscreen)"]
        W1 --> TempDir1["_TEST_DATA_DIR: /tmp/clip-renamer-1010/"]
        W1 --> Sock1["SnapshotServer (port 0 -> 54101)"]
    end

    subgraph W2_Env ["Worker 2 Isolation"]
        W2 --> QApp2["QApplication(offscreen)"]
        W2 --> TempDir2["_TEST_DATA_DIR: /tmp/clip-renamer-1011/"]
        W2 --> Sock2["SnapshotServer (port 0 -> 54102)"]
    end
```

#### Configuration & Isolation Rules:
* **Package Dependency**:
  Add `pytest-xdist>=3.5.0` to `[project.optional-dependencies] dev` in `pyproject.toml`.
* **Pytest Ini Options (`pyproject.toml`)**:
  ```toml
  [tool.pytest.ini_options]
  pythonpath = ["."]
  testpaths = ["tests"]
  addopts = "-n auto --dist=loadfile"
  ```
  `--dist=loadfile` groups all test cases in the same test module (`test_*.py`) onto the same worker process. This maximizes test setup and Qt fixture reuse, prevents inter-file thrashing, and eliminates concurrency race conditions on mock states.
* **Per-Process Data Directory Isolation**:
  In `tests/conftest.py`, ensure the temporary data directory includes the process ID:
  ```python
  _TEST_DATA_DIR = tempfile.mkdtemp(prefix=f"clip-renamer-tests-{os.getpid()}-")
  ```
* **Socket Port Isolation**:
  Live snapshot servers in `snapshot_transport.py` already bind to `127.0.0.1:0` (ephemeral port assigned by OS kernel), preventing socket collisions across parallel workers.

--------------------------------------------------------------------------------

## Alternatives Considered

### Alternative 1: In-Process Thread Concurrency (`pytest-parallel` / `pytest-thread`)

* **Pros**: Lower memory footprint than multi-process workers; shares imported modules across threads.
* **Cons**: PySide6 widgets and Qt GUI event loops require strict thread affinity. Instantiating or deleting `QWidget` hierarchies across concurrent OS threads inside a single Python process causes immediate fatal segmentation faults, X11/Windows GDI handle contention, and undefined behavior in Qt's internal thread dictionary.
* **Reason for Rejection**: Fundamentally incompatible with Qt GUI testing. Process-level isolation (`pytest-xdist`) is the only safe concurrency boundary for PySide6.

### Alternative 2: Aggressive Global Mocking of Qt (`unittest.mock` for Widgets & Controllers)

* **Pros**: Eliminates widget initialization overhead entirely; executes purely in CPU memory.
* **Cons**: Destroys testing fidelity. Real integration defects—such as splitter collapse mechanics, natural sorting in `DSTableWidget`, chevron spacing, event loop race conditions, and stylesheet cascade conflicts—would be completely masked by artificial mocks.
* **Reason for Rejection**: Directly violates the core project goal of preserving deep headless integration testing and user-visible defect detection.

### Alternative 3: Selectively Skipping UI Tests in the Pre-Push Gate

* **Pros**: Makes local test execution instantaneous by running only pure headless tests (`test_rename_engine.py`, `test_template_engine.py`).
* **Cons**: Defers UI regression detection to remote CI, creating a delayed, broken feedback cycle. Leads to dirty Git commit histories when remote CI inevitably fails on issues that could have been caught locally.
* **Reason for Rejection**: Hides the performance defect rather than resolving the root architectural resource leak and process-spawning bottlenecks.

### Alternative 4: Relying on Process-Level GC Finalizers Instead of Explicit `shutdown()`

* **Pros**: Requires no lifecycle methods on `ClipRenamerApp`.
* **Cons**: CPython's garbage collector provides no temporal guarantee on when cyclic references (common in Qt signal-slot graphs) are finalized. On Windows, file handles remain locked until GC triggers, causing pytest's `tmp_path` cleanup to fail intermittently with `WinError 32`.
* **Reason for Rejection**: Fails to provide deterministic teardown and does not resolve the Windows file-locking bottleneck.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### 1. `rename_app.py` Lifecycle Teardown

Implement explicit, idempotent shutdown logic on `ClipRenamerApp` to release all database handles, background timers, thread pools, and file loggers.

#### Modifications:
* **Add `shutdown()` Method**:
  ```python
  def shutdown(self) -> None:
      """Idempotently release durable handles, timers, and threads before destruction."""
      if getattr(self, "_is_shut_down", False):
          return
      self._is_shut_down = True
      self._closing = True

      # 1. Stop background polling timers
      if hasattr(self, "_activity_timer") and self._activity_timer.isActive():
          self._activity_timer.stop()

      # 2. Cancel probe queue and drain thread pool
      if hasattr(self, "probe_queue"):
          self.probe_queue.cancel_all()
      if hasattr(self, "thread_pool"):
          self.thread_pool.clear()
          self.thread_pool.waitForDone(500)

      # 3. Close active project session (releases QLockFile and recovery sidecar)
      session = getattr(self, "project_session", None)
      if session is not None:
          session.close()

      # 4. Close database and TMDB network/cache clients
      if getattr(self, "tmdb_client", None) is not None:
          try:
              self.tmdb_client.close()
          except Exception:
              pass
      if getattr(self, "db", None) is not None:
          try:
              self.db.close()
          except Exception:
              pass

      # 5. Flush and detach logging file handlers
      self._close_logging_handlers()
  ```

* **Add `_close_logging_handlers()` Helper**:
  ```python
  def _close_logging_handlers(self) -> None:
      """Closes and removes file handlers from logger so Windows releases file locks."""
      logger = logging.getLogger("clip_renamer")
      for handler in list(logger.handlers):
          if isinstance(handler, logging.FileHandler):
              try:
                  handler.close()
              except Exception:
                  pass
              logger.removeHandler(handler)
  ```

* **Hook into `closeEvent(self, event)`**:
  Invoke `self.shutdown()` immediately after normal project saving and dirty-state confirmation:
  ```python
  def closeEvent(self, event: QCloseEvent) -> None:
      # ... existing dirty confirmation & geometry saving ...
      self.shutdown()
      event.accept()
  ```

---

### 2. `media_utils.py` Tool Availability Memoization

Cache `ffmpeg` and `ffprobe` detection at the class level using double-checked locking, eliminating redundant subprocess overhead across all test fixtures.

#### Modifications:
* **Add Class-Level Cache Attributes to `MediaInspector`**:
  ```python
  class MediaInspector:
      _cached_tools: Optional[ToolAvailability] = None
      _cache_lock: threading.Lock = threading.Lock()
  ```

* **Update `check_tools(self, force_refresh: bool = False) -> ToolAvailability`**:
  ```python
  def check_tools(self, force_refresh: bool = False) -> ToolAvailability:
      """Check availability of external binaries (cached per-process)."""
      if not force_refresh and self._cached_tools is not None:
          return self._cached_tools

      with self._cache_lock:
          if not force_refresh and self._cached_tools is not None:
              return self._cached_tools

          ffmpeg_ok = self._probe_binary("ffmpeg")
          ffprobe_ok = self._probe_binary("ffprobe")
          MediaInspector._cached_tools = ToolAvailability(ffmpeg=ffmpeg_ok, ffprobe=ffprobe_ok)
          return MediaInspector._cached_tools
  ```

* **Add Cache Invalidation & Scoped Mocking Helpers**:
  ```python
  @classmethod
  def reset_tool_cache(cls) -> None:
      """Reset the cached tool availability."""
      with cls._cache_lock:
          cls._cached_tools = None


  @classmethod
  @contextlib.contextmanager
  def mock_tool_availability(cls, ffmpeg: bool = True, ffprobe: bool = True):
      """Scoped context manager for negative tool availability tests."""
      with cls._cache_lock:
          previous = cls._cached_tools
          cls._cached_tools = ToolAvailability(ffmpeg=ffmpeg, ffprobe=ffprobe)
      try:
          yield cls._cached_tools
      finally:
          with cls._cache_lock:
              cls._cached_tools = previous
  ```

---

### 3. `tests/conftest.py` Teardown & Worker Isolation

Ensure test teardown calls `shutdown()` on all widgets and isolate process-level scratch directories for parallel workers.

#### Modifications:
* **Update `clean_qt_widgets` Autouse Fixture**:
  ```python
  @pytest.fixture(autouse=True)
  def clean_qt_widgets():
      """Tear down all top-level Qt widgets after each test to prevent file locks and leaks."""
      yield
      app = QApplication.instance()
      if app:
          for widget in app.topLevelWidgets():
              if hasattr(widget, "shutdown") and callable(widget.shutdown):
                  try:
                      widget.shutdown()
                  except Exception:
                      pass
              try:
                  widget.close()
                  widget.deleteLater()
              except RuntimeError:
                  pass
          app.processEvents()
  ```

* **PID-Isolate `_TEST_DATA_DIR`**:
  ```python
  _TEST_DATA_DIR = tempfile.mkdtemp(prefix=f"clip-renamer-tests-{os.getpid()}-")
  ```

---

### 4. `pyproject.toml` Parallel Configuration

Configure `pytest-xdist` with loadfile grouping for parallel execution.

#### Modifications:
* **Add Dependency**:
  In `[project.optional-dependencies] dev`:
  ```toml
  "pytest-xdist>=3.5.0",
  ```
* **Update Pytest Configuration**:
  ```toml
  [tool.pytest.ini_options]
  pythonpath = ["."]
  testpaths = ["tests"]
  addopts = "-n auto --dist=loadfile"
  ```

---

### 5. Verification & Performance Validation Gate

Execute the verification sequence to prove both correctness and performance:
1. **Linting and Formatting**:
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   ```
2. **Parallel Test Suite Execution**:
   ```bash
   uv run pytest --durations=10
   ```
   *Verify*: Zero `PermissionError: [WinError 32]` warnings on teardown; all 60+ test suites passing; total runtime <25s.
3. **Worker Gateway Suite**:
   ```bash
   cd cloudflare-worker && node --test worker.test.js
   ```

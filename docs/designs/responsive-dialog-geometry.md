# Responsive Screen Clamping & Dynamic Geometry Sizing for Desktop Dialogs

* **Author:** Antigravity & User
* **Date:** 2026-10-28
* **Status:** Approved Architecture Specification

---

## 1. The Problem

On compact laptop displays (e.g. 1366×768 or 1280×720 native panels) and common high-DPI displays configured with 125% or 150% Windows display scaling, modal dialog windows in Clip Renamer—predominantly `DatabaseManagerDialog` and `ClipDatabaseDialog`—exceed the screen's available height.

Specifically:
* `DatabaseManagerDialog` enforces a static initial size of `1300×840` and a hardcoded minimum constraint of `1080×680`.
* On a standard 1080p laptop display configured at 150% OS scaling, the logical display resolution is `1280×720`. Subtracting the 48px Windows taskbar leaves a usable vertical viewport of only ~672px.
* An 840px window height overflows the usable screen height by ~168px.
* In PySide6 desktop applications, primary action rows and modal confirmation buttons (`Save Changes`, `Publish Now`, `+ Add from TMDB…`, `+ Add Manually…`, `Delete Selected`) are anchored at the bottom of the dialog layout. When a dialog exceeds the usable viewport height, these buttons are pushed below the taskbar or completely off-screen. Users cannot click action buttons without attempting to drag the dialog's title bar into inaccessible negative coordinate space.
* Static `setMinimumSize` values prevent Qt from shrinking the window even when the host display cannot fit it.

---

## 2. Overview

This design establishes a centralized, screen-aware responsive geometry management system within Clip Renamer's design system (`DSDialog`). Rather than relying on rigid, arbitrary pixel dimensions, modal dialogs dynamically adapt to the active screen hosting the parent application window.

Key aspects of the solution:
1. **Dynamic Screen Bounding**: Dialog sizes are automatically bounded to a safe ratio (maximum 94% width and 92% height) of `QScreen.availableGeometry()`, reserving margin for window frames and taskbars.
2. **Minimum Constraint Relaxation**: Dialogs relax static minimum width and height constraints whenever the physical screen space is smaller than the static minimum, preventing Qt layout deadlocks.
3. **Viewport Auto-Centering**: Dialogs center themselves within the current monitor's usable coordinate space (`avail.x()`, `avail.y()`).
4. **Elastic Internal Scroll Containment**: Master-detail inspector drawers (notably in `ManageActressesDialog`) are housed within `QScrollArea` containers so vertical shrinkage down to 500px does not crowd content or displace action bars.
5. **Universal Dialog Audit**: All 11 modal dialog classes across `ui/dialogs/` are calibrated to consistent, modern size baselines.

---

## 3. Goals & Non-Goals

### In-Scope Goals
* **G-1 (Zero Viewport Overflow)**: Guarantee that all modal dialog windows opened within Clip Renamer fit completely inside the active screen's available geometry across all supported resolutions down to 1280×720 logical pixels (and 1366×768 native displays).
* **G-2 (Unconditional Action Visibility)**: Ensure all action buttons, commit buttons (`DSButton`), and modal footers remain fully visible and clickable without requiring manual window dragging.
* **G-3 (Centralized Clamping Architecture)**: Implement a reusable, pure helper `clamp_dialog_to_screen()` in `design_system/components/dialog.py` and invoke it automatically in `DSDialog.showEvent()`.
* **G-4 (Constraint Relaxation)**: Dynamically lower rigid `setMinimumSize()` constraints when screen dimensions demand smaller footprints.
* **G-5 (Internal Scroll Containment)**: Wrap the unscrollable detail drawer in `ManageActressesDialog` in a `QScrollArea` to maintain readability without vertical distortion.
* **G-6 (Multi-Monitor Correctness)**: Position dialogs relative to the parent window's active screen (`self.parent().screen()`), incorporating `avail.x()` and `avail.y()` offsets.
* **G-7 (Regression Test Suite)**: Provide comprehensive unit tests in `tests/test_dialog_geometry.py` validating clamping math, constraint relaxation, and embedded widget safety.

### Out-of-Scope Non-Goals
* **NG-1 (Business Logic Changes)**: No modifications to database models, repositories, publisher logic, or background probe workers.
* **NG-2 (Layout Paradigm Shift)**: No conversion to mobile-style single-column pages; desktop master-detail split views are preserved.
* **NG-3 (Non-Modal Widgets)**: Main window widgets (such as table rows, command bars, and dock splitters) that already scale responsively are not modified.

---

## 4. Technical Plan

### 4.1 Component Architecture & Information Flow

The responsive geometry system consists of three architectural tiers:
1. **Pure Clamping Utility (`clamp_dialog_to_screen`)**: A standalone geometry-bounding function living in `design_system/components/dialog.py`.
2. **Base Modal Lifecycle Integration (`DSDialog.showEvent`)**: Automated single-shot clamping applied on dialog presentation, protected by window-type and idempotency guards.
3. **Internal Elastic Layouts**: Master-detail drawer scroll containment and revised base size baselines across all 11 dialog classes.

```mermaid
flowchart TD
    A["Dialog.show() / exec()"] --> B["DSDialog.showEvent()"]
    B --> C{"isWindow()?"}
    C -- "No (Embedded child widget)" --> D["Skip clamping (Layout managed by parent)"]
    C -- "Yes" --> E{"_clamped_once?"}
    E -- "Yes (User already manually adjusted)" --> F["Preserve current geometry"]
    E -- "No" --> G["clamp_dialog_to_screen()"]
    G --> H["Resolve active QScreen via parent or primaryScreen"]
    H --> I["Get screen.availableGeometry() (subtracts taskbars)"]
    I --> J["Compute max_w = avail.width() * 0.94<br/>max_h = avail.height() * 0.92"]
    J --> K{"minimumSize > max bounds?"}
    K -- "Yes" --> L["Relax minimumWidth / minimumHeight to max bounds"]
    K -- "No" --> M["Keep existing minimums"]
    L --> N["final_w = min(preferred_w, max_w)<br/>final_h = min(preferred_h, max_h)"]
    M --> N
    N --> O["dialog.resize(final_w, final_h)"]
    O --> P["Calculate centered (x, y) relative to avail.x(), avail.y()"]
    P --> Q["dialog.move(x, y)"]
    Q --> R["Set _clamped_once = True"]
```

---

### 4.2 Detailed Specifications

#### 1. Core Clamping Engine: `clamp_dialog_to_screen()`
Located in `design_system/components/dialog.py`:
```python
def clamp_dialog_to_screen(
    dialog: QWidget,
    target_size: Optional[QSize] = None,
    max_pct_w: float = 0.94,
    max_pct_h: float = 0.92,
    center: bool = True,
    available_geometry: Optional[QRect] = None,
) -> None:
    """Clamps a window dialog within its active screen's available geometry.

    Supports injection of available_geometry for deterministic offscreen unit testing.
    Accounts for device pixel ratio, taskbars, dock positions, and multi-monitor offsets.
    Relaxes rigid minimum size constraints if they exceed physical screen bounds.
    """
```
* **Screen Resolution Pipeline**:
  1. `avail = available_geometry` if provided (e.g. for deterministic unit testing).
  2. Otherwise:
     - `parent = dialog.parent()`
     - `screen = dialog.screen() or (parent.screen() if parent and hasattr(parent, 'screen') else None) or QApplication.primaryScreen()`
     - If `screen is None`, returns safely without exception.
     - `avail = screen.availableGeometry()`
* **Dimension Calculation**:
  - `max_w = int(avail.width() * max_pct_w)`
  - `max_h = int(avail.height() * max_pct_h)`
* **Constraint Relaxation**:
  - If `dialog.minimumWidth() > max_w`: calls `dialog.setMinimumWidth(max_w)`.
  - If `dialog.minimumHeight() > max_h`: calls `dialog.setMinimumHeight(max_h)`.
* **Sizing & Centering**:
  - `target_w = target_size.width() if target_size else dialog.width()`
  - `target_h = target_size.height() if target_size else dialog.height()`
  - `final_w = min(target_w, max_w)`
  - `final_h = min(target_h, max_h)`
  - `dialog.resize(final_w, final_h)`
  - If `center`:
    - `x = avail.x() + max(0, (avail.width() - final_w) // 2)`
    - `y = avail.y() + max(0, (avail.height() - final_h) // 2)`
    - `dialog.move(x, y)`

---

#### 2. Base Dialog Integration: `DSDialog`
* In `DSDialog`:
  - Adds `set_preferred_size(width: int, height: int)` method to store desired unconstrained dimensions without triggering premature geometry allocation.
  - Implements `showEvent(event: QShowEvent)`:
    * Bypasses clamping if `not self.isWindow()`.
    * Checks `_clamped_once` guard to prevent overwriting manual user resizing.
    * Calls `clamp_dialog_to_screen(self, target_size=self._preferred_size)`.

---

#### 3. Detail Drawer Scroll Containment (`ManageActressesDialog`)
In `ui/dialogs/actress_manager_dialog.py`:
* Wraps the inner contents of `_build_detail_drawer()` inside a `QScrollArea` with `widgetResizable=True`, `horizontalScrollBarPolicy = ScrollBarAlwaysOff`, and `frameShape = QFrame.Shape.NoFrame` to prevent double borders.
* Retains `ManageActressesDialog(QDialog)` as its base class (preserving its bespoke search pills, splitter, and commit footer) and implements `showEvent()` to call `clamp_dialog_to_screen(self, target_size=QSize(1060, 680))` when `not getattr(self, "embedded", False)`.

---

#### 4. Universal Calibration Matrix (11 Dialogs)

| Dialog Class | File | Target Size | Minimum Size | Scroll/Drawer Notes |
|---|---|---|---|---|
| `DatabaseManagerDialog` | `ui/dialogs/database_dialog.py` | `1240×760` | `960×520` | Dynamic tab stack; relaxes min height from 680 to 520. |
| `ClipDatabaseDialog` | `ui/dialogs/clip_database_dialog.py` | `1240×760` | `920×520` | Drawer already inside `QScrollArea`; relaxes min height from 650 to 520. |
| `ManageActressesDialog` | `ui/dialogs/actress_manager_dialog.py` | `1060×680` | `860×500` | Detail drawer wrapped in `QScrollArea`; relaxes min height from 600 to 500. |
| `RenameHistoryDialog` | `ui/dialogs/history_dialog.py` | `900×580` | `720×460` | Master-detail split layout with auto-scrolling tables. |
| `TemplateBuilderDialog` | `ui/dialogs/template_dialog.py` | `760×540` | `680×460` | Relaxed from `720×520` min to `680×460`. |
| `PublishPreflightDialog` | `ui/dialogs/publish_preflight_dialog.py` | `950×580` | `820×480` | Relaxed from `950×580` min to `820×480`. |
| `RenamePlanDialog` (*DryRun*) | `ui/dialogs/dry_run_dialog.py` | `920×540` | `780×440` | Relaxed from `900×500` min to `780×440`. |
| `RelinkDialog` | `ui/dialogs/relink_dialog.py` | `880×520` | `740×440` | Relaxed from `880×520` min to `740×440`. |
| `TmdbImportDialog` | `ui/dialogs/tmdb_import_dialog.py` | `720×600` | `640×480` | Results cards already in `QScrollArea`. |
| `TmdbTokenDialog` | `ui/dialogs/tmdb_token_dialog.py` | `560×360` | `480×300` | Clean compact layout. |
| `RenameSummaryDialog` | `ui/dialogs/summary_dialog.py` | `650×450` | `560×380` | Relaxed from `650×450` min to `560×380`. |

---

## 5. Alternatives Considered

During design synthesis, four alternative approaches were evaluated and rejected:

### Alternative 1: Static Downscaling of Default Pixel Sizes
* **Approach**: Simply reduce hardcoded dimensions in dialog constructors (e.g. changing `DatabaseManagerDialog` from `1300×840` to `1000×600`).
* **Why Rejected**: Static numbers are fragile across heterogeneous display environments. On high-resolution displays (1440p or 4K at 100% scaling), a 600px window appears artificially tiny, forcing users to manually resize every dialog. Concurrently, on 720p or 175% scaled displays, even a 600px window overflows. Static values fail to accommodate taskbar docking locations or multi-monitor setups.

### Alternative 2: Ad-Hoc Clamping in Every Dialog Class
* **Approach**: Add bespoke screen-inspection and geometry-clamping logic to each of the 11 dialog classes independently.
* **Why Rejected**: Creates maintenance debt and code duplication across 11 files. Any bug fix (such as handling multi-monitor offsets or embedded widget guards) would require synchronized edits across all dialogs. Centralizing the logic in `design_system/components/dialog.py` (`DSDialog`) follows deep module design and guarantees uniform behavior.

### Alternative 3: Automatic Fullscreen / Window Maximization on Small Displays
* **Approach**: Automatically invoke `showMaximized()` if the host screen height is below a threshold (such as 800px).
* **Why Rejected**: Violates desktop UX conventions. Modal dialogs that unexpectedly hijack the entire display obscure parent context, disorient the user, and look like poorly ported mobile applications. Dynamic proportional bounding (94% W / 92% H) preserves the floating modal window paradigm while ensuring complete viewport safety.

### Alternative 4: Whole-Dialog Scroll Area
* **Approach**: Wrap the entire dialog body (including tab bars, headers, splitters, and footers) in a single outer `QScrollArea`.
* **Why Rejected**: Severely impairs usability. An outer window scrollbar causes the bottom action buttons to hide below the fold until the user scrolls, defeating the core requirement of unconditional action visibility. It also causes "nested scrollbar hell" when interacting with tables or text areas. Keeping the action footer anchored while allowing only the internal master-detail panes to scroll maintains optimal ergonomics.

---

## 6. Detailed Implementation Plan

### 6.1 Complete File Touch List & Rationale

| # | File Path | Action | Rationale |
|---|---|---|---|
| 1 | `design_system/components/dialog.py` | Modify | Implement `clamp_dialog_to_screen()`, add `showEvent` clamping in `DSDialog` guarded by `isWindow()` and `_clamped_once`, and add `set_preferred_size()`. |
| 2 | `design_system/__init__.py` | Modify | Export `clamp_dialog_to_screen` for direct consumption by tests and standalone widgets. |
| 3 | `ui/dialogs/actress_manager_dialog.py` | Modify | Retain `ManageActressesDialog(QDialog)` base class; wrap `_build_detail_drawer()` in `QScrollArea` (`widgetResizable=True`, `frameShape=NoFrame`), relax `setMinimumSize` to `860×500`, set preferred size `1060×680`, and add `showEvent` clamping in standalone mode. |
| 4 | `ui/dialogs/database_dialog.py` | Modify | Update `DatabaseManagerDialog` to use preferred size `1240×760` and relaxed `setMinimumSize(960, 520)` instead of rigid `1300×840` / `1080×680`. |
| 5 | `ui/dialogs/clip_database_dialog.py` | Modify | Update `ClipDatabaseDialog` to use preferred size `1240×760` and relaxed `setMinimumSize(920, 520)` instead of rigid `1280×800` / `1050×650`. |
| 6 | `ui/dialogs/history_dialog.py` | Modify | Set preferred size `900×580` and relax `setMinimumSize` from `750×550` to `720×460`. |
| 7 | `ui/dialogs/template_dialog.py` | Modify | Set preferred size `760×540` and relax `setMinimumSize` from `720×520` to `680×460`. |
| 8 | `ui/dialogs/publish_preflight_dialog.py` | Modify | Set preferred size `950×580` and relax `setMinimumSize` from `950×580` to `820×480`. |
| 9 | `ui/dialogs/dry_run_dialog.py` | Modify | Set preferred size `920×540` and relax `setMinimumSize` from `900×500` to `780×440`. |
| 10 | `ui/dialogs/relink_dialog.py` | Modify | Set preferred size `880×520` and relax `setMinimumSize` from `880×520` to `740×440`. |
| 11 | `ui/dialogs/tmdb_import_dialog.py` | Modify | Set preferred size `720×600` and relax `setMinimumSize` from `680×540` to `640×480`. |
| 12 | `ui/dialogs/tmdb_token_dialog.py` | Modify | Set preferred size `560×360` and relaxed `setMinimumSize(480, 300)`. |
| 13 | `ui/dialogs/summary_dialog.py` | Modify | Set preferred size `650×450` and relax `setMinimumSize` from `650×450` to `560×380`. |
| 14 | `tests/test_dialog_geometry.py` | Create | New test suite verifying: (1) clamping math against simulated 1280×720 viewport, (2) dynamic minimum size relaxation, (3) multi-monitor offset calculation, (4) `isWindow()` child widget bypass, and (5) idempotency guard. |
| 15 | `docs/designs/responsive-dialog-geometry.md` | Create | Durable technical design record documenting dialog responsive geometry mechanics. |
| 16 | `docs/designs/SITEMAP.md` | Modify | Register `docs/designs/responsive-dialog-geometry.md` in the design document catalog. |

---

### 6.2 Step-by-Step Execution Sequence

1. **Phase 1: Pure Clamping Engine & Design System Core**
   - In `design_system/components/dialog.py`, implement `clamp_dialog_to_screen()`.
   - Update `DSDialog` to store `_preferred_size` and implement `showEvent()` calling `clamp_dialog_to_screen()` under `self.isWindow()` and `not self._clamped_once` conditions.
   - Export `clamp_dialog_to_screen` in `design_system/__init__.py`.

2. **Phase 2: Master-Detail Scroll Containment & Dialog Audits**
   - In `ui/dialogs/actress_manager_dialog.py`, wrap detail drawer in `QScrollArea`, relax minimum sizes, and wire clamping.
   - Update `ui/dialogs/database_dialog.py` and `ui/dialogs/clip_database_dialog.py` to use `1240×760` preferred size and relaxed `520px` minimum heights.
   - Update remaining 8 dialogs in `ui/dialogs/` to use calibrated preferred sizes and relaxed minimum bounds.

3. **Phase 3: Automated Testing & Gate Verification**
   - Create `tests/test_dialog_geometry.py` covering all edge cases.
   - Run CI gate checks:
     * `uv run ruff check .`
     * `uv run ruff format --check .`
     * `uv run pytest tests/test_dialog_geometry.py`
     * Full suite run: `uv run pytest`
     * Worker tests: `cd cloudflare-worker && node --test worker.test.js`
   - Finalize documentation in `docs/designs/responsive-dialog-geometry.md` and update `docs/designs/SITEMAP.md`.

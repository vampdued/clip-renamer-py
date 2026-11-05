# Persistent Activity Strip & Right Tool Drawer

*   **Author:** Antigravity & Clip Renamer Team
*   **Status:** Approved
*   **Date:** 2026-11-05

--------------------------------------------------------------------------------

## Overview

This feature redesigns the right sidebar seam of `ClipRenamerApp` into an extensible, multi-tool workspace modeled after engineering CAD software (STAAD.Pro) and modern developer environments (VS Code). 

It introduces a persistent 36 px Activity Strip pinned to the right edge of the window, paired with an expandable 380 px Content Drawer backed by a `QStackedWidget`. The drawer centralizes clip inspection, cover art assignment, and container diagnostics into dedicated, uncrowded tabs while keeping the central data table fully responsive and uncluttered by modal dialogs.

---

## The Problem

Currently, `rename_app.py` implements a binary right sidebar layout: a horizontal `QSplitter` (`main_splitter`) divides the primary clip table (`file_table`) and the clip inspector (`sidebar_widget`).

This architecture creates three primary bottlenecks:
1. **Single-Purpose Coupling:** The sidebar can host only one widget (`ClipInspectorPanel`). Introducing secondary workflows (such as poster artwork selection, keyframe extraction, or MKV container inspection) currently requires either cluttering modal dialogs or cramming unrelated controls into an already tall inspector form.
2. **Spatial Unpredictability:** When closed via `Ctrl+B` or toolbar toggle, the sidebar completely disappears. There is no persistent spatial anchor on the window edge indicating what secondary tools are available or allowing one-click switching.
3. **Splitter Handle Vulnerability:** If new panels or tabs were placed directly inside the `QSplitter`, resizing the splitter handle to the right edge would crush or hide the navigation controls.

---

## Goals

*   **G1 — Invariant 36 px Activity Strip:** Anchor a fixed 36 px vertical icon strip flush against the right window seam outside `main_splitter` so it never gets crushed, resized, or hidden during splitter interaction.
*   **G2 — Multi-Tool Content Drawer:** Provide an expandable 380 px drawer powered by `QStackedWidget`, hosting three initial tabs:
    *   **Tab 1 (`inspector`):** Embeds existing `ClipInspectorPanel` with zero regressions to form binding, TMDB linking, or live preview.
    *   **Tab 2 (`cover_art`):** Dedicated presenter for poster preview, TMDB artwork cache browsing, and image drop target.
    *   **Tab 3 (`mkv_props`):** Dedicated presenter for video, audio, and subtitle stream breakdown, language tags, and default/forced flags.
*   **G3 — Keyboard & Mouse Ergonomics:**
    *   Clicking an **inactive tab** opens the drawer (if closed) and switches to that tab.
    *   Clicking the **active tab** collapses the drawer (leaving the 36 px strip visible).
    *   `Ctrl+B` toggles the drawer open/closed while preserving the active tab.
    *   `Alt+1`, `Alt+2`, and `Alt+3` directly activate the corresponding tab and expand the drawer.
*   **G4 — Staged Form State Preservation:** Switching between tabs in `QStackedWidget` must not reset or destroy staged, uncommitted text edits in the Inspector form.
*   **G5 — State Persistence:** Persist `sidebar_expanded` (bool), `active_sidebar_tab` (str), and `drawer_width` (int) in `SettingsStore` across app launches.

---

## Non-Goals

*   **Non-Goal 1 — Detachable / Floating Windows:** No floating docks, tear-off panels, or multi-window undocking (`QDockWidget` floating behavior is explicitly excluded).
*   **Non-Goal 2 — Full MKVToolNix Binary Execution in Phase 1:** Heavy child-process batch remuxing or binary orchestration with `mkvmerge` / `mkvpropedit` is deferred to Phase 4. Phase 1 delivers the UI shell, the Inspector migration, and stream inspection wireframe presenters.
*   **Non-Goal 3 — User-Configurable Tab Reordering:** Drag-and-drop tab reordering or custom user-defined tabs are out of scope.

---

## Open Questions

*   **Question 1 (Auto-Open Behavior):** When a user selects a file in `file_table` while the drawer is closed, should the drawer stay closed until explicitly clicked/triggered, or auto-expand? (Recommended: Stay closed; respect user's explicit collapse action).
*   **Question 2 (Inactive Tab Binding):** Should background tabs decode thumbnails or probe media while hidden, or lazily bind only when activated? (Recommended: Lazy binding to minimize memory and CPU churn on large batches).

---

## Critical User Journeys (CUJs)

### CUJ 1: Quick Inspector Inspection & Collapse
*   **Given**: User has loaded 50 video clips into `file_table` with the drawer open to the Inspector tab (380 px).
*   **When**: User clicks the active Inspector icon on the 36 px Activity Strip (or presses `Ctrl+B`).
*   **Then**: The drawer collapses smoothly to 0 px; `file_table` expands to occupy all remaining horizontal width; the 36 px Activity Strip remains pinned on the right with the Inspector tab inactive.

### CUJ 2: Direct Tab Switching with Preserved Staged Edits
*   **Given**: User has selected a clip and typed an uncommitted movie title "Inception" into the Inspector form.
*   **When**: User clicks the "Cover Art" tab icon (or presses `Alt+2`).
*   **Then**: The drawer switches to the Cover Art view without closing. User inspects the poster, then clicks back to the Inspector tab (`Alt+1`). The typed title "Inception" remains intact in the line edit.

### CUJ 3: Shortcut Navigation from Data Table
*   **Given**: User is navigating `file_table` with arrow keys with the drawer collapsed.
*   **When**: User presses `Alt+3`.
*   **Then**: The drawer immediately expands to 380 px, switches to the MKV Properties view, and binds to the currently selected file. Pressing `Escape` returns keyboard focus to `file_table`.

--------------------------------------------------------------------------------

## Technical Plan (Architecture)

### 1. Window Layout & Widget Hierarchy

To prevent the 36 px activity strip from being crushed when the user drags the splitter handle, the layout separates the resizable panes from the fixed tool strip.

```mermaid
graph TD
    CentralWidget["CentralWidget (QVBoxLayout)"]
    CommandBar["CommandBar (CommandToolBar)"]
    WorkArea["WorkAreaWidget (QHBoxLayout, spacing=0, margins=0)"]
    MainSplitter["MainSplitter (QSplitter Horizontal)"]
    ActivityStrip["DSActivityStrip (QFrame, fixedWidth=36px)"]
    FileTable["FileTable (DSTableWidget, stretch=1)"]
    RightDrawer["RightDrawerContainer (QWidget, default 380px)"]
    DrawerHeader["RightDrawerHeader (32px)"]
    DrawerStack["RightDrawerStack (QStackedWidget)"]
    Page0["Page 0: ClipInspectorPanel"]
    Page1["Page 1: CoverArtWireframePanel"]
    Page2["Page 2: MkvPropertiesWireframePanel"]

    CentralWidget --> CommandBar
    CentralWidget --> WorkArea
    WorkArea --> MainSplitter
    WorkArea --> ActivityStrip
    MainSplitter --> FileTable
    MainSplitter --> RightDrawer
    RightDrawer --> DrawerHeader
    RightDrawer --> DrawerStack
    DrawerStack --> Page0
    DrawerStack --> Page1
    DrawerStack --> Page2
```

#### Detailed Layout Mechanics
- `WorkAreaWidget`: A clean `QWidget` configured with `QHBoxLayout`, zero margins, and zero spacing.
  - Left child: `MainSplitter` (`stretch=1`).
  - Right child: `DSActivityStrip` (`fixedWidth=36px`, `stretch=0`).
- `MainSplitter`: `QSplitter(Qt.Orientation.Horizontal)`:
  - Index 0: `FileTable` (`self.file_table`). Collapsible set to `False`.
  - Index 1: `RightDrawerContainer` (`self.drawer_container`). Collapsible set to `True`.
  - Sizes managed explicitly: `[max(400, total_w - drawer_w), drawer_w]` when expanded; `[total_w, 0]` when collapsed.

---

### 2. New Components

#### A. `DSActivityStrip` (`design_system/components/activity_strip.py`)
A modular PySide6 vertical tab strip component conforming to the design tokens:
- Inherits from `QFrame`.
- Object name: `#ActivityStrip`.
- Dimensions: Fixed width 36 px.
- Internal layout: `QVBoxLayout` with margins `(2, 4, 2, 4)` and 4 px spacing.
- Tab items: Managed via internal dataclass `ActivityTabItem`:
  ```python
  @dataclass
  class ActivityTabItem:
      tab_id: str
      title: str
      icon_name: str
      shortcut: str
      button: QToolButton
  ```
- Signals:
  - `tabActivated(str tab_id)`: Emitted when an inactive tab is selected.
  - `collapseRequested()`: Emitted when the already active tab is clicked again.
- API:
  - `add_tab(tab_id: str, title: str, icon_name: str, shortcut: str = "") -> None`
  - `set_active_tab(tab_id: str, emit_signal: bool = True) -> None`
  - `active_tab() -> Optional[str]`
  - `clear_active_tab() -> None`

#### B. `RightDrawerContainer` (`ui/widgets/right_drawer.py`)
Encapsulates drawer header chrome, collapse actions, and page transitions:
- Inherits from `QWidget`.
- Header: Fixed height 32 px.
  - Left: `QLabel#RightDrawerTitle` displaying the active tab's uppercase title with 600 weight and muted text color.
  - Right: `DSButton(variant="ghost", size="sm", icon_name="panel_right_close")` connected to collapse drawer.
- Content: `QStackedWidget#RightDrawerStack`.
- API:
  - `register_page(tab_id: str, title: str, widget: QWidget) -> None`
  - `set_active_page(tab_id: str) -> None`
  - `current_page() -> QWidget`
  - `current_tab_id() -> str`

#### C. Presenter Contract (`SideDrawerPresenter`)
All pages hosted in the drawer implement a consistent duck-typed or abstract protocol:
```python
class SideDrawerPresenter:
    def bind(self, clips: Sequence[VideoFile]) -> None:
        """Update view with selected clips (single or bulk mode)."""
        ...

    def clear(self) -> None:
        """Clear view to empty state when selection is empty."""
        ...

    def refresh_theme(self, theme_name: str) -> None:
        """Update any cached icon tints or delegate colors."""
        ...
```

---

### 3. Selection Dispatch & Lazy Binding Flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Table as ClipTableController
    participant App as ClipRenamerApp
    participant Drawer as RightDrawerContainer
    participant Inspector as ClipInspectorPanel
    participant CoverArt as CoverArtPanel

    User->>Table: Select video row
    Table->>App: selection_changed signal
    App->>App: on_file_select_table()
    alt Drawer is collapsed
        App-->>App: Store selected clips in self._selected_clips (no visual work)
    else Drawer is expanded
        App->>Drawer: current_page()
        alt Active page is Inspector
            App->>Inspector: bind(selected_clips)
            App-->>CoverArt: Mark dirty (needs_bind = True)
        else Active page is CoverArt
            App->>CoverArt: bind(selected_clips)
            App-->>Inspector: Mark dirty (needs_bind = True)
        end
    end
    User->>Drawer: Click "Cover Art" tab (Alt+2)
    Drawer->>Drawer: set_active_page("cover_art")
    opt CoverArt is marked dirty
        Drawer->>CoverArt: bind(self._selected_clips)
        CoverArt-->>CoverArt: needs_bind = False
    end
```

---

### 4. Centralized Styling (`design_system/styles.py`)

All styles are defined in `design_system/styles.py` using tokens, eliminating inline QSS:
```css
/* === Activity Strip (VS Code / STAAD.Pro Seam) === */
QFrame#ActivityStrip {
    background-color: {c.BG_ELEVATED};
    border-left: 1px solid {c.BORDER_DEFAULT};
    min-width: 36px;
    max-width: 36px;
}
QToolButton.activity-strip-tab {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {s.RADIUS_SM}px;
    min-width: 32px;
    max-width: 32px;
    min-height: 32px;
    max-height: 32px;
    padding: 0px;
}
QToolButton.activity-strip-tab:hover {
    background-color: {c.BG_HOVER};
    border-color: {c.BORDER_SUBTLE};
}
QToolButton.activity-strip-tab[active="true"] {
    background-color: {c.BG_SURFACE};
    border-left: 2px solid {c.ACCENT_PRIMARY};
    border-top: 1px solid {c.BORDER_DEFAULT};
    border-bottom: 1px solid {c.BORDER_DEFAULT};
    border-right: 1px solid transparent;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
}

/* === Right Drawer Container === */
QFrame#RightDrawerHeader {
    background-color: {c.BG_CANVAS};
    border-bottom: 1px solid {c.BORDER_DEFAULT};
    min-height: 32px;
    max-height: 32px;
    padding: 0px 8px;
}
QLabel#RightDrawerTitle {
    color: {c.TEXT_SECONDARY};
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.5px;
}
```

---

### 5. Settings & State Persistence

In `settings_store.py`:
- `sidebar_expanded: bool = True` (persisted drawer state).
- `active_sidebar_tab: str = "inspector"` (persisted active tab).
- `drawer_width: int = 380` (stored pixel width, clamped between 300 and 700 px).

On application shutdown:
- Stored into `app_config.json` atomically via `SettingsStore`.

On application launch:
- `restore_ui_state()` restores `main_splitter` sizes and calls `set_active_tab()` without animation jumps.

--------------------------------------------------------------------------------

## Alternatives Considered

### Alternative 1: Horizontal Segmented Tabs Inside Inspector Header

*   **Description**: Retain the current binary sidebar (without an external 36 px strip) and place horizontal segmented tabs (`[ Details | Artwork | MKV ]`) inside the top header of `ClipInspectorPanel`.
*   **Pros**:
    *   Zero horizontal screen waste when the sidebar is collapsed; the table receives 100% of the window width.
    *   Simpler layout tree (no new `WorkAreaWidget` or external strip frame required).
*   **Cons**:
    *   In a 380 px column, 3 or more tab labels become cramped, requiring text truncation or icon-only tabs that look awkward in a header bar.
    *   When the sidebar is collapsed via `Ctrl+B`, all tool indicators vanish. The user cannot see which tool is staged or switch directly to Cover Art without first opening the sidebar and then clicking the tab.
*   **Reason for Rejection**: Fails to provide a persistent, one-click spatial affordance on the window edge and does not scale cleanly beyond two tabs.

---

### Alternative 2: Secondary Bottom Drawer for MKV Stream Tables

*   **Description**: Keep the right sidebar dedicated strictly to clip metadata and cover art, but place multi-track MKV stream inspection and muxing into a collapsible bottom tray (modeled after an IDE terminal or video editor timeline).
*   **Pros**:
    *   Provides full horizontal window width, allowing multi-track tables (Track ID, Codec, Channels, Language, Bitrate, Default/Forced flags) to display without horizontal scrolling.
*   **Cons**:
    *   Divides the main window both horizontally and vertically. On 1080p displays running at 125% scaling (effective height $\approx 864\text{ px}$), stacking a command bar, table, bottom drawer, and status bar leaves less than 300 px of vertical height for the primary clip grid.
    *   Introduces a second `QSplitter`, doubling state persistence complexity and splitter handle management.
*   **Reason for Rejection**: Excessive vertical crowding on standard laptops and 1080p panels. A compact, pill-based stream card list inside a 380 px drawer adequately serves quick inspection without sacrificing vertical table rhythm.

---

### Alternative 3: Standalone Modal Dialogs for Cover Art and MKV Tools

*   **Description**: Leave the main window layout untouched; implement Cover Art assignment and MKVToolNix property editing as modal dialogs (similar to `HistoryDialog` or `TemplateDialog`).
*   **Pros**:
    *   Zero risk of main window regressions or splitter refactoring.
    *   Dialogs can be resized independently or maximized.
*   **Cons**:
    *   Modals are blocking: the user cannot navigate through table rows using the up/down arrow keys while simultaneously checking artwork or inspecting audio stream languages.
    *   Adds dialog opening and closing friction for what should be rapid, per-clip verification during batch renaming.
*   **Reason for Rejection**: Destroys the fluid pairing workflow of inspecting and updating media clips in real time.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### 1. File Touchpoint Matrix

| File Path | Action | Rationale |
|---|---|---|
| `design_system/components/activity_strip.py` | Create | New modular component implementing `DSActivityStrip` (36 px fixed width vertical tool-strip with exclusive tab selection and collapse emission). |
| `design_system/components/__init__.py` | Modify | Export `DSActivityStrip` for consumption in `design_system` and `rename_app.py`. |
| `design_system/__init__.py` | Modify | Re-export `DSActivityStrip` in package `__all__`. |
| `design_system/styles.py` | Modify | Define centralized QSS rules for `#ActivityStrip`, `QToolButton.activity-strip-tab` (`:hover`, `[active="true"]`), and `#RightDrawerHeader`. |
| `design_system/icons.py` | Modify | Ensure icons `"sliders"`, `"image"`, `"layers"`, and `"panel_right_close"` are registered with clean vector geometries. |
| `ui/widgets/right_drawer.py` | Create | Encapsulate the right content drawer (`RightDrawerContainer`), hosting the 32 px header (title + collapse button) and `QStackedWidget`. |
| `ui/wireframe_panels.py` | Create | Provide clean, styled placeholder presenters conforming to `SideDrawerPresenter` for `CoverArtWireframePanel` and `MkvPropertiesWireframePanel`. |
| `rename_app.py` | Modify | Refactor central layout to wrap `main_splitter` + `activity_strip` inside `work_area`, embed `ClipInspectorPanel` in the drawer stack, update `toggle_sidebar()` logic, wire `Alt+1/2/3` shortcuts, and serialize drawer state into the live GUI snapshot. |
| `settings_store.py` | Modify | Add `sidebar_expanded: bool` and `active_sidebar_tab: str` to `AppConfig` and default dictionary. |
| `tests/test_activity_strip.py` | Create | Unit test coverage for `DSActivityStrip` tab additions, activation signals, active property polishing, and collapse signals. |
| `tests/test_right_drawer.py` | Create | Unit test coverage for `RightDrawerContainer` page registration, stack switching, title synchronization, and form preservation. |

---

### 2. Step-by-Step Implementation Sequence

#### Step 1: Design System Component (`DSActivityStrip`)
- Author `design_system/components/activity_strip.py`.
- Define `DSActivityStrip(QFrame)`:
  - Width fixed to 36 px.
  - Internal `QVBoxLayout` with margins `(2, 4, 2, 4)` and spacing `4`.
  - Method `add_tab(tab_id, title, icon_name, shortcut)` creates a 32 × 32 px `QToolButton` with class `"activity-strip-tab"`.
  - Maintain active state tracking; set `btn.setProperty("active", True/False)` and re-polish style.
  - Emit `tabActivated(tab_id)` when an inactive tab is clicked.
  - Emit `collapseRequested()` when the currently active tab is clicked again.
- Register `DSActivityStrip` in `design_system/components/__init__.py` and `design_system/__init__.py`.

#### Step 2: Centralized Design Tokens & Stylesheet Updates
- In `design_system/styles.py`:
  - Add `#ActivityStrip` background `{c.BG_ELEVATED}` and border-left `1px solid {c.BORDER_DEFAULT}`.
  - Add `QToolButton.activity-strip-tab` styling: transparent fill, 4 px radius, `{c.TEXT_MUTED}` icon tint.
  - Add `QToolButton.activity-strip-tab:hover`: `{c.BG_HOVER}` fill, `{c.TEXT_PRIMARY}` icon tint.
  - Add `QToolButton.activity-strip-tab[active="true"]`: `{c.BG_SURFACE}` fill, `{c.ACCENT_PRIMARY}` 2 px left border, `{c.BORDER_DEFAULT}` top/bottom borders.
  - Add `#RightDrawerHeader`: 32 px fixed height, `{c.BG_CANVAS}` fill, `{c.BORDER_DEFAULT}` bottom border.
  - Add `QLabel#RightDrawerTitle`: 12 px font size, semibold weight, `{c.TEXT_SECONDARY}` color.
- In `design_system/icons.py`:
  - Verify vector SVG definitions for `"sliders"` (Inspector), `"image"` (Cover Art), `"layers"` (MKV Props), and `"panel_right_close"`.

#### Step 3: Right Drawer Container & Wireframe Panels
- Author `ui/widgets/right_drawer.py`:
  - `RightDrawerContainer(QWidget)` with `QVBoxLayout(margins=0, spacing=0)`.
  - Header row: `QLabel#RightDrawerTitle` + `DSButton(variant="ghost", size="sm", icon_name="panel_right_close")`.
  - Stack: `QStackedWidget#RightDrawerStack`.
  - Method `register_page(tab_id, title, widget)`.
  - Method `set_active_page(tab_id)` updates `QStackedWidget.setCurrentWidget()` and title label text.
  - Collapse button emits `collapseRequested()`.
- Author `ui/wireframe_panels.py`:
  - Implement `CoverArtWireframePanel(QWidget)` and `MkvPropertiesWireframePanel(QWidget)`.
  - Each panel implements `SideDrawerPresenter` protocol: `bind(clips)`, `clear()`, `refresh_theme(name)`.
  - Render clean, branded placeholder cards explaining upcoming functionality without visual defects.

#### Step 4: Window Layout Refactor & Wiring in `rename_app.py`
- Modify `create_widgets()`:
  - Instantiate `self.activity_strip = DSActivityStrip(self)`.
  - Populate tabs:
    - `"inspector"`: Title "Inspector", Icon "sliders", Shortcut "Alt+1"
    - `"cover_art"`: Title "Cover Art", Icon "image", Shortcut "Alt+2"
    - `"mkv_props"`: Title "MKV Properties", Icon "layers", Shortcut "Alt+3"
  - Instantiate `self.drawer_container = RightDrawerContainer(self)`.
  - Register pages:
    - `self.drawer_container.register_page("inspector", "CLIP INSPECTOR", self.inspector_panel)`
    - `self.drawer_container.register_page("cover_art", "COVER ART & POSTERS", CoverArtWireframePanel(self))`
    - `self.drawer_container.register_page("mkv_props", "MKV STREAM PROPERTIES", MkvPropertiesWireframePanel(self))`
- Modify `setup_layouts()`:
  - Create `self.work_area = QWidget()`.
  - Set `work_layout = QHBoxLayout(self.work_area)` with zero margins and zero spacing.
  - `work_layout.addWidget(self.main_splitter, 1)`
  - `work_layout.addWidget(self.activity_strip, 0)`
  - Update `main_splitter`:
    - Widget 0: `self.file_table` (`collapsible=False`)
    - Widget 1: `self.drawer_container` (`collapsible=True`)
    - Set initial sizes: `[850, 380]`
  - Replace `main_layout.addWidget(self.main_splitter, 1)` with `main_layout.addWidget(self.work_area, 1)`.
- Connect Signals:
  - `self.activity_strip.tabActivated.connect(self._on_activity_tab_activated)`
  - `self.activity_strip.collapseRequested.connect(self.toggle_sidebar)`
  - `self.drawer_container.collapseRequested.connect(self.toggle_sidebar)`
- Refactor `toggle_sidebar()`:
  - If drawer is currently visible: collapse to 0 px via `main_splitter.setSizes([total_w, 0])`, hide `drawer_container`, and call `self.activity_strip.clear_active_tab()`.
  - If drawer is hidden: expand to stored width (default 380 px) via `main_splitter.setSizes([total_w - w, w])`, show `drawer_container`, and activate current tab in `activity_strip`.
- Wire Shortcuts:
  - Add actions for `Alt+1`, `Alt+2`, and `Alt+3` to activate corresponding tab and ensure drawer is expanded.

#### Step 5: Settings Persistence & Live GUI Snapshot
- In `settings_store.py`:
  - Add `sidebar_expanded: bool = True` and `active_sidebar_tab: str = "inspector"` to `AppConfig`.
- In `rename_app.py`:
  - `save_settings()` stores `self.activity_strip.active_tab()` and drawer visibility.
  - `restore_ui_state()` restores active tab and splitter sizes without visual jumps.
  - `_build_snapshot()` includes `"sidebar": {"expanded": bool, "active_tab": str}` in snapshot JSON.

#### Step 6: Test Suite & Verification
- Author `tests/test_activity_strip.py`:
  - Verify tab registration, button sizing, active property toggling, `tabActivated` emission, and `collapseRequested` emission.
- Author `tests/test_right_drawer.py`:
  - Verify `RightDrawerContainer` page registration, stack switching, title synchronization, and child widget preservation.
- Execute validation commands:
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run pytest tests/test_activity_strip.py tests/test_right_drawer.py tests/test_design_system.py`
  - `uv run pytest tests/test_controllers.py tests/test_rename_engine.py`

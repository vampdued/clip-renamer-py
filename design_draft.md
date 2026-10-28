# Desktop Window Layout, Menu Hierarchy & Action Modernization

*   **Author:** Clip Renamer Core Team
*   **Status:** Draft
*   **Date:** 2026-10-28

--------------------------------------------------------------------------------

## Overview

Clip Renamer's desktop presentation layer currently exhibits toolbar clutter, an unorganized menu bar, and legacy status-bar action buttons:
1. **Top Command Bar Clutter & Asymmetry:** A decorative `BrandBadge` (app icon + bold text) occupies ~140px of prime horizontal space, while Undo/Redo controls are completely absent from the toolbar. The template selector sits adrift between spacers in a center-right slot rather than being grouped with presentation controls.
2. **Non-Standard Menu Hierarchy:** Menus lack a standard `Edit` menu (forcing Undo and Redo into `File`), duplicate actions exist across `Settings` and `Tools` (`Naming Templates...`), `View` contains only a single toggle item while column visibility controls are buried in table header context menus, and `View Rename History` is misplaced under `File`.
3. **Legacy Footer Action Buttons:** Footer actions (`rename_btn`, `preview_all_btn`, `history_btn`) use raw `QPushButton` instances with hardcoded strings (e.g., `" Rename Selected Files"`), lacking `DSButton` design tokens, vector SVG icons, and dynamic selection awareness.

This design document formalizes the restructuring of the presentation architecture:
- Reorganizing the Top Command Bar into a clean, 3-zone layout (Data Ingress, History Stack, Selection/Removal on the left; Search in the center; Template Presets, Count Pill, and Inspector Toggle on the right).
- Establishing a standard 6-menu native desktop hierarchy (`File`, `Edit`, `View`, `Tools`, `Settings`, `Help`) with deduplicated actions, column visibility controls, and dedicated Edit shortcuts.
- Modernizing footer action buttons with `DSButton` styling and dynamic selection-aware labels (`"Rename Selected (3)"` / `"Preview All (12)"`).

## The Problem

Desktop media management requires rapid scanning, batch selection, and iterative editing. Currently, operators face several usability bottlenecks:
- **Wasted Toolbar Real Estate:** The persistent `BrandBadge` consumes space that should hold core operational controls like Undo and Redo. Operators must use keyboard shortcuts or dig into the `File` menu to undo mistakes.
- **Cognitive Confusion in Menu Navigation:** Settings and Tools have overlapping template configuration entries. Rename history is filed under `File`, while database tools are in `Tools`. Essential view settings like table columns cannot be discovered or restored from the top menu bar.
- **Unclear Footer Execution Scope:** The primary rename button displays a static label and fails silently or raises a dialog if clicked without active selections. Operators cannot tell at a glance how many files will be impacted before initiating a batch rename.

## Goals

*   **G1: Clean 3-Zone Command Bar:** Eliminate the brand badge from the top toolbar to reclaim 140px; group Left Ingress/History/Selection, Center Search, and Right Template/View controls.
*   **G2: Standard Desktop 6-Menu Hierarchy:** Introduce `Edit` (Undo, Redo, Select All, Select None, Invert Selection, Remove Clips), enrich `View` with direct `Columns ▸` controls and preview refresh, move `Rename History` to `Tools`, and consolidate template/actress settings under `Settings`.
*   **G3: Design System Modernization:** Replace raw `QPushButton` status bar widgets with `DSButton(size="sm")`, leveraging active color tokens, crisp vector icons (adding `"redo"` to `icons.py`), and dynamic labels that reflect live selection counts.
*   **G4: Zero Core Logic Disruption:** Maintain complete backward compatibility with existing controller test hooks, headless snapshot contracts, and rename engine execution.

## Non-Goals

*   Modifying rename engine logic, collision resolution strategies, or database schema.
*   Redesigning the `ClipInspectorPanel` internal fields, validation, or cast chips.
*   Altering CLI commands or MCP server tool contracts.
*   Changing thumbnail generation or background media probing pipelines.

## Open Questions

*   **Question 1**: When 0 clips are highlighted in the table, should the primary action button read `"Rename Selected"` (disabled) or fallback to `"Rename All (N)"`? (Initial direction: `"Rename Selected"` disabled when selection is empty to prevent accidental batch renames).
*   **Question 2**: Should the new `View -> Columns` submenu dynamically mirror the right-click header menu, or should `ClipTableController` expose a single canonical `QMenu` shared by both?

## Critical User Journeys (CUJs)

### CUJ 1: Media Ingress & Rapid Reversible Edits
*   **Given**: An operator has launched Clip Renamer with an empty session.
*   **When**: The operator clicks `Add Files…` on the toolbar, loads 10 video clips, and applies a batch inspector modification (e.g., tags movie title "Leo"). Realizing a typo, the operator clicks `Undo` on the toolbar (or presses `Ctrl+Z`).
*   **Then**: The top toolbar `Undo` button disables, `Redo` enables with tooltip `Redo Movie edit (Ctrl+Y)`, and the table preview immediately rolls back the movie title without touching uncommitted disk files.

### CUJ 2: Selection-Aware Batch Renaming
*   **Given**: 15 clips are loaded in the table. None are currently selected.
*   **When**: The operator inspects the bottom action bar.
*   **Then**: `Rename Selected` is visually disabled (`isEnabled() == False`) with text `Rename Selected`, while `Preview All` reads `Preview All (15)`. When the operator selects 4 rows, `rename_btn` dynamically updates to `Rename Selected (4)` and becomes enabled with commit styling.

### CUJ 3: Table Layout Customization via Main Menu
*   **Given**: An operator working on an ultra-wide monitor wants to inspect audio codec and channels columns.
*   **When**: The operator navigates to `View -> Columns ▸` in the menu bar and checks `Audio Codec` and `Audio Channels`.
*   **Then**: The table displays both columns immediately, and subsequent right-clicks on the table header reflect the same checked state. Clicking `View -> Columns -> Reset Column Layout` restores default column visibility.

## Technical Plan (Architecture)

### 1. Structural Component Architecture

```mermaid
flowchart TD
    MainWindow[rename_app.py: MainWindow]
    
    subgraph TopBar[Top Command Bar - Clean 3-Zone]
        LeftZone[Left Zone: Ingress, History, Selection]
        CenterZone[Center Zone: Search Input]
        RightZone[Right Zone: Template, Count Pill, Inspector Toggle]
        
        LeftZone --> AddBtn["select_files_btn (+ Add Files...)"]
        LeftZone --> Sep1[VLine]
        LeftZone --> UndoBtn["undo_btn (Undo Ctrl+Z)"]
        LeftZone --> RedoBtn["redo_btn (Redo Ctrl+Y)"]
        LeftZone --> Sep2[VLine]
        LeftZone --> SelectBtn["select_btn (Select ▾)"]
        LeftZone --> RemoveBtn["remove_files_btn (Remove)"]
        
        RightZone --> PresetCombo[preset_combo]
        RightZone --> PresetBtn["template_config_btn (⚙)"]
        RightZone --> CountLabel[selection_count_label]
        RightZone --> ToggleSidebar[sidebar_toggle_btn]
    end

    subgraph MenuHierarchy[Standard 6-Menu Desktop Hierarchy]
        M_File["File (Alt+F)"]
        M_Edit["Edit (Alt+E)"]
        M_View["View (Alt+V)"]
        M_Tools["Tools (Alt+T)"]
        M_Settings["Settings (Alt+S)"]
        M_Help["Help (Alt+H)"]
    end

    subgraph FooterBar[Status Bar Action Area]
        PreviewAllBtn["preview_all_btn (Preview All (N))"]
        HistoryBtn["history_btn (History)"]
        RenameBtn["rename_btn (Rename Selected (N))"]
    end

    MainWindow --> TopBar
    MainWindow --> MenuHierarchy
    MainWindow --> FooterBar
```

### 2. Icon Registry Extension (`design_system/icons.py`)

Add the standard Feather/Lucide `"redo"` SVG vector to `SVG_REGISTRY`:
```python
"redo": """<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 7v6h-6"/><path d="M3 17a9 9 0 0 1 9-9 9 9 0 0 1 6 2.3l3 3.7"/></svg>""",
```

### 3. Command Toolbar Rebuild (`rename_app.py`)

- **Eject BrandBadge**: Remove `brand_badge`, `brand_logo_label`, and `brand_title_label`.
- **Assemble Left Box**: Group `select_files_btn` (`variant="primary"`), `undo_btn` (`variant="ghost"`), `redo_btn` (`variant="ghost"`), `select_btn` (`variant="default"` with `DSMenu`), and `remove_files_btn` (`variant="danger"`).
- **Assemble Right Box**: Group `preset_combo`, `template_config_btn` (`variant="ghost"`), `selection_count_label`, and `sidebar_toggle_btn`.
- **Undo Synchronization**: Register `undo_btn` and `redo_btn` state updates inside `_refresh_undo_redo_actions()`:
  ```python
  self.undo_btn.setEnabled(self.undo_stack.can_undo)
  self.undo_btn.setToolTip(
      f"Undo {self.undo_stack.undo_label} (Ctrl+Z)" if self.undo_stack.undo_label else "Undo (Ctrl+Z)"
  )
  self.redo_btn.setEnabled(self.undo_stack.can_redo)
  self.redo_btn.setToolTip(
      f"Redo {self.undo_stack.redo_label} (Ctrl+Y)" if self.undo_stack.redo_label else "Redo (Ctrl+Y)"
  )
  ```

### 4. Menu Hierarchy Reorganization (`rename_app.py`)

Refactor `create_menus()` into 6 private methods:
1. `_create_file_menu()`: Add Files…, Separator, New Project, Open Project, Recent Projects ▸, Save Project, Save Project As…, Separator, Exit.
2. `_create_edit_menu()`: Undo (Ctrl+Z), Redo (Ctrl+Y), Separator, Select All (Ctrl+A), Select None, Invert Selection, Separator, Remove Selected Clips (Del).
3. `_create_view_menu()`: Toggle Inspector Panel (Ctrl+I), Separator, Columns ▸ (`self.table_controller._build_column_menu()`), Separator, Refresh All Previews (F5).
4. `_create_tools_menu()`: Preview All (Ctrl+P), Dry-Run Plan (Ctrl+D), Separator, Clip Database Manager… (Ctrl+Shift+D), Rename History & Undo Log…, Separator, Open Log File.
5. `_create_settings_menu()`: Theme ▸, Separator, File Collision Strategy ▸, Separator, Preferred Resolution…, Preferred Media Format…, Generate Kodi NFO Files, Separator, Manage Actresses…, Naming Templates & Presets…, TMDB API Token…, Library Catalogue ▸.
6. `_create_help_menu()`: Keyboard Shortcuts, About Clip Renamer.

### 5. Footer Modernization (`rename_app.py`)

Replace raw `QPushButton` instantiations:
- `self.preview_all_btn = DSButton("Preview All", variant="default", size="sm", icon_name="preview")`
- `self.history_btn = DSButton("History", variant="ghost", size="sm", icon_name="history")`
- `self.rename_btn = DSButton("Rename Files", variant="primary", size="sm", icon_name="sparkles")`

Update dynamic counter in `update_selection_counter()`:
- `selected > 0`: `rename_btn.setText(f"Rename Selected ({selected})")`, `setEnabled(True)`.
- `selected == 0`: `rename_btn.setText("Rename Selected")`, `setEnabled(False)`.
- `total > 0`: `preview_all_btn.setText(f"Preview All ({total})")`, `setEnabled(True)`.
- `total == 0`: `preview_all_btn.setText("Preview All")`, `setEnabled(False)`.


--------------------------------------------------------------------------------

## Alternatives Considered

### Alternative A: Retaining BrandBadge as a Compact Icon-Only Pill
*   **Pros**: Preserves visual app branding directly inside the top command bar.
*   **Cons**: Redundant with the window title bar ("Clip Renamer - [Project]"); takes up ~32px of toolbar horizontal space; introduces unnecessary non-interactive chrome into an operational toolbar.
*   **Reason for Rejection**: Modern desktop productivity software (VS Code, Chrome, Sublime, Windows Explorer) delegates branding strictly to window title chrome and `Help -> About`. Reclaiming this space prioritizes operational density and prevents toolbar button overflow on lower-resolution displays.

### Alternative B: Placing Template Selector in Center Toolbar or Dedicated Row
*   **Pros**: Maximizes horizontal width for long custom template preset names.
*   **Cons**: Adding a second toolbar row wastes ~36px of vertical table viewport height; placing it in the center crowds the global clip search input.
*   **Reason for Rejection**: The right zone directly precedes the Inspector panel. Keeping the template combo adjacent to the Inspector toggle creates natural visual alignment: formatting configurations sit directly above the live rendered filename preview.

### Alternative C: Confining Undo/Redo Strictly to Edit Menu and Keyboard Shortcuts
*   **Pros**: Keeps the left command bar cluster smaller.
*   **Cons**: Operators making rapid table adjustments lack visual feedback regarding whether uncommitted modifications exist in the undo stack.
*   **Reason for Rejection**: Desktop users editing metadata expect immediate visual confirmation of undo stack depth. Ghost-styled toolbar icon buttons with dynamic tooltips (e.g., `Undo Movie edit (Ctrl+Z)`) provide psychological safety and immediate accessibility.

### Alternative D: Fallback to Renaming All Loaded Clips When Selection is Empty
*   **Pros**: Saves an extra click to "Select All" when an operator wants to batch-rename all loaded files.
*   **Cons**: Extremely dangerous: accidental clicks on the primary commit button could rename dozens of unvetted files without explicit user intention.
*   **Reason for Rejection**: Explicit selection enforces safety in destructive and batch filesystem operations. Disabling `Rename Selected` when selection count is zero prevents unintended mass renames while clearly communicating state through the dynamic label.


--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Security & Privacy**: Zero external network requests or authentication mutations. Presentation-only Qt refactoring.
- **Performance & Latency**: Instantaneous toolbar rendering and menu creation. No background threads blocked; uses native Qt layout caches and vector SVGs.
- **Backward Compatibility & Rollout**: All existing widget attribute references (`rename_btn`, `select_files_btn`, `undo_action`, `redo_action`, etc.) are preserved as direct properties or backward-compatible aliases, ensuring all existing controller unit tests and headless snapshot harnesses continue to function without modification.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### 1. File Modification Inventory

#### `design_system/icons.py` (Modify)
*   **Type / Scope**: Design System Vector Icon Registry
*   **Rationale**: Currently defines `"undo"` but lacks `"redo"`. Adding the official Feather/Lucide `"redo"` SVG vector ensures `DSButton(icon_name="redo")` renders a matching, theme-aware 24x24 vector icon.
*   **Proposed Changes**:
    *   Add `"redo"` entry to `SVG_REGISTRY` mapping to the standard 24x24 stroke-based SVG vector.

#### `rename_app.py` (Modify)
*   **Type / Scope**: Presentation Window Coordinator
*   **Rationale**: Primary file requiring layout restructuring, menu decomposition, and status-bar button modernization.
*   **Proposed Changes**:
    *   **Top Command Bar**:
        *   Remove `brand_badge`, `brand_logo_label`, and `brand_title_label`.
        *   Build `left_box` with `QHBoxLayout`: `select_files_btn` (`variant="primary"`), vertical divider, `undo_btn` (`variant="ghost"`, icon `"undo"`), `redo_btn` (`variant="ghost"`, icon `"redo"`), vertical divider, `select_btn` (`variant="default"` with `DSMenu`), `remove_files_btn` (`variant="danger"`).
        *   Keep centered search bar flanked by expanding spacers.
        *   Build `right_box` with `QHBoxLayout`: `template_lbl`, `preset_combo`, `template_config_btn` (`variant="ghost"`, icon `"template"`), `selection_count_label`, and `sidebar_toggle_btn`.
    *   **Undo Stack Callback Integration**:
        *   Extend `_refresh_undo_redo_actions()` to update `undo_btn` and `redo_btn` `setEnabled()` status and set dynamic tooltips (`f"Undo {label} (Ctrl+Z)"`).
    *   **Menu Hierarchy Refactor**:
        *   Split `create_menus()` into 6 modular private helper methods:
            1. `_create_file_menu()`: File operations, Project persistence, Exit.
            2. `_create_edit_menu()`: Undo, Redo, Select All/None/Invert, Remove Clips.
            3. `_create_view_menu()`: Toggle Inspector Panel, Columns ▸ submenu (wired to `self.table_controller._build_column_menu()`), Refresh All Previews.
            4. `_create_tools_menu()`: Preview All, Dry-Run Plan, Clip Database Manager…, Rename History & Undo Log…, Open Log File.
            5. `_create_settings_menu()`: Theme ▸, Collision Strategy ▸, Media Preferences, Manage Actresses…, Naming Templates & Presets…, TMDB API Token…, Library Catalogue ▸.
            6. `_create_help_menu()`: Keyboard Shortcuts, About Clip Renamer.
    *   **Footer Status Bar Modernization**:
        *   Replace raw `QPushButton` instantiations with `DSButton(size="sm")` for `preview_all_btn`, `history_btn`, and `rename_btn` (`variant="primary"`).
        *   Update `update_selection_counter()`:
            *   When `selected > 0`: `rename_btn.setText(f"Rename Selected ({selected})")`, enabled.
            *   When `selected == 0`: `rename_btn.setText("Rename Selected")`, disabled.
            *   When `total > 0`: `preview_all_btn.setText(f"Preview All ({total})")`, enabled.
            *   When `total == 0`: `preview_all_btn.setText("Preview All")`, disabled.

#### `tests/test_ui_layout.py` (Create)
*   **Type / Scope**: UI & Layout Unit Test Suite
*   **Rationale**: Explicitly test the new layout hierarchy, menu structure, and dynamic button states without relying on manual visual verification.
*   **Proposed Changes**:
    *   Test `undo_btn` and `redo_btn` enabled/disabled states against `UndoStack`.
    *   Test dynamic text and enabled states on `rename_btn` and `preview_all_btn` as rows are added, selected, and cleared.
    *   Test 6-menu bar existence (`File`, `Edit`, `View`, `Tools`, `Settings`, `Help`) and menu action counts.
    *   Verify `View -> Columns` submenu contains all standard column toggles.

### 2. Verification Plan

*   **Static Analysis & Linting**:
    *   `uv run ruff check .`
    *   `uv run ruff format --check .`
*   **Unit & Controller Tests**:
    *   `uv run pytest tests/test_ui_layout.py`
    *   `uv run pytest tests/test_controllers.py`
    *   `uv run pytest tests/test_inspector_panel.py`
    *   `uv run pytest tests/test_undo_stack.py`
*   **Full Test Suite & Worker Gateway**:
    *   `uv run pytest` (928 tests)
    *   `cd cloudflare-worker && node --test worker.test.js` (18 tests)
*   **Visual Smoke & Acceptance**:
    *   Launch application with `uv run rename_app.py` or inspect with screenshot tool to verify crisp layout alignment, correct button padding, and responsive resizing.

--------------------------------------------------------------------------------

*Drafted with EGM*

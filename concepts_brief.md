# Desktop Window Layout, Menu Hierarchy & Action Modernization

* **Author:** Clip Renamer Core Team
* **Date:** 2026-10-28

## Overview

Clip Renamer's desktop presentation layer currently exhibits toolbar clutter, an unorganized menu bar, and legacy status-bar action buttons:
1. **Top Command Bar Clutter & Asymmetry:** A decorative `BrandBadge` (app icon + bold text) occupies ~140px of prime horizontal space, while Undo/Redo controls are completely absent from the toolbar. The template selector sits between spacers in a center-right slot rather than being grouped with presentation toggles.
2. **Non-Standard Menu Hierarchy:** Menus lack a standard `Edit` menu (forcing Undo and Redo into `File`), duplicate actions exist across `Settings` and `Tools` (`Naming Templates...`), `View` contains only a single toggle item while column visibility controls are buried in header context menus, and `View Rename History` is misplaced under `File`.
3. **Legacy Footer Action Buttons:** Footer actions (`rename_btn`, `preview_all_btn`, `history_btn`) use raw `QPushButton` instances with hardcoded strings (e.g. `" Rename Selected Files"`), lacking `DSButton` design tokens, vector SVG icons, and dynamic selection awareness.

This feature restructures the presentation architecture into a clean, 3-zone command toolbar (Data Ingress, History Stack, Selection/Removal on the left; Search in the center; Template Presets, Count Pill, and Inspector Toggle on the right), establishes a standard 6-menu hierarchy (`File`, `Edit`, `View`, `Tools`, `Settings`, `Help`) with deduplicated actions and column visibility controls, and modernizes the footer action buttons with `DSButton` styling and dynamic selection-aware labels.

## Analysis

### Lens 1: Design & Ergonomics (`egm-design`)
- **Brand Chip Ejection:** The window title bar already displays `"Clip Renamer - [Project Name]"`. A branded badge inside the active operational toolbar violates desktop productivity standards and wastes ~140px of width. Removing it prevents toolbar crowding on standard 1080p and 1200px laptop displays.
- **Left Zone Rhythm & Fitts's Law:** Grouping controls into semantic clusters separated by thin vertical dividers (`QFrame[frameShape="VLine"]`) creates clear visual rhythm:
  1. *Ingress:* `Add Files…` (`DSButton(variant="primary", size="sm", icon_name="plus")`).
  2. *History:* `Undo` & `Redo` (`DSButton(variant="ghost", size="sm")`), grouped tightly with tooltips showing the dynamic action name (e.g., `Undo Movie edit (Ctrl+Z)`).
  3. *Selection/Pruning:* `Select` (`DSButton(variant="default", size="sm")`) and `Remove` (`DSButton(variant="danger", size="sm")`).
- **Right Zone View & Template Alignment:** Locating `Template:` directly beside `Inspector` groups all presentation and output-formatting toggles together. When the inspector opens on the right (380px width), the template configuration sits directly in the user's line of sight above the live filename preview.
- **Footer Balance & Visual Focal Point:** Status bars on Windows should not host bulky default buttons. Using `DSButton(size="sm")` ensures a compact 28px height that fits flush in `QStatusBar` without expanding status bar vertical margins. The `Rename` button becomes the primary visual anchor (`variant="primary"` with `"sparkles"` or `"rename"` icon).

### Lens 2: Deep Codebase Details (`egm-codebase-details`)
- **Missing `"redo"` Vector in Icon Registry:** In `design_system/icons.py`, `SVG_REGISTRY` contains `"undo"`, but has no `"redo"` entry. The Feather/Lucide `redo` SVG vector must be added:
  ```xml
  <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 7v6h-6"/><path d="M3 17a9 9 0 0 1 9-9 9 9 0 0 1 6 2.3l3 3.7"/></svg>
  ```
- **UndoStack Callback Synchronization:** `rename_app.py` already registers `self.undo_stack.set_changed_callback(self._refresh_undo_redo_actions)`. `_refresh_undo_redo_actions()` must be extended to update the new toolbar buttons:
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
- **Column Visibility Integration:** `ClipTableController` implements `_build_column_menu()`. The new `View -> Columns` submenu can directly delegate to `self.table_controller._build_column_menu()` so the table header context menu and the application menu bar share identical state and signals.
- **Backward-Compatibility Aliases:** Test hooks must remain valid: `self.rename_btn`, `self.preview_all_btn`, `self.history_btn`, `self.select_files_btn`, `self.select_btn`, `self.remove_files_btn`, `self.select_all_btn`, and `self.select_none_btn`.

### Lens 3: Systemic & Zoom-Out Perspective (`egm-zoom-out`)
- **Display Geometry & Min Dimensions:** The app enforces `self.setMinimumSize(min(1200, width), min(750, height))`. At 1200px width:
  - Left Zone: ~320px
  - Center Zone (Search): ~280px
  - Right Zone: ~380px
  - Spacers: ~220px total (~110px each)
  This guarantees zero layout clipping or horizontal button wrapping across all supported display scaling ratios (100% to 150% DPI).
- **Keyboard-First Power User Parity:** Standard Windows Alt accelerators: `Alt+F` (File), `Alt+E` (Edit), `Alt+V` (View), `Alt+T` (Tools), `Alt+S` (Settings), `Alt+H` (Help).
- **Snapshot & Headless Control Plane Stability:** Headless control plane and snapshot servers query controller state (`table_controller.selection_changed`, `inspector_panel.formChanged`). UI layout reorganization leaves the snapshot contract completely unaffected.

### Lens 4: Mental Models & Comprehension (`egm-comprehension`)
- **Eliminating Cognitive Friction:** Having "Naming Templates..." in both Settings and Tools created ambiguity about whether one was a preset selector and the other an editor. Unified under `Settings -> Naming Templates & Presets…`, with direct access from the toolbar config icon.
- **Relocating Rename History:** History in `File` was jarring because file menus represent filesystem storage, not mutation timelines. Moving it to `Tools -> Rename History & Undo Log…` (and referencing Undo in `Edit`) matches user mental models from IDEs and media tools.
- **Clear Action Consequence:** Currently, clicking "Rename Selected Files" with 0 files selected displays a warning dialog. The new state dynamically reads `"Rename Selected (3)"` when 3 rows are selected, or disabled `"Rename Selected"` when none are highlighted. This communicates execution scope before the click.

### Lens 5: Implementation Readiness & Feasibility (`egm-implementation-readiness`)
- Five clear staging steps:
  1. Add `"redo"` SVG vector to `design_system/icons.py`.
  2. Rebuild Command Toolbar in `rename_app.py:create_widgets`.
  3. Restructure menus into 6 standard categories via private helper builders in `rename_app.py`.
  4. Modernize footer action buttons with `DSButton(size="sm")` and dynamic selection wiring in `update_selection_counter()`.
  5. Run test suites (`tests/test_controllers.py`, `tests/test_inspector_panel.py`) and CI lint checks.

### Lens 6: Structural & Modular Cleanliness (`egm-structural`)
- `rename_app.py` remains a coordinator window, delegating table column operations to `ClipTableController`.
- Menu construction is refactored into focused private helper methods (`_create_file_menu()`, `_create_edit_menu()`, `_create_view_menu()`, `_create_tools_menu()`, `_create_settings_menu()`, `_create_help_menu()`) to preserve readability and maintainability.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  * Reorganize Top Command Bar into clean 3-zone layout (Left: Add Files, Undo, Redo, Select, Remove; Center: Search; Right: Template Preset combo, Template Config, Count Pill, Inspector toggle).
  * Remove redundant brand badge from Top Command Bar.
  * Add Feather SVG `"redo"` vector to `design_system/icons.py`.
  * Create standard 6-menu hierarchy (`File`, `Edit`, `View`, `Tools`, `Settings`, `Help`).
  * Surface Table Column visibility toggles in `View -> Columns`.
  * Move Rename History to `Tools` and consolidate Naming Templates under `Settings`.
  * Modernize footer buttons with `DSButton(size="sm")` and dynamic selection-aware labels (`"Rename Selected (3)"` / `"Preview All (12)"`).
  * Preserve backward compatibility for test attribute references.

* **Out-of-Scope Non-Goals:**
  * Changing core rename engine logic, collision resolution strategies, or database schema.
  * Changing inspector panel internal fields or validation logic.
  * Modifying CLI or MCP server tool schemas.

## Key Decisions & Staging for Next Steps

### Architectural Layout Map
```
PROPOSED TOP COMMAND BAR (Clean 3-Zone Layout):
+------------------------------------------------------------------------------------------------------------------+
| [Add Files…] | [Undo] [Redo] | [Select ▾] [Remove]  <Spacer>  [Search clips... (Ctrl+F)]  <Spacer>  [Template: Combo [⚙]] [N of M] [Inspector] |
+------------------------------------------------------------------------------------------------------------------+
  \_________________ Left Zone _________________/               \___ Center Zone ___/          \_________________ Right Zone _________________/
   Ingress  |  History Stack  |  Selection/Prune                      Search                       Formatting  |  Count  |  Panel Toggle
```

### Menu Structure
1. **File:** Add Files…, Separator, New Project, Open Project, Recent Projects ▸, Save Project, Save Project As…, Separator, Exit.
2. **Edit:** Undo (Ctrl+Z), Redo (Ctrl+Y), Separator, Select All (Ctrl+A), Select None, Invert Selection, Separator, Remove Selected Clips (Del).
3. **View:** Toggle Inspector Panel (Ctrl+I), Separator, Columns ▸ (Original, Movie, Year, Cast, Episode, Resolution, Media Format, Video Codec, Audio Codec, Audio Channels, Source, Size, Duration, Target Filename, Status, Reset Column Layout), Separator, Refresh All Previews (F5).
4. **Tools:** Preview All (Ctrl+P), Dry-Run Plan (Ctrl+D), Separator, Clip Database Manager… (Ctrl+Shift+D), Rename History & Undo Log…, Separator, Open Log File.
5. **Settings:** Theme ▸ (Light, Dark), Separator, File Collision Strategy ▸ (Ask, Skip, Suffix, Overwrite), Separator, Preferred Resolution…, Preferred Media Format…, Generate Kodi NFO Files, Separator, Manage Actresses…, Naming Templates & Presets…, TMDB API Token…, Library Catalogue ▸.
6. **Help:** Keyboard Shortcuts, About Clip Renamer.

### Next Steps Staging
1. Update `design_system/icons.py` with `"redo"` SVG vector.
2. Refactor `rename_app.py` command toolbar and menu builders.
3. Update status bar action buttons to `DSButton` with dynamic selection wiring.
4. Verify with test suite and visual inspection.

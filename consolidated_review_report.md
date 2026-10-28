# Consolidated Document Review Report: Desktop Layout, Menus & Action Modernization

**Target File:** [`docs/designs/desktop-layout-and-menus.md`](file:///c:/Users/VampDued/Documents/clip-renamer-py/docs/designs/desktop-layout-and-menus.md)  
**Feature Scope:** Lines 1–187  
**Detailed Plan Scope:** Lines 188–252  
**Evaluation Mode:** REVIEW (Full-Flow Audit)  
**Reviewer Lenses:** `[egm-zoom-out, egm-comprehension, egm-design, egm-structural, egm-style, egm-implementation-readiness, egm-codebase-details]`  
**Standards Evaluated Against:** `zoom-out-standard.md`, `re-implementation-standard.md`, `feature-spec-standard.md`, `implementation-readiness-standard.md`

---

## Executive Summary & Triage Overview

The design document outlines a much-needed visual and ergonomic modernization of Clip Renamer's presentation layer: eliminating toolbar clutter, standardizing the menu bar to a native 6-menu hierarchy, and modernizing footer commit actions.

However, the evaluation across all 7 specialized Goldfish lenses identified **4 🔴 Blockers**, **7 🟡 Majors**, and **5 🟢 Nits**. The most critical deficiencies involve:
1. Omitted signal-slot connections for new Undo/Redo toolbar buttons (resulting in non-functional buttons).
2. Direct breach of Design System token semantics by assigning `variant="primary"` (blue) to `rename_btn` instead of `variant="commit"` (emerald).
3. Leaving Open Question 2 unresolved while prescribing a stale, private `_build_column_menu()` call for the View menu.
4. An incomplete code snippet for `_refresh_undo_redo_actions()` that, if applied, breaks existing `QAction` menu items and keyboard shortcuts.

### Severity Breakdown
* 🔴 **Blockers:** 4
* 🟡 **Majors:** 7
* 🟢 **Nits:** 5
* **Total Prioritized Findings:** 16

---

## Traceability Matrix

| Finding ID | Severity | Reviewer Lens | Target Scope | Evaluation Rubric | Short Description |
|---|---|---|---|---|---|
| **B1** | 🔴 Blocker | `egm-comprehension`, `egm-implementation-readiness` | Lines 79–80, 121, 123–129, 204, 207–208 | Re-Implementation (§Missing Signals) | Missing `clicked.connect` for `undo_btn` and `redo_btn` |
| **B2** | 🔴 Blocker | `egm-codebase-details`, `egm-design` | Lines 57, 146, 218 | Feature Spec (§Design Tokens) | `rename_btn` assigned `variant="primary"` instead of `variant="commit"` |
| **B3** | 🔴 Blocker | `egm-zoom-out`, `egm-structural`, `egm-comprehension` | Lines 45–46, 136, 213 | Zoom-Out (§Architecture & API Boundary) | Unresolved Open Question 2 leaves View column sync broken and private |
| **B4** | 🔴 Blocker | `egm-codebase-details`, `egm-comprehension` | Lines 123–129, 207–208 | Re-Implementation (§Snippet Completeness) | `_refresh_undo_redo_actions()` snippet omits QAction text/enabled updates |
| **M1** | 🟡 Major | `egm-zoom-out`, `egm-style` | Lines 136, 213 | Feature Spec (§Ergonomics & Shortcuts) | Sidebar toggle shortcut arbitrarily changed from `Ctrl+B` to `Ctrl+I` |
| **M2** | 🟡 Major | `egm-implementation-readiness`, `egm-zoom-out` | Lines 188–224 | Implementation Readiness (§File Inventory) | File Modification Inventory missing `ui/controllers/clip_table_controller.py` |
| **M3** | 🟡 Major | `egm-comprehension`, `egm-style` | Lines 146, 150, 218, 221 | Re-Implementation (§State Transitions) | `rename_btn` startup text flips between `"Rename Files"` and `"Rename Selected"` |
| **M4** | 🟡 Major | `egm-structural`, `egm-implementation-readiness` | Lines 139, 216 | Feature Spec (§Completeness) | Phantom `Keyboard Shortcuts` Help item without dialog or implementation plan |
| **M5** | 🟡 Major | `egm-zoom-out`, `egm-comprehension` | Lines 136–137, 213–214 | Zoom-Out (§Subsystem Semantics) | Semantic confusion between `Refresh All Previews` (View) and `Preview All` (Tools) |
| **M6** | 🟡 Major | `egm-codebase-details`, `egm-comprehension` | Lines 135, 212 | Implementation Readiness (§Focus Collisions) | Window-scoped `Del` shortcut on Edit menu conflicts with cell/form text editing |
| **M7** | 🟡 Major | `egm-codebase-details`, `egm-zoom-out` | Lines 138, 215 | Zoom-Out (§Subsystem Integration) | `Library Catalogue ▸` submenu redesign breaks `_update_library_indicator()` contract |
| **N1** | 🟢 Nit | `egm-style` | Lines 138, 215 | Feature Spec (§Typography & HIG) | Misleading ellipsis `…` on checkable toggle options in Settings menu |
| **N2** | 🟢 Nit | `egm-codebase-details` | Lines 120, 203 | Re-Implementation (§Dead Code) | Dead code risk for `get_app_logo_pixmap` after BrandBadge ejection |
| **N3** | 🟢 Nit | `egm-implementation-readiness` | Line 245 | Implementation Readiness (§Verification) | Hardcoded test count (`928 tests`) creates immediate documentation drift |
| **N4** | 🟢 Nit | `egm-codebase-details` | Lines 121, 184 | Implementation Readiness (§Compatibility) | Omission of legacy test aliases `select_all_btn` and `select_none_btn` |
| **N5** | 🟢 Nit | `egm-design`, `egm-comprehension` | Lines 78, 81 | Re-Implementation (§Widget Layout) | Missing construction specification for `VLine` dividers in Command Bar |

---

## Prioritized Findings (Blockers ➔ Major ➔ Nits)

### 🔴 Blockers

#### [B1] Missing Signal Connection for Undo & Redo Toolbar Buttons
* **Reviewer Lens:** `egm-comprehension`, `egm-implementation-readiness`
* **Affected Scope:** Lines 79–80, 121, 123–129, 204, 207–208
* **Discrepancy Description**: Section 3 and the Detailed Implementation Plan specify creating `undo_btn` and `redo_btn` inside `left_box` and updating their `isEnabled()` status and tooltips in `_refresh_undo_redo_actions()`. However, nowhere does the specification connect their `clicked` signals to `self.undo_session_command` and `self.redo_session_command`.
* **Rationale & Recommendation**: Without signal wiring, the buttons are non-interactive decorations. Explicitly specify the connection in `rename_app.py:create_widgets()`:
  ```python
  self.undo_btn.clicked.connect(self.undo_session_command)
  self.redo_btn.clicked.connect(self.redo_session_command)
  ```
  Note that `connect_signals()` should NOT duplicate this connection, consistent with the existing policy documented at line 1089 of `rename_app.py`.

---

#### [B2] Semantic Token Breach: Primary Variant Specified for Commit Action (`rename_btn`)
* **Reviewer Lens:** `egm-codebase-details`, `egm-design`
* **Affected Scope:** Lines 57, 146, 218
* **Discrepancy Description**: In Section 5 (line 146) and Detailed Implementation Plan (line 218), `rename_btn` is instantiated as `DSButton("Rename Files", variant="primary", size="sm", icon_name="sparkles")`. In CUJ 2 (line 57), it is described as having `"commit styling"`. In `design_system/tokens.py` (lines 44–45) and `design_system/styles.py` (lines 217–228), `variant="primary"` maps to `ACCENT_PRIMARY` (blue, used for ingress like `Add Files…`), whereas `variant="commit"` maps to `ACCENT_COMMIT` (emerald green, specifically reserved for destructive or irreversible batch operations like renaming).
* **Rationale & Recommendation**: Using `variant="primary"` violates design system token semantics and contradicts the CUJ specification. Change `variant="primary"` to `variant="commit"` in both Section 5 (line 146) and Section 1 of Detailed Implementation Plan (line 218):
  ```python
  self.rename_btn = DSButton("Rename Selected", variant="commit", size="sm", icon_name="sparkles")
  ```

---

#### [B3] Unresolved Open Question 2 Leaving View Menu Column Synchronization Broken & Unspecified
* **Reviewer Lens:** `egm-zoom-out`, `egm-structural`, `egm-comprehension`
* **Affected Scope:** Lines 45–46, 136, 213
* **Discrepancy Description**: Open Question 2 asks: *"Should the new View -> Columns submenu dynamically mirror the right-click header menu, or should ClipTableController expose a single canonical QMenu shared by both?"* This question is left unanswered. However, lines 136 and 213 prescribe calling `self.table_controller._build_column_menu()`. In Qt, calling `_build_column_menu()` once during window initialization returns a `DSMenu` populated with actions reflecting column states at startup. If the user toggles a column via the table header context menu later, the `View -> Columns` menu checkmarks become permanently stale. Moreover, in Qt, sharing a single `QMenu` instance across both menubar submenus and context menus leads to re-parenting and execution issues.
* **Rationale & Recommendation**: Resolve Question 2 explicitly. Have `ClipTableController` expose a public `create_column_menu(parent)` factory or have `_create_view_menu` build the menu dynamically on the `aboutToShow` signal:
  ```python
  self.columns_menu.aboutToShow.connect(self._sync_columns_menu)
  ```
  Alternatively, wire `ClipTableController.column_visibility_changed` to update the check states of the `QAction`s in `self.columns_menu`. Document this architecture and remove Question 2 from Open Questions.

---

#### [B4] Overwriting `_refresh_undo_redo_actions()` Code Snippet Breaks Existing Menu Actions
* **Reviewer Lens:** `egm-codebase-details`, `egm-comprehension`
* **Affected Scope:** Lines 123–129, 207–208
* **Discrepancy Description**: Section 3 (lines 124–129) provides a code snippet for `_refresh_undo_redo_actions()` that only updates `self.undo_btn` and `self.redo_btn`. In `rename_app.py` (lines 1215–1225), `_refresh_undo_redo_actions()` currently updates `self.undo_action` and `self.redo_action` (`setText` and `setEnabled`). A developer following the provided snippet literally would delete or omit the action updates, breaking the Edit menu and keyboard shortcut states.
* **Rationale & Recommendation**: Present the complete, updated method in the spec showing that BOTH the QActions and the toolbar buttons are synchronized:
  ```python
  def _refresh_undo_redo_actions(self) -> None:
      undo_label = self.undo_stack.undo_label
      undo_text = f"&Undo {undo_label}" if undo_label else "&Undo"
      if hasattr(self, "undo_action"):
          self.undo_action.setText(undo_text)
          self.undo_action.setEnabled(self.undo_stack.can_undo)
      if hasattr(self, "undo_btn"):
          self.undo_btn.setEnabled(self.undo_stack.can_undo)
          self.undo_btn.setToolTip(f"Undo {undo_label} (Ctrl+Z)" if undo_label else "Undo (Ctrl+Z)")

      redo_label = self.undo_stack.redo_label
      redo_text = f"&Redo {redo_label}" if redo_label else "&Redo"
      if hasattr(self, "redo_action"):
          self.redo_action.setText(redo_text)
          self.redo_action.setEnabled(self.undo_stack.can_redo)
      if hasattr(self, "redo_btn"):
          self.redo_btn.setEnabled(self.undo_stack.can_redo)
          self.redo_btn.setToolTip(f"Redo {redo_label} (Ctrl+Y)" if redo_label else "Redo (Ctrl+Y)")
  ```

---

### 🟡 Major Issues

#### [M1] Undocumented Breaking Shortcut Change: Sidebar Toggle `Ctrl+B` Changed to `Ctrl+I`
* **Reviewer Lens:** `egm-zoom-out`, `egm-style`
* **Affected Scope:** Lines 136, 213 (compared against `rename_app.py:739, 960`)
* **Discrepancy Description**: In `rename_app.py`, `toggle_sidebar_action` has shortcut `Ctrl+B` (standard for sidebars across VS Code, modern IDEs, and Clip Renamer). Line 136 lists `Toggle Inspector Panel (Ctrl+I)` without justification or migration plan.
* **Rationale & Recommendation**: Changing established shortcuts harms muscle memory and breaks existing documentation. Retain `Ctrl+B` (or support both `Ctrl+B` and `Ctrl+I` via `QAction.setShortcuts`). If `Ctrl+I` was chosen for "Inspector", document the rationale and update the toolbar button tooltip (`sidebar_toggle_btn`) to match.

---

#### [M2] Incomplete File Modification Inventory Missing `ClipTableController` and Style Assets
* **Reviewer Lens:** `egm-implementation-readiness`, `egm-zoom-out`
* **Affected Scope:** Lines 188–224
* **Discrepancy Description**: Section 1 of the Detailed Implementation Plan only lists `design_system/icons.py`, `rename_app.py`, and `tests/test_ui_layout.py`. It relies on `self.table_controller._build_column_menu()`, which is a private method in `ui/controllers/clip_table_controller.py`. Furthermore, if separators `Sep1[VLine]` and `Sep2[VLine]` (lines 78, 81) require design tokens or stylesheet rules in `design_system/styles.py`, that file is missing too.
* **Rationale & Recommendation**: Add `ui/controllers/clip_table_controller.py` to the File Modification Inventory to formalize the column menu helper as a public method (`build_column_menu()` with an alias for backwards compatibility). Specify whether `styles.py` requires updates for toolbar vertical dividers.

---

#### [M3] Inconsistent Initial Label for `rename_btn` at Application Startup
* **Reviewer Lens:** `egm-comprehension`, `egm-style`
* **Affected Scope:** Lines 146 vs 150 vs 218 vs 221
* **Discrepancy Description**: Lines 146 and 218 instantiate `rename_btn` with `"Rename Files"`. Lines 150 and 221 specify that when `selected == 0`, `rename_btn.setText("Rename Selected")` and `setEnabled(False)`. On startup with an empty session (0 files loaded, 0 selected), `update_selection_counter()` sets `"Rename Selected"`, causing an immediate text flip if initialized to `"Rename Files"`.
* **Rationale & Recommendation**: Standardize the default initialization string to `"Rename Selected"` with `setEnabled(False)` upon widget creation:
  ```python
  self.rename_btn = DSButton("Rename Selected", variant="commit", size="sm", icon_name="sparkles")
  self.rename_btn.setEnabled(False)
  ```

---

#### [M4] Phantom Help Action: "Keyboard Shortcuts" Undefined in Architecture and Implementation
* **Reviewer Lens:** `egm-structural`, `egm-implementation-readiness`
* **Affected Scope:** Lines 139, 216
* **Discrepancy Description**: Lines 139 and 216 add `Keyboard Shortcuts` to `_create_help_menu()`. However, `rename_app.py` has no `KeyboardShortcutsDialog`, no action handler, and no implementation plan or test for this feature.
* **Rationale & Recommendation**: Either define a minimal modal dialog listing standard shortcuts (`Ctrl+Z`, `Ctrl+Y`, `Ctrl+A`, `Ctrl+O`, `Ctrl+S`, `Ctrl+F`, `Ctrl+B`, `Del`, `F5`) in `ui/dialogs/`, or explicitly defer `Keyboard Shortcuts` as a future milestone and omit it from the `_create_help_menu()` deliverable for this scope.

---

#### [M5] Ambiguity Between `Refresh All Previews (F5)` in View and `Preview All (Ctrl+P)` in Tools
* **Reviewer Lens:** `egm-zoom-out`, `egm-comprehension`
* **Affected Scope:** Lines 136–137, 213–214
* **Discrepancy Description**: The spec introduces `Refresh All Previews (F5)` under `View` and `Preview All (Ctrl+P)` under `Tools`. In `rename_app.py`, `table_controller.refresh_all_previews()` repaints existing formatted strings, while `self.preview_all()` runs the full `RenameEngine` pipeline to regenerate new filenames. The spec does not define which slot `Refresh All Previews` connects to, leading to confusion between visual repaint vs full preview recalculation.
* **Rationale & Recommendation**: Explicitly define the slot for each:
  - `View -> Refresh All Previews (F5)` should trigger `self.preview_all()`, ensuring the user sees an updated state.
  - Clarify the naming: rename `View -> Refresh All Previews` to `Refresh Previews (F5)` and make `Tools -> Preview All New Names (Ctrl+P)` point to the same canonical preview generator, or consolidate them.

---

#### [M6] Window-Level Shortcut Hazard for `Remove Selected Clips (Del)` in Edit Menu
* **Reviewer Lens:** `egm-codebase-details`, `egm-comprehension`
* **Affected Scope:** Lines 135, 212
* **Discrepancy Description**: Adding `Remove Selected Clips (Del)` to the native `Edit` menu with shortcut `Del` (or `QKeySequence.StandardKey.Delete`) creates a dangerous focus collision. In Qt, if a window-level action intercepts `Del`, pressing `Delete` while editing a cell in `DSTableWidget` or typing inside a `QLineEdit` in `ClipInspectorPanel` can trigger the clip removal action instead of deleting text characters.
* **Rationale & Recommendation**: Specify `Qt.ShortcutContext.WidgetWithChildrenShortcut` or configure the table as the shortcut parent. Alternatively, preserve the existing table key press handler for `Key_Delete` and keep the Edit menu shortcut contextual, ensuring active line edits consume the `Key_Delete` event first.

---

#### [M7] Library Catalogue Settings Submenu Contract Underspecified
* **Reviewer Lens:** `egm-codebase-details`, `egm-zoom-out`
* **Affected Scope:** Lines 138, 215
* **Discrepancy Description**: Line 138 consolidates settings into: `Library Catalogue ▸`. In the current codebase, `self.library_catalogue_action` is a direct QAction in `settings_menu` whose text is dynamically mutated by `_update_library_indicator()` (`Library Catalogue: Connected (...)` or `Library Catalogue: Not configured`), accompanied by `clear_library_catalogue_action`. The spec does not explain whether `Library Catalogue ▸` is a submenu containing `Choose Catalogue...` and `Clear Catalogue`, or how `_update_library_indicator()` will update the submenu title.
* **Rationale & Recommendation**: Specify the submenu structure clearly:
  - Submenu `self.library_menu = DSMenu("Library Catalogue", settings_menu)`
  - `self.library_catalogue_action = self.library_menu.addAction(...)`
  - `self.clear_library_catalogue_action = self.library_menu.addAction("Clear Library Catalogue", ...)`
  Update `_update_library_indicator()` specification to match.

---

### 🟢 Nits & Minor Polish

#### [N1] Misleading Ellipsis on Checkable Boolean Actions in Settings
* **Reviewer Lens:** `egm-style`
* **Affected Scope:** Lines 138, 215
* **Discrepancy Description**: `Preferred Resolution…` and `Preferred Media Format…` are listed with trailing ellipses `…`. According to desktop HIG, an ellipsis denotes that an action requires additional input/dialog before execution. In `rename_app.py`, these are toggleable checkmarks (`self.res_action`, `self.media_format_action`).
* **Rationale & Recommendation**: Remove ellipses from toggle actions: `"Use Standard Resolutions"` and `"Include Media Format (HDR/DoVi)"`.

---

#### [N2] Unused Code Warning for `get_app_logo_pixmap` Following BrandBadge Ejection
* **Reviewer Lens:** `egm-codebase-details`
* **Affected Scope:** Lines 120, 203
* **Discrepancy Description**: Removing `brand_logo_label` makes `get_app_logo_pixmap` in `rename_app.py` unused within the file.
* **Rationale & Recommendation**: Note in the implementation steps whether `get_app_logo_pixmap` should be removed or preserved for backwards compatibility with a `# pragma: no cover` or public docstring to avoid dead code accumulation.

---

#### [N3] Drift-Prone Hardcoded Test Count in Verification Plan
* **Reviewer Lens:** `egm-implementation-readiness`
* **Affected Scope:** Line 245 (`uv run pytest (928 tests)`)
* **Discrepancy Description**: Specifying exact test counts (`928 tests`) creates immediate documentation drift when any test is added or removed.
* **Rationale & Recommendation**: Replace `(928 tests)` with `(entire test suite)` to keep the document durable.

---

#### [N4] Omission of Backward-Compatibility Aliases for `select_all_btn` and `select_none_btn`
* **Reviewer Lens:** `egm-codebase-details`
* **Affected Scope:** Lines 121, 184
* **Discrepancy Description**: `rename_app.py` line 678 explicitly sets `self.select_all_btn = self.select_all_action` and `self.select_none_btn = self.select_none_action` for backwards compatibility with legacy tests. Section 3 doesn't explicitly retain these aliases.
* **Rationale & Recommendation**: Explicitly list `self.select_all_btn` and `self.select_none_btn` among the preserved aliases in Section 3 and Detailed Implementation Plan.

---

#### [N5] VLine Separators Implementation Details in Command Bar
* **Reviewer Lens:** `egm-design`, `egm-comprehension`
* **Affected Scope:** Lines 78, 81
* **Discrepancy Description**: Diagram shows `Sep1[VLine]` and `Sep2[VLine]`, but implementation notes in Section 3 and Section 1 do not show how vertical dividers are constructed.
* **Rationale & Recommendation**: Document the divider construction helper:
  ```python
  def _create_vsep() -> QFrame:
      sep = QFrame()
      sep.setFrameShape(QFrame.Shape.VLine)
      sep.setFrameShadow(QFrame.Shadow.Plain)
      sep.setStyleSheet("color: palette(midlight); max-height: 18px;")
      return sep
  ```

---

## Action Plan for Doc Revision

1. **Resolve B1 & B4**: Update Section 3 and Detailed Implementation Plan to include explicit `clicked.connect` wiring for `undo_btn` and `redo_btn` and provide the full, dual-updating `_refresh_undo_redo_actions()` implementation.
2. **Resolve B2**: Correct `rename_btn` from `variant="primary"` to `variant="commit"` across Sections 1, 5, and the Detailed Implementation Plan.
3. **Resolve B3**: Answer Open Question 2 by defining `ClipTableController.create_column_menu()` and connecting the View menu's `aboutToShow` signal.
4. **Resolve M1–M7**:
   - Restore `Ctrl+B` for sidebar toggle.
   - Add `ui/controllers/clip_table_controller.py` to the modification inventory.
   - Harmonize startup text to `"Rename Selected"` (disabled).
   - Resolve phantom `Keyboard Shortcuts` feature and `Del` focus collision.
   - Clarify `Refresh Previews` vs `Preview All` and the `Library Catalogue ▸` submenu structure.
5. **Apply N1–N5 Polish**: Strip invalid ellipses from toggle actions, clean up dead code, and make verification commands evergreen.

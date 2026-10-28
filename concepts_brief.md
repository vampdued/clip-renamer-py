# Desktop Layout, Command Bar & Database Center Consolidation

* **Author:** Antigravity (Pair Programming with User)
* **Date:** 2026-10-28
* **Status:** Synthesized & Validated via EGM Swarm (6 Lenses)

## Overview

Consolidate the desktop GUI layout, eliminate visual padding/margin mismatches, streamline toolbar and menu ergonomics, and unify fragmented database dialogs into a single, cohesive **Database Manager** dialog (`DatabaseManagerDialog`).

## Analysis (Synthesized across 6 Goldfish Lenses)

### 1. Database Dialog Consolidation (`egm-design`, `egm-codebase-details`, `egm-zoom-out`)
* **Core Problem:** Clip records (`ClipDatabaseDialog`), performer aliases/codes (`ManageActressesDialog`), and the V.FaP library path (`Settings -> Library Catalogue`) currently live in three separate dialogs and menus. Users inspecting clips with unmapped performer aliases must close the clip dialog, open Actress Manager, edit, save, and reopen Clip Database.
* **Architecture:** Implement `DatabaseManagerDialog` in `ui/dialogs/database_dialog.py` as a tabbed coordinator embedding three focused views:
  1. **Clip Records:** Browse, filter, inspect metadata, stage to workspace, publish to V.FaP library.
  2. **Performer Registry:** Actress codebook, aliases, TMDB person search & photo caching.
  3. **Library Connection:** V.FaP SQLite catalogue path picker, connection status, and library statistics.
* **Deep-Link Compatibility:** Menu actions (`Tools -> Database Manager…`, `Settings -> Manage Actresses…`, `Settings -> Library Catalogue…`) open `DatabaseManagerDialog` directly to tab index 0, 1, or 2.
* **Worker Hygiene:** Cleanly cancel/drain background workers (`FilePresenceWorker`, `TmdbEnrichmentWorker`) on dialog close to prevent zombie threads or Qt parent destruction crashes.

### 2. Command Bar Ergonomics & 28px Alignment (`egm-structural`, `egm-design`)
* **Geometry Lock:** Enforce `setFixedHeight(28)` across all command bar controls:
  * `DSSearchInput` (`#PillSearch`): locked to 28px to match `DSButton(size="sm")` baseline.
  * `DSComboBox` (`#ToolbarPresetCombo`): locked to 28px.
  * Selection Badge (`#SelectionCountPill`): locked to 28px, centered vertically.
* **Button Hierarchy:**
  * `Select ▾`: Strip redundant leading `select_all` icon; retain clean text + chevron dropdown.
  * `Remove`: Demote from persistent red `danger` to `variant="ghost"` with a trash icon that transitions to danger tint on hover or when clips are selected.
  * `Template Selector`: Segment the preset combo and template config cog into an integrated pill container.

### 3. Native Menu Typography & Icon Rhythm (`egm-implementation-readiness`, `egm-structural`)
* **Ampersand Accelerator Bug:** Fix `rename_app.py` line 1060: replace `"Naming Templates & Presets…"` with `"Naming Templates && Presets…"` to eliminate the unwanted mnemonic underscore (`_Presets`).
* **Icon Indentation Consistency:** Equip all action items in `Tools` and `Settings` menus with 16×16 Feather vector icons (`play` for dry-run, `database` for database manager, `file_text` for logs, `users` for actresses, `template` for templates, `book_open` for library) so menu action labels align on a single vertical baseline without jagged zigzagging.

### 4. Inspector Panel Frame & Margin Alignment (`egm-structural`, `egm-design`)
* **Outer Border Symmetry:** Wrap `ClipInspectorPanel` (`#SidebarWidget`) in `1px solid BORDER_DEFAULT` with `border-top: none;` and `border-radius: RADIUS_LG`, mirroring the table grid card.
* **Header Line Synchronization:** Match `InspectorHeader` height to 30px with `setContentsMargins(8, 0, 8, 0)` so the horizontal dividing line between header and content forms a continuous, uninterrupted line across the main splitter with `QHeaderView::section`.
* **Standardized 8px Padding:** Harmonize internal margins across `ThumbnailBox` (8px), form layout (8px), and `PreviewCard` (8px) using `SpatialTokens.SPACE_SM = 8`.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  * Create `DatabaseManagerDialog` (`ui/dialogs/database_dialog.py`) coordinating Clips, Performers, and Library tabs with deep links from menus.
  * Fix the `Naming Templates && Presets…` accelerator typo.
  * Add uniform 16×16 Feather icons to all menu actions in `Tools` and `Settings`.
  * Lock Command Bar heights to 28px; remove redundant select icon; ghost `Remove` button; badge file count.
  * Align Inspector panel outer border, header line, and internal 8px padding with the table grid.
  * Add comprehensive layout and dialog tests; pass full CI test gate.

* **Out-of-Scope Non-Goals:**
  * Modifying underlying database schemas (`clips.db`, `actresses.db`, `vfap.db`).
  * Changing core renaming or publishing logic in headless modules.
  * Altering CLI or MCP contracts.

## Key Decisions & Staging for Next Steps

* **Step 1:** Implement icon registry additions (`file_text`, `book_open`, `users`) in `design_system/icons.py`.
* **Step 2:** Implement `DatabaseManagerDialog` in `ui/dialogs/database_dialog.py` and re-export in `ui/dialogs/__init__.py`.
* **Step 3:** Wire `rename_app.py` menu actions, deep links, icon assignments, and command bar 28px locks.
* **Step 4:** Polish `ui/inspector_panel.py` and `design_system/styles.py` borders, header height, and 8px margins.
* **Step 5:** Run full test suite, verify visually, and commit.

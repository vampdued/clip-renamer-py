# Technical Design: Two-Tier Spotlight Search Palette (`Ctrl+K`) & Responsive Wrapping `DSFlowLayout`

* **Author:** Clip Renamer Pro Team
* **Date:** 2026-10-29
* **Status:** Remediated Technical Design (Post-Critic Review)

---

## 1. The Problem

In Clip Renamer's [Movie Enrichment](file:///c:/Users/VampDued/Documents/clip-renamer-py/GLOSSARY.md#movie-enrichment) workflow (the [Cast Bridge](file:///c:/Users/VampDued/Documents/clip-renamer-py/GLOSSARY.md#cast-bridge)), users experience two visual and cognitive obstacles:

1. **Movie Disambiguation Blindness**: Searching for titles with multiple adaptations, regional remakes, or identical release years (e.g., *Leo (2023)* which matches both the Vijay Tamil blockbuster and the Adam Sandler Netflix animation, or *Vikram*, *Devdas*, *Singham*) currently triggers `TmdbMoviePopup`. This legacy popup is a narrow (300px) `QListWidget` displaying only `Title (Year) • MOVIE` with tiny 36×50 icons and zero plot synopsis, director, original language, or cast members. Users cannot distinguish identical titles without leaving the app to check TMDB in a browser.
2. **Truncated Quick-Add Cast Chips**: `CastChipsBar` in the inspector sidebar is constrained inside a fixed-height 28px `QScrollArea` with `ScrollBarAlwaysOff` and a single horizontal `QHBoxLayout`. When TMDB returns 5 to 8 top-billed performers, only the first 2 or 3 chips fit. The remaining chips are clipped off-screen with zero scroll or wrap capability, preventing 1-click cast assignment unless the user drastically widens the sidebar across half the monitor.

---

## 2. Overview

This design introduces a two-tier command palette architecture and a responsive wrapping layout component:

- **Two-Tier Spotlight Search Palette (`Ctrl+K`)**: A centered modal dialog (`880px × 560px`) inheriting `DSDialog` and viewport clamping. The left tier renders candidate cards featuring 44×66 poster thumbnails, year badges, and media tags (`MOVIE`/`TV`). The right tier provides an instant preview inspector displaying a 140×210 poster, canonical title, release year, media format tag, and plot overview synopsis. Selection via keyboard (`Enter`) or double-click closes the palette, populates inspector fields through the standard undo pipeline, and triggers background credit hydration.
- **Responsive Wrapping `DSFlowLayout`**: A reusable, native PySide6 `QLayout` subclass implementing the height-for-width contract (`hasHeightForWidth() -> bool`, `heightForWidth(w: int) -> int`, `expandingDirections() -> Qt.Orientations`). `CastChipsBar` is refactored from a rigid 28px container into a responsive chip flow where all 6–10 performers wrap cleanly into 2–3 rows matching the inspector's dynamic width.

---

## 3. Goals & Non-Goals

### Goals
- **Instant Visual Disambiguation**: Allow users to definitively identify the intended film in under 2 seconds using high-resolution posters, plot overviews, and release dates.
- **Full Cast Accessibility**: Guarantee that 100% of top-billed cast chips returned by TMDB are visible, accessible, and 1-click togglable without manual horizontal scrolling.
- **Keyboard-First Ergonomics**: Provide full keyboard navigation (`Ctrl+K` to open, `↑ / ↓` to cycle candidates while search input retains focus, `Enter` to select, `Esc` to cancel, `Ctrl+O` to open on TMDB).
- **Preserve Single-Hit Auto-Apply**: Retain the instant 0ms auto-apply optimization for queries yielding exactly one exact match without modal disruption.
- **Strict GUI Thread Safety & Zero Stutters**: Ensure all network queries and poster artwork downloads occur off the UI thread via `QThreadPool` and [`ui.seq_worker`](file:///c:/Users/VampDued/Documents/clip-renamer-py/ui/seq_worker.py), with `QPixmap` construction strictly isolated to the GUI thread.
- **Undo Pipeline Integrity**: Route palette selections through `MovieEnrichment.announce_movie()` / `ClipInspectorPanel.editsApplied` so `UndoStack` captures `ClipFieldsCommand` and form dirty state is tracked.

### Non-Goals
- Full-text semantic or vector search of local video transcripts.
- Modifying SQLite database schemas (`tmdb_movie` already contains `poster_path`, `overview`, and `cast_json`).
- Speculative plugin architectures or global command execution across non-media entities in this release.
- Modifying headless CLI (`cli/`) or MCP server (`clip_mcp/`) operational contracts.

---

## 4. Technical Plan

### 4.1 System Architecture & Data Flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant App as MainWindow (rename_app)
    participant Insp as ClipInspectorPanel
    participant Palette as SpotlightSearchPalette (View)
    participant Ctrl as MovieEnrichment (Controller)
    participant Client as TmdbClient
    participant Chips as CastChipsBar (DSFlowLayout)

    User->>App: Press Ctrl+K (or Click 🔍 in Inspector)
    App->>Palette: open_for_query(query, target_clips)
    Palette->>Palette: Show centered modal (880x560)
    Palette->>Ctrl: search_movie(query) via seq_worker
    Ctrl->>Client: search_cached_movies(prefix) [0ms]
    Ctrl->>Client: search_media(query) (Background Thread)
    Client-->>Ctrl: Normalized candidates (title, year, poster_path, overview)
    Ctrl-->>Palette: candidatesReady.emit(results)
    Palette->>Palette: Render candidate cards; trigger async poster download
    
    User->>Palette: Arrow Keys (↑ / ↓) in Search Input
    Palette->>Palette: Event filter forwards navigation; updates Right Inspector Preview
    
    User->>Palette: Press Enter (or Double-Click)
    Palette->>Palette: Close Dialog
    Palette->>Ctrl: announce_movie(selected_movie)
    Ctrl->>Insp: Set movie & year; emit editsApplied (pushes Undo Command)
    Ctrl->>Client: get_media_credits(tmdb_id) (Background Thread)
    Client-->>Ctrl: Top female cast list
    Ctrl->>Chips: set_cast(cast_list)
    Chips->>Chips: DSFlowLayout wraps 6-8 chips into 2-3 rows
    User->>Chips: Click chip -> Heroine toggled into clip
```

### 4.2 Component Design: `DSFlowLayout` (`design_system/components/flow_layout.py`)

A pure PySide6 layout manager implementing standard height-for-width calculations:

- **Inheritance**: `QLayout`
- **Internal Storage**: `_item_list: List[QLayoutItem]`
- **Qt Contract Implementation**:
  - `hasHeightForWidth() -> bool`: Always returns `True`.
  - `heightForWidth(width: int) -> int`: Traverses `_item_list`, simulating wrapping at `width - margins`. Adds item heights and vertical spacing to calculate the exact bounding height required.
  - `expandingDirections() -> Qt.Orientations`: Returns `Qt.Orientation(0)`.
  - `setGeometry(rect: QRect)`: Positions each item along the current horizontal line; when an item's width exceeds available line space, advances the `y` coordinate by `line_height + v_spacing` and starts a new line.
  - `sizeHint() -> QSize` & `minimumSize() -> QSize`: Returns the minimum bounding box.
  - `addItem(item: QLayoutItem)`, `itemAt(index: int)`, `takeAt(index: int)`, `count() -> int`.
- **Zero Domain Knowledge**: The layout knows nothing about clips, actresses, or TMDB.

### 4.3 Component Refactor: `CastChipsBar` (`ui/widgets/tmdb_widgets.py`)

- **Retaining Structural Hierarchy**:
  - `CastChipsBar` retains its `main_layout = QVBoxLayout(self)` containing `self._title_label = QLabel("Quick-add cast:")`.
  - Eliminate the intermediate fixed-height 28px `QScrollArea`.
  - Assign `DSFlowLayout` to `self._chips_container = QWidget()`:
    ```python
    self._chips_layout = DSFlowLayout(self._chips_container, margin=0, h_spacing=4, v_spacing=4)
    ```
  - Set `sizePolicy = QSizePolicy(Preferred, MinimumExpanding)`.
- **Refactoring Button Insertion & Clear Loop**:
  - In `set_cast()`: insert chip buttons using `self._chips_layout.addWidget(btn)` (removing `insertWidget` and the trailing `addStretch`).
  - In `clear_cast()` / `set_cast()`: update clear loop from `while count() > 1` to `while count() > 0`.
- **Integration with Inspector Scroll Area**:
  - The parent `ClipInspectorPanel` houses the entire form within `self.inspector_scroll = QScrollArea()`.
  - As `CastChipsBar` dynamically expands from 24px (1 row) to ~48px (2 rows) or ~72px (3 rows), the form flows naturally downward, ensuring all chips remain visible and 1-click togglable.

### 4.4 Component Design: `SpotlightSearchPalette` (`ui/dialogs/spotlight_palette.py`)

- **Class**: `SpotlightSearchPalette(DSDialog)`
- **Preferred Size**: `880px × 560px`, bounded by `clamp_dialog_to_screen()`.
- **Layout Structure**:
  1. **HUD Margin Override**:
     - Reset `self.root_layout.setContentsMargins(0, 0, 0, 0)` and `self.root_layout.setSpacing(0)` to enable flush, edge-to-edge header presentation.
  2. **Top Header**:
     - `DSSearchInput` with `SIZE_DISPLAY` (13pt) font, magnifying glass vector icon, clear button, and placeholder text: `"Search TMDB movies, series, or enter title… (Esc to close)"`.
     - Status indicator label on right (`"Searching…"`, `"6 results"`, `"Offline"`).
     - Event filter installed on search input to forward `Key_Up`, `Key_Down`, `Key_PageUp`, `Key_PageDown`, and `Key_Return` directly to the candidate list without relinquishing text focus.
  3. **Split Body (`QHBoxLayout`, spacing=0)**:
     - **Left Tier (Candidates List - 360px)**:
       - `QListWidget` with `QStyledItemDelegate` for smooth painting and native selection rendering.
       - Each card item (74px height):
         - Poster thumbnail (44×66px, 4px corner radius) with placeholder while loading.
         - Title label (`WEIGHT_SEMIBOLD`, elided if overly long).
         - Metadata badges: Release Year pill (`BADGE_MUTED_BG` / `BADGE_MUTED_FG` / `BADGE_MUTED_BORDER`), Media Type tag (`MOVIE`/`TV`), Popularity rating badge (`BADGE_4K_BG` / `BADGE_4K_FG` / `BADGE_4K_BORDER`).
         - Active selection style: `SELECTION_BG` with 3px `ACCENT_PRIMARY` left bar.
     - **Vertical Divider**: 1px hairline rule in `BORDER_SUBTLE`.
     - **Right Tier (Details Inspector - 520px)**:
       - Header row: Large poster well (`DSCard`, 140×210px) paired with Title (`SIZE_DISPLAY` `WEIGHT_BOLD`), Original Title, Release Date, and Media Type badge.
       - Plot Overview: `QLabel(wordWrap=True)` in `TEXT_SECONDARY` font with smooth scrolling if text exceeds height.
  4. **Bottom Footer Bar**:
     - Left: Legend pills (`↑↓ Navigate`, `↵ Select`, `Esc Close`).
     - Right: Action buttons (`DSButton("Open on TMDB", variant="ghost")` wired to `Ctrl+O` via `QDesktopServices.openUrl`, and `DSButton("Select Movie", variant="primary")`).
- **Asynchronous Image Loading Pipeline & GUI Thread Safety**:
  - Background `QRunnable` threads download image files using `tmdb_client.download_photo(poster_path, target_dir)` inside `DataDirectory.file("tmdb_posters")` using filename `poster_{tmdb_id}.jpg`.
  - Background threads never touch `QPixmap` or GUI widgets; they emit a signal with the local file path to the GUI thread.
  - The GUI thread constructs `QPixmap` safely, caches the pixmap in an in-memory `QCache`, and updates the candidate card and preview well.
  - Fallback: Uses `_create_placeholder_pixmap` with film reel vector icon (`get_icon("film")`).
- **Sequence Guarding**:
  - Uses an incrementing sequence counter (`self._seq`) to ignore stale out-of-order network responses from debounced typing.

### 4.5 Controller Integration & Shortcut Registration

- **`MovieEnrichment` (`ui/controllers/movie_enrichment.py`)**:
  - Remains a headless controller. Emits `candidatesReady` when multiple matches occur.
- **`ClipInspectorPanel` (`ui/inspector_panel.py`)**:
  - Clicking `tmdb_movie_search_btn` or pressing Enter in `movie_edit` opens `SpotlightSearchPalette`.
  - When candidate selection occurs in the palette, routes to `movie_enrichment.announce_movie(movie_data)`, populating form inputs, updating dirty state, and triggering `editsApplied` (which pushes `ClipFieldsCommand` to `UndoStack`).
- **`rename_app.py`**:
  - Registers application-wide shortcut `Ctrl+K` wired to `_open_spotlight_search()`.
  - Pre-populates the search input with the focused clip's `movie_name` if present.

---

## 5. Alternatives Considered

### 5.1 Inline Sidebar Dropdown with Posters Only
- **Approach**: Retain the narrow `TmdbMoviePopup` anchored directly under the `Movie/Series` input in the inspector sidebar, but render 36×54 poster thumbnails within the dropdown rows.
- **Reason for Rejection**: The inspector panel width is constrained to ~280–320px. Squeezing poster art, full titles, release dates, and plot overviews into a 300px column forces severe horizontal truncation or vertical scrolling within a dropdown popup.

### 5.2 Concurrent Multi-Entity Indexing in Phase 1
- **Approach**: Build a unified global search index immediately in Phase 1 that searches TMDB movies, local database actresses, and table clips in a single multi-section list.
- **Reason for Rejection**: Violates YAGNI and introduces unnecessary scope risk. TMDB network queries require 200–400ms latency handling, while local actress searches take <2ms. Mixing disparate result schemas prematurely complicates keyboard navigation and result ranking.

### 5.3 Horizontal Scrollbar for Quick-Add Cast Chips
- **Approach**: Retain the fixed 28px height of `CastChipsBar` and enable a visible horizontal scrollbar or navigation arrows.
- **Reason for Rejection**: Forces tedious manual scrolling to discover top-billed performers. Visual scanning requires seeing all options at a glance. In a 300px sidebar, 6–8 chips only occupy 2–3 rows (~48–72px height), which fits effortlessly into the existing vertical scroll container of the inspector.

---

## 6. Detailed Implementation Plan

The implementation is executed in four sequential, verified phases:

```
[Phase 1: DSFlowLayout] ──► [Phase 2: CastChipsBar] ──► [Phase 3: Spotlight Palette] ──► [Phase 4: Wire Ctrl+K]
```

### 6.1 Unified File Manifest & Rationales

| File Path | Action | Rationale |
| :--- | :--- | :--- |
| `design_system/components/flow_layout.py` | **Create** | Implements the native PySide6 `DSFlowLayout(QLayout)` height-for-width calculation and wrapping contract (`expandingDirections`, `hasHeightForWidth`, `heightForWidth`, `setGeometry`). |
| `design_system/components/__init__.py` | **Modify** | Exports `DSFlowLayout` from the components subpackage. |
| `design_system/__init__.py` | **Modify** | Re-exports `DSFlowLayout` at top-level package namespace and updates `__all__`. |
| `ui/widgets/tmdb_widgets.py` | **Modify** | Refactors `CastChipsBar`: replaces rigid 28px scroll container with `DSFlowLayout` attached to `_chips_container`, fixes button insertion (`addWidget`) and clear loop. |
| `ui/dialogs/spotlight_palette.py` | **Create** | Implements the two-tier `SpotlightSearchPalette(DSDialog)` with debounced search, `QStyledItemDelegate` candidate cards, live preview inspector, and GUI-thread-safe poster worker. |
| `ui/dialogs/__init__.py` | **Modify** | Re-exports `SpotlightSearchPalette`. |
| `ui/inspector_panel.py` | **Modify** | Replaces legacy `TmdbMoviePopup` with `SpotlightSearchPalette` invocation and wires selection to `announce_movie` undo pipeline. |
| `rename_app.py` | **Modify** | Binds application-wide keyboard shortcut `Ctrl+K` to `_open_spotlight_search`. |
| `tests/test_flow_layout.py` | **Create** | Comprehensive unit tests for `DSFlowLayout`: height-for-width calculations, wrapping thresholds, item mutations, and reflow geometry. |
| `tests/test_spotlight_palette.py` | **Create** | Unit tests for `SpotlightSearchPalette`: query debouncing, candidate list selection, inspector binding, keyboard shortcuts, and thread-safe pixmap caching. |
| `tests/test_tmdb_widgets.py` | **Modify** | Validates that `CastChipsBar` wraps into multiple rows and maintains button toggle signals. |

### 6.2 Step-by-Step Execution Sequence

#### Step 1: Implement `DSFlowLayout` & Unit Tests
1. Create `design_system/components/flow_layout.py` inheriting `QLayout`.
2. Implement methods:
   - `addItem(item)`: Appends to internal `_item_list`.
   - `count()`: Returns length of `_item_list`.
   - `itemAt(index)`: Returns item at index or `None`.
   - `takeAt(index)`: Removes and returns item at index.
   - `hasHeightForWidth() -> bool`: Returns `True`.
   - `heightForWidth(width: int) -> int`: Returns calculated height by simulating line wrapping.
   - `expandingDirections() -> Qt.Orientations`: Returns `Qt.Orientation(0)`.
   - `setGeometry(rect: QRect)`: Sets effective item geometries across wrapped lines.
   - `sizeHint() -> QSize` & `minimumSize() -> QSize`: Returns bounding sizes based on items and margins.
3. Export `DSFlowLayout` in `design_system/components/__init__.py` and `design_system/__init__.py`.
4. Create `tests/test_flow_layout.py` and verify 100% test pass.

#### Step 2: Refactor `CastChipsBar` to Responsive Flow
1. In `ui/widgets/tmdb_widgets.py`, refactor `CastChipsBar.__init__`:
   - Keep `main_layout = QVBoxLayout(self)` and `_title_label`.
   - Eliminate `QScrollArea` container and fixed height `28px`.
   - Initialize `self._chips_container = QWidget()` and `self._chips_layout = DSFlowLayout(self._chips_container, margin=0, h_spacing=4, v_spacing=4)`.
   - Set size policy `Preferred, MinimumExpanding`.
2. In `set_cast()`: insert chip buttons via `self._chips_layout.addWidget(btn)`. Update clear loop to `while count() > 0`.
3. Verify with `pytest tests/test_tmdb_widgets.py tests/test_inspector_panel.py`.

#### Step 3: Implement `SpotlightSearchPalette` Dialog
1. Create `ui/dialogs/spotlight_palette.py` inheriting `DSDialog`:
   - Set preferred size `(880, 560)` with `clamp_dialog_to_screen()`.
   - Reset root layout margins `(0, 0, 0, 0)` for flush header HUD.
   - Construct top search header with `DSSearchInput` and status label; install event filter for Up/Down/Enter navigation.
   - Construct left candidate `QListWidget` using `QStyledItemDelegate` (44×66 poster, title, year badge, format tag).
   - Construct right inspector panel with 140×210 poster well (`DSCard`), canonical title, release date, media tag, and plot synopsis `QLabel(wordWrap=True)`.
   - Construct bottom footer bar with legend pills, `Ctrl+O` TMDB browser link, and `Select Movie` button.
2. Implement thread-safe image loading:
   - Worker downloads file to `DataDirectory.file("tmdb_posters")` as `poster_{tmdb_id}.jpg` and emits local path signal.
   - GUI thread constructs `QPixmap` safely upon signal reception.
3. Add `tests/test_spotlight_palette.py` and verify all dialog actions and keyboard shortcuts.

#### Step 4: UI Integration & Global Shortcut
1. In `ui/inspector_panel.py`:
   - Connect movie search button to open `SpotlightSearchPalette`.
   - Route candidate selection to `announce_movie(movie_data)` to trigger `editsApplied` undo capture.
2. In `rename_app.py`:
   - Register global shortcut `Ctrl+K` in main window action registry.
3. Run full pre-push gate:
   - `uv run ruff check .`
   - `uv run ruff format --check .`
   - `uv run pytest`
   - `cd cloudflare-worker && node --test worker.test.js`

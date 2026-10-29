# Technical Design: Two-Tier Spotlight Search Palette (`Ctrl+K`) & Responsive Wrapping `DSFlowLayout`

* **Author:** Clip Renamer Pro Team
* **Date:** 2026-10-29
* **Status:** Approved Technical Design

---

## 1. The Problem

In Clip Renamer's Movie Enrichment workflow (the **Cast Bridge**), users experience two visual and cognitive obstacles:

1. **Movie Disambiguation Blindness**: Searching for titles with multiple adaptations, regional remakes, or identical release years (e.g., *Leo (2023)* which matches both the Vijay Tamil blockbuster and the Adam Sandler Netflix animation, or *Vikram*, *Devdas*, *Singham*) currently triggers `TmdbMoviePopup`. This legacy popup is a narrow (300px) `QListWidget` displaying only `Title (Year) • MOVIE` with tiny 36×50 icons and zero plot synopsis, director, original language, or cast members. Users cannot distinguish identical titles without leaving the app to check TMDB in a browser.
2. **Truncated Quick-Add Cast Chips**: `CastChipsBar` in the inspector sidebar is constrained inside a fixed-height 28px `QScrollArea` with `ScrollBarAlwaysOff` and a single horizontal `QHBoxLayout`. When TMDB returns 5 to 8 top-billed performers, only the first 2 or 3 chips fit. The remaining chips are clipped off-screen with zero scroll or wrap capability, preventing 1-click cast assignment unless the user drastically widens the sidebar across half the monitor.

---

## 2. Overview

This design introduces a two-tier command palette architecture and a responsive wrapping layout component:

- **Two-Tier Spotlight Search Palette (`Ctrl+K`)**: A centered modal command palette (`880px × 560px`) adhering to the Studio Design System (`DSDialog`). The left tier renders candidate cards featuring 44×66 poster thumbnails, year badges, rating badges, and media tags. The right tier provides an instant preview inspector with a 140×210 poster, full title, original title/language, release year, runtime, star rating, genre tags, complete plot overview, and top-billed cast pills. Selection via keyboard or double-click instantly updates the focused clip(s) and triggers background credit hydration.
- **Responsive Wrapping `DSFlowLayout`**: A reusable, native PySide6 `QLayout` subclass implementing the height-for-width contract (`hasHeightForWidth=True`, `heightForWidth(w)`). `CastChipsBar` is refactored from a rigid 28px container into a responsive chip flow where all 6–10 performers wrap cleanly into 2–3 rows matching the inspector's dynamic width.

---

## 3. Goals & Non-Goals

### Goals
- **Instant Visual Disambiguation**: Allow users to definitively identify the intended film in under 2 seconds using high-resolution posters, plot overviews, release dates, and cast lists.
- **Full Cast Accessibility**: Guarantee that 100% of top-billed cast chips returned by TMDB are visible, accessible, and 1-click togglable without manual horizontal scrolling.
- **Keyboard-First Ergonomics**: Provide full keyboard navigation (`Ctrl+K` to open, `↑ / ↓` to cycle candidates, `Enter` to select and apply, `Esc` to cancel, `Ctrl+O` to open on TMDB).
- **Extensible Search Base**: Architect the palette with a modular `SearchProvider` interface so that Actress Codebook lookup, Clip search, and Command actions can be integrated in future releases.
- **Zero UI Stutters**: Ensure all network queries and poster artwork downloads occur off the UI thread via `QThreadPool` and `ui.seq_worker`.

### Non-Goals
- Full-text semantic or vector search of local video transcripts.
- Modifying SQLite database schemas (`tmdb_movie` already contains `poster_path`, `overview`, and `cast_json`).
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
    participant Palette as SpotlightSearchPalette
    participant Ctrl as MovieEnrichment Controller
    participant Client as TmdbClient
    participant Chips as CastChipsBar (DSFlowLayout)

    User->>App: Press Ctrl+K (or Click 🔍 in Inspector)
    App->>Palette: open_for_query(query, target_clips)
    Palette->>Palette: Show centered modal (880x560)
    Palette->>Client: search_cached_movies(prefix) [0ms]
    Palette->>Palette: Render cached candidates
    Palette->>Ctrl: Debounced TMDB query (300ms)
    Ctrl->>Client: search_media(query) (Background Thread)
    Client-->>Ctrl: Raw candidates with poster_path, overview
    Ctrl-->>Palette: Update candidate cards & lazy load posters
    
    User->>Palette: Arrow Keys (↑ / ↓)
    Palette->>Palette: Update Right Inspector (Poster, Plot, Cast Pills)
    
    User->>Palette: Press Enter (or Double-Click)
    Palette->>Ctrl: movie_selected(movie_data)
    Palette->>Palette: Close Dialog
    Ctrl->>Insp: Apply movie title & year to clip(s)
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
  - `setGeometry(rect: QRect)`: Positions each item along the current horizontal line; when an item's width exceeds available line space, advances the `y` coordinate by `line_height + v_spacing` and starts a new line.
  - `sizeHint() -> QSize` & `minimumSize() -> QSize`: Returns the minimum bounding box.
  - `addItem(item: QLayoutItem)`, `itemAt(index: int)`, `takeAt(index: int)`, `count() -> int`.
- **Zero Domain Knowledge**: The layout knows nothing about clips, actresses, or TMDB.

### 4.3 Component Refactor: `CastChipsBar` (`ui/widgets/tmdb_widgets.py`)

- **Removal of Fixed Constraints**:
  - Remove lines 477–492 which wrapped buttons inside a `QScrollArea(ScrollBarAlwaysOff)` with `setFixedHeight(28)`.
  - Set `DSFlowLayout(self, margin=0, h_spacing=4, v_spacing=4)`.
  - Set `sizePolicy = QSizePolicy(Preferred, MinimumExpanding)`.
- **Integration with Inspector Scroll Area**:
  - The parent `ClipInspectorPanel` houses the entire form within `self.inspector_scroll = QScrollArea()`.
  - As `CastChipsBar` dynamically expands from 24px (1 row) to ~48px (2 rows) or ~72px (3 rows), the form flows naturally downward, ensuring all chips remain visible and 1-click togglable.

### 4.4 Component Design: `SpotlightSearchPalette` (`ui/dialogs/spotlight_palette.py`)

- **Class**: `SpotlightSearchPalette(DSDialog)`
- **Preferred Size**: `880px × 560px`, bounded by `clamp_dialog_to_screen()`.
- **Layout Structure**:
  1. **Top Header**:
     - `DSSearchInput` with 13pt display font, magnifying glass vector icon, clear button, and placeholder text: `"Search TMDB movies, series, or enter title… (Esc to close)"`.
     - Status indicator label on right (`"Searching…"`, `"6 results"`, `"Offline"`).
  2. **Split Body (`QHBoxLayout`, spacing=0)**:
     - **Left Tier (Candidates List - 360px)**:
       - `QListWidget` with custom-rendered item widgets or styled list delegate.
       - Each card item (74px height):
         - Poster thumbnail (44×66px, 4px corner radius) with placeholder while loading.
         - Title label (`WEIGHT_SEMIBOLD`, elided if overly long).
         - Metadata badges: Release Year pill (`BADGE_MUTED`), Media Type tag (`MOVIE`/`TV`), Rating pill (`★ 8.3` amber).
         - Active selection style: `SELECTION_BG` with 3px `ACCENT_PRIMARY` left bar.
     - **Vertical Divider**: 1px hairline rule in `BORDER_SUBTLE`.
     - **Right Tier (Details Inspector - 520px)**:
       - Header row: Large poster well (`DSCard`, 140×210px) paired with Title (`SIZE_DISPLAY Bold`), Original Title/Language, Release Date, Runtime, and Genre chips.
       - Plot Overview: `QLabel(wordWrap=True)` in `TEXT_SECONDARY` font with capped max lines and smooth vertical scrolling if needed.
       - Top Cast Preview: Compact chip row previewing the film's lead cast members before bridging.
  3. **Bottom Footer Bar**:
     - Left: Legend pills (`↑↓ Navigate`, `↵ Select`, `Esc Close`).
     - Right: Action buttons (`DSButton("Open on TMDB", variant="ghost")` and `DSButton("Select Movie", variant="primary")`).
- **Asynchronous Image Loading**:
  - Reuses `_photo_url` and `_download_photo` in `tmdb.py`.
  - Downloads execute in background `QRunnable` threads via `QThreadPool.globalInstance()`.
  - Caches posters locally in `tmdb_photos/` so future searches for the same title display artwork instantly with zero network delay.

### 4.5 Controller Integration & Shortcut Registration

- **`MovieEnrichment` (`ui/controllers/movie_enrichment.py`)**:
  - Updates `search_movie(query)` to open `SpotlightSearchPalette` whenever search is triggered explicitly via search button or `Ctrl+K`.
  - Connects palette's `movie_chosen(dict)` to `apply_movie(movie_data)` and fetches media credits.
- **`rename_app.py`**:
  - Registers application-wide shortcut `Ctrl+K` wired to `_open_spotlight_search()`.
  - Pre-populates the search input with the focused clip's `movie_name` if present.

---

## 5. Alternatives Considered

### 5.1 Inline Sidebar Dropdown with Posters Only
- **Approach**: Retain the narrow `TmdbMoviePopup` anchored directly under the `Movie/Series` input in the inspector sidebar, but render 36×54 poster thumbnails within the dropdown rows.
- **Reason for Rejection**: The inspector panel width is constrained to ~280–320px. Squeezing poster art, full titles, release dates, and plot overviews into a 300px column forces severe horizontal truncation or vertical scrolling within a dropdown popup. Furthermore, it fails to establish a reusable command palette foundation for future actress and clip search expansion.

### 5.2 Concurrent Multi-Entity Indexing in Phase 1
- **Approach**: Build a unified global search index immediately in Phase 1 that searches TMDB movies, local database actresses, and table clips in a single multi-section list.
- **Reason for Rejection**: Violates the YAGNI principle and introduces unnecessary scope risk. TMDB network queries require 200–400ms latency handling, while local actress searches take <2ms. Mixing disparate result schemas prematurely complicates keyboard navigation and result ranking. Structuring Phase 1 around a modular `SearchProvider` interface solves the movie disambiguation problem immediately while keeping the architecture open for future providers.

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
| `design_system/components/flow_layout.py` | **Create** | Implements the native PySide6 `DSFlowLayout(QLayout)` height-for-width calculation and wrapping contract. |
| `design_system/components/__init__.py` | **Modify** | Exports `DSFlowLayout` from the components subpackage. |
| `design_system/__init__.py` | **Modify** | Re-exports `DSFlowLayout` at top-level package namespace and updates `__all__`. |
| `ui/widgets/tmdb_widgets.py` | **Modify** | Refactors `CastChipsBar` to replace the rigid 28px `QScrollArea` + `QHBoxLayout` with `DSFlowLayout`. |
| `ui/dialogs/spotlight_palette.py` | **Create** | Implements the two-tier `SpotlightSearchPalette(DSDialog)` with debounced search, candidate cards, live inspector preview, and background image worker. |
| `ui/dialogs/__init__.py` | **Modify** | Re-exports `SpotlightSearchPalette`. |
| `ui/controllers/movie_enrichment.py` | **Modify** | Coordinates `SpotlightSearchPalette` display on explicit search or multi-candidate responses and wires selection to `apply_movie`. |
| `ui/inspector_panel.py` | **Modify** | Replaces legacy `TmdbMoviePopup` with `SpotlightSearchPalette` invocation and updates search button handler. |
| `rename_app.py` | **Modify** | Binds application-wide keyboard shortcut `Ctrl+K` to `_open_spotlight_search`. |
| `tests/test_flow_layout.py` | **Create** | Comprehensive unit tests for `DSFlowLayout`: height-for-width calculations, wrapping thresholds, item mutations, and reflow geometry. |
| `tests/test_spotlight_palette.py` | **Create** | Unit tests for `SpotlightSearchPalette`: query debouncing, candidate list selection, inspector binding, and keyboard shortcuts. |
| `tests/test_tmdb_widgets.py` | **Modify** | Validates that `CastChipsBar` wraps into multiple rows and maintains button toggle signals. |

### 6.2 Step-by-Step Execution Sequence

#### Step 1: Implement `DSFlowLayout` & Unit Tests
1. Create `design_system/components/flow_layout.py` inheriting `QLayout`.
2. Implement methods:
   - `addItem(item)`: Appends to internal `_item_list`.
   - `count()`: Returns length of `_item_list`.
   - `itemAt(index)`: Returns item at index or `None`.
   - `takeAt(index)`: Removes and returns item at index.
   - `hasHeightForWidth()`: Returns `True`.
   - `heightForWidth(width)`: Returns calculated height by simulating line wrapping.
   - `setGeometry(rect)`: Sets effective item geometries across wrapped lines.
   - `sizeHint()` & `minimumSize()`: Returns bounding sizes based on items and margins.
3. Export `DSFlowLayout` in `design_system/components/__init__.py` and `design_system/__init__.py`.
4. Create `tests/test_flow_layout.py` and verify 100% test pass.

#### Step 2: Refactor `CastChipsBar` to Responsive Flow
1. In `ui/widgets/tmdb_widgets.py`, refactor `CastChipsBar.__init__`:
   - Eliminate `QScrollArea` container and fixed height `28px`.
   - Initialize `self._chips_layout = DSFlowLayout(self, margin=0, h_spacing=4, v_spacing=4)`.
   - Set size policy `Preferred, MinimumExpanding`.
2. In `set_cast()`, insert chip buttons directly into `_chips_layout`.
3. Verify with `pytest tests/test_tmdb_widgets.py tests/test_inspector_panel.py`.

#### Step 3: Implement `SpotlightSearchPalette` Dialog
1. Create `ui/dialogs/spotlight_palette.py` inheriting `DSDialog`:
   - Initialize `set_preferred_size(880, 560)` with `clamp_dialog_to_screen()`.
   - Construct top search header with `DSSearchInput` and status label.
   - Construct left candidate `QListWidget` with custom widget items (44×66 poster, title, year badge, format tag, star rating).
   - Construct right inspector panel with 140×210 poster well (`DSCard`), metadata labels, plot synopsis `QLabel(wordWrap=True)`, and top cast preview chips.
   - Construct bottom footer bar with legend pills and action buttons (`Open on TMDB`, `Select Movie`).
2. Implement asynchronous image loader using `QThreadPool` and `tmdb.py:_download_photo`, caching posters in `tmdb_photos/` and falling back to film reel vector icon placeholders.
3. Add `tests/test_spotlight_palette.py` and verify all dialog actions and keyboard shortcuts.

#### Step 4: Controller Integration & Global Shortcut
1. In `ui/controllers/movie_enrichment.py`:
   - Update `search_movie()` to launch or focus `SpotlightSearchPalette`.
   - Handle selection callback to hydrate clip fields and trigger credits bridging.
2. In `ui/inspector_panel.py`:
   - Connect movie search button to open `SpotlightSearchPalette`.
3. In `rename_app.py`:
   - Register global shortcut `Ctrl+K` in main window action registry.
4. Run full pre-push gate:
   - `uv run ruff check .`
   - `uv run ruff format --check .`
   - `uv run pytest`
   - `cd cloudflare-worker && node --test worker.test.js`

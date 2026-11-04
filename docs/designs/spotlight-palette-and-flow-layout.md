# Technical Design: Two-Tier Spotlight Search Palette (`Ctrl+K`) & Responsive Wrapping `DSFlowLayout`

* **Author:** Clip Renamer Pro Team
* **Date:** 2026-10-29
* **Status:** Finalized Technical Design (Post-Implementation Readiness Review)

---

## 1. The Problem

In Clip Renamer's [Movie Enrichment](file:///c:/Users/VampDued/Documents/clip-renamer-py/GLOSSARY.md#movie-enrichment) workflow (the [Cast Bridge](file:///c:/Users/VampDued/Documents/clip-renamer-py/GLOSSARY.md#cast-bridge)), users experience two visual and cognitive obstacles:

1. **Movie Disambiguation Blindness**: Searching for titles with multiple adaptations, regional remakes, or identical release years (e.g., *Leo (2023)* which matches both the Vijay Tamil blockbuster and the Adam Sandler Netflix animation, or *Vikram*, *Devdas*, *Singham*) currently triggers `TmdbMoviePopup`. This legacy popup is a narrow (300px) `QListWidget` displaying only `Title (Year) • MOVIE` with tiny 36×50 icons and zero plot synopsis, director, original language, or cast members. Users cannot distinguish identical titles without leaving the app to check TMDB in a browser.
2. **Truncated Quick-Add Cast Chips**: `CastChipsBar` in the inspector sidebar is constrained inside a fixed-height 28px `QScrollArea` with `ScrollBarAlwaysOff` and a single horizontal `QHBoxLayout`. When TMDB returns 5 to 8 top-billed performers, only the first 2 or 3 chips fit. The remaining chips are clipped off-screen with zero scroll or wrap capability, preventing 1-click cast assignment unless the user drastically widens the sidebar across half the monitor.

---

## 2. Overview

This design introduces a two-tier command palette architecture and a responsive wrapping layout component:

- **Two-Tier Spotlight Search Palette (`Ctrl+K`)**: A centered modal dialog (`880px × 560px`) inheriting `DSDialog` and viewport clamping. The left tier renders candidate cards featuring 44×66 poster thumbnails, year badges, and media tags (`MOVIE`/`TV`). The right tier provides an instant preview inspector displaying a 140×210 poster label inside a 144×214 poster card, canonical title, release year, media format tag, and plot overview synopsis. Selection via keyboard (`Enter`) or double-click closes the palette, populates inspector fields through the standard undo pipeline, and triggers background credit hydration.

Scope note (live at fb27657): the palette has since grown beyond this design's movie-only scope — it now offers Hybrid / Cache-only / Live-only search modes and an actress-search tier (Ctrl+Shift+K). Those surfaces are not specified in this document.
- **Responsive Wrapping `DSFlowLayout`**: A reusable, native PySide6 `QLayout` subclass implementing the height-for-width contract (`hasHeightForWidth() -> bool`, `heightForWidth(w: int) -> int`, `expandingDirections() -> Qt.Orientations`). `CastChipsBar` is refactored from a rigid 28px container into a responsive chip flow where all 6–10 performers wrap cleanly into 2–3 rows matching the inspector's dynamic width.

---

## 3. Goals & Non-Goals

### Goals
- **Instant Visual Disambiguation**: Allow users to definitively identify the intended film in under 2 seconds using high-resolution posters, plot overviews, and release dates.
- **Full Cast Accessibility**: Guarantee that 100% of top-billed cast chips returned by TMDB are visible, accessible, and 1-click togglable without manual horizontal scrolling.
- **Keyboard-First Ergonomics**: Provide full keyboard navigation (`Ctrl+K` to open, `↑ / ↓` to cycle candidates while search input retains focus, `Enter` to select, `Esc` to cancel, `Ctrl+O` to open on TMDB).
- **Preserve Single-Hit Auto-Apply**: Retain the instant 0ms auto-apply optimization for queries yielding exactly one exact match without modal disruption. **Deviation (live at `fb27657`): NOT IMPLEMENTED — `search_movie` always emits `candidatesReady` and `show_movie_candidates` always opens the palette, even for exactly 1 match; `apply_movie` has no production callers.**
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
       - Header row: Large poster well (`DSCard`, 144×214px outer card containing a 140×210px poster label) paired with Title (`SIZE_DISPLAY` `WEIGHT_BOLD`), Original Title, Release Date, and Media Type badge.
       - Plot Overview: `QLabel(wordWrap=True)` in `TEXT_SECONDARY` font with smooth scrolling if text exceeds height.
  4. **Bottom Footer Bar**:
     - Left: Legend pills (`↑↓ Navigate`, `↵ Select`, `Esc Close`).
     - Right: Action buttons (`DSButton("Open on TMDB", variant="ghost")` wired to `Ctrl+O` via `QDesktopServices.openUrl`, and `DSButton("Select Movie", variant="primary")`).
- **Asynchronous Image Loading Pipeline & GUI Thread Safety**:
  - Background `QRunnable` threads download image files using `tmdb_client.download_photo(poster_path, target_dir)` inside `DataDirectory.file("tmdb_posters")` using filename `tmdb_{tmdb_id}.jpg` (the name `download_photo` itself writes).
  - Background threads never touch `QPixmap` or GUI widgets; they emit a signal with the local file path to the GUI thread.
  - The GUI thread constructs `QPixmap` safely, caches the pixmap in an in-memory plain dict (`self._pixmap_cache: Dict[int, QPixmap]`, unbounded — not a `QCache`), and updates the candidate card and preview well.
  - Fallback: Uses `_create_placeholder_pixmap` with film reel vector icon (`get_icon("film")`).
- **Sequence Guarding**:
  - Uses an incrementing sequence counter (`self._seq`) to ignore stale out-of-order network responses from debounced typing.

### 4.5 Controller Integration & Shortcut Registration

- **`MovieEnrichment` (`ui/controllers/movie_enrichment.py`)**:
  - Remains a headless controller. Emits `candidatesReady` for any non-empty result set (cached or network), not only for multiple matches.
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
[Phase 1: DSFlowLayout] ──► [Phase 2: CastChipsBar] ──► [Phase 3: Spotlight Palette] ──► [Phase 4: Wire Ctrl+K & Lifecycle]
```

### 6.1 Unified File Manifest & Rationales

| File Path | Action | Rationale |
| :--- | :--- | :--- |
| `design_system/components/flow_layout.py` | **Create** | Implements the native PySide6 `DSFlowLayout(QLayout)` height-for-width calculation and wrapping contract (`_do_layout`, `expandingDirections`, `hasHeightForWidth`, `heightForWidth`, `setGeometry`). |
| `design_system/components/__init__.py` | **Modify** | Exports `DSFlowLayout` from the components subpackage. |
| `design_system/__init__.py` | **Modify** | Re-exports `DSFlowLayout` at top-level package namespace and updates `__all__`. |
| `ui/widgets/tmdb_widgets.py` | **Modify** | Refactors `CastChipsBar`: replaces rigid 28px scroll container with `DSFlowLayout` attached to `_chips_container` added to `main_layout`, fixes button insertion (`addWidget`), widget deletion in clear loop, and sets `Preferred` vertical size policy. |
| `ui/dialogs/spotlight_palette.py` | **Create** | Implements the two-tier `SpotlightSearchPalette(DSDialog)`: suppresses default header (`title=""`), expands `DSSearchInput` to full width, debounces candidate-only search without clip mutations, renders cards via `QStyledItemDelegate`, and loads posters safely on the GUI thread. |
| `ui/dialogs/__init__.py` | **Modify** | Re-exports `SpotlightSearchPalette`. |
| `ui/inspector_panel.py` | **Modify** | Replaces legacy `TmdbMoviePopup` with `movieChosen = Signal(dict)`; implements candidate palette presentation upon `show_movie_candidates(candidates)` (single-hit auto-apply itself is NOT IMPLEMENTED — see Goals deviation). |
| `rename_app.py` | **Modify** | Updates line 918 connection from `movie_popup.movie_chosen` to `inspector_panel.movieChosen`; binds application-wide keyboard shortcut `Ctrl+K` to `_open_spotlight_search` pre-populated with focused clip context. |
| `tests/test_flow_layout.py` | **Create** | Comprehensive unit tests for `DSFlowLayout`: height-for-width calculations, wrapping thresholds, item mutations, hidden widget handling, and reflow geometry. |
| `tests/test_tmdb_widgets.py` | **Create** | Unit tests for `CastChipsBar`: multi-row height expansion under varied widths, button toggle signals (`actress_toggled`), and active state synchronization. |
| `tests/test_spotlight_palette.py` | **Create** | Unit tests for `SpotlightSearchPalette`: query debouncing, pre-filled text on open, candidate list selection, inspector binding, keyboard shortcuts, and thread-safe pixmap caching. |

### 6.2 Step-by-Step Execution Sequence

#### Step 1: Implement `DSFlowLayout` & Unit Tests
1. Create `design_system/components/flow_layout.py` inheriting `QLayout`.
2. Implement core methods:
   - `addItem(item: QLayoutItem)`: Appends item to internal `_item_list`.
   - `count() -> int`: Returns length of `_item_list`.
   - `itemAt(index: int) -> Optional[QLayoutItem]`: Returns item at index or `None`.
   - `takeAt(index: int) -> Optional[QLayoutItem]`: Removes and returns item at index.
   - `hasHeightForWidth() -> bool`: Returns `True`.
   - `expandingDirections() -> Qt.Orientations`: Returns `Qt.Orientation(0)`.
   - `_do_layout(rect: QRect, test_only: bool) -> int`: Unified layout calculator.
     - Iterates through `_item_list`. Skips items where `item.widget() and not item.widget().isVisible()`.
     - Advances horizontal position `x += item.sizeHint().width() + self.horizontalSpacing()`.
     - If `x > rect.right()` and current line has items, wraps to `y += line_height + self.verticalSpacing()`, resetting `x` and line height.
     - If `not test_only`, positions each item: `item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))`.
     - Returns total computed height including margins.
   - `heightForWidth(width: int) -> int`: Calls `_do_layout(QRect(0, 0, width, 0), test_only=True)`.
   - `setGeometry(rect: QRect) -> None`: Calls `super().setGeometry(rect)` and `_do_layout(rect, test_only=False)`.
   - `sizeHint() -> QSize` & `minimumSize() -> QSize`: Returns minimum bounding box.
3. Export `DSFlowLayout` in `design_system/components/__init__.py` and `design_system/__init__.py`.
4. Create `tests/test_flow_layout.py` testing item addition, wrapping thresholds, hidden widgets, and dynamic height changes. Verify with `uv run pytest tests/test_flow_layout.py`.

#### Step 2: Refactor `CastChipsBar` to Responsive Flow
1. In `ui/widgets/tmdb_widgets.py`, refactor `CastChipsBar.__init__`:
   - Retain `main_layout = QVBoxLayout(self)` and `self._title_label = QLabel("Quick-add cast:")`.
   - Eliminate `QScrollArea` container and its fixed height `28px`.
   - Initialize `self._chips_container = QWidget()` and add directly to `main_layout`:
     ```python
     main_layout.addWidget(self._chips_container)
     self._chips_layout = DSFlowLayout(self._chips_container, margin=0, h_spacing=4, v_spacing=4)
     ```
   - Set size policy: `self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)` (relies on `hasHeightForWidth() -> True` to allow natural height expansion without expanding vertical gaps in `QFormLayout`).
2. In `set_cast()`:
   - Insert chip buttons directly via `self._chips_layout.addWidget(btn)` (removing `insertWidget` and trailing `addStretch`).
   - Clean up existing widgets in clear loop:
     ```python
     while self._chips_layout.count() > 0:
         item = self._chips_layout.takeAt(0)
         if item and item.widget():
             item.widget().deleteLater()
     ```
3. Create `tests/test_tmdb_widgets.py` validating that `CastChipsBar` wraps into multiple rows when narrowed, emits `actress_toggled` on button clicks, and correctly updates active button styles (`✓ Name` vs `+ Name`).
4. Verify with `uv run pytest tests/test_tmdb_widgets.py tests/test_inspector_panel.py`.

#### Step 3: Implement `SpotlightSearchPalette` Dialog
1. Create `ui/dialogs/spotlight_palette.py` inheriting `DSDialog`:
   - Initialize `super().__init__(title="", parent=parent)` to suppress default `DSDialog` title, subtitle, and divider line.
   - Configure root layout: reset margins to `(0, 0, 0, 0)` and spacing to `0` for an edge-to-edge command palette HUD.
   - Set preferred geometry: `self.set_preferred_size(880, 560)` clamped via `clamp_dialog_to_screen()`.
2. Construct search header:
   - `DSSearchInput` with `self.search_input.setMaximumWidth(16777215)` and `QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)` to override the default 420px maximum width.
   - Search status label (`"Searching…"`, `"6 results"`, `"Offline"`).
   - Install event filter on `search_input` forwarding `Key_Up`, `Key_Down`, `Key_PageUp`, `Key_PageDown`, and `Key_Return` directly to the candidate list without losing cursor focus.
3. Construct split body:
   - **Left Tier (Candidate List - 360px)**: `QListWidget` styled with custom `QStyledItemDelegate` importing `active_tokens()`. Card size: `360×74px`. Renders 44×66 poster thumbnail (with placeholder fallback), title (`tokens.TEXT_PRIMARY`), release year badge (`tokens.BADGE_MUTED_BG`), media tag (`MOVIE`/`TV`), and selection highlight (`tokens.SELECTION_BG`).
   - **Vertical Hairline**: 1px rule in `tokens.BORDER_SUBTLE`.
   - **Right Tier (Inspector Preview - 520px)**: Poster well (`DSCard`, 144×214px outer card containing a 140×210px poster label), title (`tokens.SIZE_DISPLAY`), release date, media tag badge, and overview synopsis `QLabel(wordWrap=True)`.
4. Construct bottom action footer:
   - Keyboard legend pills (`↑↓ Navigate`, `↵ Select`, `Esc Close`).
   - Action buttons: `DSButton("Open on TMDB", variant="ghost")` wired to `Ctrl+O` via `QDesktopServices.openUrl`, and `DSButton("Select Movie", variant="primary")` emitting `movieChosen(data)`.
5. Implement thread-safe poster image loader:
   - Resolve target directory: `poster_dir = get_data_directory().file("tmdb_posters")`; ensure creation with `poster_dir.mkdir(parents=True, exist_ok=True)`.
   - Worker thread downloads file to `poster_dir / f"tmdb_{tmdb_id}.jpg"` and emits local filepath signal to the GUI thread.
   - GUI thread constructs `QPixmap(str(filepath))` safely, caches in memory, and updates active card and preview well.
6. Create `tests/test_spotlight_palette.py` testing debounced query submission, pre-filling search input, candidate list selection, inspector synchronization, keyboard navigation forwarding, and placeholder fallback.

#### Step 4: UI Integration & Dual Search Lifecycle
1. Bifurcate Movie Enrichment into two distinct lifecycles:
   - **Path A (Inspector Search - Auto-Apply First)**:
     - User presses Enter or clicks 🔍 in `ClipInspectorPanel`'s `movie_edit`.
     - Emits `movieSearchRequested(query)`, invoking `MovieEnrichment.search_movie(query)`.
     - If query yields exactly 1 match: **NOT IMPLEMENTED (see Goals deviation above)** — the intended behavior is auto-apply immediately to selected clips with 0ms delay and zero modal dialog; current behavior emits `candidatesReady` and opens the palette like any other result count.
     - If query yields multiple matches (>1): emits `candidatesReady`, which triggers `ClipInspectorPanel.show_movie_candidates(candidates)` to open `SpotlightSearchPalette` pre-loaded. (In practice `candidatesReady` is emitted for any result count, including 1.)
   - **Path B (Palette Interactive Search - Browsing First)**:
     - User presses `Ctrl+K`: opens `SpotlightSearchPalette` centered on screen, pre-filling search input with the focused clip's `movie_name` (selected for instant overwrite).
     - Live typing in the palette queries TMDB in read-only candidate mode (`TmdbClient.search_media` or dedicated candidate query) and **never** calls `apply_movie()` or mutates clips in the background.
     - Candidate selection (Enter / double-click / "Select Movie" button) closes palette, emits `movieChosen(movie_data)`, and routes to `MovieEnrichment.announce_movie(movie_data)` and `ClipInspectorPanel._on_movie_chosen` to trigger `editsApplied` (which pushes `ClipFieldsCommand` to `UndoStack`).
2. Update Seams & Wiring:
   - In `ui/inspector_panel.py`: Replace `self.movie_popup = TmdbMoviePopup(self)` with `movieChosen = Signal(dict)`. Wire candidate selection to emit `self.movieChosen.emit(data)`.
   - In `rename_app.py`:
     - Update line 918 from `self.inspector_panel.movie_popup.movie_chosen.connect(...)` to `self.inspector_panel.movieChosen.connect(self.movie_enrichment.announce_movie)` to prevent startup `AttributeError`.
     - Register application-wide shortcut `Ctrl+K` wired to `_open_spotlight_search()`. Wire palette's `movieChosen` to `self.movie_enrichment.announce_movie` and `self.inspector_panel._on_movie_chosen`.
3. Run full pre-push gate:
   - `uv run ruff check .`
   - `uv run ruff format --check .`
   - `uv run pytest`
   - `cd cloudflare-worker && node --test worker.test.js`

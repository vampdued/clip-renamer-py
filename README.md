# Video Clip Renamer Pro

> Modern desktop media clip renamer with TMDB integration, deep ffprobe inspection, customizable naming templates, and a headless agent control plane (CLI & MCP).

---

## Overview

**Video Clip Renamer Pro** is a high-performance media asset manager and renaming studio built in Python (PySide6). It organizes, tags, enriches, and renames video clips with canonical metadata from **The Movie Database (TMDB)**, parses technical stream properties (HDR10+, Dolby Vision, codec, resolution) via `ffprobe`, and integrates directly with external media libraries like **V.FaP** and **Jellyfin**.

In addition to its desktop GUI, Clip Renamer features a fully decoupled, headless **Control Plane** exposed via a comprehensive Command-Line Interface (`cli`) and an official Model Context Protocol (`clip_mcp`) server with 30 tools for AI agent pair-programming and automation.

---

## Key Features

### 🖥️ Modern Desktop GUI (PySide6)
- **Ergonomic 3-Zone Command Bar**: Ingress buttons and undo/redo on the left, centered search/filter input, and template selectors with inspector toggle on the right.
- **Native 6-Menu Hierarchy**: Standard `File`, `Edit`, `View`, `Tools`, `Settings`, and `Help` menus with keyboard shortcuts and dynamic column configuration.
- **Semantic Natural Sorting**: Multi-column natural sorting that intelligently parses episode numbers, resolutions, and file stems.
- **Live Clip Inspector**: Dedicated metadata panel featuring syntax-highlighted filename previews, quick-add cast chips, and direct TMDB movie linking.
- **Explicit Project Lifecycle (`.crproj`)**: Premiere/Resolve-style project model. Launches blank, prompts only when actual working-set clips have unsaved changes, and maintains a crash-recovery sidecar for peace of mind.

### 🏷️ Deterministic Identity & Naming Templates
- **Crockford Base32 Clip IDs**: Mints collision-resistant, anchored Clip IDs (`cr_xxxxxxxxxx`) embedded directly in filenames for permanent provenance.
- **Flexible Token Formatting**: Customizable patterns supporting `{movie}`, `{year}`, `{cast}`, `{res}`, `{quality}`, `{source}`, `{format}`, and `{clip_id}`, along with modifiers (`:clean`, `:title`, `:upper`, `:lower`, `:space`, `:dot`).
- **Conflict & Collision Strategies**: Configurable resolution modes (`skip`, `ask`, `suffix`, `overwrite`) with identity-safe duplicate protection.

### 🎬 TMDB & Media Probing
- **Automatic Metadata Enrichment**: Enriches titles, release years, cast, and performer codes via cached TMDB searches and actress codebooks.
- **Deep Technical Probing**: Auto-detects resolutions (4K/1080p/720p), dynamic range (HDR10, HDR10+, Dolby Vision profiles), audio formats, and generates clean thumbnail previews.
- **Cloudflare Worker Gateway**: Transparent API and image proxy edge-caching TMDB requests.

### 🤖 Headless Control Plane & Agent Integration
- **CLI Frontend (`python -m cli`)**: JSON-based headless command line for dry-run planning, execution, rollback, inspection, and library publishing.
- **Model Context Protocol (`clip_mcp`)**: 30 MCP tools over stdio (29 generated specs plus `execute`) supporting planning, execution, live GUI snapshots/screenshots, and transactional undo across AI IDEs (Claude Desktop, OpenCode, Antigravity).

---

## Quickstart

### Prerequisites
- **Python 3.10+**
- **uv** (recommended package and project manager)
- **ffmpeg** and **ffprobe** installed and accessible on system `PATH`

### Installation & Launch

1. **Clone the repository**:
   ```bash
   git clone https://github.com/your-org/clip-renamer.git
   cd clip-renamer
   ```

2. **Sync dependencies and launch the application**:
   ```bash
   uv sync
   uv run rename_app.py
   ```

3. **Run the Headless CLI**:
   ```bash
   uv run python -m cli --help
   uv run python -m cli plan "D:/Clips" --movie "Inception" --year 2010
   ```

4. **Launch the MCP Server**:
   ```bash
   uv run python -m clip_mcp
   ```

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+O` | Select & add video files |
| `Ctrl+S` | Save current project (`.crproj`) |
| `Ctrl+Shift+S` | Save Project As… |
| `Ctrl+N` | Start a new project |
| `Ctrl+F` | Focus search / filter bar |
| `Ctrl+B` | Toggle inspector sidebar visibility |
| `Ctrl+A` | Select all rows in the grid |
| `Ctrl+Shift+A`| Clear selection |
| `Ctrl+I` | Invert row selection |
| `Ctrl+Z` | Undo last change / rename batch |
| `Ctrl+Y` / `Ctrl+Shift+Z` | Redo change / rename batch |
| `Delete` | Remove selected clips from table |
| `F5` | Refresh live previews |

---

## Architecture & Codebase Map

The application strictly separates headless business logic from the PySide6 presentation layer:

```
clip-renamer-py/
├── rename_engine.py       # Canonical VideoFile, filename formatting, and plan execution
├── template_engine.py     # Pattern tokenization, tag modifiers, and terminal clip_id enforcement
├── clip_identity.py       # Pure Crockford Base32 Clip ID generation and validation
├── control_plane.py       # Headless control plane powering CLI and MCP interfaces
├── registry.py            # Phase 2 op registry: generates CLI parsers + MCP tool specs from 34 op entries
├── dispatcher.py          # Phase 3 authorize funnel: dispatch() with allowlist, read-only, confirm gates
├── media_utils.py         # Subprocess ffprobe analysis, HDR detection, and memoized tool checks
├── tmdb.py                # TMDB API gateway client, SQLite cache, and actress enrichment
├── library_publisher.py   # Direct SQLite publisher projecting clip records into V.FaP library
├── data_directory.py      # Resolves and manages the unified per-user Data Directory
├── database/              # SQLite WAL storage (AppDatabase, ClipRepository, ActressRepository)
├── clip_mcp/              # Official stdio Model Context Protocol (MCP) server
├── cli/                   # Argparse headless command-line interface
├── design_system/         # PySide6 modular design tokens, DSTableWidget, DSButton, vector icons
├── ui/                    # Application presentation package
│   ├── controllers/       # Decoupled table, movie enrichment, and project session controllers
│   ├── dialogs/           # Modal managers (Actress Codebook, Templates, History, Database)
│   ├── widgets/           # Specialized UI delegates and autocomplete widgets
│   └── inspector_panel.py # ClipInspectorPanel seam (single/bulk editing, syntax preview)
└── rename_app.py          # Main PySide6 application window coordinating controllers
```

---

## Development & Testing

Clip Renamer includes a test suite with 60+ test suites and 930+ assertions across headless logic, database transactions, and PySide6 UI controllers.

### Running Tests

```bash
# Run all tests in parallel with pytest-xdist (auto-detects CPU cores)
uv run pytest

# Run fast headless unit tests only
uv run pytest tests/test_rename_engine.py tests/test_template_engine.py tests/test_database.py

# Run UI controller tests
uv run pytest tests/test_controllers.py tests/test_ui_layout.py
```

### Pre-Push Verification Gate

Before pushing changes, run the verification gate mirroring CI (`.github/workflows/ci.yml`):

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
cd cloudflare-worker && node --test worker.test.js
```

### Packaging & Executable Build

To bundle the application into a standalone Windows executable with PyInstaller:

```bash
uv run --extra dev python scripts/build_exe.py
```
*Note: `scripts/build_exe.py` still defaults to onefile (`dist/ClipRenamer.exe`); pass `--onedir` for the folder build (`dist/ClipRenamer/ClipRenamer.exe`). Decided (not yet the script default): folder (onedir) build + portable data (an empty `clip-renamer.portable` file beside the exe makes the exe's folder the Data Directory; `--data-dir`/env override it; the TMDB token stays in the OS keyring; ffmpeg/ffprobe stay PATH-only). See `docs/build-and-smoke.md`.*

---

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.

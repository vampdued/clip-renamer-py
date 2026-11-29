<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand-kit/01-logo/svg/clip-renamer-lockup-horizontal-reversed.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/brand-kit/01-logo/svg/clip-renamer-lockup-horizontal-primary.svg">
    <img alt="Video Clip Renamer Pro" src="assets/brand-kit/01-logo/svg/clip-renamer-lockup-horizontal-primary.svg" width="420">
  </picture>

  <p><strong>Desktop media clip organizer, batch renamer, TMDB enricher, and headless CLI/MCP control plane.</strong></p>

  <p>
    <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white">
    <img alt="PySide6" src="https://img.shields.io/badge/GUI-PySide6-41CD52?logo=qt&logoColor=white">
    <img alt="Version 0.11.1" src="https://img.shields.io/badge/Version-0.11.1-4C8DFF">
    <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-202124">
  </p>
</div>

## Overview

**Video Clip Renamer Pro** is a Windows-first Python (PySide6) desktop studio for organizing, enriching, and batch-renaming video clips. It pairs canonical metadata from **The Movie Database (TMDB)** and deep technical stream inspection (`ffprobe` for 4K/1080p/HDR10+/Dolby Vision) with immutable **Crockford Base32 Clip IDs** (`cr_xxxxxxxxxx`), transactional undo/re-apply, and a decoupled headless **Control Plane** exposed via CLI (`python -m cli`) and an official Model Context Protocol server (`python -m clip_mcp`).

## Screenshots

| Studio Light (Single Selection & Inspector) | Studio Dark (Bulk Selection) |
| :---: | :---: |
| ![Main Window — Studio Light](docs/screenshots/main-light.jpg) | ![Main Window — Studio Dark](docs/screenshots/main-dark.jpg) |

| Cast Directory & Identity Hub | Quick Search Palette |
| :---: | :---: |
| ![Cast Directory — Studio Dark](docs/screenshots/cast-directory-dark.jpg) | ![Quick Search — Studio Light](docs/screenshots/quick-search-light.jpg) |

## Key Features

### Desktop Studio (PySide6)
- **Focused 3-Zone Command Bar:** File ingress, undo/redo, selection menu, instant filter (`Ctrl+F`), template switcher with inline management, and inspector toggle (`Ctrl+B`).
- **Studio Light & Studio Dark Themes:** LCD-calibrated neutral surfaces (`90/9/1` accent budget) with WCAG AA contrast, single-line middle-elided table rows, and crisp 125%/150% Windows DPI scaling.
- **Adaptive Clip Inspector:** Single and multi-clip bulk editing, cast chips with TMDB/codebook autocomplete, live syntax-highlighted filename preview, and one-click copy.
- **Explicit Project Lifecycle (`.crproj`):** Launches clean, tracks unsaved working-set changes, supports crash-recovery sidecars, and relinks moved files on open.
- **Consolidated Database Manager:** Inspect historical Clip Records, manage the Cast Directory (portraits, aliases, TMDB links, favorites), and connect an external SQLite library database.

### Deterministic Identity & Naming Templates
- **Immutable Clip IDs (`cr_xxxxxxxxxx`):** 13-character Crockford Base32 IDs embedded as the terminal filename token so renamed clips never lose provenance across moves, undos, or library syncs.
- **Flexible Token Templates:** Customize patterns with `{movie}`, `{year}`, `{resolution}` (`{res}`), `{source}`, `{cast}`, `{scene}`, `{media_format}` (`{format}`), `{duration}`, and `{clip_id}` plus modifiers (`:dot`, `:space`, `:clean`, `:upper`, `:lower`, `:title`).
- **Dry-Run & Transactional History:** Every rename runs through an immutable `RenamePlan` preview with collision strategies (`ask`, `skip`, `suffix`, `overwrite`) and per-item undo / re-apply.

### TMDB Enrichment & Media Inspection
- **Automatic Stream Probing:** Background `ffprobe` queue detects resolution, duration, and dynamic range (`DoVi`, `HDR10+`, `HDR10`, `HLG`, `SDR`) without blocking the UI.
- **Typo-Tolerant Search & Cast Bridge:** Quick Search (`Ctrl+K` / `Ctrl+Shift+K`) resolves movies and cast from local SQLite cache or live TMDB, surfacing quick-add cast chips directly in the inspector.
- **Optional Cloudflare Worker Gateway:** Self-hosted proxy in `cloudflare-worker/` edge-caches TMDB API and poster requests while keeping API tokens server-side.

### Headless CLI & MCP Control Plane
- **CLI (`python -m cli`):** JSON-first command-line interface for planning, executing, undoing, probing, and managing clips, cast, and templates.
- **MCP Server (`python -m clip_mcp`):** 30 stdio tools generated from `registry.py` and gated through `dispatcher.py` for AI coding agents (Claude Desktop, OpenCode, Antigravity), including live read-only GUI snapshots and working-set copilot updates.

## Quickstart

### Prerequisites
- **Python 3.10+**
- **[uv](https://docs.astral.sh/uv/)** (recommended package manager)
- **ffmpeg** and **ffprobe** available on system `PATH`

### Clone & Run

```bash
git clone https://github.com/vampdued/clip-renamer-py.git
cd clip-renamer-py

# Sync runtime and dev dependencies
uv sync --extra dev

# Launch the desktop app
uv run rename_app.py

# Run the headless CLI
uv run python -m cli --help
uv run python -m cli plan "D:/Clips" --movie "Fighter" --year 2024 --cast "Deepika Padukone"

# Launch the MCP stdio server
uv run python -m clip_mcp
```

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+O` | Add video files |
| `Ctrl+N` / `Ctrl+S` / `Ctrl+Shift+S` | New / Save / Save Project As (`.crproj`) |
| `Ctrl+F` | Focus clip search bar |
| `Ctrl+K` / `Ctrl+Shift+K` | Open Quick Search (Movies / Cast directory) |
| `Ctrl+B` | Toggle Clip Inspector |
| `Ctrl+A` / `Ctrl+Shift+A` / `Ctrl+I` | Select all / Clear selection / Invert selection |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo edit or rename batch |
| `Delete` | Remove selected clips from list |
| `F5` | Refresh live filename previews |

## Portable Mode & Data Directory

All durable state (`clip_renamer.db`, TMDB cache, settings, thumbnails, logs) lives in one **Data Directory**:
- **Default:** Per-user OS application data folder.
- **Portable Mode:** Use the `--portable` release zip (which places `portable.txt` beside `ClipRenamer.exe`) (or pass `--data-dir <path>` / `CLIP_RENAMER_DATA_DIR`) to store all app data alongside the executable. TMDB credentials remain securely in the OS keyring.

## Packaging & Windows EXE Build

Build a fast-startup Windows folder (`dist/ClipRenamer/ClipRenamer.exe` + console sibling `clip-renamer.exe` for CLI/MCP), compressed release archive (`dist/ClipRenamer-0.11.1-win64.zip`), optional Inno Setup installer (`dist/ClipRenamer-0.11.1-setup.exe`), and `dist/SHA256SUMS.txt` with unused Qt modules and translations automatically pruned:

```bash
# Default: fast-startup onedir folder + compressed release zip + SHA256SUMS.txt
uv run --extra dev python packaging/build_exe.py

# Standard onedir folder + compressed zip + Windows Inno Setup installer (.exe)
uv run --extra dev python packaging/build_exe.py --installer

# Portable release zip (includes portable.txt marker)
uv run --extra dev python packaging/build_exe.py --portable

# Single standalone executable (dist/ClipRenamer.exe)
uv run --extra dev python packaging/build_exe.py --onefile

# Optional UPX compression (off by default to avoid Windows Defender false positives)
uv run --extra dev python packaging/build_exe.py --upx
```

See [docs/build-and-smoke.md](docs/build-and-smoke.md) for the release smoke-test checklist.

## Project Structure

```text
clip-renamer-py/
├── assets/                  # App icons (app.ico, app_icon.png) and full brand kit
├── cli/                     # Headless argparse CLI (python -m cli)
├── clip_mcp/                # Official stdio MCP server (python -m clip_mcp)
├── cloudflare-worker/       # Optional TMDB edge proxy & image cache (Node tests)
├── database/                # SQLite WAL storage (clips, actresses, history, activity)
├── design_system/           # Tokens, QSS compiler, Lucide icons, DS* components, gallery
├── docs/                    # ADRs, design specs, glossary, screenshots, MCP guides
├── packaging/               # PyInstaller spec (clip_renamer.spec) & build_exe.py
├── tests/                   # 89 test suites (1,440+ headless, DB, CLI, MCP & GUI tests)
├── tools/                   # Developer utilities (capture_ui_screenshots.py, render_icon_sheet.py)
├── ui/                      # PySide6 controllers, dialogs, widgets & ClipInspectorPanel
├── control_plane.py         # Unified headless control plane backing GUI, CLI & MCP
├── registry.py              # Table-driven op registry generating CLI & MCP schemas
├── dispatcher.py            # Authorization, read-only & confirm-gating funnel
├── rename_engine.py         # Canonical VideoFile, match_cast, planning & execution
├── template_engine.py       # Pattern tokenization, modifiers & Clip ID enforcement
├── tmdb.py                  # TMDB API client, SQLite cache & typo-tolerant search
└── rename_app.py            # Main PySide6 application entry point
```

## Development, Testing & UI Screenshots

```bash
# Lint and format check
uv run ruff check .
uv run ruff format --check .

# Run full pytest suite (parallel via pytest-xdist)
uv run pytest

# Run Cloudflare Worker tests
cd cloudflare-worker && node --test worker.test.js

# Capture Light & Dark JPG screenshots + side-by-side HTML gallery
uv run python tools/capture_ui_screenshots.py
```

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details.

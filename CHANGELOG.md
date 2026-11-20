# Changelog

All notable changes to **Video Clip Renamer Pro** are documented in this file.

## [0.10.0] — 2026-11-20

### Added
- **UI Screenshot Suite (`tools/capture_ui_screenshots.py`):** Captures 19 major views, open menus/dropdowns, and dialogs in both Studio Light and Studio Dark modes as compressed JPGs with a side-by-side `index.html` contact sheet.
- **Release Packaging (`packaging/build_exe.py` & `packaging/clip_renamer.spec`):** Fast-startup `--onedir` default build with aggressive Qt module/DLL/translation pruning, compressed release `.zip` packaging, `--portable` marker support, optional `--onefile` / `--upx` flags, and `SHA256SUMS.txt` generation.
- **Repository Hygiene:** Organized assets (`assets/icons/`, `assets/brand-kit/`), documentation (`docs/`), and packaging (`packaging/`); added MIT `LICENSE`.

### Changed
- **Canonical `cast` Terminology & API:** Standardized user-facing copy and internal APIs from `heroines` / `match_heroines` / `HeroineChipsInput` / `--heroines` / `{heroines}` to `cast` / `match_cast` / `CastChipsInput` / `--cast` / `{cast}` across engine, CLI, MCP, UI, and tests.
- **Design System & Accessibility:** Enforced WCAG AA (4.5:1) contrast on muted text and dark-mode destructive fills, added `setAccessibleName()` and `setBuddy()` semantics, removed all 36 inline `setStyleSheet()` overrides outside `design_system/`, removed keyboard `NoFocus` traps, and enforced a 12 px typography floor.
- **Home & Dialog Polish:** Removed redundant inspector toggles and ambiguous toolbar icons, moved template management into the Template dropdown, gated unfinished wireframe drawer tabs behind `CLIP_RENAMER_SHOW_WIREFRAMES=1`, enforced single-line middle-elided table rows, fixed 125% Windows DPI clipping in `AboutDialog`, unified Database Manager footers, and paired Dry-Run status labels with icons.

### Fixed
- **SQLite JSON Null Hardening:** Hardened all JSON deserialization and serialization paths across `database/clip_repo.py`, `database/actress_repo.py`, `database/activity_repo.py`, `database/history_repo.py`, and `tmdb.py` so literal JSON `"null"` never triggers `TypeError: 'NoneType' object is not iterable`.

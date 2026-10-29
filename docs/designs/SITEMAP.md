# Technical Designs Sitemap

| Design Document | Date | Author | Target Components | Description |
|---|---|---|---|---|
| [Clip Database Manager](clip-database-manager.md) | 2026-10-27 | Clip Renamer Core Team | `ui/dialogs/`, `clip_repo.py`, `library_publisher.py`, `rename_app.py` | Dedicated master-detail GUI manager for operational `clip_records`, async presence detection, and conflict-checked V.FaP publishing. |
| [Desktop Window Layout & Menus](desktop-layout-and-menus.md) | 2026-10-28 | Clip Renamer Core Team | `rename_app.py`, `design_system/icons.py`, `ui/controllers/clip_table_controller.py` | Modernized 3-zone command bar, standard 6-menu hierarchy with Edit/Columns, and selection-aware footer action buttons. |
| [Test Suite Performance & Runtime Optimization](test-suite-runtime-optimization.md) | 2026-10-28 | Antigravity & User | `rename_app.py`, `media_utils.py`, `tests/conftest.py`, `pyproject.toml` | Eliminates teardown file locking (`WinError 32`), memoizes tool detection, and enables process-isolated parallel test execution with `pytest-xdist`. |
| [Responsive Screen Clamping & Dynamic Geometry Sizing for Desktop Dialogs](responsive-dialog-geometry.md) | 2026-10-28 | Antigravity & User | `design_system/components/dialog.py`, `ui/dialogs/`, `tests/test_dialog_geometry.py` | Centralized screen-aware viewport bounding, constraint relaxation, and internal drawer scroll containment eliminating dialog overflow on compact displays. |
| [Two-Tier Spotlight Search Palette & Responsive Wrapping DSFlowLayout](spotlight-palette-and-flow-layout.md) | 2026-10-29 | Clip Renamer Core Team | `design_system/components/flow_layout.py`, `ui/widgets/tmdb_widgets.py`, `ui/dialogs/spotlight_palette.py`, `ui/controllers/movie_enrichment.py`, `rename_app.py` | Fast keyboard-first centered modal command palette (Ctrl+K) with candidate poster cards & rich details inspector for movie disambiguation, paired with native wrapping DSFlowLayout eliminating cast chip truncation. |


# Unify on the design_system package and rebuild the UI in staged, screenshot-checked passes

Status: accepted

Two styling systems had grown side by side: `ui/theme/modern_themes.py` (the stylesheet actually applied by `rename_app.py`) and the `design_system/` package (token-driven QSS engine, components, and icon registry — partially consumed by the app, though its engine was unused). The duplication caused theme drift, dead code, and inconsistent dialog styling, and made every visual change a two-place edit.

We decided to consolidate: `design_system/` becomes the single source of truth — design tokens compile into the application stylesheet, and screens consume its components. The visual language evolves the existing "Studio" identity (Studio Light stays the default): soft tinted selections, color-coded media badges, calm LCD-calibrated surfaces — plus denser table rows and WCAG AA-compliant on-fill text (Studio Dark flips solid accent fills to dark on-fill text). `ui/theme/` is deleted at the end of the migration.

The rebuild itself is staged (app shell → inspector → dialogs → finishing → cleanup). Every stage is signed off against `design_system/gallery.py` (the Style Gallery) and per-screen screenshot checkpoints under `docs/ui-redesign/`; the pre-redesign captures live in `docs/ui-redesign/baseline/`.

## Consequences

- Theme/icon imports in `rename_app.py`, `ui/widgets/`, `ui/dialogs/`, and `ui/inspector_panel.py` migrate to `design_system`, after which `ui/theme/` is removed.
- `tests/test_design_system.py` expectations track the new palette; UI tests change only where they referenced the retired system.
- `design_system/showcase.py` is superseded by `design_system/gallery.py` and was retired in Stage 5 (cleanup).

## Amendment — Stage 4 review polish: radius role-map & single-hairline junctions

The Stage 4 review surfaced inconsistent corner rounding on similar elements ("0 files" count chip, hub filter pills, inspector toggle) and doubled divider lines at pane junctions. Rather than case-by-case fixes, both are settled as system rules.

**Radius role-map** — every radius in the app is one of five roles:

| Role | Token | Applies to |
| --- | --- | --- |
| Controls & chips | `RADIUS_MD` (6px) | buttons, inputs/combos, toolbuttons, menu-bar and menu items, filter chips, count chips, meta-pills, token chips, shortcut pills, thumbnails/avatars, badge chips |
| Surfaces | `RADIUS_LG` (8px) | cards (filename preview, drop zone, result cards), panels/insets, popups (menus, combo dropdowns, tooltips), scroll containers, large portraits |
| Tag chips | `RADIUS_PILL` (14px) | cast chips only — the one remaining true pill |
| Micro sub-controls | `RADIUS_SM` (4px) | checkbox indicators, progress chunks, scrollbar grips |
| Data grids | `0` | table widgets |

The prior one-offs (hard-coded 11px count chip, 4px inspector toggle, toolbuttons/menu items/popups) are removed; inline painter radii in `gallery.py`, `modern_widgets.py`, `inspector_panel.py`, and the dialogs read from the tokens instead.

**Junctions** — every splitter seam or shared edge renders exactly one hairline:

- The divider is owned by the leading pane's border: the clip table (and hub table) keep their right border — which is also the focus frame that recolors to `BORDER_FOCUS` — while the inspector sidebar, the hub's detail drawer, and the History dialog's notes view drop their `border-left`.
- `QSplitter::handle` is transparent at rest (hover/pressed keep the accent cue).
- The clip grid drops `border-top`: the command bar's `border-bottom` is the single shared top edge for the grid and the inspector.

Regression-tested against the compiled stylesheet in `tests/test_design_system.py` (`test_radius_role_map`, `test_junction_hairline_rules`). Evidence: refreshed `docs/ui-redesign/stage-4/` set + before/after zooms in `docs/ui-redesign/stage-4/polish/`.

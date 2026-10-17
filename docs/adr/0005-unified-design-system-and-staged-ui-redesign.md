# Unify on the design_system package and rebuild the UI in staged, screenshot-checked passes

Status: accepted

Two styling systems had grown side by side: `ui/theme/modern_themes.py` (the stylesheet actually applied by `rename_app.py`) and the `design_system/` package (token-driven QSS engine, components, and icon registry — partially consumed by the app, though its engine was unused). The duplication caused theme drift, dead code, and inconsistent dialog styling, and made every visual change a two-place edit.

We decided to consolidate: `design_system/` becomes the single source of truth — design tokens compile into the application stylesheet, and screens consume its components. The visual language evolves the existing "Studio" identity (Studio Light stays the default): soft tinted selections, color-coded media badges, calm LCD-calibrated surfaces — plus denser table rows and WCAG AA-compliant on-fill text (Studio Dark flips solid accent fills to dark on-fill text). `ui/theme/` is deleted at the end of the migration.

The rebuild itself is staged (app shell → inspector → dialogs → finishing → cleanup). Every stage is signed off against `design_system/gallery.py` (the Style Gallery) and per-screen screenshot checkpoints under `docs/ui-redesign/`; the pre-redesign captures live in `docs/ui-redesign/baseline/`.

## Consequences

- Theme/icon imports in `rename_app.py`, `ui/widgets/`, `ui/dialogs/`, and `ui/inspector_panel.py` migrate to `design_system`, after which `ui/theme/` is removed.
- `tests/test_design_system.py` expectations track the new palette; UI tests change only where they referenced the retired system.
- `design_system/showcase.py` is superseded by `design_system/gallery.py` and is removed in the cleanup stage.

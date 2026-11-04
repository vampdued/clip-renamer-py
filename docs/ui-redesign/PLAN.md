# UI Redesign — Studio 2.0 (stage-gated plan)

> **Historical — redesign complete (all stages signed off).** The per-stage screenshot checkpoints referenced below (`baseline/`, `stage-0/`–`stage-4/`) are not in this repository; only `stage-5/final/` is kept. Do not follow this plan as current work instructions.

Started 2026-10-16. Context: a full UI review with live screenshots identified real issues (captures preserved in `docs/ui-redesign/baseline/`). Redesign decisions were settled in a grilling round; ADR 0005 records the design-system consolidation.

## Locked decisions

1. **Scope** — presentation-layer rebuild + targeted flow fixes: filename-preview consistency, bulk-inspector placeholder leak, actress hub UI blocking, dialog styling inconsistencies. Headless modules (`rename_engine`, `template_engine`, `media_utils`, `tmdb`, `database/`, `settings_store`) stay untouched.
2. **One design system** — `design_system/` is canonical; `ui/theme/` is deleted at the end of Stage 1 (ADR 0005).
3. **Look** — evolve "Studio": Studio Light default, soft tinted selections, color-coded media badges, denser table rows, AA-compliant accent fills.
4. **Process** — staged, with per-screen screenshot checkpoints compared against `baseline/`.
5. **Tests** — UI tests updated only where they referenced the retired system; headless suites untouched.

## Stages

| Stage | Deliverable | Checkpoint |
| --- | --- | --- |
| 0 — done, signed off | New tokens + tokenized stylesheet + `design_system/gallery.py` Style Gallery | Gallery screenshots (light/dark) → `stage-0/` |
| 1 — done, signed off | App shell on the new system: command bar, table, status bar; delete `ui/theme/`; preview-consistency fix | Main window screenshots vs baseline |
| 2 — done, signed off | Inspector: panel restyle, bulk-edit fix, cast chips | Main window + inspector states |
| 3 — done, signed off | Dialogs: template, actress hub (+ performance fix), history, dry-run, summary, progress, TMDB import/token, hub sub-dialogs | Dialog screenshot set (light/dark) → `stage-3/` |
| 4 — done, signed off | Finishing: empty state, menus/context menus, scrollbars, tooltips, focus states; review polish: radius role-map + single-hairline junctions | Full screenshot set → `stage-4/`; before/after zooms → `stage-4/polish/` |
| 5 — done, signed off | Cleanup: retire `showcase.py` and touched root shims, final test pass | Final set vs baseline |

## Screenshot workflow

- Capture recipe and reusable PowerShell drivers live in `baseline/scripts/` (bridge on `127.0.0.1:7901`; `/eval`, `/screenshot`, `/widgets`, `/idle` endpoints).
- Every stage stores its screenshots in `docs/ui-redesign/<stage>/` and is presented side-by-side against `baseline/` before the next stage starts.

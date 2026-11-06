# Design-system polish — Stage 1 screenshot checklist (item 10)

Stage 1 (S1 focus ring, S2 pressed states, S4 table current row) is
verified offscreen in this repo, but offscreen renders at DPR 1.5,
not 1.25 — the laptop is the only gate that can verify how it looks
at 125% scaling. This checklist is that gate. **Running it is a
human job on the real laptop; do not treat the offscreen grabs as a
substitute.**

## Setup

- Machine: Windows 11, 16-inch laptop, display scaling **125%**.
- App: `uv run rename_app.py` (or the built exe) from branch
  `design-system-polish-stage1`.
- Before shots: same steps on `feature/ui-rebranding` @ `80b7a39`
  (the branch Stage 1 is based on). After shots: this branch.
- Theme: take every shot twice — once in the light theme, once in
  the dark theme (theme switcher in the app).
- How to capture: Windows Snipping Tool / Win+Shift+S, save the
  PNG next to this file's name (e.g. `shot-01-button-tab-light.png`).

## Pass / fail rules

- **Focus ring:** visible 2px ring with a 2px gap on Tab/Backtab
  focus; **no** ring after a mouse click on the same control.
- **Pressed:** fill visibly darker than the resting fill — the
  exact expected fills are in items 11–14 of
  `design-system-polish.md` (primary/commit `#e85c00`,
  danger `#a0221e` light / `#be363a` dark, ghost `#d3d5d7` light /
  `#2f3135` dark).
- **Current row:** the table's current row shows the ring around
  the whole row, distinct from the 2px selection bar on its left
  edge and from the selection fill.
- A shot **fails** if the ring is missing, clipped, doubled (ring
  + old border), or if a click shows a ring.

## Shots

| # | Widget × state × theme | Before / after | Pass condition |
|---|------------------------|----------------|----------------|
| 1 | Rename button (commit variant), Tab focus, light | pair | orange ring, 2px + 2px gap, around the whole button |
| 2 | Rename button, Tab focus, dark | pair | same, readable on dark fill |
| 3 | Rename button, mouse click, light | after only | **no** ring after click |
| 4 | Primary button (e.g. Add Files), Tab focus, light | pair | ring in on-fill colour, not orange-on-orange |
| 5 | Primary button, Tab focus, dark | pair | same |
| 6 | Danger button, Tab focus, light | pair | ring visible on the danger fill |
| 7 | Default/ghost button, Tab focus, light | pair | ring visible |
| 8 | Name/pattern input (`DSLineEdit`), Tab focus, light | pair | ring around the field, text unmoved |
| 9 | Search input (`DSSearchInput`), Tab focus, light | pair | ring around the pill, text unmoved |
| 10 | Preset combo (`DSComboBox`, template dialog), Tab focus, light | pair | ring around the combo |
| 11 | Tab segment (`DSSegmentButton`), Tab focus, light | pair | ring around the segment |
| 12 | Clip table, Tab focus, light | pair | ring around the whole table |
| 13 | Clip table, Tab focus, dark | pair | same |
| 14 | Clip table, mouse click into a row, light | after only | **no** table ring after click |
| 15 | Primary button, pressed (held click), light | pair | fill `#e85c00`, darker than resting |
| 16 | Commit button, pressed, light | pair | fill `#e85c00` |
| 17 | Danger button, pressed, light | pair | fill `#a0221e` |
| 18 | Danger button, pressed, dark | pair | fill `#be363a` |
| 19 | Ghost button, pressed, light | pair | fill `#d3d5d7` |
| 20 | Ghost button, pressed, dark | pair | fill `#2f3135` |
| 21 | Table current row (arrow-key to a row), light | pair | ring around the row |
| 22 | Table current row, dark | pair | same |
| 23 | Table current row that is also selected, light | pair | ring + selection bar + selection fill all visible, none hiding another |
| 24 | Table row hover, light | pair | row hover fill visible under the current-row ring (if hover fires) |
| 25 | Table with a 35-row batch, current row mid-list, light | pair | ring visible around the current row in a full batch, no clipping at the viewport edge |
| 26 | Table with a 35-row batch, current row mid-list, dark | pair | same |

## Results

Fill in after the run. One line per shot: shot # / pass / fail /
notes.

- (pending)

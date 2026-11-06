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

## Eyeball findings (2026-11-06) — table columns too narrow

First eyeball run (dark theme, main window + History dialog) found the
Stage 1 states themselves working — the current-row ring is visible on
the selected row in both screenshots — but the table's content was
unreadable. Not a Stage 1 regression: the widths were broken before
Stage 1, and Stage 1's delegate does not touch the text rect.

1. **Main table: stale saved column widths restored forever.** The
   widths on screen (~42–52px for the fixed columns; flex proportions
   matching no `auto_fit_columns` viewport) were persisted widths from
   an earlier session. `rename_app` restores them verbatim and the only
   re-fit branch fires for an *empty* table, so with clips loaded the
   narrow widths came back on every launch. `set_column_widths` only
   checked `w > 10`, and the header menu has no auto-fit/reset.
2. **Even a fresh fit was too tight.** The hardcoded fixed widths
   (Year 50, Res/Source/Format/Duration 60/70/60/60) left ~0–6px slack
   under Inter: the Duration header clipped to "Duratior", 7-char
   durations elided, "HDR10+" elided, the "Resolution" header elided
   to "Res", "WEB-DL" had 2px spare. The screenshots also render in a
   wider font than the VM's Inter (digit widths match Segoe UI), which
   eats the slack entirely.
3. **History dialog, same class:** Kind "Rename batch" elided to
   "Rename ..." (95px vs 108 needed); Date & Time elided the time.
4. **Inspector, same "unreadable text" class:** a long movie title
   showed its tail ("eason 2 S01E03 ...") because programmatic
   `setText` leaves the cursor at the end; the DUR pill value clipped
   to "1:05:5:" (three pills totalled ~290px against a ~288px row).

Fix (commits on this branch, after the Stage 1 commits): fixed-column
minimums measured from the fonts in use at runtime
(`ClipTableController.min_column_widths`), used by `auto_fit_columns`
and clamped on restore (`set_column_widths`) and on save
(`column_widths`), so stale narrow widths heal on the next launch;
History Date/Kind measured the same way; inspector fields reset the
cursor to 0 after programmatic `setText`; pill inner margins trimmed
2px/side. Regression tests in `test_controllers.py`,
`test_history_dialog_ux.py`, `test_inspector_panel.py`. Re-run the
checklist after pulling this fix: the table values, headers, History
timestamps and the inspector title/pills should all read fully.

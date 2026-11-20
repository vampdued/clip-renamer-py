# Video Clip Renamer Pro: Design and UI Guide for AI Agents (Blue edition)

Read this file fully before you change any UI, color, icon, copy or brand asset in this repository. If a rule here conflicts with an existing pattern in the code, follow this file and mention the conflict in your summary.

## 1. Project context

- Desktop app built with **Python 3.10+ and PySide6**. Presentation code is in `ui/` and `design_system/`. Business logic (`rename_engine.py`, `template_engine.py`, `control_plane.py`, `database/`) is headless and must not import from `ui/`.
- Platform target is **Windows first**. Supported themes are **light (default)** and **dark**.
- Tooling: `uv`, `ruff`, `pytest`. See section 13 for the verification gate.
- Brand personality: **clean, minimal, calm, precise, trustworthy.** Visual style: minimalist, geometric, flat. **Ship the light theme as the default** and keep dark at equal quality.

## 1b. Design direction: clean and minimal

- **90 / 9 / 1 rule:** about 90% neutral surfaces, 9% text and borders, 1% blue accent. If a screen looks blue, remove blue.
- **Flat and quiet:** 1 px hairline borders, no shadows except under menus and dialogs, one 6 px radius on controls, generous spacing.
- **One typeface family:** Inter for all UI text. Monospace only for filenames, IDs and paths.
- **Neutral by default:** normal states are gray text with a small icon. Color is for real exceptions (failure, warning, the one primary action).
- **Fewer chips and badges:** show ordinary values (1080p, SDR) as plain text. Use a chip only for notable values (2160p, 480p, HDR10+, Dolby Vision).
- **Fewer controls on screen:** if an action is rare, move it into a menu rather than adding another button.

## 2. Non-negotiable rules

1. **No hardcoded colors in widgets.** Every color comes from the theme tokens in section 4. Do not write hex values or `QColor("#...")` in `ui/` code.
2. **Blue is a budget, not a default** (section 5). One solid blue button per view.
3. **Never put white text on brand blue.** Use charcoal `#202124` (5.03:1). White on `#4C8DFF` is 3.2:1 and fails WCAG AA for normal text.
4. **Never use `#4C8DFF` as text on white (3.2:1).** Use the `accent_text` token (`#2B5FD9`, 5.61:1) instead.
5. **Flat design only:** no gradients, glows, bevels or decorative shadows in the app UI. The only allowed shadow is a subtle one under menus, popups and dialogs.
6. **Do not recolor, stretch, rotate, outline or add effects to the logo.** Use the supplied files only (section 10).
7. **Do not add text, play buttons, pencils or extra symbols to the logo or app icon.**
8. **Both themes must work.** A change is not done until you have checked dark and light.
9. **Every interactive control needs all of these states:** default, hover, pressed, focused (keyboard), disabled. Selected where it applies.
10. **Keep behavior unchanged** unless the task asks for a behavior change. Do not mix visual refactors with logic changes in one commit.

## 3. Brand colors (identity only)

These three colors define the brand and appear in the logo, app icon, marketing and splash screens.

| Name | HEX |
|---|---|
| Brand blue | `#4C8DFF` |
| Deep charcoal | `#202124` |
| Pure white | `#FFFFFF` |

The app UI needs more than these three: neutrals for surfaces and text, and muted status colors. Use the tokens below. Brand blue has two jobs in the UI: the single primary action and a few small markers (section 5).

## 4. UI color tokens

Create or update the tokens in the design system package (for example `design_system/tokens.py`) and generate all stylesheets from them.

```python
DARK = dict(
    bg="#1B1C1F",
    surface="#202124",
    raised="#26272B",
    hover="#2E3035",
    line="#34363A",
    text="#F1F3F4",
    text2="#B4B7BC",
    text3="#93979E",
    accent="#4C8DFF",
    accent_hover="#6AA0FF",
    accent_press="#4888F8",
    on_accent="#202124",
    accent_text="#4C8DFF",
    success="#3FB27F",
    warning="#E8B931",
    danger="#FF6A45",
    danger_fill="#C93B1C",
)
LIGHT = dict(
    bg="#F6F7F8",
    surface="#FFFFFF",
    raised="#F1F3F5",
    hover="#E9ECEF",
    line="#E6E8EB",
    text="#202124",
    text2="#5F6368",
    text3="#62676E",
    accent="#4C8DFF",
    accent_hover="#6AA0FF",
    accent_press="#4888F8",
    on_accent="#202124",
    accent_text="#2B5FD9",
    success="#1E7A45",
    warning="#8A6500",
    danger="#C2381A",
)
```

Token usage:

| Token | Use |
|---|---|
| `bg` | Window background behind panels |
| `surface` | Table, inspector, dialogs |
| `raised` | Inputs, cards, chips, secondary buttons |
| `hover` | Hover fill for rows, buttons and menu items |
| `line` | 1 px borders and dividers |
| `text` / `text2` / `text3` | Primary, secondary, tertiary and placeholder text |
| `text3` | Use only on `surface` or `bg`, never on `raised`, because contrast drops to about 4.48:1 |
| `accent` | Primary button fill, selection bar, focus ring, progress |
| `on_accent` | Text and icons on an accent fill |
| `accent_text` | Blue used as text or a link. Use on `surface` or `bg`, where it meets AA in each theme |
| `success` / `warning` / `danger` | Status only, always paired with an icon or label. Danger is a red-orange, clearly different from blue |

## 5. The accent budget

Blue must cover **about 1% of the pixels** and never more than 5% on any screen.

**Blue is allowed only for:**

1. The **single primary action** of the current view (one solid blue button).
2. The **selection indicator**: a 2 px bar on the left edge of the selected row, not a full-row tint.
3. The **keyboard focus ring** on every control (2 px, 2 px offset).
4. The **Clip ID** (`cr_xxxxxxxxxx`) inside the filename preview.
5. **Progress** bars and activity indicators.
6. **Links** (using `accent_text`) and **brand moments:** empty-state illustration, About dialog, splash screen, app icon.

**Blue is not allowed for:**

- Secondary buttons, toolbar buttons that are not the primary action, tab backgrounds, filter pills, table borders, or whole-row highlights.
- Informational text such as TMDB IDs, counts or labels.
- Entire text blocks such as the full filename preview.
- Success states (use green) or warnings (use amber). Blue is for action and identity, not status.

If you are unsure, use a neutral.

## 6. Typography

| Use | Font | Size and weight |
|---|---|---|
| UI text | Inter | 13 px, 400 or 500 |
| Table header | Inter | 12 px, 600 |
| Dialog and section title | Inter | 18 to 20 px, 700 |
| Filenames, IDs, durations, paths | JetBrains Mono | 12 to 13 px, 500 |
| Wordmark | Inter Bold (outlined in the lockup files) | not set in code |

- Use **tabular numbers** for durations, years and counts.
- Fallbacks: Segoe UI for Inter, Consolas for JetBrains Mono.
- Never set body text below 12 px.

## 7. Layout, shape and motion

- **Spacing:** 4 px grid. Allowed steps: 4, 8, 12, 16, 24, 32.
- **Corner radius:** controls 6 px, panels and cards 10 px, chips and pills fully rounded. Never mix other radii.
- **Borders:** 1 px, color `line`.
- **Row height:** 36 px in tables. No zebra striping.
- **Icons:** Lucide-derived outline vectors from `design_system/icons/lucide`, retrieved through `get_icon()`. Every glyph measures **1.5 px** at the size it is drawn: the renderer derives the SVG stroke from the target size, so never hand-tune `stroke-width` in the artwork. Sizes follow one ladder — **14** inline glyphs (menu chevrons, combo arrows, chip and input affordances), **16** toolbar buttons and menu actions, **20** dialog-scale buttons and avatars, **24** dialog headers and thumbnails. Illustrations (empty state, poster placeholders, wireframe art) use **36 / 48 / 72** and keep the art's own relative stroke. Icons inherit `text2` and turn `text` on hover. Never draw an interface glyph (star, check, dot, chevron, cross) as text or emoji: use `get_icon()`, or `badge_icon()` when the glyph must sit over artwork.
- **Motion:** 120 to 180 ms, ease-out, for hover, press and panel transitions. Nothing decorative or looping. Respect the OS "reduce animations" setting where available.

## 8. Components

### Buttons

| Type | Fill | Text | Border | Use |
|---|---|---|---|---|
| Primary | `accent` | `on_accent` | none | One per view |
| Secondary | `raised` | `text` | `line` | Everything else that matters |
| Tertiary | transparent | `text2` | none | Low-priority actions |
| Destructive | transparent | `danger` | `danger` | Delete, with a solid red version only inside the confirmation dialog |

- Height 32 px (compact 28 px). Horizontal padding 14 px.
- Hover: primary uses `accent_hover`, others use `hover`. Pressed: primary uses `accent_press`.
- Disabled: 40% opacity, no hover change.

### Inputs

- Fill `raised`, border `line`, radius 6 px, height 32 px.
- Focus: border becomes `accent`, plus the 2 px focus ring.
- Placeholder uses `text3`. Error border uses `danger` with a message below.

### Table (`DSTableWidget`)

- Header: `surface`, 12 px semibold `text2`, bottom border `line`.
- Selected row: `hover` fill plus the 2 px blue bar on the left. Do not tint the entire row blue.
- Cells: values that are normal (for example 1080p, SDR) are **plain muted text**. Only notable values (2160p, 480p, HDR10+, Dolby Vision) get a chip.
- Long names: **elide in the middle**, so the Clip ID and extension at the end stay visible.
- Numeric columns are right-aligned. Sorting stays natural and semantic.

### Chips

- Pill shape, `raised` fill, 12 px text.
- Neutral by default. Status chips use a 12% tint of `success`, `warning` or `danger` with matching text and an icon.

### Filename preview

- Monospace. Title part in `text`, year and resolution in `text2`, **only the `cr_` Clip ID in `accent_text`**, extension in `text3`.
- The Copy button is secondary.

### Menus and dialogs

- Menus: `surface`, 1 px `line` border, radius 10 px, item height 32 px, hover `hover`. Checked items use a check icon in `text`, not blue.
- Dialogs: `surface`, 24 px padding, title 18 px bold. Footer: Cancel (secondary) on the left of the confirm button. Confirm is the only blue button, and it is labeled with a verb (Save changes, Rename 12 clips).
- Tabs and segmented controls: selected segment uses `raised` with `text`, and unselected segments use `text2`. Do not fill tabs with blue.

## 9. Screen specs

**Main window**
- Toolbar left: Add Files, undo and redo, Select, Remove. Center: search. Right: Template selector, column-layout toggle, inspector toggle.
- Add Files is **neutral secondary** once at least one clip is loaded. It is primary only in the empty-state drop zone.
- Inspector toggle active state: `raised` fill, no blue border.
- Footer: file count, History (tertiary), **Rename Selected as the single primary button**. It shows the count, for example "Rename 12 clips".
- Update Selected Clip in the inspector is **secondary**.

**Empty state**
- One blue Add Files button inside the drop zone. The toolbar copy is neutral. Dashed border uses `line`, not blue. The logo mark may appear in full color.

**Clip inspector**
- Section titles 12 px semibold `text2`. Labels `text2`. Fields use the input spec.
- The Movie/Series field must never contain release tags (for example "WEBRip 6CH x265 HEVC"). Strip quality, codec, source and audio tags before showing or applying a title.

**Database Manager**
- Tabs (Clip Records, Performer Registry, Library Store) use the neutral segmented style.
- Filter pills (All, Favorites) neutral, selected uses `raised`.
- Table border `line`. TMDB IDs are `text2`. A linked performer shows a small check icon in `success`.
- Only **Save Changes** is blue. Add from TMDB, Enrich via TMDB, Add Manually and Edit Aliases are secondary. Delete Selected is destructive.

**Settings menu**
- Check marks in `text`. Submenu arrows `text3`. Dividers `line`.

## 10. Logo and brand assets

- Use files from the brand kit (`01-logo/svg`) only. Do not redraw or approximate the mark.
- Primary mark on light backgrounds, **reversed** mark on dark backgrounds, mono versions only when color is unavailable.
- Below **32 px** use the **compact** mark. Minimum sizes: full mark 32 px, compact 16 px, horizontal lockup 96 px wide.
- Clear space around the mark: at least 25% of its width.
- App icon: the dark rounded tile is primary. Windows `.ico` must contain 16, 24, 32, 48, 64, 128 and 256 px.
- The logo never contains text. When the name is needed, use the horizontal lockup files.

## 11. Accessibility

- Text contrast at least **4.5:1** (3:1 for text 18 px or larger and for UI graphics).
- Reference ratios: charcoal on white 16.1, white on charcoal 16.1, charcoal on blue 5.03, blue on charcoal 5.03, blue on white 3.2 (not allowed for text), white on blue 3.2 (not allowed for text).
- Never rely on color alone. Status needs an icon or text label as well.
- All controls reachable by keyboard with a visible focus ring. Keep the documented shortcuts working (Ctrl+O, Ctrl+S, Ctrl+F, Ctrl+B and so on).
- Minimum click target 28 px high for dense toolbars, 32 px elsewhere.
- Tooltips on every icon-only button.
- Test at 125% and 150% Windows display scaling. Nothing may clip or overlap.

## 12. Copy and tone

- Direct, confident, short. Sentence case for all UI text, not Title Case.
- Buttons start with a verb and name the object: "Rename 12 clips", not "OK".
- Error messages say what happened and what to do next. Never blame the user.
- Do not use exclamation marks in the app UI. Use "Clip ID", not "ClipID" or "clip id".

## 13. How to work

1. Read the relevant widget and the design system before editing. Reuse `DSButton`, `DSTableWidget` and existing icon helpers. Add new design-system components instead of styling one-off widgets.
2. Change tokens in one place, and generate Qt stylesheets from them. Search the repo for stray hex values and replace them with tokens.
3. Make small, reviewable commits, one concern per commit (tokens, buttons, table, dialogs).
4. Check both themes and the empty, loaded, selected and disabled states. Include before and after screenshots in your summary.
5. Run the verification gate before reporting done:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

6. Optional contrast check for any new color pair:

```python
def lum(h):
    c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)
```

## 14. Definition of done

- [ ] No hardcoded hex colors remain in `ui/` or `design_system/` outside the token file.
- [ ] Each view has at most one solid blue button, and the blue budget in section 5 is respected.
- [ ] No white text on blue anywhere.
- [ ] Dark and light themes both checked on the main window, empty state, inspector, menus and Database Manager.
- [ ] All states (hover, pressed, focus, disabled, selected) work.
- [ ] Tables elide in the middle and the Clip ID stays visible.
- [ ] Logo files come from the brand kit, with the compact mark below 32 px.
- [ ] Icon changes: `docs/design/icon-sheet.png` regenerated with `tools/render_icon_sheet.py`, both themes checked.
- [ ] `ruff` and `pytest` pass.
- [ ] Summary lists what changed, what you intentionally did not change, and any open questions.

## 15. Do not

- Do not introduce new accent colors, gradients, glows or heavy shadows.
- Do not use blue for hover on neutral controls.
- Do not restyle widgets individually when a design-system component exists.
- Do not change filenames, Clip ID generation, template tokens or rename behavior as part of a visual task.
- Do not add decorative animation, emoji or stock icons that do not match the 1.5 px Lucide outline set.
- Do not draw interface glyphs (stars, checks, dots, chevrons, crosses) as Unicode text or emoji; use `get_icon()`.
- Do not ship a change you have only viewed in one theme.

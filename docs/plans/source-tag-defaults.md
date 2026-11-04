# Plan — Source Tag Defaults (pick-list + canonical vocabulary)

> Implemented — historical plan record. The live vocabulary is `source_tags.py`; do not edit this plan as spec.

Status: **implemented** — see "As built" at the end for the deltas from this plan.

## Goal

Turn the free-text `Source` clip field into a **canonical, Indian-market-focused vocabulary** with a
curated pick-list, without closing the field: free text stays legal, nothing is ever rejected.

## Settled decisions

| # | Decision |
|---|---|
| 1 | `Source` keeps its free-text field; the defaults are an **assist**, not an enum. |
| 2 | Vocabulary = **Platforms** (Indian first) + **Standards**, grouped in the popup. |
| 3 | Control = small **arrow `QToolButton`** beside `source_edit` opening a `QMenu` (no combo box). |
| 4 | Popup contents: `Platforms`, `Standards`, `In this project` (rebuilt on click, capped ~20). |
| 5 | Picking **only sets the line-edit text** and marks the form changed — no direct clip mutation. |
| 6 | **No auto-fill**; empty stays empty. Legacy `SRC` fallback (`rename_engine.py:267`) untouched. |
| 7 | Commit = **canonicalize** (alias map) else **trim + upper**. Table cell gets the same, no dropdown. |
| 8 | Canonical tokens are **dot-free, upper-case**; unknown values pass through. |
| 9 | One headless vocabulary module, shared by GUI/CLI/docs. **No new MCP tool, no new CLI subcommand.** |

## Vocabulary

```
Platforms : JHS  ZEE5  SLIV  JC  MX  SUNNXT | AMZN  NF  DSNP  ATVP
Standards : WEB-DL  WEBRip  HDRip  BluRay  BDREMUX
            DVDRip  PreDVD  HDCAM  DVDScr  HDTV
```

Alias map (key = lower-cased, with spaces/dots/hyphens stripped; ambiguous short aliases excluded):

| Canonical | Accepted inputs |
|---|---|
| `WEB-DL` | webdl, web-dl, WEB.DL |
| `WEBRip` | webrip, web-rip |
| `HDRip` | hdrip |
| `BluRay` | bluray, blu-ray |
| `BDREMUX` | bdremux, bd remux, bd.remux, remux |
| `DVDRip` | dvdrip |
| `PreDVD` | predvd, pre-dvd, pdvd |
| `HDCAM` | hdcam |
| `DVDScr` | dvdscr |
| `HDTV` | hdtv |
| `JHS` | jhs, hotstar, jiohotstar |
| `ZEE5` | zee5 |
| `SLIV` | sliv, sonyliv |
| `JC` | jc, jiocinema |
| `MX` | mx, mxplayer |
| `SUNNXT` | sunnxt, sun nxt |
| `AMZN` | amzn, prime, primevideo |
| `NF` | nf, netflix |
| `DSNP` | dsnp, disney, disneyplus |
| `ATVP` | atvp, appletv |

Excluded on purpose: bare `hs`, `cam`, `scr`, `z5` (too short to alias safely when nothing is rejected).

## Design — where the seam goes (deep-module rationale)

**Revision 1's flaw.** It exposed `normalize_source()` as a helper and called it at six input boundaries
(inspector, table cell, `control_plane` ×2, `project_store`, plus CLI/MCP by inheritance). Normalisation
was therefore a *convention six callers must remember*, not an invariant the code enforces. The deletion
test says the alias logic reappears in six places, so the module earned its keep — but it earned it as a
**helper**, at the wrong seam.

**Revision 2.** Two modules, two different jobs:

1. **`source_tags.py` — the vocabulary, a pure value module.** No Qt, no I/O, no state.
   - Interface (3 constants + 2 functions):
     - `PLATFORM_TAGS`, `STANDARD_TAGS`, `ALIASES`
     - `normalize_source(value) -> str` — `""`/`None` → `""`; alias hit → canonical; else `strip().upper()`. Never raises.
     - `menu_groups(project_tags) -> list[tuple[str, list[str]]]` — data in, data out; dedupes
       case-insensitively, drops factory duplicates, caps `In this project`, omits that group when empty.
   - Depth: the caller learns two signatures; behind them sit the alias table, the key-stripping rule,
     the canonical-form invariants, ordering and dedupe policy.

2. **`rename_engine.VideoFile.source` — the enforcement seam.** A property whose setter calls
   `normalize_source`, replacing the plain attribute at `rename_engine.py:72`.
   - Interface for callers becomes *"assign a string"*. They know nothing about aliases.
   - Every existing assignment site is covered for free: `control_plane.py:335` and `:446`,
     `project_store.py:232`, `clip_table_controller.py:338` and `:774`, `rename_app.py:1277`
     (`_apply_clip_fields` — the inspector's Apply path), plus `ClipFieldsCommand` replay.
   - `None`/non-string assignment coerces to `""`, which is a real latent bug fixed in passing
     (`entry.get("source", "")` can return `None` from a hand-edited plan JSON).
   - Tests cross the same seam callers do: `VideoFile(path).source = "webdl"` → `"WEB-DL"`.

**Why not normalise in the inspector's `collect()`** (as revision 1 suggested): `collect()` runs on every
keystroke, so typing `webdl` would flip the field to `WEBD`, then `WEB-DL` under the cursor — hostile.
Commit/apply is the true seam; the field shows canonical text on the next `_populate_form()` after Apply,
and the table cell is refreshed explicitly after a cell commit.

**Deleted vs revision 1:** the early-return `VideoFile(source=None)` special case, the two lines in
`control_plane`, the line in `project_store`, the table controller's pre-assignment normalisation, and
the inspector's `collect()` change. One rule, one place.

**Consequence worth naming:** legacy values (`"webdl"` in an old `.crproj` or Clip Record) are canonical
*in memory* as soon as they enter a `VideoFile`, and are written back canonical on the next save. No
migration, no rewrite on open. Dirty state is unaffected — `ProjectSession.mark_dirty()` is event-driven
(`ui/controllers/project_session.py:160`), not snapshot-diffed, so canonicalising during load does not
mark a freshly opened project dirty.

## UI contract — `ui/inspector_panel.py`

- `self.source_menu_btn = QToolButton` (arrow, `InstantPopup`, tooltip "Pick a source tag") added right
  after `source_edit` in `yr_src_layout`.
- `menu.aboutToShow` → rebuild from `menu_groups(current_tags)`; current value check-marked.
- Picking: `source_edit.setText(tag)` → existing `textChanged`/`formChanged` path; Apply carries it out
  through `_apply_clip_fields` → `VideoFile.source`. In bulk mode the pick replaces the `Mixed`
  placeholder for all selected clips.

## Normalization boundaries (final)

| Boundary | Who enforces |
|---|---|
| Inspector Apply | `VideoFile.source` (via `_apply_clip_fields`) |
| Table cell commit / pre-plan sync | `VideoFile.source`, then cell text refreshed to canonical |
| CLI `--source`, MCP `plan(source=…)` | `VideoFile.source` via `control_plane` |
| Plan-JSON restore | `VideoFile.source` (`control_plane.py:446`) |
| Project load | `VideoFile.source` (`project_store.py:232`) |
| Template rendering, undo snapshots, old DB rows | nothing — render unchanged, rows untouched |

## Copy / docs

- `ui/inspector_panel.py` placeholder → `e.g. JHS WEB-DL`
- `template_engine.py:48` hint → `"Media source/standard (e.g. WEB-DL, JHS)"`
- `cli/__main__.py:104` help → mention the pick-list, `WEB-DL` example
- `docs/mcp-usage-guide.md` examples `"source": "NF"` → `"WEB-DL"`
- `GLOSSARY.md` → new **Source Tag** entry
- `docs/adr/0013-source-tag-vocabulary.md` (0012 is the Clip ID ADR)

## Files touched

| File | Change |
|---|---|
| `source_tags.py` | **new** — vocabulary, aliases, `normalize_source`, `menu_groups` |
| `rename_engine.py` | `VideoFile.source` becomes a canonicalising property (`_source`) |
| `ui/inspector_panel.py` | arrow button + rebuilt menu + placeholder |
| `ui/controllers/clip_table_controller.py` | refresh cell text from `video.source` after commit |
| `template_engine.py`, `cli/__main__.py` | copy only |
| `docs/mcp-usage-guide.md`, `GLOSSARY.md`, `docs/adr/0013-source-tag-vocabulary.md` | docs |
| `tests/test_source_tags.py` | **new** |
| `tests/test_rename_engine.py` | property seam cases |
| `tests/test_inspector_panel.py`, `tests/test_cli.py`, `tests/test_mcp.py`, `tests/test_project_store.py` | additions |

## Tests

- `tests/test_source_tags.py`: canonicalisation, alias table integrity (every alias target exists in the
  factory groups), dot-free/upper-case invariant over both groups, unknown passthrough, `menu_groups`
  dedupe / cap / group order / empty third group omitted.
- `tests/test_rename_engine.py`: `VideoFile.source` canonicalises on set; `None` → `""`; unknown
  passthrough; `format_filename` renders the canonical token.
- `tests/test_inspector_panel.py`: button exists and is enabled with a bound clip; menu lists the three
  groups; picking sets the line text and raises `formChanged`; bulk `Mixed` replaced by the pick.
- `tests/test_cli.py` / `tests/test_mcp.py`: `--source webdl` and `plan(source="webdl")` land as `WEB-DL`
  in the plan JSON; unknown values survive.
- `tests/test_project_store.py`: a project containing `"webdl"` loads as `WEB-DL`.

## Out of scope

Table-cell dropdown · MCP `sources` tool / CLI subcommand · DB migration of old rows · legacy `SRC`
fallback · predefined composites (`JHS WEB-DL`) · per-item metadata, icons, favourites/pinning ·
table column resizing/delegate work · live canonicalisation while typing.

## Verification before "done"

`uv run ruff check .` → `uv run ruff format --check .` → `uv run pytest` → `cd cloudflare-worker; node --test worker.test.js`,
plus a manual GUI smoke: add clips, click the arrow, pick a tag, Apply, confirm the live preview and
generated filename show the canonical token.

## As built

All of the above landed in one pass; the gate is green (`ruff check`, `ruff format --check`,
448 tests, 18 worker tests). Deltas worth recording:

- **The "upper-case" invariant does not hold literally.** Scene convention keeps `WEBRip`, `HDRip`,
  `BluRay`, `DVDScr` mixed-case, so the pinned invariant is *dot-free and a fixed point of
  `normalize_source`*. Unknown values are still upper-cased.
- **The button is a `QToolButton` with `DownArrow` + `InstantPopup`**, not a `DSButton`: a
  `QPushButton` with a menu already draws its own `menu-indicator` chevron, which would have doubled
  up with an icon. `QToolButton` is already themed in `design_system/styles.py`.
- **The table controller mirrors the canonical token back into the cell** instead of only refreshing
  on the next repopulate, so `webdl` visibly becomes `WEB-DL` the moment it is committed.
- GUI visual smoke (the look of the arrow button next to `source_edit` in both Studio themes) is the
  one item a machine could not check and still wants a human eye.

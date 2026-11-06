# Design: apply the Qt-native-vs-custom findings to Clip Renamer Py

* **Status:** Finalised — all 5 sections approved (Overview, Technical Plan, Alternatives, Detailed Implementation, Rollback)
* **Source brief:** `concepts_brief_design_system_polish.md`
* **Branch:** `feature/ui-rebranding` (HEAD `80b7a39`)
* **Date:** 2026-11-06
* **Review:** `egm-review` consolidated report (`consolidated_review_report_design_system_polish.md`, 2026-11-06) — 20 blockers / 13 majors / 10 nits; resolved via `goldfish_review_report.md` (31 PROPOSE FIX applied, 2 escalated decisions recorded below, 0 contested, 10 nits declined)
* **Re-audit:** `re_audit_report_design_system_polish.md` (2026-11-06, the single permitted re-audit, 4 reviewers) — 4 unique blockers / ~28 majors / ~15 nits; fixed in this revision pass by direct edit and accepted on inspection (no further re-audit per protocol). Two of the re-audit's catches were errors introduced by the resolve itself: the QTDS commit hash was the EGM plugin's (`6a8001e`, corrected here to QTDS `5dab5b8`) and the hover derivation silently changed colour (`lighter(110)` of `#ff6500` is `#ff7419`, not `#ff7a26` — now stated explicitly in item 11).

## The Problem

Clip Renamer Py is a desktop app for one person, used on a 16-inch
Windows 11 laptop at 125% scaling. Its interface is built on a custom
design system (CRDS) that lives inside the app. The interface works,
but the small states that make a desktop app complete are weak
or missing: pressing the Rename button gives no visible press
feedback, Tab focus shows a border that also appears on mouse click
and shifts text by a pixel, and the clip table gives no clear sign of
which row is current when moving with the keyboard through a batch
of 35 clips.

Baseline (before-states, for the screenshots to compare against):
the affected widgets are the `DSButton` variants (including
Rename), `DSLineEdit` / `DSSearchInput`, `DSSegmentedTabs`, and
the clip table. Today, pressing Rename produces no visible change;
Tab focus and mouse click produce the same 1px border; in a 35-clip
batch there is no visible difference between the current row, a
selected row, and a hovered row. (The report's "border swap shifts
text by 1px" claim belonged to `main` and does not hold on this
branch: the branch's `:focus` rules are 1px with padding unchanged,
so there is no text shift left to remove — see item 8.)

A comparison report read Qt's original widget source and both custom
design systems in the workspace (CRDS, and the standalone QTDS), and
listed what Qt does that the custom system does not: keyboard-only
focus rings, pressed colours derived from the base colour, a
two-layer table painting contract, per-widget DPI handling, and
re-tinting on theme change by walking registered widgets instead of
a hand-kept list.

The problem is not that the custom system is the wrong choice. The
custom system should stay, for reasons that survive scrutiny: it
carries the app's density (28px rows), its media badges, its commit
action, and its identity. The problem is that the custom system
never took over the mechanisms Qt gives for free, and some of its
states were never built at all.

## Overview

This work ports Qt's mechanisms into CRDS on the `feature/ui-rebranding`
branch, in small staged slices, each with a named check. Stage 1 is
three items only: the keyboard-only focus ring, derived pressed
states for buttons, and current-row plus hover state for the clip
table. Later slices cover re-tinting, the icon cache, inspector
states, tab keyboard behaviour, dialog focus return, progress, and
contrast tests, in that order, each justified again after Stage 1
is seen on the real laptop. Rough relative sizes: Stage 1 = M
(three items, one prototype), Slice 2 = M, Slice 3 = S. If the S1
prototype fails, the cost is a redesign of the ring geometry on
`DSButton` only — about one item's effort — with the fallback in
Alternatives as the exit.

Before any item is coded, the report's findings must be re-checked
against the branch head. The report audited `main`; the branch
rewrote the tokens (primary and commit are both orange `#ff6500`,
text on accent is charcoal `#202124`, type is in pixels) and added
the activity strip and right drawer. Claims made about `main` —
including the "commit-green" colour story — do not hold on the
branch, and the report's line numbers point at `main`, not at the
branch. The orange rebrand is settled: primary = commit =
`#ff6500`; no distinct commit colour is restored.

Stage 1 is built to cherry-pick cleanly onto `main` (one commit
per item, each revertible on its own). Whether the
`feature/ui-rebranding` branch merges to `main` is decided after
the Stage 1 eyeball test, not before Slice 2 — the polish has a
home on `main` either way. The cherry-pick itself happens only
after Stage 1 is accepted on the real laptop, never before the
eyeball gate.

Stage 1 ships with theme-switch re-tinting of the new states as
an accepted gap — the ring colours are set at apply time and
refresh on the next apply; the callback registry (item 19) lands
in Slice 2 and closes the gap.

### Terms

* **CRDS** — the in-app custom design system, in
  `clip-renamer-py-latest/design_system/`. The system of record.
* **QTDS** — the standalone design system in
  `~/workspace/qt-design-system` (v1.1.0). Reference only; never
  imported by the app.
* **QSS** — Qt Style Sheets, the stylesheet language that styles
  the app's widgets.
* **DPR** — device pixel ratio. 1.25 on the user's 125% Windows
  laptop; 1.5 on this VM's offscreen platform.
* **Steal** — a mechanism ported from Qt upstream or from QTDS,
  tagged with its source file. S1–S14 are the steals from the
  comparison report §2; ranked improvements 1–15 are from
  report §3.
* **Registry-walk** — iterating registered icon targets on theme
  change to re-tint them, instead of a hand-kept list.
* **Mixin** — `DSFocusMixin`, a class mixed into widgets to add
  the keyboard-only focus ring.
* **Delegate** — a `QStyledItemDelegate` that paints cell
  content (here, the current-row ring).
* **Roving tabindex** — only the current tab stop is focusable;
  arrow keys move it.
* **Indeterminate** — the tristate checkbox state, distinct from
  checked and unchecked.
* **Fail loud** — raise an error / fail the build, never silently
  continue.
* **Strict gate** — contrast assertions checked in
  `ThemeManager.apply`; on violation it warns, keeps the
  last-good theme, and continues (see item 36). It never raises
  and never fails `apply` itself.
* **Backtab** — Shift+Tab, the reverse-tab keyboard focus reason
  (`Qt.FocusReason.BacktabFocusReason`); a keyboard reason, so
  the ring shows for it.
* **Scope switch** — the "This clip · Selected · Whole batch"
  control that governs whether an edit applies per clip or as a
  batch (one-pass build; not built by this polish work).
* **Engine badges** — the per-job badges in the one-pass build
  naming which engine ran a job (`mkvpropedit` vs `mkvmerge`).
* **Old-versus-new diff** — the before/after filename and
  property comparison shown at the approval gate in the
  one-pass build.
* **Commit** — the final rename/apply action. On the branch its
  colour is orange `#ff6500`, identical to primary.
  `fill="commit"` is a semantic progress-fill value, not a
  distinct colour from primary on this branch.
* **Media badges** — the per-clip format/codec badges in the
  table.
* **One-pass build** — the ultimate app's single pass per clip
  (probe → enrich → cover/tag/mux → rename), which this polish
  work does not build.
* **Identity hex values** — primary `#ff6500`, commit `#ff6500`,
  text on accent `#202124` (charcoal), danger hover `#b02521`
  (light) / `#d13b40` (dark).

## Goals

* The three Stage 1 states work and are checkable: focus ring
  only on keyboard focus (ring present in the offscreen grab
  after Tab, absent after mouse click); buttons darken by the
  derivation factor (pressed = base `darker(110)` — `#e85c00`
  for orange; hover = base `lighter(110)` — `#ff7419` for
  orange; see item 11 for the full expected values); and in the
  clip table the current row shows the 1px ring and the hovered
  row's background differs from adjacent rows, at 125% scaling.
* Each Stage 1 item lands as its own commit that can be reverted
  on its own, with a named check: a render-level test where one
  is possible, plus before/after screenshots at 125% on the real
  laptop.
* Canonical-system rule (recorded decision, not a goal): QTDS
  is reference-only and CRDS is the system of record, owned by
  the user. No import from QTDS in the app; every ported pattern
  carries a source-tag comment naming its QTDS file and commit
  (`5dab5b8` — QTDS HEAD at this revision, v1.1.0); ports are
  adapted to CRDS, not copied, and their tests live in the
  app's own test suite. Enforcement: a test in
  `tests/test_design_system.py` asserting QTDS is not imported
  anywhere in the app, and tests asserting every ported
  component's behaviour against its QTDS source. QTDS itself is
  frozen as reference after this work — it is not updated to
  track CRDS.
* The work stays on the `feature/ui-rebranding` branch, verified
  against current `main` first (see Step zero), with the audited
  head recorded in this draft.

## Non-Goals

* Queue / job-row component, approval-gate surface, stop-on-failure
  affordances, and cover/track state badges. Those belong to the
  one-pass build, not to this polish work.
* A high-contrast theme for CRDS, until the user asks for one.
* A wholesale swap to QTDS, or to native Qt styles.
* Native's look — Fusion's palette, Windows 11's WinUI tables,
  the OS accent colour. Only the mechanisms are ported.
* Vista-style state transitions, which QSS cannot express.
* Decoupling the stylesheet from app object names (report item 12).
  That is the largest effort with the lowest visible value, and it
  is deferred, not part of this work. It is revisited when a new
  `#ObjectName` selector is needed that cannot be expressed as a
  component class or dynamic property.

## Technical Plan

### Step zero: verify the base, then re-audit on the branch head

No Stage 1 code is written until the report's findings are
re-checked against the branch head. First verify the branch is
on current `main`: `git merge-base main
origin/feature/ui-rebranding` must equal `main` HEAD
(`1544f30` at finalisation). The branch sits directly on
current `main`, so the rebase the brainstorm assumed is a
no-op; if the branch has drifted from `main` again before work
starts, the rebase becomes real and must be re-added as
Detailed item 1. Then re-audit against the resulting head and
record that hash (`80b7a39` at finalisation) in this draft.

The re-audit's deliverable is a per-item target table written
into this design doc as an appendix ("Re-audit, <date>: base
commit <hash>"), one row per report item with branch file/line
target, status (kept / discarded / changed), and the
re-audit's pass criterion: every report item has a branch
target or a recorded discard, and the branch builds with the
gate green. Prerequisites: check out
`origin/feature/ui-rebranding` into a work branch; run Python
with `uv run`; gate command `uv run ruff check .` →
`uv run ruff format --check .` → `uv run pytest`; headless
via `QT_QPA_PLATFORM=offscreen` (enforced in
`tests/conftest.py`). The orange token rewrite is the first
check: `ACCENT_PRIMARY` and `ACCENT_COMMIT` are both `#ff6500`
on the branch, so any derived pressed colour must be computed
against orange on charcoal `#202124`, and the "commit-green"
reasoning in the report is discarded.

```
main (1544f30)
  |
  +-- feature/ui-rebranding (80b7a39) -- verify merge-base == main HEAD, record head
        |
        +-- re-audit: per-item file/line targets on the branch
              |
              +-- Stage 1 (S1, S2, S4) -- one commit per item
                    |
                    +-- Slice 2 (S11, S6, S13) -- backlog, re-justified after Stage 1
                          |
                          +-- Slice 3 (S8, S9, S10, S12) -- backlog, re-justified after Stage 1
```

### Architecture flows

**Theme change.** `ThemeManager.apply` runs palette → global
icon colour → global QSS → `refresh_registered_icons()` →
theme-change callbacks (see item 19), in that order.
Callbacks are emitted once, after all four steps, with a
re-entrancy guard in `apply()`. Widgets created after the walk
are tinted on creation via the registry.

**Focus ring.** Focus-reason tracking (`Tab` / `Backtab` /
`Shortcut` / `MenuBar` = keyboard, mouse = no ring) → margin
reservation in `__init__` → `paintEvent` draws the ring after
normal painting → interaction with existing QSS borders (old
`:focus` rules deleted per widget, see item 8).

### State ownership

Three state machines interact in this work, each with an owner
and an interaction test: focus-reason tracking (owner: the
focus mixin, `design_system/components/focus.py`), theme
change (owner: `ThemeManager`, `design_system/__init__.py`),
and drawer/strip state (owner: the branch's drawer/strip
code, unchanged by this work). Interaction tests: focus ×
drawer tab (open each drawer tab by keyboard, ring appears on
the focused control); theme switch × drawer tab (switch theme
with each tab open, icons re-tint); roving tabindex × strip
tabs (strip tabs keep their branch-spec behaviour, see S8).
The drawer presenter protocol is an enforced contract: every
registered page implements all three presenter methods —
`bind(clips)`, `clear()`, `refresh_theme(name)` (the
`SideDrawerPresenter` protocol, branch spec
`docs/designs/activity-strip-and-right-drawer.md` §C) — checked
by a test.

Structural rule, effective from Stage 1: all new QSS goes
through component classes or dynamic properties, never new
`#ObjectName` rules. This is what stops the `build_stylesheet`
coupling (one ~1,168-line f-string, roughly half app
object-name selectors) from growing while item 12 stays
deferred.

### Stage 1: the three visible states

One line per item; the full rationale and file lists live in
the Detailed Implementation only, which is the single source
of truth per item.

* **S1 — Keyboard-only focus ring** (Detailed items 3–10):
  port the QTDS focus mixin into CRDS; ring values
  `FOCUS_RING_WIDTH = 2`, `FOCUS_RING_OFFSET = 2`; ring colour
  is `BORDER_FOCUS` on plain surfaces and the on-fill colour
  (`TEXT_ON_ACCENT` / `TEXT_ON_COMMIT`) on filled primary /
  commit buttons, following the branch's existing variant
  `:focus` rules (see item 3); prototype on `DSButton`
  first with a 0px geometry-change tolerance. Accepted gap:
  Stage 1 ships without theme-switch re-tinting of the ring
  colours (item 19, Slice 2, closes the gap).
* **S2 — Derived pressed states** (Detailed items 11–14):
  one derivation point (pressed = base `darker(110)`,
  hover = base `lighter(110)`), `TEXT_ON_DANGER` token,
  real `:pressed` rules; minimal contrast assertions land in
  Stage 1 with S2.
* **S4 — Table current-row + hover state** (Detailed items
  15–18): `DSCurrentRowDelegate` paints the 1px ring;
  `QTableWidget::item:hover` verified before it is relied on;
  table behaviour stays in the controller.

### Slice 2: plumbing and inspector states (backlog)

One line per item; these are specified in the Detailed
Implementation so the worklist is complete, but they do not
land until Stage 1 is accepted on the real laptop and each is
re-justified.

* **S11 — Registry-walk re-tinting** (Detailed items 19–22):
  action registry (not a menu/toolbar walk) plus a callback
  registry on `ThemeManager` (not a Qt signal).
* **S6 — Icon-cache move** (Detailed item 23): fail-loud
  existence check first; the cache-directory move is
  explicitly optional and second.
* **S13 — Field error state + indeterminate checkbox**
  (Detailed items 24–27): semantics are a pre-implementation
  decision step, not an implementation item; the error state
  is cut from this slice until a validating field exists.

### Slice 3: keyboard, dialogs, progress, tests (backlog)

One line per item; same backlog status as Slice 2.

* **S8 — Tabs keyboard behaviour** (Detailed items 28–30):
  roving tabindex, Home/End, wraparound, `setTabIcon`.
* **S9 — Dialog focus return** (Detailed item 31): opener
  captured from `QApplication.focusWidget()`, restored with
  `QTimer.singleShot(0, …)`; `DSDialog` subclasses only.
* **S10 — Progress component** (Detailed items 32–34):
  40% chunk, 33 ms tick, 1.2 s/traversal sweep;
  `DSProgressBar`, consumer is the rename job's progress
  display.
* **S12 — Contrast tests** (Detailed items 35–36): full
  machine-checked suite plus the strict gate, whose failure
  mode is warn.

### Why Slices 2/3 stay fully specified (recorded decision)

The re-audit asked for items 19–36 to be cut to a one-line-per-item
backlog. This revision keeps the full specification, deliberately,
and records the cost: if Stage 1 fails the eyeball test, items
19–36 are accepted waste — written once, from the branch, costing
nothing to keep. Cutting them would delete detail already approved
section-by-section, and the Worklist table above already serves as
the one-line backlog (one row per job with target files and
acceptance check). Two one-line decisions from that same finding
are recorded here:

* **S10 stays provisional.** No visible defect is named for it in
  this design — "its progress is currently indistinguishable
  from a scan" is a hypothesis, not an observed failure, and
  its consumer is a code path, not a widget (see item 32). At
  Slice 3 re-justification the implementer must name the defect
  and the host widget, or S10 is dropped.
* **S12 stays only as the guard for S2.** The full suite and the
  strict gate are justified as the protection for S2's derived
  colours and for future token edits — not as a standalone
  testing project.

### Verification per item

Every item carries its own check, and no item merges on
"looks fine offscreen": the existing pytest suite stays green,
a render-level test is added where the state can be rendered
headless (offscreen `grab()` before and after the state
change), and a screenshot checklist runs on the real laptop at
125% — light and dark themes, keyboard Tab walk, theme switch.
The checklist's shots, per slice: Stage 1 covers focus,
pressed, and current row only (widget × state × theme, with a
before/after pair per shot); indeterminate shots are added when
Slice 2 lands (error shots were cut with `setError()` — see item
24). The reference style is Windows 11 on the user's machine,
Fusion as fallback; the shipped Qt version is PySide6 6.12
(record the resolved version in the re-audit appendix, item 2),
and findings taken from the Qt 6.13-alpha snapshot are
re-verified against it.

### What this plan deliberately does not build

The queue/job-row component, the approval-gate surface, and the
cover/track state badges are new one-pass build work. They
change what states exist, not how states render, and they are
designed in the one-pass work, not here.

## Risks & Mitigations

| Risk | Mitigation | Detection | Owner |
|---|---|---|---|
| Branch drift / rebase failure | Verify merge-base first (Step zero); rebase only if drifted | `git merge-base` | user |
| Eyeball-gate availability (one person, one machine, no fallback, no deadline) | Work stays on the branch, unverified, until screenshots happen; no merge to `main` before the gate | Screenshot checklist file | user |
| Silent QSS failure | Render-level `grab()` tests where possible plus the 125% screenshot checklist | Test failure / eyeball | implementer |
| Focus-ring geometry shift | Prototype measurement with 0px tolerance (S1) | Geometry assertion in item 4 | implementer |
| Theme-change callback re-entrancy | Callbacks emitted once, after all four theme steps, with a re-entrancy guard in `apply()` | Theme-switch test (item 22) | implementer |
| Icon-cache deletion (unobserved) | Fail-loud existence check only; the move is optional | Build-time check (item 23) | implementer |

Rollback rule at spec level: Stage 1 reverts first if the
125% eyeball test fails.

## Alternatives Considered

**Wholesale swap to QTDS.** Replace the in-app system with the
standalone qt-design-system. Rejected: the standalone system's
rows are 40px against the app's 28px, which nearly halves the
visible rows in a 35-clip batch; it has 8 icons against the
app's 44 plus 19 aliases; it has no media-badge taxonomy, no
menu-bar, spinbox, or text-edit coverage, and no inspector
surface. Porting the app's pieces into it would be a larger
rewrite than porting QTDS's mechanisms into the app, for a
worse-fitting result.

**Switch to native Qt styles.** Drop the custom system and ship
with the Windows 11 or Fusion style. Rejected: the result looks
like every other Qt app, with no identity and no density control;
Fusion has no hover branch for checkboxes, radios, or tabs; and
the app's core states — status badges, the old-versus-new diff,
the scope switch, engine badges — cannot be expressed by the
native styles without custom delegates anyway, so the work would
end up as a generic shell plus bespoke hacks with no token
system holding them together. The native mockup built during
this work stays as a reference for the layout, not as the look.

**Native chrome with custom styling only for badges and commit.**
Use native widgets everywhere and keep custom QSS only for the
one surface native genuinely cannot express: media badges.
(The orange rebrand is settled — primary = commit = `#ff6500` —
so there is no distinct commit colour for native to fail to
express; the earlier "commit-green semantics" justification is
deleted.) Not adopted as the plan, but kept as the fallback,
with a trigger: if the Stage 1 eyeball test finds the focus
ring or pressed states read worse than the native mockup on
the same screen, switch to this fallback. It was not chosen now
because the comparison was argued, not measured — nobody has
yet put the two side by side on the laptop and asked which
specific states read worse natively.

**Apply all 15 items at once.** Rejected: the items span three
kinds of work (QTDS ports, CRDS bug fixes, new components) with
hard order dependencies and no per-item acceptance, so a single
landing would be unreviewable and unrevertible item by item.
Staging costs almost nothing and buys revertibility; the staged
plan is what this draft adopts.

**Do the polish on `main` first, then cherry-pick to the branch.**
The polish is small and self-contained, and `main` is the
tested tree. Not adopted as the primary path, because the user
asked for the work to use the rebranding branch, and the branch
is where the layout it must fit (activity strip, right drawer)
lives. The draft keeps the branch as the target but takes the
safety from this alternative: verify the base first, record the
audited head, and land one revertible commit per item so each
can be cherry-picked onto `main` independently — Stage 1 is
built to cherry-pick cleanly onto `main`, and the branch-merge
decision is made after the Stage 1 eyeball test.

**Vendor QTDS as a dependency.** Import the standalone system
and delete CRDS. Rejected for the same reasons as the wholesale
swap, plus a maintenance one: the two systems disagree on
fundamentals (pixels versus points, row height, icon vocabulary,
theme-apply contract), so a vendored component would arrive
pre-incompatible and need adaptation in both directions. The
draft instead freezes QTDS as reference-only and owns the
ported patterns inside CRDS.

**QSS-only focus ring.** Approximate the keyboard-only ring
with a `:focus` rule. Rejected: QSS has no pseudo-class for
keyboard focus change, so `:focus` fires on mouse click too —
which is exactly the bug being fixed. Anything needing that
state must be done in Python, not in QSS.

**High-contrast theme now.** Rejected for now, deferred until
the user asks: a third token set plus ring width plus audit,
with no benefit for the single known user on the single known
machine.

## Detailed Implementation

One unified list, in the order the work lands. Every file is
named with what changes in it and why. No implementation code
appears in this draft — only the plan, detailed enough to
implement Stage 1 from, except for the decision steps named in
items 4 and 26 and the re-justification gate on Slices 2/3. All
paths are relative to `~/workspace/clip-renamer-py-latest/`, on
the `feature/ui-rebranding` branch, verified against current
`main` (`1544f30`); the audited head (`80b7a39`) is recorded
in this draft before work starts.

### Worklist

One row per job. S-numbers are the steals (report §2);
ranked numbers are the improvements (report §3). "15 report
items" in step zero means the ranked improvements 1–15. This
table is the authoritative mapping of job → target files;
the file lists in the Detailed items below are subordinate
to it — if an item's file list changes, change this table
first.

| Job | Target file(s) | Acceptance check | Status |
|---|---|---|---|
| S1 (focus ring) | `design_system/components/focus.py` (new), `button.py`, `input.py`, `tabs.py`, `table.py`, `tokens.py`, `styles.py` | Ring present on Tab, absent on click; 0px geometry change | Stage 1, items 3–10 |
| S2 (derived pressed) | `tokens.py`, `styles.py`, `components/button.py` | Pressed = base `darker(110)`; contrast pairs pass | Stage 1, items 11–14 |
| S4 (current-row + hover) | `components/table.py`, `styles.py` | Ring on current row; hover distinct from selection | Stage 1, items 15–18 |
| S3 (press shift) | — | — | OUT: QSS padding shift moves the text, not the button, and risks 1px jitter; dropped unless a live screenshot proves otherwise |
| S5 (delegate contract) | `components/table.py` | — | IN, folded into S4 / item 15 |
| S7 (palette-derived colours) | `tokens.py` | — | IN, folded into S2 / item 11 |
| S14 (menu danger items) | — | — | DEFERRED to backlog: no menu danger-item defect is named in this design |
| S11 (registry-walk re-tint) | `design_system/__init__.py`, `icons.py`, `rename_app.py` | Theme switch re-tints every menu action icon | Slice 2 backlog, items 19–22 |
| S6 (icon-cache move) | `icons.py` | Existence check fails loud on a missing icon | Slice 2 backlog, item 23 (check first, move optional) |
| S13 (error + indeterminate) | `styles.py`, `inspector_panel.py` | Semantics decided before coding; tristate distinct | Slice 2 backlog, items 25–27 (item 24 cut — see item 24) |
| S8 (tabs keyboard) | `components/tabs.py`, `dialogs/database_dialog.py` | Roving tabindex, Home/End, wraparound | Slice 3 backlog, items 28–30 |
| S9 (dialog focus return) | `components/dialog.py` | Focus returns to opener on hide | Slice 3 backlog, item 31 |
| S10 (progress) | `components/progress.py` (new), `styles.py` | Sweep 40% / 33 ms / 1.2 s; consumer is rename progress | Slice 3 backlog, items 32–34 (provisional — defect and host widget to be named at re-justification; see the S10 decision above) |
| S12 (contrast tests) | `tests/test_design_system.py`, `design_system/__init__.py` | Full suite + strict gate (warn) | Slice 3 backlog, items 35–36 (stays only as the guard for S2) |

Items 19–36 are backlog: specified here so the worklist is
complete, but they do not land until Stage 1 is accepted on
the real laptop and each is re-justified.

### Step zero — verify the base and re-audit

1. **Verify the branch is on current `main`, record the
   audited head in this draft.** Rationale: the branch sits
   directly on current `main` (merge-base `1544f30` = `main`
   HEAD), so the rebase the brainstorm assumed is a no-op.
   Run `git merge-base main origin/feature/ui-rebranding` and
   confirm it equals `main` HEAD; record `80b7a39` as the
   audited head. If the branch has drifted from `main` again
   before work starts, the rebase becomes real and must be
   re-added as this item. Verify the branch still builds and
   the test suite passes (gate: `uv run ruff check .` →
   `uv run ruff format --check .` → `uv run pytest`) and
   record the resolved PySide6 version in the re-audit
   appendix (item 2) before any design work lands on it.
2. **Re-audit the report against the branch head.**
   Rationale: the report audited `main`; the branch rewrote
   `design_system/tokens.py` (orange `#ff6500`, pixel type)
   and `styles.py`, and added the strip, drawer, and wireframe
   panels. Produce the re-audit deliverable: a per-item target
   table written into this design doc as an appendix
   ("Re-audit, <date>: base commit <hash>"), one row per
   report item with branch file/line target, status (kept /
   discarded / changed). Pass criterion: every report item
   has a branch target or a recorded discard, and the branch
   builds with the gate green. No item is coded from `main`'s
   line numbers. Prerequisites: check out
   `origin/feature/ui-rebranding` into a work branch; run
   Python with `uv run`; headless via
   `QT_QPA_PLATFORM=offscreen` (enforced in
   `tests/conftest.py`). Files read, not changed:
   `design_system/tokens.py`, `design_system/styles.py`,
   `design_system/components/button.py`,
   `design_system/components/table.py`,
   `design_system/components/tabs.py`,
   `design_system/components/activity_strip.py`,
   `ui/widgets/right_drawer.py`, `ui/wireframe_panels.py`,
   `rename_app.py`, `design_system/components/input.py`,
   `design_system/components/menu.py`,
   `design_system/components/dialog.py`,
   `design_system/icons.py`, `design_system/__init__.py`,
   `ui/dialogs/database_dialog.py`,
   `ui/inspector_panel.py`, `tests/test_design_system.py`.

### Stage 1, item S1 — keyboard-only focus ring

3. **(S1) `design_system/tokens.py` (change).** Add ring width
   and ring offset tokens, and the focus-ring colour per theme:
   `FOCUS_RING_WIDTH = 2`, `FOCUS_RING_OFFSET = 2` (carried
   from QTDS `tokens.py:252–254`, `SPACING.FOCUS_RING_WIDTH`
   / `FOCUS_RING_OFFSET` — `focus.py` only consumes them).
   The tokens live in `SpatialTokens` (which today also holds
   `HEIGHT_*`, `ROW_HEIGHT`, and `CONTROL_HEIGHT` alongside
   `SPACE_*` and `RADIUS_*`). Ring colour: `BORDER_FOCUS`
   (`#ff6500` both themes) on plain surfaces; on filled
   primary / commit buttons the ring uses the on-fill colour
   (`TEXT_ON_ACCENT` / `TEXT_ON_COMMIT`, both `#202124`) —
   a `#ff6500` ring on a `#ff6500` fill is invisible, and the
   branch's existing variant `:focus` rules already ring
   filled buttons in on-fill colours (`styles.py:290–301`).
   The mixin reads the colour from class attributes defined
   here in the plan, not from tokens directly: `DSFocusMixin`
   carries `ds_ring_width`, `ds_ring_offset`, and
   `ds_ring_color` (QTDS `focus.py` names them and sets
   `ds_ring_color`'s default to blue `#3b82f6` — that default
   must be overridden at adoption, never inherited);
   `ThemeManager.apply()` sets them from the tokens on every
   theme apply, per widget class for the on-fill variants (see
   item 19 for the Slice 2 refresh; Stage 1 ships with the
   accepted gap that a theme switch does not re-tint the ring
   until then). Rationale: the mixin reads ring geometry from
   tokens; without them the ring size is hardcoded in paint
   code.
4. **(S1) `design_system/components/button.py` (change).**
   Adopt the focus mixin on `DSButton` first, as the prototype,
   and measure the geometry at 125% before rolling out
   further. Wiring (applies to every adopting widget): the new
   file `design_system/components/focus.py` holds `DSFocusMixin`
   (ported from QTDS `focus.py` by copy-and-adapt, not import);
   the host widget calls `self._ds_init_margins()` in
   `__init__` and calls `self.ds_paint_focus_ring(painter)`
   from its own `paintEvent`, after normal painting; export the
   mixin from `design_system/components/__init__.py` (which
   currently exports exactly 12 names, no focus export).
   Per-widget wiring: `DSButton` (this item); `DSLineEdit` /
   `DSSearchInput` / `DSComboBox` (item 5); `DSSegmentButton`
   (item 6); `DSTableWidget` (item 7, ring painted after the
   selection bar). Decision rule: the ring fits inside 28px
   rows with zero geometry change; if the prototype measurement
   shows any geometry change, rows grow to 32px (on the 4/8px
   grid — 30px is off-grid) and the density trade-off returns
   to the user for approval before rollout. Ring-only-on-some-
   widgets is not an option. Items 5–7 are explicitly
   conditional on this item's outcome (each of items 5, 6, and
   7 repeats this gate). The shared base `QPushButton:focus`
   rule is not deleted in this commit — its deletion is
   sequenced in item 8, after the last `QPushButton` migration.
   Rationale: buttons are the most-clicked controls and the
   smallest risk surface for the prototype; the screenshot and
   geometry measurement from this step decide the
   ring-versus-28px-rows resolution for every other widget.
5. **(S1) `design_system/components/input.py` (change).**
   Conditional on item 4's outcome; do not start until the
   prototype decision is recorded. Create `DSComboBox` as a
   new `QComboBox` subclass in this file (constructor takes the
   same arguments as the plain `QComboBox` usage it replaces —
   `self.preset_combo = QComboBox()` in
   `ui/dialogs/template_dialog.py:64`, the app's only combo
   usage; the gallery's `preset_combo` in
   `design_system/gallery.py:376` is deliberately left plain,
   a showcase exception, since the gallery is in "Files
   deliberately not touched"), adopt the mixin on it, and
   switch the app's combo usage to it; adopt the mixin on
   `DSLineEdit` and `DSSearchInput` as well, reusing the shared
   helper's geometry instead of adding a per-widget override
   copy. The geometry helper is `DSFocusMixin._ds_init_margins`
   in the new `design_system/components/focus.py`; it is
   "wrong" if the reserved margin changes the widget's
   `sizeHint` — fix by reserving the margin inside the existing
   contents margins instead of adding to them. Until the new
   class lands, plain `QComboBox` instances keep their QSS
   `:focus` rule and are out of S1 scope. Rationale: the
   standalone system's known wart is three copies of the same
   override; this item fixes the helper's geometry first if it
   is wrong for QSS-styled widgets, rather than copying the
   wart a fourth time.
6. **(S1) `design_system/components/tabs.py` (change).**
   Conditional on item 4's outcome; do not start until the
   prototype decision is recorded. A plain `QPushButton` has
   no hook for its own `paintEvent`, so the mixin cannot be
   adopted on the segments as they stand: create a new
   `DSSegmentButton(QPushButton)` subclass in this file that
   adopts `DSFocusMixin` and defines the `paintEvent` that
   calls `ds_paint_focus_ring(painter)` after normal painting,
   and change `DSSegmentedTabs.add_tab` to construct it
   instead of a plain `QPushButton(label)`. Rationale: tab
   segments are keyboard-navigated controls and currently show
   no keyboard-only indication. The branch's activity-strip
   tabs (`DSActivityStrip`, `QToolButton`s with Alt+1–3
   shortcuts) are OUT of S1 scope — they keep the keyboard
   behaviour in the branch spec.
7. **(S1) `design_system/components/table.py` (change).**
   Conditional on item 4's outcome; do not start until the
   prototype decision is recorded. Adopt the mixin where the
   table's focus indication lives, so Tab into the table shows
   the ring and mouse click does not. `DSTableWidget` already
   has a `paintEvent` (drawing the 2px selection bar); extend
   it per item 4's wiring table and paint the ring after the
   selection bar, so both indicators stay visible. Implementation
   note (verified 2026-11-06): a `QPainter` on the scroll area
   itself cannot begin inside its `paintEvent` — Qt quirk, the
   painter stays inactive even in a minimal `QTableWidget`
   subclass — so the ring is painted on the **viewport**, in the
   same painter as the selection bar, via the new optional `rect`
   parameter of `ds_paint_focus_ring` (`rect=viewport().rect()`).
   `_ds_init_margins` is overridden to a no-op on the table: the
   reserved margin would shrink the viewport and push the ring
   7px from the outer edge instead of 3px. Ring verified in an
   offscreen grab (1,066 orange edge pixels on Backtab focus).
   MRO note:
   the mixin's `focusInEvent` / `focusOutEvent` record the
   focus reason first, then call `super()` (QTDS `focus.py`:
   reason is set before the `super()` call, not after).
   Rationale: the table is the keyboard-heaviest surface in a
   batch review.
8. **(S1) `design_system/styles.py` (change).** Delete the old
   `:focus` rules per the disposition table below — one focus
   mechanism only, so the ring and the border never
   double-render. (The earlier rationale about a "1px text
   jitter" is deleted: that mechanism belonged to `main` and
   is already gone on this branch, commits `0334cb5`,
   `1e531a8`.) The variant `:focus` rules are DELETED, not
   kept: `:focus` fires on mouse click too, so keeping them
   would leave a click-triggered border on every variant
   button — including Rename (commit variant) — which is
   exactly what S1 removes.

   | Selector group (`styles.py`) | Disposition | Lands in |
   |---|---|---|
   | Base `QPushButton:focus` (line 183) | DELETE — but only after the last `QPushButton` migration, because it is one shared rule, not per-widget | Item 6's commit |
   | Variant `:focus` rules, `styles.py:290–301` (primary, commit, danger, ghost — 1px borders in on-fill colours) | DELETE | Item 4's commit (the mixin lands on `DSButton` variants there) |
   | `QLineEdit#PillSearch:focus, QLineEdit#CommandBarSearch:focus, QLineEdit#SearchFilterEdit:focus` (line 131) | DELETE — these are `DSSearchInput` instances | Item 5's commit |
   | Grouped `QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus` (line 376) | SPLIT the group: delete the `QLineEdit` and `QComboBox` selectors when the mixin lands on `DSLineEdit` / `DSComboBox`; KEEP the `QTextEdit`, `QPlainTextEdit`, and `QSpinBox` selectors (no mixin adoption for them in Stage 1) | Item 5's commit (split); the kept selectors stay |
   | `QCheckBox::indicator:focus` (444), `QCheckBox:focus` (449, label tint) | KEEP — no mixin adoption on checkboxes in Stage 1; checkbox focus stays QSS | — |
   | `QToolButton:focus` (479, activity-strip tabs) | KEEP — strip tabs are out of S1 scope (item 6) | — |
   | `QTableWidget:focus, QTableView:focus` (503) | DELETE — the table's focus indication moves to the mixin ring | Item 7's commit |
   | `QPushButton#HistoryFilterTab:focus` (870), `[active="true"]:focus` (875) | KEEP for now — `HistoryFilterTab` has no mixin adoption in Stage 1; its click-triggered border is a known remaining instance, to be covered when its widget adopts the mixin | — |

   Between item 4 and item 6, `DSButton` briefly shows both
   the ring and the base 1px border; item 6's commit ends the
   transient double-rendering. Verify with a Tab walk: no
   layout shift on any widget, no `:focus` border on click on
   any migrated widget.
9. **(S1) `tests/test_design_system.py` (change).** Add
   `test_focus_ring_keyboard_only`: simulate keyboard focus
   with real key presses — `QTest.keyClick` Tab to move focus
   onto the button versus `QTest.mouseClick` from another
   focused widget — assert the ring is painted for Tab and
   not for click; edge cases `Backtab` (`QTest.keyClick` with
   `Qt.Key.Key_Backtab`, NOT Tab with `ShiftModifier` — the
   modifier form leaves Shift stuck down in
   `QApplication.keyboardModifiers()` in this offscreen
   environment, which breaks `selectRow` and everything
   selection-dependent in later tests in the same process;
   diagnosed 2026-11-06) and menu-bar focus. Do NOT simulate Tab with
   `setFocus(Qt.TabFocusReason)`: in this environment that
   call delivers `ActiveWindowFocusReason` instead of
   `TabFocusReason`, so the test would fail for the harness,
   not the ring. Plus a render-level offscreen `grab()` check
   asserting the ring pixels on the button's bounding-rect
   edges after Tab and their absence after click. Rationale: a
   focus ring that never appears (or appears on click) is
   invisible to the existing property-level tests.
10. **Screenshot checklist (new file,
    `docs/designs/design-system-polish-screenshots.md`).**
    Before/after pairs at 125% on the real laptop for Tab walk
    through buttons, inputs, tabs, and table, in both themes:
    one shot per widget × state (focus, pressed, current row)
    × theme, with a before/after pair per shot and a pass
    condition per shot (ring present/absent as specified in
    item 9; pressed darkened by factor 110; current-row ring
    present). Rationale: offscreen renders at DPR 1.5, not
    1.25, so the laptop is the only gate that can verify this
    item.

### Stage 1, item S2 — derived pressed states

11. **(S2) `design_system/tokens.py` (change).** Add one
    derivation helper that computes hover and pressed colours
    from the base token, with one stated exception for danger
    (below). Per-variant bases and expected values, computed
    once from the stated factors with the shipped PySide6 6.12
    (these are the test's expected values — the test asserts
    the computed values equal the values named here):
    * Primary / commit: base `ACCENT_PRIMARY` /
      `ACCENT_COMMIT` (`#ff6500`, both themes). Pressed =
      base `darker(110)` → `#e85c00`; hover = base
      `lighter(110)` → `#ff7419`. The existing literal
      `_HOVER` tokens (`ACCENT_PRIMARY_HOVER="#ff7a26"`,
      `ACCENT_COMMIT_HOVER="#ff7a26"`) are deleted and
      replaced by the computed values — note this changes the
      hover colour from `#ff7a26` to `#ff7419`, a deliberate
      consequence of deriving from the factor rather than
      keeping the hand-picked literal.
    * Danger: hover is NOT derived — it keeps the existing
      `ACCENT_DANGER_HOVER` literal (`#b02521` light /
      `#d13b40` dark). The uniform `lighter(110)` rule would
      break it: `lighter(110)` of `ACCENT_DANGER` is `#dd3530`
      (light) / `#fc4f55` (dark), and white text on dark
      `#fc4f55` is 3.29:1, below WCAG AA. The existing hover
      values are darker shades chosen for white-text contrast
      (white on `#b02521` is 6.70:1; on `#d13b40`, 4.76:1).
      Pressed = `darker(110)` of the hover fill →
      `#a0221e` (light, white 7.66:1) / `#be363a` (dark,
      white 5.56:1).
    * Ghost: hover keeps `BG_HOVER` (as today); pressed =
      `darker(110)` of `BG_HOVER` → `#d3d5d7` (light) /
      `#2f3135` (dark).
    * Default: keeps the existing base-rule values (hover
      `BG_HOVER`, pressed `BG_SUBTLE`); the helper does not
      derive them.
    Add the missing `TEXT_ON_DANGER` token (`#ffffff` in both
    themes, asserted against danger hover `#b02521` (light) /
    `#d13b40` (dark) and danger pressed `#a0221e` / `#be363a`),
    and add `_PRESSED` tokens produced by that helper (not
    hand-written literals). Rationale: one derivation point
    stops the per-variant drift that produced the duplicated
    hardcoded `#ffffff` and the missing pressed rules — with
    the danger exception recorded, not silently derived.
12. **(S2) `design_system/styles.py` (change).** Give primary
    and commit real `:pressed` rules from the derived tokens
    (the primary `:pressed` rule exists today but is a no-op —
    fill `ACCENT_PRIMARY`, identical to the resting state,
    which is the no-feedback bug; commit has no `:pressed`
    rule at all), and give danger and ghost the same treatment
    (danger pressed = the derived danger pressed token;
    ghost pressed = the derived ghost pressed token). Also
    replace the hardcoded `#ffffff` in `styles.py:251` (the
    danger `:hover` rule's text colour) with the new
    `TEXT_ON_DANGER` token, and fix the stale "emerald"
    comment on the commit variant in the same edit (it is
    orange on this branch). Rationale: the Rename button —
    the most-clicked button in the app — currently gives no
    press feedback at all.
13. **(S2) `design_system/components/button.py` (change).**
    Remove the hardcoded `"#ffffff"` in the icon re-tint code
    and use the new `TEXT_ON_DANGER` token. Rationale: the
    literal is duplicated in Python and in QSS, so the two
    drift apart.
14. **(S2) `tests/test_design_system.py` (change).** Assert the
    derived pressed and hover values, and assert the token
    contrast pairs they are computed against. Contrast rule:
    every derived colour must pass the same token pairs and
    minimum ratios as the base tokens (WCAG AA 4.5:1 for text,
    3:1 for large text/UI); the pairs are the authoritative
    list in this item — primary/text-on-accent,
    commit/text-on-commit, danger/text-on-danger, and the same
    pairs in the dark theme. (`tokens.py` lists no pairs; the
    only ratio comment in the file is `TEXT_ON_ACCENT` on
    orange ≈ 5.45:1.) These Stage 1 assertions cover only the
    pairs S2 derives from; the full machine-checked suite lands
    in Slice 3 (item 35). Deviation note: the resolve
    prescribed the minimal assertions "before S2"; they land
    here, inside S2's own item, with this item — the substance
    (Stage 1, derived pairs only) is preserved, so a future
    reader should not re-flag the wording. Rationale: a
    derived colour computed against orange on charcoal has no
    contrast guarantee unless it is tested; the contrast
    assertions land with this item, not after it.

### Stage 1, item S4 — table current-row + hover state

15. **(S4) `design_system/components/table.py` (change).** Add
    `DSCurrentRowDelegate(QStyledItemDelegate)`, registered
    with `DSTableWidget.setItemDelegate()`. It reads the current
    row from the view (`currentIndex()`) and all visual values
    from style-option flags; it holds no other app state. The
    ring is a 1px `BORDER_FOCUS` outline inset 0px spanning
    all visible cells of the current row. Edge composition
    (a delegate paints one cell at a time, so the row outline
    is composed per cell): each cell's `paint()` draws its
    segment of the outline — top and bottom edges always, the
    left edge only on the first visible cell, the right edge
    only on the last visible cell; the delegate obtains the
    current row from `option.widget.currentIndex()`.
    Hover contract (for item 16's fallback): if
    `QTableWidget::item:hover` does not fire, the delegate
    paints the hover itself — in `paint()`, a cell whose style
    option carries `State_MouseOver` is filled with
    `BG_HOVER` before the ring is drawn, so hover and the
    current-row ring compose (hover fill under the ring).
    Interaction: the existing 2px orange selection bar (left
    edge, from `DSTableWidget.paintEvent`) stays and means
    selection; the ring means currency (current row). A current
    row that is also selected shows both. Boundary: the
    delegate lives in the design system; all table behaviour
    stays in `ui/controllers/clip_table_controller.py` (see
    item 17). Rationale: this is the only way the ring can
    exist at all; a stylesheet rule cannot express it, because
    QSS has no `:current` pseudo-class and the current cell is
    not the same as the selected rows in extended selection.
16. **(S4) `design_system/styles.py` (change).** Add a
    `QTableWidget::item:hover` rule (hover fill `BG_HOVER`)
    and keep the existing `:selected` styling untouched —
    after first verifying the pseudo-state fires on the shipped
    PySide6 version (offscreen `grab()` before/after hovering
    a row, asserting the background change). If it does not
    fire, hover is painted by the delegate instead (item 15's
    hover contract: `State_MouseOver` fill with `BG_HOVER`)
    and the QSS rule is deleted. Rationale: hover is
    expressible in QSS if the pseudo-state fires; if it does
    not, the hover half would silently do nothing, because QSS
    failures are silent.
17. **(S4) `ui/controllers/clip_table_controller.py` (no
    change — note under item 15, no commit).** Listed because
    it owns the table's behaviour (context menu, shortcuts,
    double-click-to-play) and this item deliberately does not
    move that behaviour into the design-system component.
    Rationale: the file is named so the implementer does not
    mistake the delegate work for a behaviour move.
18. **(S4) `tests/test_design_system.py` (change).** Add
    `test_current_row_ring_rendered`: render-level offscreen
    `grab()` of the table, asserting the 1px `BORDER_FOCUS`
    ring pixels on the current row's bounding rect, selected
    rows unchanged; edge case: current row also selected. Plus
    a screenshot pair at 125% for a 35-row batch. Rationale:
    the ring is a painted state, invisible to property tests.

### Slice 2, item S11 — registry-walk re-tinting

19. **(S11) `design_system/__init__.py` (change).** Add a
    callback registry to `ThemeManager`: `on_theme_changed(
    callback)` / `_emit_theme_changed(theme_name)` — a
    plain-Python callback list, no Qt signal, no `QObject`
    migration (`ThemeManager` is a plain class today, and a
    signal cannot live on it). `apply()` calls the callbacks
    after all four existing steps (palette → global icon colour
    → global QSS → `refresh_registered_icons()`), in that order;
    the four steps stay where they are and are not moved behind
    the signal. Callback signature: `callback(theme_name: str)
    -> None`. Connection sites: the focus-ring class attributes
    defined in item 3 (`ds_ring_width`, `ds_ring_offset`,
    `ds_ring_color`, set from tokens by `ThemeManager.apply()`),
    the icon registry (item 20), and the table delegate (item
    15). Accepted gap, recorded here as well as in the
    Overview: Stage 1 ships without theme-switch re-tinting of
    the new states; this callback registry closes the gap in
    Slice 2. Rationale: today theme application is four
    uncoordinated steps with no event, so nothing can reliably
    refresh on theme change.
20. **(S11) `design_system/icons.py` (change).** Extend the
    re-tint registry with an action registry:
    `register_action(action, icon_name, color)` /
    `refresh_registered_actions()`; each registered `QAction`
    is re-tinted by rebuilding its `QIcon` from the same vector
    source (`get_icon(name, color_override)`,
    `icons.py:162`) and calling `action.setIcon()`.
    Registration happens at every action-creation site —
    enumerated, not assumed: the menu/toolbar builders in
    `rename_app.py` (the bulk of the actions, e.g. lines
    1151–1242), `design_system/components/menu.py:30`
    (`QAction(text, self)`), and
    `design_system/components/input.py:74` (the clear action);
    actions created after theme apply are registered on
    creation and tinted immediately. `QMenu` icons themselves
    (e.g. `recent_projects_menu.setIcon(...)`) are in scope
    and registered the same way. The menu/toolbar walk
    alternative is dropped. Rationale: actions are not widgets,
    so a widget-only walk would leave every menu icon stale on
    theme switch; a registry is enumerable in a test, a walk is
    not.
21. **(S11) `rename_app.py` (change; lands after item 22).**
    Delete the hand-maintained `update_all_icons()` list —
    blocked on item 22: it lands only after the theme-switch
    test passes — including removing its call site at
    `rename_app.py:1526` (after `theme_manager.apply(...)`).
    Rationale: deleting it before the registry covers actions
    reintroduces the exact bug it claims to prevent.
22. **(S11) `tests/test_design_system.py` (change).** Add
    `test_theme_switch_retints_all_menus`: construct a
    `MainWindow` headlessly so all menus exist — with a temp
    data dir (`MainWindow.__init__` takes an optional
    `data_dir`, `rename_app.py:406`; the test passes a temp
    dir so it never touches real app data) — switch theme,
    assert every menu action icon re-tinted; edge case: an
    action created after the switch. Rationale: stale tints
    are invisible to unit tests and visible only on a live
    theme switch.

### Slice 2, item S6 — icon-cache move

23. **(S6) `design_system/icons.py` (change).** Two commits, in
    this order. (a) Add a build-time existence check that fails
    loud (raises an error, aborting the stylesheet build) when
    a QSS icon file is missing — this is the half that actually
    closes the silent-failure risk, and it lands first. The
    check lives in `get_qss_icon_path` (`icons.py:204`, the
    single function that computes QSS icon paths), runs on
    every call (i.e. on every stylesheet build, via
    `ThemeManager.apply`), and raises if the file is missing
    after generation. ("Build-time" here means
    stylesheet-build time — this is a Python app, there is no
    separate build step.) (b) Move generated QSS icons from the
    OS temp directory into the per-theme cache directory —
    explicitly optional, second: `QStandardPaths.GenericCacheLocation`
    + `clip-renamer/<theme>/` (the QTDS pattern
    `GenericCacheLocation/qt-design-system/<theme>/` adapted);
    the move changes the `_QSS_ICON_DIR` base in that same
    `get_qss_icon_path` function. Key format
    `<icon-name>_<colour-hex>_<dpr>.svg` (the generator writes
    SVG, `icons.py:212` — not `.png`); invalidation on theme
    change and on `DevicePixelRatioChange`; no startup cleanup
    (stale files are overwritten on next use). Rationale: the
    temp directory can be cleaned mid-session, and QSS holds a
    path, not bytes, so a deleted file fails silently today;
    the existence check is what actually closes the risk, the
    move alone does not. Multi-monitor per-screen DPR stays a
    known open gap, scoped to the single 125% screen.

### Slice 2, item S13 — field error state + indeterminate checkbox

24. **(S13) `design_system/components/input.py` — CUT from
    this slice, moved to backlog.** The `setError()` state is
    not built in Slice 2: the inspector has no validation logic
    at all on the branch (`ui/inspector_panel.py` has no
    validation, no error path, no field that can produce an
    error state), so there is no consumer for it. It returns
    only when a real validating field is named.
25. **(S13) `design_system/styles.py` (change).** Add a real
    `:indeterminate` rule for tristate checkboxes. The error
    rule is CUT from this item along with `setError()` (item
    24): a danger-border rule with no setter and no trigger
    can never fire, so it does not land. The tristate half
    requires widget code, not just QSS — and its target is
    named by the item 26 decision step, not here: no checkbox
    carries the mixed state today. The only `QCheckBox` in
    `ui/inspector_panel.py` is `bulk_use_original_for_scene_checkbox`
    ("From Filename for all", line 410), a boolean feature flag
    that must NOT be made tristate; the actual bulk "mixed" UI
    is placeholder text (line 698) and
    `heroines_input.set_mixed(True)` (line 705). Item 26
    decides whether the tristate control is a new checkbox in
    the inspector bulk section or the `heroines_input` mixed
    affordance — this item then sets `setTristate(True)` on
    that named control plus the state logic that drives it. A
    QSS `:indeterminate` rule alone can never fire.
    Rationale: bulk "mixed" is placeholder text only today, and
    a tristate checkbox currently renders as unchecked.
26. **(S13) `ui/inspector_panel.py` — DECISION STEP, not an
    implementation item.** Before S13, write one paragraph per
    state into this design (in the S13 subsection of the
    Technical Plan) — trigger, visual, meaning — answering:
    which inspector fields validate, what an error looks like,
    and whether "indeterminate" means the same as today's
    "Mixed" placeholder or a distinct state — and naming the
    tristate control for item 25 (a new checkbox in the
    inspector bulk section, or the `heroines_input` mixed
    affordance). S13 does not start until this paragraph
    exists in the design. Rationale: the state cannot be
    implemented until its meaning for bulk edits is written
    down.
27. **(S13) `tests/test_design_system.py` (change).** Assert
    the tristate renders distinctly from checked and unchecked
    (test function `test_tristate_renders_distinctly`, with
    the item-26-named control driven through checked /
    unchecked / indeterminate). The error-rule assertion is
    cut with the error rule itself (item 25) — a QSS-string
    assertion is not a rendered-state test. Rationale: the
    state is visual and would otherwise ship untested.

### Slice 3, item S8 — tabs keyboard behaviour

28. **(S8) `design_system/components/tabs.py` (change).** Add
    roving tabindex, Home/End, and wraparound to
    `DSSegmentedTabs`, and add a `setTabIcon(index, icon)`
    method (signature: `setTabIcon(index: int, icon: QIcon) ->
    None`; it sets the icon on the segment button at `index` —
    a `DSSegmentButton` after item 6). Roving tabindex is
    implemented by setting `NoFocus` on non-current segment
    buttons (the current segment keeps `StrongFocus`);
    Left/Right move focus only, selection follows on
    Space/Enter; Home/End move focus to the first/last segment
    (focus only); wraparound on Left from first → last and
    Right from last → first. The keyboard handling lives in
    the existing `keyPressEvent` (`tabs.py:56`). Applies to the
    segmented control only; the branch's activity-strip tabs
    keep the keyboard behaviour in the branch spec. Rationale:
    every segment is a tab stop today, and app code reaches
    into the private `_buttons` list to set icons.
29. **(S8) `ui/dialogs/database_dialog.py` (change).** Replace
    the private `_buttons` access with the new `setTabIcon`
    API. Rationale: the private access is the call site the new
    API exists to remove.
30. **(S8) `tests/test_design_system.py` (change).** Extend the
    tab tests to cover the new navigation contract
    (`test_segmented_tabs_roving_tabindex`: roving tabindex,
    Home/End, wraparound; edge case: Home/End move focus only,
    not selection). Rationale: the existing tests cover only
    index change and Left/Right, so a regression would strand
    keyboard users with no test failing.

### Slice 3, item S9 — dialog focus return

31. **(S9) `design_system/components/dialog.py` (change).**
    Scope is all `DSDialog` subclasses only (not `QMessageBox`
    or native file dialogs). Capture the opening widget as an
    instance attribute on the dialog, from
    `QApplication.focusWidget()` in `showEvent`, and restore
    focus to it when the dialog hides, deferred with
    `QTimer.singleShot(0, …)` from the `hideEvent` hook —
    `DSDialog` has a `showEvent` and no `hideEvent` today, so
    the implementer adds one. Nested dialogs restore to the
    intermediate dialog (a per-dialog attribute, not a stack);
    if the opener was deleted or is disabled at restore time,
    focus goes to the dialog's parent window, or nowhere if
    there is none. Applies to both `exec()` and `show()`.
    Rationale: synchronous restore is known broken, and focus
    currently lands nowhere when a dialog closes. Keep the
    native dialog frame and the existing
    `clamp_dialog_to_screen()` behaviour unchanged.

### Slice 3, item S10 — progress component

32. **(S10) `design_system/components/progress.py` (new
    file).** Port the standalone system's specified
    indeterminate sweep: 40% chunk, 33 ms tick, 1.2 s/traversal
    (a timed chunk, not Qt's default busy animation). Component
    is `DSProgressBar`, ported from QTDS
    `components/progress.py` (`fill`, `setIndeterminate`, sweep
    timer); `fill="commit"` renders the progress fill in the
    commit colour (`#ff6500`) — a semantic fill value, not a
    distinct colour from primary on this branch. Accessible name
    is the job label (e.g. "Renaming clip 3 of 8").
    Reduced motion: `DSProgressBar` takes a `reduced_motion`
    flag from its caller (default `False`); when on, the sweep
    becomes a static indeterminate bar with no animation.
    Detecting the OS setting is out of scope for the component
    — QTDS detects it via a `ThemeManager.reduce_motion` flag
    (`theme.py:96`, read as `mgr.reduce_motion` in
    `progress.py:66–68`), not via `QStyleHints`, and CRDS has
    no such flag today; how CRDS obtains the setting is decided
    at Slice 3 re-justification. Consumer: the rename job's
    progress, today reported as text via
    `probe_queue.progress_updated` →
    `_on_probe_progress_updated` (`rename_app.py:509–512,
    2186`); there is no `QProgressBar` in the main window
    today (the only ones on the branch are in
    `actress_manager_dialog.py:1073` and
    `tmdb_import_dialog.py:466`), so this component is a new
    display, not a replacement — its first host (the main
    window's status bar) is named at Slice 3 re-justification
    together with the defect it fixes (see the S10 decision in
    the Technical Plan). Export `DSProgressBar` from
    `design_system/components/__init__.py`. Rationale: the
    rename job is the app's core action and its progress is
    currently indistinguishable from a scan.
33. **(S10) `design_system/styles.py` (change).** Add the
    `[fill="commit"]` rule for the new component. The rule
    relies on the ported component setting the dynamic
    property itself (`setProperty("fill", fill)`, QTDS
    `progress.py:30`) — that line is part of the port, not
    assumed. Rationale: the component needs its QSS half to
    render.
34. **(S10) `tests/test_design_system.py` (change).** Assert
    the component's states and the accessible name (test
    function `test_progress_sweep_and_name`: sweep advances on
    the timer, `fill="commit"` renders the commit colour,
    accessible name equals the job label; edge case: reduced
    motion shows a static bar). The test drives the sweep by
    invoking the timer's timeout slot directly rather than
    waiting wall-clock time. Rationale: the sweep is timed
    behaviour, not a static rule.

### Slice 3, item S12 — contrast tests

35. **(S12) `tests/test_design_system.py` (change).** Add the
    full machine-checked contrast assertions for the token
    pairs: the same pairs and minimum ratios as item 14
    (WCAG AA 4.5:1 for text, 3:1 for large text/UI), now
    covering every token pair, not only the pairs S2 derives
    from — "every pair" means every text token against every
    fill token it can appear on, in both themes, generated by
    that rule rather than hand-listed. The ratios asserted are
    the ones defined in item 14, including the one ratio that
    today exists only as a comment in `tokens.py`
    (`TEXT_ON_ACCENT` on orange ≈ 5.45:1). Rationale: a token
    edit can silently break readability with no test failing.
36. **(S12) `design_system/__init__.py` (change).** Add the
    strict gate to `ThemeManager.apply`, as its first
    statement, validating the incoming tokens before any
    mutation — a gate that runs after the palette, icon colour,
    and QSS steps could not "keep the last-good theme",
    because the bad theme would already be applied. Failure
    mode is warn: on a contrast violation, `apply()` logs a
    warning through Python's `logging` module naming the token
    pair and ratio, keeps the last-good theme (stored as
    `ThemeManager._last_good_theme`, updated on every
    successful apply), and continues starting the app. It never
    raises and never silently falls back without logging. If
    the gate triggers, the theme-change callbacks (item 19) do
    not fire — the theme did not change. A running app that
    hits the gate keeps its current theme and shows the warning
    in the log. Rationale: a gate that raises on a bad token
    edit would break app startup, so the failure mode is part
    of the item, not an afterthought.

### Files deliberately not touched

* `design_system/components/activity_strip.py`,
  `ui/widgets/right_drawer.py`, `ui/wireframe_panels.py`,
  `design_system/components/master_detail.py`,
  `design_system/brand.py` — the branch's layout surfaces.
  This work changes how states render on them, not what they
  are; no layout change is in scope.
* `design_system/gallery.py` — the gallery is a showcase, not
  a ship surface; it is re-rendered offscreen to check the
  changes, not edited by them.
* `design_system/font_config.py` — Indic font fallback and
  the bundled Inter font are untouched.
* `rename_app.py` except for the `update_all_icons()` deletion
  in item S11 — no other app behaviour changes.
* `docs/designs/activity-strip-and-right-drawer.md` — the
  branch spec; its open questions (drawer auto-open on
  selection, lazy binding of hidden tabs) are not decided by
  this work.

### Rollback

One commit per code change. The re-audit (item 2) and the
screenshot checklist (item 10) are prerequisites/artifacts,
not commits. Item 17 ("no change") has no commit. The `:focus`
deletions in item 8 land per the disposition table there: the
variant rules with item 4's commit, the search-pill and grouped
input rules with item 5's commit, the table rule with item 7's
commit, and the shared base `QPushButton:focus` rule with item
6's commit (the last `QPushButton` migration). Item 21 (delete
`update_all_icons()`) is blocked on item 22 (theme-switch
test) — it lands only after that test passes. Stage 1 reverts
first (its Stage 1 commits, in reverse chronological order) if
the 125% eyeball test fails; the user decides the eyeball test
has failed. Slice 2 and Slice 3 do not land until Stage 1 is
accepted on the real laptop. If the branch has drifted from
`main` again before work starts (see item 1), no design work
starts — the branch is the prerequisite, not the work.

### Re-audit appendix

Re-audit, 2026-11-06: base commit `80b7a39`
(`origin/feature/ui-rebranding`, verified on current `main`
`1544f30`, merge-base = `main` HEAD). Resolved PySide6 version (recorded here per item 1): 6.12.0
(verified against the app venv's Python, 2026-11-06).
One row per ranked improvement (report §3), with its branch
file/line target and status (kept / discarded / changed).
Pass criterion met: every report item has a branch target or a
recorded discard below, and the branch builds with the gate
green.

| # | Ranked improvement (report §3) | Branch target | Status |
|---|---|---|---|
| 1 | Keyboard-only offset focus ring (S1) | `design_system/components/focus.py` (new), `button.py`, `input.py`, `tabs.py`, `table.py`, `tokens.py:221–239`, `styles.py:131–875` | Kept, changed — adapted to CRDS (per-surface ring colour, item 3); see items 3–10 |
| 2 | Pressed states + `TEXT_ON_DANGER` (S2) | `design_system/tokens.py:44–48,106–110,162–166`, `styles.py:251`, `components/button.py:122` | Kept — expected derived values stated in item 11; hover changes `#ff7a26` → `#ff7419`; see items 11–14 |
| 3 | Current-row + hover state (S4) | `design_system/components/table.py` (new `DSCurrentRowDelegate`), `styles.py:494–503` | Kept, changed — delegate with per-cell edge composition instead of a left-edge marker; see items 15–18 |
| 4 | Field error state + indeterminate checkbox (S13) | `ui/inspector_panel.py:410,698–705`, `design_system/styles.py` | Changed — error state CUT (inspector has no validation at all, no consumer); tristate kept, gated on the item 26 decision step; see items 24–27 |
| 5 | Replace `update_all_icons()` with the registry walk (S11) | `rename_app.py:1526–1528`, `design_system/icons.py:162`, `design_system/__init__.py:42–48` | Kept — action registry chosen over the walk; see items 19–22 |
| 6 | Tabs: roving tabindex + Home/End + wraparound + AT role (S8) | `design_system/components/tabs.py:56`, `ui/dialogs/database_dialog.py:278–281` | Kept, changed — AT role not carried into the design (items 28–30 specify keyboard behaviour only) |
| 7 | Dialog focus return, deferred (S9) | `design_system/components/dialog.py` | Kept; see item 31 |
| 8 | Progress component (S10) | `design_system/components/progress.py` (new), `rename_app.py:509–512,2186` | Kept, provisional — no visible defect named; defect and host widget to be named at Slice 3 re-justification; see item 32 |
| 9 | Contrast tests for CRDS tokens (S12) | `tests/test_design_system.py`, `design_system/__init__.py:48–83` | Kept — stays only as the guard for S2; see items 35–36 |
| 10 | Fix the DPR hole in QTDS's table checkbox delegate (S5/S6) | `design_system/components/table.py` | Changed — the delegate contract folds into S4/item 15; the QTDS checkbox-delegate DPR call itself has no CRDS target (no delegate exists in CRDS's table today) |
| 11 | Move QSS icons out of the OS temp dir (S6) | `design_system/icons.py:204–215` (`_QSS_ICON_DIR`, `get_qss_icon_path`) | Kept, changed — fail-loud existence check first, cache move optional second; key format `.svg`; see item 23 |
| 12 | Decouple the stylesheet from app object names (gradual) | — | Discarded / deferred — a Non-Goal of this design (report item 12); revisited only when a selector can't be expressed otherwise |
| 13 | Clean up dead QSS branches | `design_system/styles.py` (e.g. `accent-action` selectors) | Discarded — not carried into this design; no item |
| 14 | Search Esc should keep focus | `design_system/components/input.py:115–124` | Discarded — not carried into this design; no item |
| 15 | Fail loud on unknown icons | `design_system/icons.py` (`get_icon`) | Changed — covered in part by item 23's fail-loud check for QSS icon files; the `get_icon` null-return itself is not changed by this design |

# Unified GUI/CLI/MCP control plane for Python Clip Renamer (Photocraft pattern)

*   **Author:** VampDued
*   **Status:** Approved 2026-11-04 — Phases 1–3 built and pushed (Phase 1: `944414d`; Phase 2: `e3e1658`; Phase 3: `f0f3a75`); contracts draft approved as the Phase 2/3 record (see Recorded decisions)
*   **Date:** 2026-11-04

## Overview

The Python Clip Renamer has three frontends: a PySide6 GUI, a command-line tool, and an MCP server that lets agents drive the app. The CLI and MCP already run through one shared operation layer, `control_plane.py`, which holds 34 `op_*` functions behind one confirm gate, revision checks, and one error vocabulary. The GUI routes through that layer: its main window imports 12 `op_*` names plus `dispatch`/`gui_context` from the dispatcher, and its widgets and dialogs call the plane through adapters (dialogs, selection, collision prompts, table mirroring, session command push).

This design unifies all three frontends on Photocraft's pattern: one command registry over the `op_*` functions, with every frontend executing through one dispatch point. The plane is the authority, so GUI behavior changes where it differs from the plane. The design serves one user on their own machine plus agents, and covers the Python app only. The RS rewrite is untouched.

Approval scope (recorded 2026-11-04, see Recorded decisions): Phase 1 only is approved — GUI onto `op_*`, duplicates deleted, cross-frontend equivalence tests green. The registry, dispatcher, and authorize hook are unapproved proposals: they are considered only if the Phase 1 stop-and-evaluate gate passes on defined evidence, and only with the contracts this document currently lacks (registry id scheme plus worked example; dispatcher signature, request-context fields, actor vocabulary, denial codes, call-site inventory). "Choke point" in this document means the safety/state gate, not merely the call path: in Phase 1 that gate is `op_*` plus the confirm gate and revision checks; in the unapproved end state it would be the dispatcher plus the plane.

## The Problem

The same operation exists in more than one place, with different safety behavior:

- Clip edits exist as the records-dialog coordinator and as `op_clip_edit`, and the inspector paths the user actually touches route through a third path (`_record_clip` plus one session-stack command), with different semantics for errors, value preservation, and cast resolution.
- Rename exists as the GUI's `_execute_plan` (per-collision dialogs, table mirroring, session command push, per-error dialogs, per-file record writes, best-effort auto-publish) and as `op_execute` (plan dict in, JSON progress out, no auto-publish by design).
- Codebook writes exist three ways: dialog staging plus save, direct picks via the repository, and plane ops. Dialog-saved codebook changes emit no activity rows and no data-edit rows, so a second GUI on the same data dir never rescans them.
- Template writes exist twice: GUI in-memory presets saved via `SettingsStore.update`, and plane `persist_custom_presets` with SHA-256 revision checks.

Two safety gaps follow from the split. GUI writes bypass the plane's confirm gate and revision checks. Agents driving the GUI through `working_set` updates or screenshots bypass every GUI-side confirm. The honest limit on this problem statement: the audit proves structural duplication but cites no user-facing bug caused by it, and some drift is already guarded by parity tests. The benefit claimed here is therefore future drift prevention and one shared undo and activity story, not a fix for a demonstrated failure.

## Goals

*   **G1 — GUI onto the plane, in a corrected order.** Consolidate plane construction first (the GUI hand-builds `ControlPlane(...)` ad hoc instead of using `build_control_plane_from_handles`), then route codebook direct picks as the first write: new entries via `op_codebook_add`, existing entries via merge-safe `op_codebook_edit` (a plain add upsert would clear biography, photo, favorites, and tags — see item 3). Clip-edit follows at both GUI call sites — the records dialog and the main-window inspector paths (`update_selected_from_form`, `apply_bulk_edit` via `_record_clip`) — plus the field-name map fix. Rename goes last, with a per-behavior adapter contract covering its six post-steps and the ask-to-skip collision conversion.
*   **G2 — One safety story for every frontend.** One confirm gate, one revision-check implementation, and one error vocabulary, with a defined GUI-actor confirm contract: what a GUI dialog maps to, what `confirmed=True` from the GUI attests, and how bridged agent calls are distinguished from local GUI calls in the activity record.
*   **G3 — Cross-frontend equivalence, tested at the Phase 1 gate.** The same operation through the GUI path, the CLI path, and the MCP path produces the same store state. Each migrated surface runs in shadow mode first, with shadow semantics defined per operation kind: dual execution with result comparison only for reads and single-record writes; plan comparison without double-apply (or isolated data-directory copies) for destructive operations such as rename, which must never execute twice against the same files. Equality means the same store state on the tables the operation touches, excluding timestamps and excluding activity rows that differ only by actor tag by design; the GUI-path leg runs as a real offscreen window test where the surface touches GUI behavior, otherwise as a window-method test with that limit stated. The old path is deleted only on proven equality, and no surface ships half-migrated.
*   **G4 — Registry scoped to CLI and MCP schemas only.** Named tools stay the agent-facing surface. Generated schemas must be at least as descriptive as today's hand-written ones (29 generated specs in `_TOOL_SPECS` plus the separately registered `execute` tool), and generated specs must be diff-gated against today's hand-written ones or explicitly versioned.
*   **G5 — Phase 1 ends at a hard stop-and-evaluate gate.** No registry work starts until Phase 1's duplicates are deleted and its equivalence tests are green. The bridge stays deferred until a concrete agent task fails without it. The gate's pass criteria are defined in Recorded decisions: evidence examples, decider, and fail action. An undefined gate cannot fail, so without those criteria Phases 2–3 do not proceed.
*   **G6 — No regression in existing contracts.** JSON on stdout, JSON errors on stderr, exit codes 0 / 2 / 1, the read-only flag blocking mutations even with confirm, revision tokens with current-values echo, one shared SQLite store with WAL, the activity feed with `affected` targets, and the publish-explicit rule (the plane never auto-publishes).

## Non-Goals

*   The RS rewrite, in any form.
*   Menu generation from the registry. GUI menus stay hand-written.
*   A bridge beyond observation plus the existing narrow `working_set.update` channel, until a concrete agent task demands it.
*   Any schema migration. None is needed: the store is already shared.
*   Auto-publish. The plane never auto-publishes, and that rule survives.
*   Any change to screenshot behavior during modal dialogs.
*   A daemon. A bridge, if ever built, is a server with a lifecycle inside the GUI process and must be named as one, not implied away.

## Open Questions

*   **Q1 — Python's lifetime in one sentence (gates everything).** Is the Python app the permanent home, or interim until the RS rewrite succeeds it? If interim, Phase 1 only.
*   **Q2 — Staging (gates the codebook step).** Does staging become a plane concept with merge rules against concurrent CLI/MCP edits, or stay dialog-local forever (which narrows the "one choke point" claim to exclude the codebook dialog)? The user's "behavior may change" answer points toward dropping staging; the call must be recorded explicitly.
*   **Q3 — Undo model (gates Phase 1).** Which model is canonical? Rows are the likely candidate, since the plane already has them, but the choice must specify sync rules in both directions plus what happens to redo and to single-step bulk undo.
*   **Q4 — GUI-actor confirm and authorize precedence (gates Phase 1).** What a GUI dialog maps to, what `confirmed=True` from the GUI attests, how bridged agent calls are distinguished in the activity record, and the authorize-vs-confirm precedence rule with one denial error code per kind.
*   **Q5 — Registry shape (gates any registry work).** One canonical id scheme with an exact mapping rule to CLI names and MCP tool names, plus one worked example end to end; data parameters in the schema, call parameters (callback, confirmation, targeting) handled by the dispatcher, never by the schema; per-surface visibility rules; `confirmed` placed explicitly (schema vs injected) with generated help text shown for one mutating command; `enabled` defined per surface or dropped.
*   **Q6 — Per-surface release contracts (gates Phase 1's release).** Who writes activity, who pushes session commands, who owns the revision; instance-id and actor stamping per migrated path (the coordinator's `actor="gui"` default must become `user` for GUI calls, or the dispatcher rule must change); `plans/` retention policy (GUI renames via `op_plan` would otherwise write one plan JSON per rename, unbounded); a rollback marker for plane-routed GUI writes; a failure-UX contract per surface (status-bar text, activity row, dialog, in plain language, never raw error codes).
*   **Q7 — Dispatcher construction cost.** The authorize hook needs a dispatcher that does not exist today: every call site rerouted, with gate context (actor, confirmation, read-only) firing once per top-level call and inherited by nested calls. What is the build cost, and which call sites move first?
*   **Q8 — Two-connection handle ownership in the GUI process.** Either the plane owns all handles and the GUI borrows them, or the GUI owns them and the plane is built from handles exclusively — plus a test that opens both paths and writes concurrently.

## Recorded decisions (2026-11-04, Step 0)

*   **Approval (2026-11-04, after the Phase 1 gate):** the user approved the Phase 2/3 contracts draft (`docs/designs/phase2-3-contracts-DRAFT.md`, code blocks formatted) as the Phase 2/3 record, revisited the stop-after-Phase-1 gate, and authorized implementation. Phase 2 (registry, `e3e1658`) and Phase 3 (dispatcher + authorize hook, `f0f3a75`) were built on that approval and pushed. The gate-evidence verdict at approval time was still "not met" — approval rested on the user's explicit word, not on gate evidence. The allowlist stays unadopted (hook passes everything) until a separate adoption decision.

These decisions were recorded by the user on 2026-11-04 and supersede the either/or forks elsewhere in this document. Where this section and an earlier section disagree, this section wins.

*   **Q1 — Python's lifetime: interim until the RS rewrite succeeds it.** The plan therefore stops after Phase 1 unless revisited. Phases 2–3 (registry, dispatcher, authorize hook) are unapproved proposals, not approved scope.
*   **Q2 — Staging: plane concept.** Staging moves behind plane operations with merge rules against concurrent CLI/MCP edits. Dialog-local staging goes away; the codebook dialog's save path is migrated, not merely annotated. The open-time snapshot-delete semantics of the dialog save path must be preserved in the plane-concept merge rules, not silently dropped.
*   **Q3 — Undo model: rows-canonical, redo kept.** Data-edit rows are canonical. Redo is preserved by storing forward payloads alongside inverse payloads. Bulk edit is one undo step: N per-record rows are grouped into one undo step. Implemented for History in schema v10 (`4a36bf6`): rows sharing `undo_group_id` collapse to one History row and undo as one step via `op_undo_data_edit_group`. Rename batches stay a separate undo kind, routed by `op_undo`.
*   **Q4 — GUI-actor confirm contract: explicit user gesture = confirmation.** Dialog Accept/Save and a direct pick click each attest the user intended that write at that moment, and pass `confirmed=True`. Bridged agent calls are not user-confirmed and need their own confirmation path; they are never stamped as user gestures. Authorize-vs-confirm precedence (for the unapproved Phase 3 proposal only) is: authorize denial wins, then read-only, then confirm; a bridge token, if a bridge ever exists, never waives confirmation. The bridge token rule is dormant until a bridge exists and is not a Phase 3 test.
*   **Q6 (decided parts) — release contracts.** Actor for GUI calls is `user` (the coordinator's `actor="gui"` default is fixed wherever GUI paths stamp activity). Instance id is the window's instance id on every migrated GUI path. The rollback marker is an activity-feed annotation, not a settings key. `plans/` retention covers CLI-written plan JSON only (GUI renames never call `op_plan`; they pass in-memory plans to `op_execute`); the retention value N is picked: `PLAN_RETENTION_COUNT = 50` (`control_plane.py`), pruned whenever a plan is written. Failure UX per surface is a per-surface translation function from plane errors to plain language (status-bar text, activity row, dialog; never raw error codes), with at least one worked mapping per surface — for example, a revision mismatch on clip edit maps to "This record changed since you opened it. Refresh and try again."
*   **Q8 / handle ownership: pinned by existing code (F-057).** The window owns its database connection, repositories, TMDB client, and engine; the plane is built from those handles exclusively via `build_control_plane_from_handles`. The "plane owns handles" alternative is rejected: it would reintroduce lock contention with the GUI's feed poll and double first-run seeding.
*   **Collision channel: pinned to a callback parameter**, mirroring `engine.execute_plan`'s existing `on_collision` callback (GUI passes `on_collision_prompt`). The per-item-policy alternative is rejected.
*   **Per-file record writes on rename: stay GUI-side.** The rename loop already does `_record_clip` per renamed file alongside auto-publish; moving them into the plane is rejected as churn without benefit, and revision ownership stays with the GUI-side loop.
*   **Field-name map location: translate at dialog call time.** The map itself already exists (`_CLIP_EDIT_FIELDS`, agent names to columns); dialog call sites translate column names to agent names before calling `op_clip_edit`, which validates against agent names.
*   **Phase 1 gate criteria.** Evidence that would pass the gate (any one suffices to open a Phase 2/3 proposal, none suffices to approve it without its contracts): a second real drift bug attributable to a missing registry or hook, or a named agent task blocked without the hook. Decider: the user. Fail action: stop after Phase 1 permanently unless the user revisits it; Phases 2–3 are not revisited on enthusiasm. Before any Phase 2/3 approval, the missing contracts must be supplied: registry id scheme plus worked clip-edit example, and dispatcher signature, request-context fields and types, actor vocabulary with per-frontend assignment, enumerated denial codes with per-frontend delivery, and a call-site inventory with a completeness check.
*   **Q5 (registry shape) and the remaining Q6 items stay open**, but they gate only the unapproved Phases 2–3, not Phase 1. They are not decided by this section.

## Authority table (which path enforces safety and state)

"Choke point" means the safety/state gate. "Frontend" means GUI, CLI, or MCP. "Migration unit" means codebook, clip-edit, templates, or rename inside the GUI. This table is the invariant; exceptions are listed as exceptions, not footnotes.

*   **Durable writes via CLI/MCP:** plane `op_*` — confirm gate, revision checks, read-only block. Enforced by the plane. No exception.
*   **Durable writes via GUI, Phase 1:** plane `op_*` via GUI adapters — same plane gates, with GUI adapters owning only interaction (dialogs, selection, collision prompts via callback, table mirroring, session command push). Enforced by the plane; adapters do not re-implement safety.
*   **Dialog-local codebook delete, if Q2's plane-concept migration has not yet landed for that unit:** dialog-local operation with activity emission — an admitted, bounded exception, owned by the codebook unit, to be deleted when the plane-concept delete lands. It does not make the choke-point claim false; it names its one carve-out.
*   **`working_set.update`:** a plane op (`op_working_set_update`) routed through MCP `_call`, confirm-gated since Phase 1c: it takes a `confirmed` parameter and calls `_require_writable`, so unconfirmed calls are refused and a read-only plane blocks it. Bridged agent calls carry the confirmation a dialog would have collected, and are never stamped as user gestures.
*   **Observation operations (`gui.snapshot`, `gui.screenshot`, `settings.read`, `clips.list`):** pass through the plane's read paths and the `targeted_plane` skip rules; whether a future authorize hook would gate reads is undecided and belongs to the unapproved Phase 3 proposal, not to Phase 1.
*   **Per-surface visibility masks (registry proposal only):** masked entries are absent on that surface; an agent calling a masked operation gets an explicit "not available on this surface" error, not silent absence. Mask ownership and drift detection belong to the registry contract required at the Phase 1 gate.

## Glossary (terms as used in this document)

*   **Plane:** `control_plane.py` and its `op_*` functions — the shared operation layer behind CLI and MCP today, and behind the GUI after Phase 1.
*   **Dispatcher:** the Phase 3 module (`dispatcher.py`, built in `f0f3a75`) that routes every call site through one function carrying a request context. Phase 1 calls `op_*` directly; there is no dispatcher in Phase 1.
*   **Registry:** the Phase 2 module (`registry.py`, built in `e3e1658`) that generates CLI subcommands and MCP tool specs from authored entries. It covers CLI and MCP only, never GUI menus.
*   **Choke point:** the safety/state gate (see Authority table). Not a synonym for "the dispatcher" or "the plane" alone.
*   **Frontend:** GUI, CLI, or MCP as a whole. **Migration unit:** codebook, clip-edit, templates, or rename within the GUI.
*   **Gate:** used only for (a) the per-unit atomicity rule (one unit fully migrated before the next starts) and (b) the Phase 1 stop-and-evaluate decision. "Drafting precondition" (not "drafting gate") means a requirement that had to hold before this design was drafted, such as the worked clip-edit example.
*   **Staging:** edits held in a dialog and applied atomically on save, as opposed to immediate writes.
*   **Bridge:** a loopback execution path into the live GUI process, as opposed to headless execution against the shared store. Deferred; no bridge exists in this plan.
*   **MCP:** Model Context Protocol — the server that lets agents drive the app. **RS:** the Rust rewrite of Clip Renamer (the `clip-renamer-rs` project), which is untouched by this design.
*   **WAL:** write-ahead logging (SQLite mode). **Instance id:** the identifier of one running GUI window. **Working set:** the GUI's live in-memory state, updated via the `working_set.update` channel. **`targeted_plane`:** the mechanism that resolves an operation to a specific live GUI instance's plane, with skips for snapshot, screenshot, and setup commands. **Onefile build:** the single-file PyInstaller executable used for rollback. **F-016:** the publish-explicit rule — the plane never auto-publishes. **Data-edit rows / undo rows / History entries:** the same store — `data_edit_history` rows rendered in the History dialog; "Qt stack" and "session stack" both mean the GUI's `UndoStack` session command stack, which becomes a renderer of row history under Q3.
*   **34 ops vs 30 tools:** 34 `op_*` functions exist; 29 generated MCP specs plus the separately registered `execute` tool make 30 tools. Four operations have no dedicated MCP tool: `op_codebook_delete` (GUI-only), `op_undo_data_edit` (reachable via the `undo` tool + `kind`), and `op_undo_data_edit_group` / `op_redo_data_edit_group` (masked GUI-only History entries); the registry names all four with their masks.

## Risks & Mitigations

*   **Allowlist lifecycle (Phase 3 proposal only):** storage, administration, and fail-open vs fail-closed behavior are unspecified. Mitigation: no Phase 3 approval without a fail-closed rule (missing or corrupt allowlist denies, never allows) and a named management path. This risk does not block Phase 1, which has no allowlist.
*   **Denial-message disclosure (Phase 3 proposal only):** stating which allowlist entry is missing discloses policy contents to potentially untrusted agents. Mitigation: denial reasons shown to agents must name the denied operation, not the missing policy entry, unless the user explicitly approves disclosure. The current draft sentence saying otherwise is superseded by this rule.
*   **Dispatcher as a single point of failure (Phase 3 proposal only):** one funnel bug breaks all three frontends. Mitigation: the dispatcher wraps, does not replace, direct `op_*` calls for trusted local use (compatibility rule to be stated in the Phase 3 contract), and Phase 2 shells are re-gated after the Phase 3 reroute.
*   **Registry correlated failure (Phase 2 proposal only):** one bad entry breaks the same operation on CLI and MCP at once. Mitigation: fault isolation per surface plus self-test failure action — fail closed for MCP, refuse with a stderr diagnostic for CLI — and registry versions pinned to matching op code.
*   **Activity-feed growth:** plane-routed GUI writes add activity rows for every GUI action. Mitigation: the existing amortized 10k-row retention stands; no new retention work is added in Phase 1.
*   **Threading (Phase 1):** the GUI owns its SQLite connection on the GUI thread; plane operations are synchronous; background workers and the 1-second activity poll also touch the store. Mitigation: thread rule — all plane calls touching GUI state hop to the GUI thread, worker results are delivered by signal, and the GUI owns close lifecycle and WAL checkpointing (per F-057). Shadow mode's thread plan follows the same rule.
*   **Rollback behavior (Phase 1):** data rollback is clean (no schema change); behavior rollback is degraded but diagnosable via the activity-feed marker (two undo systems, History entries presented differently by the old build). Mitigation: the old build's handling of new activity-row shapes must be tested at the Phase 1 gate, not assumed.

## Technical Plan (Architecture)

### Current state

Today the app has two execution shapes, not one:

```text
GUI (rename_app.py + ui/) ──direct calls──> engine, repositories, stores
                                                      │
CLI (cli/__main__.py) ──op_*──> control_plane ────────┤
MCP (clip_mcp/server.py) ──op_*──> control_plane ────┘
                                                      ▼
                                    SQLite store + activity feed
                                    (WAL, revision tokens, plans/)
```

The GUI bypasses the plane for everything except the History dialog's data-edit undo. The CLI and MCP share the plane but keep separate hand-written shells: argparse subcommands on one side, `_TOOL_SPECS` plus a registration loop on the other.

### Target state (post-gate end state — unapproved; Phases 2–3 only)

```text
GUI ──adapters──> dispatcher ──> op_* ──> SQLite store + activity feed
CLI ──generated──> dispatcher ──> op_* ──> SQLite store + activity feed
MCP ──generated──> dispatcher ──> op_* ──> SQLite store + activity feed
                      │
                      ├─ request context: actor, confirmation, read-only
                      ├─ gates fire once per top-level call, inherited by nested calls
                      └─ registry (CLI + MCP only) generates shells from op entries
```

### Phase 1 state (approved scope — no dispatcher, no registry)

```text
GUI ──adapters──> op_* ──> SQLite store + activity feed
CLI ──hand-written──> op_* ──> SQLite store + activity feed
MCP ──hand-written──> op_* ──> SQLite store + activity feed
```

The GUI keeps its interactive layer (dialogs, selection state) but stops owning orchestration of durable writes: it calls the plane through adapters, and the plane owns safety, revisions, undo rows, and activity records. Orchestration is moved into adapters, not removed — the end state still has two orchestration layers (adapters plus plane), and this document states that plainly. The registry generates the two headless shells only in the unapproved Phase 2. GUI menus stay hand-written.

### Components

**1. Plane construction consolidation (first work, before any surface migrates).**
Today the GUI hand-builds `ControlPlane(...)` ad hoc in the History dialog path instead of using `build_control_plane_from_handles`, so two construction paths already exist and can drift (plans dir, inspector handle, instance id). The design collapses construction to one path, decided by recorded F-057 (see Recorded decisions): the GUI owns its handles and the plane is built from those handles exclusively. Construction happens after instance registration at startup, so the window's instance id is set before the plane is built from handles. This also settles the two-connection question: one handle-ownership rule for the GUI process, not two connections with unclear lifecycles. Thread rule: all plane calls touching GUI state hop to the GUI thread; worker results are delivered by signal; the GUI owns close lifecycle and WAL checkpointing.

**2. Dispatcher and request context (built with the authorize hook, not before it).**
Phase 1 GUI migration calls `op_*` directly; no dispatcher is needed for that, and there is no dispatcher in Phase 1. The dispatcher arrives only with the authorize hook in the unapproved Phase 3, and it is a refactor, not a parameter: every call site (all 34 ops, both headless shells, every migrated GUI call) is rerouted through it. The dispatcher carries one request context object — actor, confirmation, read-only flag — down the call chain. Gates fire once per top-level call and are inherited, not re-evaluated, by nested calls (this matters because nested calls exist today — for example, `op_clip_enrich`'s apply commit closure calls `op_clip_edit` internally with hardcoded `confirmed=True` and no `instance_id`; re-running the confirm gate inside would fail spuriously, and re-running the authorize hook without the outer actor context would deny spuriously). Correction to the earlier draft: `op_clip_backfill` does not call `op_clip_edit` internally in the current checkout; it writes via the repository directly and self-gates via `_require_writable`, which is itself another direct-write path the Phase 1 migration must account for. The only exception is a nested call that crosses an actor boundary, which re-evaluates. Actor is a plane-level field, not a per-call parameter: callers obtain a plane with `actor="user"` for GUI calls (via the `build_control_plane_from_handles` actor parameter) and pass `instance_id` per call.

Gate precedence, for the unapproved Phase 3 proposal only: authorize denial wins over everything, then read-only, then confirm. Confirm never overrides an authorize denial, and a bridge token never waives confirmation — but that bridge-token rule is dormant until a bridge exists and is not a Phase 3 test. Denials get one error code per kind, mapped into the existing CLI/MCP vocabulary (exit 2 for refusals on the CLI, JSON error payloads on MCP), so agents and users can tell the two gates apart. Denial reasons shown to agents name the denied operation, not the missing policy entry (see Risks & Mitigations, which supersedes the earlier draft sentence). Whether observation operations pass the hook at all is undecided and belongs to the Phase 3 contract.

**3. Registry for CLI and MCP only.**
One registry entry per operation carries: a canonical id; the exact mapping rule to the CLI name and the MCP tool name (today one operation has three names, and the brief requires one worked example end to end for clip edit before any design is drafted — that example is a drafting gate, not an afterthought); the data parameter schema; a per-surface visibility mask (this is how "no `codebook.delete` MCP tool" survives generation: the entry exists but is masked off MCP); a stability marker (stable, experimental, deprecated with a removal version) plus tombstones ("removed, use X") for renamed or removed tools; and a help-text field (today's hand-written help, including "Requires --yes" hints, must survive generation). Call parameters — callbacks, confirmation, instance targeting — are handled by the dispatcher, never by the schema. Any entry that cannot be split that way stays out of the registry.

Generation is diff-gated: generated CLI subcommands and MCP tool specs must be byte-identical to today's hand-written ones, or explicitly versioned with a migration note. The CLI's `targeted_plane` skip for snapshot, screenshot, and setup commands survives generation as a distinct rule, not as a special case to be deleted: wrapping those commands uniformly would open and first-run-seed the target GUI's live database file. Registry construction is fault-isolated per surface (a bad entry disables that entry on that surface with a logged warning, never aborts construction), and a registry self-test runs before any surface renders. The separately registered `execute` tool stays special: it is an async wrapper with a `force` flag and does not generate cleanly from the same entry shape, so the registry holds 29 generated entries plus `execute`, and the draft states whether a generic execute-by-id tool exists alongside the named tools (proposed: yes for the CLI's plan-execution path, no new generic MCP tool — named tools stay the agent surface).

**4. GUI adapters (the permanent layer, not a temporary shim).**
The GUI is a stateful, interactive, single-instance process with live in-memory state that stateless `op_*` functions cannot represent. Forcing it through `op_*` does not eliminate its orchestration layer; it moves that layer into adapters, and this design names them as permanent:

- *Collision adapter.* `op_execute` gains a per-item consent channel as a callback parameter (pinned, mirroring the engine's `on_collision` callback) before the rename migration, not during it. Today `op_execute` takes a batch-wide `force` flag and downgrades "ask" to "skip" silently; migrating GUI rename as-is would drop the per-collision dialog or force a batch-wide overwrite policy, which is a safety regression. The GUI's in-memory plan flows into `op_execute` directly as a dict; no plan-file round-trip is needed.
- *Undo adapter.* One canonical undo model: data-edit rows, with redo kept. The Qt stack becomes a renderer of row history, not a parallel command store, and forward payloads are stored alongside inverse payloads so redo works. Bulk edit groups N per-record rows into one undo step. This requires the field-name map fix first: the dialog passes column names (`movie_title`, `scene_tag`) while the plane's undo path requires agent names, so title and scene edits fail cross-undo today; translation happens at dialog call time (see Recorded decisions). Rename batches stay a separate undo kind (`op_undo` already routes batch vs data-edit kinds).
- *Activity and identity adapter.* Every migrated GUI path stamps the window's instance id and actor `user`, exactly as the History-dialog path already does, so the window's own poll skips its own writes instead of rescanning them as remote work. Codebook paths gain activity emission: dialog-saved codebook changes today emit zero activity rows, so a second GUI never rescans them. Operation names the dispatcher keys on (`codebook_add`, `gui.copilot_update`, own-instance `user` filtering) are preserved verbatim.
- *Codebook delete decision (resolved by recorded Q2).* The plane structurally refuses delete-shaped edits today. Under the recorded plane-concept staging decision, delete is added to the plane as an operation before the codebook step lands; dialog-local delete with activity emission is only the interim exception listed in the Authority table, ending when the plane delete op lands. The dialog save path's open-time snapshot-delete semantics must be preserved in the plane delete/merge rules.

**5. State and storage: no migration.**
No schema change. The SQLite store, WAL mode, busy timeout, and revision tokens are untouched. `.crproj` projects survive because the reconciler hydrates on revision comparison. `plans/` retention covers CLI-written plan JSON only (see Recorded decisions); GUI renames never write plan files. A lightweight activity-feed annotation identifies plane-routed GUI writes, so behavior rollback stays diagnosable even though data rollback is clean.

### Rollout

Per-surface atomicity is a hard gate, not guidance: one surface fully migrated, its GUI duplicate deleted, and its cross-frontend equivalence test green before the next surface starts. Order: construction consolidation, codebook direct picks (new via add, existing via merge-safe edit), clip-edit (records dialog plus inspector single and bulk paths, plus the field-name map), templates, rename last. Each surface runs in shadow mode first, with per-kind shadow semantics from G3. Rollback: the previous onefile build opens a store touched by plane-routed GUI writes (no schema change, plan JSON ignored by the old GUI); behavior rollback is degraded but diagnosable via the activity-feed marker, and the old build's handling of new activity-row shapes must be tested at the Phase 1 gate, not assumed.

## Alternatives Considered

### Alternative A: Do nothing beyond the existing parity tests

*   **Pros:** Zero migration risk. The GUI keeps working exactly as it does today. The existing parity tests already pin the execute path and the undo seam.
*   **Cons:** The diagnosed duplication keeps growing with every new operation and field: each one is implemented twice or three times and can drift silently. The safety split stays: GUI writes bypass the plane's confirm gate and revision checks, agents driving the GUI bypass GUI-side confirms, and dialog-saved codebook changes stay invisible to the activity feed and to a second GUI. Parity tests guard only the seams they pin, not new operations.
*   **Reason for Rejection:** It preserves the problem the design exists to solve. The cost of doing nothing is paid on every future change, while the migration cost is paid once per surface.

### Alternative B: Phase 1 only, permanently (the reviewers' counter-argument)

*   **Pros:** Closes the diagnosed drift at the lowest cost: GUI onto `op_*`, duplicates deleted, cross-frontend tests green. Every stable contract stays untouched. The registry, dispatcher, and bridge — all speculative for a 34-operation single-user app — are never built.
*   **Cons:** Leaves schema duplication in place (argparse plus `_TOOL_SPECS` described separately) and leaves the agent allowlist gap open: agents driving the GUI still bypass GUI-side confirms, with no hook to gate them.
*   **Reason for Rejection (as the whole design):** Not rejected — under the recorded Q1 decision (Python interim until RS succeeds it), this alternative becomes the final state unless the user revisits it. Phase 1 is built first and ends at a hard stop-and-evaluate gate with defined criteria (see Recorded decisions). The full design goes beyond Phase 1 only if that gate passes on evidence and the missing registry/dispatcher contracts are supplied.

### Alternative C: Copy Photocraft wholesale (menus, no-confirmation safety, files-only state, bridge with modal gate)

*   **Pros:** Maximum fidelity to the reference. One registry generates everything, one safety model (capabilities plus allowlist) governs agents, and the bridge reaches the live session.
*   **Cons:** Menu generation is not credible for a mature, hand-built Qt window; it would cover only the shallow menu layer or require a restructure declared out of scope. The no-confirmation stance drops the confirm gate and the read-only flag, which are stronger than Photocraft's equivalents. Files-only, last-save-wins state regresses the shared SQLite store, revision tokens, and activity feed. The modal gate regresses existing behavior: the screenshot bridge deliberately delivers while dialogs are open. The bridge adds a loopback command server, token lifecycle, and a threading model the plan does not supply, without a demonstrated failing task.
*   **Reason for Rejection:** The reference's shape is worth importing; its wholesale package is not. The design takes the registry-plus-choke-point shape and refuses the parts that would weaken what the Python app already does better.

### Alternative D: Registry first, GUI migration after

*   **Pros:** The schema language is settled before any surface migrates, so migrated surfaces land directly on the final shape instead of being rerouted later.
*   **Cons:** The highest-value step (GUI onto `op_*`) waits on the design of a schema language, and a stall in registry design stalls the whole unification story. Phase 1 does not need Phase 2 to succeed: `op_*` already exists with stable signatures.
*   **Reason for Rejection:** Sequencing. The valuable, proven fix must not be held hostage to the speculative one.

### Alternative E: Generic execute-by-id as the agent surface

*   **Pros:** One tool instead of 28. The MCP surface becomes a thin dispatch over the registry, exactly as Photocraft's `command_run` works.
*   **Cons:** Opaque string ids and untyped parameter bags are a downgrade for agents against 28 named tools with individual schemas. Generated per-tool schemas would have to be at least as descriptive as today's hand-written ones to avoid that downgrade — which is the same schema work the registry claims to delete. Agents would also face two ways to do the same thing (named tools plus generic execute) with no rule for when to use which.
*   **Reason for Rejection:** Named tools stay the agent-facing surface regardless of internals. A generic execute tool exists only for the CLI's plan-execution path, not as a new MCP tool.

### Alternative F: Declare two choke points as the end state (plane for headless, GUI session for interactive)

*   **Pros:** Honest about the GUI's nature: a stateful, interactive, single-instance process with live in-memory state (working sets, staged dialogs, Qt undo, selection) that stateless `op_*` functions cannot represent. The shared engine and repository layer already exists, so this alternative claims the unification is already achieved where it matters.
*   **Cons:** It leaves the safety split that the problem statement targets: GUI confirms vs plane confirms, Qt stack vs data-edit rows, activity gaps for dialog-saved changes. The shared engine layer demonstrably did not prevent the duplication — the duplication grew on top of it, in the orchestration layer this alternative leaves split.
*   **Reason for Rejection:** The design's answer is one choke point for safety and state (dispatcher plus plane) with a separate, named GUI interaction layer (adapters), rather than two choke points. The adapters are the honest concession to the GUI's statefulness; splitting safety itself is not conceded.

### Alternative G: Generate the registry by introspection from `op_*` functions, with no authored entries

*   **Pros:** No parallel table to drift from the functions it wraps. New operations appear on all surfaces automatically, with schemas derived from signatures.
*   **Cons:** Entry metadata does not exist in function signatures: help text (including "Requires --yes" hints), per-surface visibility masks, stability markers and tombstones, the canonical-id mapping rule, and the split between data parameters and call parameters. Introspection can derive parameter names and types; it cannot derive any of that. A purely introspected registry would either lose that metadata or smuggle it back in as decorators — which is an authored registry by another name.
*   **Reason for Rejection (as the sole source):** Entries stay authored. Introspection may assist generation (for example, checking authored schemas against live signatures in the registry self-test), but it does not replace authored entries.

### Alternative H: Registry only, no dispatcher, hook deferred

*   **Pros:** Removes schema duplication for the two thin headless shells without the cost of rerouting every call site. The registry's value (one authored schema feeding CLI and MCP) is captured on its own.
*   **Cons:** Leaves the authorize gap open and leaves GUI call sites on direct `op_*` calls. The diff gate still costs the transcription inventory.
*   **Reason for Rejection (as the approved scope):** Not rejected as a future option — it is a candidate Phase 2 shape to be judged at the Phase 1 gate, once the registry contract exists. It is not approved now because Q1 makes Phase 1 the final state unless revisited.

### Alternative I: Hook only, no dispatcher module (context parameter threaded through `op_*`)

*   **Pros:** Gives agents an authorize gate without a new dispatcher module or a full reroute: a context parameter (actor, confirmation, read-only) threaded through `op_*`, with gates firing once per top-level call via context inheritance.
*   **Cons:** Threading a parameter through 34 functions plus nested calls is itself a large refactor, and without a funnel the "one choke point" guarantee rests on every caller passing context correctly — the same convention problem the dispatcher was meant to solve. Direct calls that omit context would need a fail-closed default, which changes existing callers and tests.
*   **Reason for Rejection (as the approved scope):** Not rejected as a future option — it is a candidate Phase 3 shape to be judged at the gate against the dispatcher alternative on cost. It is not approved now because Q1 makes Phase 1 the final state unless revisited.

## Detailed Implementation Plan

Single unified list. No production code appears in this section: file changes are described as what changes and why, with API and schema shapes in prose only. Implementation order is the rollout order from the Technical Plan; nothing in a later phase starts until the earlier phase's gate is green.

### Step 0 — Record the open decisions (no files, gates everything)

Before any migration code is written, the open questions from the Overview are answered in writing and appended to this design: Q1 (Python's lifetime in one sentence), Q2 (staging: plane concept vs dialog-local), Q3 (canonical undo model), Q4 (GUI-actor confirm contract plus authorize-vs-confirm precedence), Q5 (registry id scheme, mapping rule, `confirmed` placement, `enabled` handling), Q6 (per-surface release contracts). Recorded answers for Q1–Q4 and the decided parts of Q6/Q8 are in the Recorded decisions section above, which supersedes this paragraph's forks: Q1 answers "interim until RS succeeds it," so the plan stops after Phase 1 unless revisited. Q2 answers "plane concept," so the codebook step migrates the staged dialog path behind plane operations with merge rules, and the "one choke point" claim is not narrowed for the codebook dialog.

### Phase 1a — Plane construction consolidation

#### 1. `rename_app.py` (Modify)

*   **What:** Replace every ad hoc `ControlPlane(...)` construction in the GUI with the single from-handles construction path, and pass the window's instance id through it.
*   **Why:** Two construction paths already exist and can drift (plans dir, inspector handle, instance id). One path is the precondition for every migrated surface stamping the right instance id and actor, which the window's own activity poll depends on to skip its own writes.

#### 2. `control_plane.py` (Modify)

*   **What:** Make the from-handles constructor the single supported construction path for in-process use, and document the pinned handle-ownership rule from Recorded decisions (F-057: window owns handles, plane built from handles exclusively). Construction happens after instance registration, so the instance id is never `None` at construction time.
*   **Why:** Settles the two-connection question before migration multiplies it: one rule for who opens, owns, and closes handles in the GUI process, plus the concurrent-write test that proves it. The single ad hoc construction site in the GUI is `rename_app.py:4539` (History dialog path); the real duality being collapsed is the two factories (`build_control_plane`, `build_control_plane_from_handles`).

### Phase 1b — Codebook direct picks (first write)

#### 3. `rename_app.py`, direct-pick call site (Modify)

*   **What:** Route the GUI's codebook direct picks through the plane instead of calling the repository directly, split by case: new entries via `op_codebook_add`; existing entries via merge-safe `op_codebook_edit` (field-scoped via `update_checked`). Never route an existing entry through a plain `op_codebook_add` upsert.
*   **Why:** Direct picks are single-record, already revision-token-based, move no files, need no collision dialogs, and failure is non-destructive — the safest first write — but only with the merge split: a plain add upsert builds a fresh model carrying only name, code, aliases, and tmdb_id and would clear biography, birthday, place_of_birth, profile_path, local_photo, popularity, is_favorite, and tags. GUI picks today use merge-safe `apply_codebook_entry`; the plane path must preserve that merge behavior. The 1-second poll already reloads the codebook cache on `codebook_add` events, so the mirroring half is proven.

#### 4. `ui/dialogs/actress_manager_dialog.py` (Modify)

*   **What:** Implement the recorded plane-concept staging decision. The dialog's two-tier staging, staged-new set, and atomic commit move behind plane operations with merge rules against concurrent CLI/MCP edits. The plane-concept merge rules must preserve the dialog save path's open-time snapshot-delete semantics (deletes are judged against the snapshot the dialog opened with, protecting staged edits from remote `codebook_add` events that landed after opening) and the merge behavior of `apply_codebook_entry`. Dialog-local activity emission is via a named plane helper, not direct repository writes, so the migration does not create a new bypass; the helper counts as part of the plane path, not as a choke-point exception.
*   **Why:** The dialog is the surface where the staging contradiction lives. It cannot be migrated on an undecided question, and its current save path (delete plus upsert with zero activity records) is the reason a second GUI never rescans dialog-saved codebook changes.

#### 5. `control_plane.py`, codebook delete (Modify)

*   **What:** Add a delete operation to the plane before the codebook step lands, under the recorded plane-concept decision. Dialog-local delete with activity emission is only the interim exception in the Authority table, ending when this op lands.
*   **Why:** The plane structurally refuses delete-shaped edits today, so migrating the dialog without this decision silently drops delete capability.

### Phase 1c — Clip-edit (records dialog plus inspector paths, plus vocabulary fix)

#### 6. `ui/dialogs/clip_database_dialog.py` (Modify)

*   **What:** Route records-dialog edits through `op_clip_edit`, passing agent field names, the record revision, `confirmed` per the recorded GUI-actor contract (explicit user gesture = confirmation), and the window's instance id per call, on a plane built with `actor="user"` (actor is a plane-level field, not an `op_clip_edit` parameter — `op_clip_edit` accepts no actor argument). The dialog constructor changes to receive the plane (or dispatcher handle in Phase 3) plus the window's instance id; the dialog today receives repositories and constructs its coordinator at `clip_database_dialog.py:68–102`, and that plumbing is part of this item. In the same item, route the main-window inspector paths through `op_clip_edit`: `update_selected_from_form` (`rename_app.py:3523`) via `_record_clip` (`:3922`), and `apply_bulk_edit` (`:3838`) as a bulk item (see item 8 for bulk undo grouping). The inspector paths are a second GUI call site, not a footnote: they write records through `ClipRecorder`, never raise, preserve older non-empty values, resolve fuzzy cast names through the recorder, and record one session command for N clips on bulk edit.
*   **Why:** Stamping actor `user` fixes the live rescan bug where the coordinator's `actor="gui"` default causes the window's own edits to be treated as remote events. Routing only the dialog while leaving the inspector on direct writes would certify clip-edit as migrated while the most-used edit path still bypasses the plane — a half-migrated surface passing the atomicity gate. Inspector semantics that differ from `op_clip_edit` (never-raises, value preservation, single-step bulk undo) are mapped in the adapter: `op_clip_edit` raises and rejects empty field sets, so the adapter translates inspector never-raise into a GUI-side error presentation (not a silent drop) and preserves older non-empty values by reading the current record before applying the edit; revision source of truth for in-memory `VideoFile` vs record is the record revision, refreshed before the call.

#### 7. `ui/controllers/clip_edit_coordinator.py` (Modify, then Delete)

*   **What:** First, add the field-name map at dialog call time (pinned location): dialog column names such as `movie_title` and `scene_tag` are translated to plane agent names before calling `op_clip_edit`, which validates against agent names. Then, when the clip-edit surface is fully migrated and its equivalence test is green, delete the coordinator: its orchestration is now `op_clip_edit` plus the GUI adapter.
*   **Why:** The vocabulary mismatch is the one small fix that makes the shared undo store actually shared for clip edits. The map itself already exists (`_CLIP_EDIT_FIELDS`); the work is the reverse application point, not a new map design. Deletion is gated on the equivalence test, not done speculatively, per the per-surface atomicity rule.

#### 8. `control_plane.py`, undo vocabulary (Modify)

*   **What:** Accept the field-name map at the dialog call site (item 7) so `_undo_inverse_fields` handles agent names, confirm `op_undo`'s kind routing (rename batches vs data-edit rows) as the canonical undo entry point the GUI will use, store forward payloads alongside inverse payloads so redo works under the rows-canonical model, and group N per-record rows from one bulk edit into one undo step.
*   **Why:** The undo stores are already shared; only the invocation stacks and the vocabulary are split. This change unifies the vocabulary without building a new undo mechanism, and it closes the recorded Q3 decision: redo is kept, bulk undo stays single-step. Inspector bulk edit today records one `ClipFieldsCommand` for N clips; per-record rows without grouping would turn that into N undo steps, which is a user-visible regression.

### Phase 1d — Templates (converge on one writer)

#### 9. `rename_app.py`, template paths (Modify)

*   **What:** Route GUI template preset saves through the plane's preset persistence instead of writing presets directly.
*   **Why:** Two writers (GUI in-memory presets plus `SettingsStore.update`, vs plane `persist_custom_presets` with SHA-256 revision checks) write the same file with different safety behavior. One writer ends that.

#### 10. `settings_store.py` (Modify)

*   **What:** Converge preset writes on the plane path: reads stay from config (`AppConfig.custom_naming_presets`), writes go through plane persistence (`persist_custom_presets`). Do not remove the settings key itself — only the write path changes. The template dialog's role is confirmed here: `ui/dialogs/template_dialog.py` shows no `SettingsStore` or `persist_custom_presets` usage, so it hands presets to the main window and needs no change unless that check proves wrong during implementation, in which case the dialog is listed as a changed file.
*   **Why:** The file boundary must match the ownership boundary: presets belong to the plane's revision-checked persistence, settings belong to the settings store. Leaving both writers in place preserves the duplication the migration exists to delete. Guard behavior is specified: `persist_custom_presets` refuses to save if unrelated settings changed concurrently, so a GUI-initiated preset save in that case surfaces the error to the user (not a silent drop) and the user retries; settings writes are not silently serialized around the user.

### Phase 1e — Rename last (adapter contract, six post-steps)

#### 11. `control_plane.py`, collision channel on `op_execute` (Modify)

*   **What:** Add a per-item consent channel as a callback parameter (pinned, mirroring the engine's `on_collision` callback) to `op_execute` before the rename migration, and resolve the ask-to-skip conversion: either the conversion is fixed so "ask" is honored through the callback, or it is explicitly preserved as GUI-only behavior with the misleading comment corrected.
*   **Why:** `op_execute` today takes a batch-wide `force` flag and no collision parameter. Migrating GUI rename as-is drops the per-collision dialog or forces a batch-wide overwrite policy — a safety regression, not a UI difference. The GUI's in-memory plan flows into `op_execute` directly as a dict; no plan-file round-trip is needed.

#### 12. `rename_app.py`, rename path (Modify)

*   **What:** Route GUI renames through `op_execute` via the collision adapter, with a per-behavior contract for the six post-steps: per-collision dialogs (move into the plane as the callback parameter), table mirroring (stay GUI-side as a post-step, fed by the plane result, which must carry the per-item destination and Clip ID mapping mirroring needs — if `op_execute`'s result lacks that mapping, item 11 gains a result-shape change to add it), session `RenameBatchCommand` push (stay GUI-side, fed by the plane result), per-error dialogs (stay GUI-side, fed by plane errors translated to plain language via the per-surface translation function, never raw error codes), per-file record writes (stay GUI-side — the rename loop already does `_record_clip` per renamed file, and revision ownership stays with that loop), and best-effort auto-publish (stays GUI-side only — the plane never auto-publishes by rule F-016, the publish-explicit rule, and this migration must not change that).
*   **Why:** "Route rename through the plane" is a reimplementation of six behaviors, not a routing change. Naming each behavior's home before the migration starts is what keeps a half-migrated rename — the most dangerous mid-migration state — from shipping.

#### 13. `control_plane.py`, plan retention (Modify)

*   **What:** Add a plan-retention policy for CLI-written plan JSON to the plan listing path: prune after N days, where N is picked before this item is implemented (N is currently open — see Recorded decisions). There is no history-clear trigger in `control_plane.py` or `cli/__main__.py`, so no history-clear trigger is claimed; if a history-clear operation is added later, it must be named here before it prunes anything.
*   **Why:** CLI-written plan JSON would otherwise accumulate unbounded with full file paths, and plan files are a path-history leak on a shared machine. GUI renames write no plan files, so this policy does not cover them.

### Phase 1 gate — Equivalence, shadow mode, atomicity (tests)

#### 14. Existing per-surface test modules (Modify, extend in place)

*   **What:** Extend the existing tests covering each migrated surface (clip-edit, rename, codebook, templates), including the execute-parity and undo-cross-seam tests, to assert cross-frontend equivalence: the same operation through the GUI path, the CLI path, and the MCP path produces the same store state.
*   **Why:** Equivalence tests are the Phase 1 gate. They move here from the end of the plan because a test written after the old implementation is deleted cannot catch the migration breaking it.

#### 15. `tests/test_migration_shadow.py` (Create)

*   **What:** Shadow-mode harness per surface, with per-kind semantics from G3: dual execution with result comparison only for reads and single-record writes; plan comparison without double-apply (or isolated data-directory copies) for destructive operations such as rename and codebook save. "Proven equality" means the equality predicate from G3 (same store state on the tables the operation touches, excluding timestamps and activity rows differing only by actor tag). Per-surface test modules are named here so "extend in place" is not a discovery task: `tests/test_clip_database_dialog.py` (clip-edit dialog), `tests/test_clip_records.py` (clip records), `tests/test_template_engine.py` (templates), `tests/test_rename_flow.py` (rename), plus the existing `tests/test_execute_parity.py` and `tests/test_undo_cross_seam.py`, and for codebook `tests/test_actress_manager.py` and `tests/test_actress_hub.py`, and for shells `tests/test_cli_verbs.py` and `tests/test_mcp.py`.
*   **Why:** The suite passing cannot catch GUI-thread vs worker-thread behavior, revision collisions between a stale in-memory record and a bumped record, crash mid-dialog-save, or the staged-edits-plus-remote-event matrix. Shadow mode catches the failures that matter before deletion — but only if it never executes a destructive operation twice against the same files.

#### 16. `tests/test_instance_stamping.py` (Create)

*   **What:** Tests that every migrated GUI path stamps the window's instance id and actor `user`, including a two-GUIs-on-one-data-dir case asserting the window's own poll skips its own writes. Harness: two in-process windows with the single-instance `QLockFile` bypassed in test setup only. If the lock cannot be bypassed in-process, the two-window case is replaced by a poll-logic unit test (activity rows with own vs remote instance ids and actors) and that substitution is recorded here — the test as specified cannot run against a locked single instance without a stated bypass.
*   **Why:** Instance-id discipline is load-bearing for the activity poll's self-skip rule. A migrated path that stamps wrongly makes the window rescan its own just-written rows and badge them stale while the user is editing them. GUI-path equivalence tests state their harness per surface: a real offscreen window where the surface touches GUI behavior (dialogs, table mirroring, thread hops), otherwise window-method calls with that limit stated.

### Phase 2 — Registry for CLI and MCP only (unapproved proposal; requires Phase 1 gate plus registry contract)

#### 17. `registry.py` (Create)

*   **What:** The authored registry: one entry per operation with canonical id, exact mapping rule to CLI name and MCP tool name, data parameter schema, per-surface visibility mask, stability marker with tombstones for renamed or removed tools, help text, and a reference to the `op_*` function it runs. Plus generation (CLI subcommands with argparse, MCP tool specs), a diff gate (generated specs byte-identical to today's hand-written ones or explicitly versioned), fault isolation per surface (a bad entry disables that entry with a logged warning, never aborts construction), and a self-test that runs before any surface serves commands. The registry contract required at the Phase 1 gate must be supplied before this item starts: the canonical id scheme, the exact mapping rule (including nesting and the existing underscore/dot/hyphen inconsistencies), the schema format, and one worked clip-edit example end to end with generated help text. A transcription inventory step precedes generation: all 36 CLI parser definitions' help text, plus the CLI epilog and global flags, transcribed into registry entries and checked by the diff gate. New root modules (`registry.py`, and `dispatcher.py` in Phase 3) are collected by the existing onefile build via imports (`clip_renamer.spec` / `scripts/build_exe.py`); if that proves wrong, the spec change is listed here. Note: the README's tool figure now reads 30 (29 specs plus `execute`), matching the verified count.
*   **Why:** This is the only new runtime module for Phase 2, and it exists only for the two surfaces that are already thin shells. GUI menus stay hand-written. Call parameters (callbacks, confirmation, targeting) are handled by the dispatcher, never by the schema; any entry that cannot be split that way stays out of the registry. "Byte-identical" for the diff gate means canonical JSON bytes with sorted keys, unless a versioned migration note says otherwise.

#### 18. `cli/__main__.py` (Modify)

*   **What:** Replace the hand-written subcommand parsers with registry-generated ones, preserving the JSON stdout contract, JSON errors on stderr, exit codes 0 / 2 / 1, the plan-JSON load before the `op_execute` call, and the `targeted_plane` skip for snapshot, screenshot, and setup commands as a distinct rule.
*   **Why:** The skip rule is not the same thing as the `@no_data_dir_access` decorator: wrapping snapshot and screenshot uniformly would open and first-run-seed the target GUI's live database file. Generation must preserve that distinction, and the diff gate proves it.

#### 19. `clip_mcp/server.py` (Modify)

*   **What:** Replace the hand-written `_TOOL_SPECS` list with registry-generated specs, preserving the `_call` wrapper semantics (target stamping, error conversion), the 29 generated entries plus the separately registered `execute` tool, and the existing tool names unless a rename is explicitly versioned.
*   **Why:** MCP schemas are consumed by agents with cached configs; even small renames break existing workflows with opaque errors. The diff gate is what makes "the 30 tools stay the same tools, now generated" actually true.

#### 20. `tests/test_registry_generation.py` (Create)

*   **What:** Tests for the diff gate (generated specs byte-identical to hand-written or versioned), fault isolation (one bad entry does not break a surface), the self-test, stability markers and tombstones, and the acceptance test that generated tool schemas are at least as descriptive as today's hand-written ones. Descriptiveness metric: every field and help string of the hand-written spec present in the generated spec, verified by the diff gate, plus a named checklist for anything the diff gate cannot compare. Tombstone semantics: error text, retention duration, and whether a tombstoned name can be reused are stated in the registry contract before this test is written.
*   **Why:** These tests are the registry's reason to exist in verifiable form. Without the diff gate and the descriptiveness test, generation is a rewrite disguised as a cleanup.

### Phase 3 — Dispatcher and authorize hook (unapproved proposal; requires Phase 1 gate plus dispatcher contract)

#### 21. `dispatcher.py` (Create)

*   **What:** The dispatch module: a request context object (actor, confirmation, read-only flag) with fields and types stated in the Phase 3 contract, the dispatch function every call site routes through (signature stated in that contract), gate ordering (authorize denial wins, then read-only, then confirm; bridge token never waives confirmation — dormant until a bridge exists), one denial error code per kind mapped into the existing CLI/MCP vocabulary (the existing CLI refusal vocabulary — usage, confirmation_required, read_only, not_found, invalid_plan, ambiguous, revision_mismatch, already_undone — contains no allowlist-denial code, so the new code, for example `authorization_denied`, must be named in the contract), denial reasons shown to the agent naming the denied operation (not the missing policy entry), and nested-call inheritance (gates fire once per top-level call; nested calls inherit context unless they cross an actor boundary). The contract must also state the context-propagation mechanism (parameter threading, context variable, or plane mutation) and its interaction with `plane.actor` / `plane.read_only` and hardcoded nested confirmations, whether direct `op_*` calls stay valid for trusted local use, whether observation operations pass the hook, and the allowlist's storage, entry format, management path, and fail-closed behavior.
*   **Why:** The authorize hook has no funnel to live in today — `op_*` are plain functions called directly. This module is that funnel, and its cost (rerouting every call site) is stated here rather than hidden in a footnote.

#### 22. `control_plane.py`, `cli/__main__.py`, `clip_mcp/server.py`, migrated GUI call sites (Modify, reroute)

*   **What:** Reroute every operation call site through the dispatcher, preserving the confirm gate's behavior for existing callers and the `targeted_plane` skip rules. This is a second pass over the Phase 2 shells, which initially call `op_*` directly: Phase 2 output is provisional and is re-gated after this reroute. Call-site inventory and a mechanical completeness check are part of the Phase 3 contract (for example, a search pattern that must return zero direct calls outside the dispatcher, with named exceptions for trusted local use if direct calls stay valid). Nested-call example, corrected: enrich-apply calling clip-edit internally (not backfill, which does not call clip-edit in the current checkout).
*   **Why:** A hook that fires on some call sites is not a choke point. Rerouting is the work that makes the authorize guarantee real, including for nested calls such as enrich-apply calling clip-edit internally.

#### 23. `tests/test_authorize_hook.py` (Create)

*   **What:** Tests for gate precedence, denial error codes per frontend (with per-frontend delivery: CLI stderr text vs MCP error payload message), denial reasons visible to agents, nested-call inheritance (outer confirmation and actor context inherited, no spurious failures or denials), actor-boundary re-evaluation (with two defined examples: one crossing, one not — enrich-apply internally vs a bridged agent call entering the GUI session), and the dormant bridge-token rule (moved to the bridge-revival criteria, not a Phase 3 gate test, until a bridge exists).
*   **Why:** Two gates compose poorly without tests pinning their interaction. These tests are the precedence rule in executable form.

### Phase 4 — Bridge: deferred, no files

No files are touched for the bridge in this plan. Revival criteria, recorded here so a future session does not revive it on enthusiasm: a concrete agent task that fails for lack of live-session execution (not observation), plus a threading contract (listener thread to GUI thread hop before any repo or table access), a dirty-state contract, a session-stack contract for remote operations, a recovery-sidecar contract, token lifecycle (rotation, revocation, two GUIs), and the rule that any modal gate applies only to bridged writes, never to observation (screenshot behavior during modals must not regress).

### Explicitly untouched

*   `snapshot_transport.py` and the loopback snapshot listener: observation plus the narrow `working_set.update` channel stay as they are. Phase 4's "bearer token" would be a new auth scheme (today's transport sends its token as a raw first line), not a carry-over, and is not introduced here.
*   The SQLite schema, WAL mode, busy timeout, and revision-token mechanics: no migration, no change.
*   Agent configuration files that consume MCP schemas (`opencode.json`, `.agents/mcp_config.json`, the MCP skill doc): verified against the diff gate, changed only if a tool rename is explicitly versioned.
*   The audit, the concepts brief, and this design document: reference inputs, not implementation targets.

### Verification plan

*   **Unit and integration tests:** the full existing suite plus the new test modules above, run on every phase gate. A phase is not done while any surface it touched is half-migrated. "Done" per phase means observable predicates: old path deleted, duplicate deleted, equivalence test green, shadow comparison passing on the named fields. Pre-push gate per the repo's CI: `uv run ruff check .`, then `uv run ruff format --check .`, then `uv run pytest` (plus the Worker Gateway Tests job where the change touches it) — pytest alone does not pass CI.
*   **Equivalence gate:** the same operation through GUI, CLI, and MCP paths produces the same store state, asserted per surface before its old path is deleted, with the GUI-path harness stated per surface (real offscreen window vs window-method calls) and the Windows smoke run owned by the user on their Windows machine for surfaces touching GUI behavior.
*   **Shadow mode:** each migrated surface runs old and new paths side by side with results compared before deletion, under the per-kind shadow semantics from G3.
*   **Windows check:** the onefile build (`uv run --extra dev python scripts/build_exe.py`) and a GUI smoke run on the user's Windows machine per surface that touches GUI behavior (collision dialogs, staged codebook dialog, bulk undo granularity, rename post-steps), since GUI-thread behavior cannot be proven headless.
*   **Contract check:** CLI JSON output, exit codes, and MCP tool names verified byte-identical to today unless a change is explicitly versioned.

### Undo migration — outcomes (post-Phase 1 follow-up)

Recorded so a future audit does not re-flag these as control-plane bypasses:

*   **Batch undo migrated:** session Ctrl+Z and History-dialog batch undo go through `op_undo(kind="batch")`; no code path emits `gui.undo` anymore. The poll-mirror path installs the same op-backed undo function, and `_poll_apply_undo_stack` skips the window's own undo events (same instance+actor rule as rescan) so Ctrl+Y survives its own poll tick.
*   **Field-edit undo migrated:** inspector/bulk field edits thread their `data_edit_id` into the session command; undo goes through `op_undo_data_edit` plus hydration from the record, with a memory-applier fallback plus a visible warning on stack-order refusal (never a force-undo); bulk undo is per-clip and partial-failure shaped. Redo uses the new `op_redo_data_edit` from stored forward payloads. Record-less edits (cell edits, record-less clips) keep the memory applier — there is no durable state to revert.
*   **Copilot row stays GUI-side, deliberately:** `apply_working_set_update` is the sanctioned single writer of `gui.copilot_update` rows. The write is already plane-gated upstream (`op_working_set_update` enforces confirm + read-only before dispatch), the applied clip ids/paths are known only during GUI application, actor `"copilot"` is not in the plane's actor vocabulary, and the poll exclusion on that exact operation name is load-bearing (copilot updates are working-set memory only). Double-row trap: if `op_working_set_update` ever records its own row, the GUI row must be deleted in the same commit.
*   **ClipsCommand add/remove stays GUI-side:** working-set membership only, with no durable counterpart and no plane op (another window cannot share this window's working set).
*   **Batch redo stays engine-direct:** no plane redo op exists for batches, and faking `execute` rows for redo would corrupt the History State column. The asymmetry is disclosed, not hidden.
*   **`library.publish.*` rows are a different thread:** background publish-bridge observations, not undo/copilot, and not part of this migration.

<!-- Provenance: Indicates initial structural drafting via EGM. -->

*Drafted with EGM*

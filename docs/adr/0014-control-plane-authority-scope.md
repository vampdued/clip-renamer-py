# Control-plane authority scope

Status: accepted (council 2026-10-23, Plan A Phase 0).

> Note (2026-11-04): the "27 `op_*` functions" count in this record is stale — the tree now has 34 ops. Its safety-model description also predates Phase 3: frontend calls now funnel through `dispatcher.dispatch` (authorize > read-only > confirm); op-level `_require_writable` remains as the in-op layer. The decision itself (control plane as authority, GUI direct-engine exception) stands.

`control_plane.py` (3,059 lines, 27 `op_*` functions) is the authority for every headless operation — the CLI and the MCP server do not touch the engine or the database except through it. The GUI is the deliberate exception: it keeps its direct engine path for rename execution, because rerouting the interactive rename through the plane would trade a tested seam for a second one with no user-visible gain. The seam is fixed by contract instead — the GUI↔plane execute parity test (F-123) and shared validation extraction — not by rerouting (council decision D-A2).

The flat op registry stays one file (council decision D-A1; the split was contested and not adopted). Its safety model is auditable *because* it is one file: `_require_writable` gates every mutation at 11 call sites — one grep, one read. Splitting would convert that structural guarantee into a convention N modules must remember. What changes instead: the `ControlPlane` fields get typed, each op group receives a narrowed context instead of the `Any` bag (F-014), and the docstring prose is trimmed.

Construction is split into open-for-read vs open-for-write (F-011, F-012): seeding and migration become lazy instead of constructor side effects, and the snapshot read-only exemption is declared once. The GUI builds its plane through the new `build_control_plane_from_handles(...)` factory (F-057) — no second SQLite handle set on the same data dir, no silent `plans_dir`/`inspector` defaults, no re-run of first-run seeding. The direct construction the GUI uses today is deliberate (a second connection set is pure risk for a one-window app); the factory keeps the deliberateness and removes the footguns.

## Consequences

- Headless callers (CLI, MCP) have exactly one door into mutations: the `op_*` surface. Anything that bypasses it is a bug, not a shortcut.
- The GUI's rename path stays direct; parity with the plane is enforced by test (F-123), not by construction. If the two ever disagree, the test — not an argument — decides.
- `_require_writable` remains the single choke for write gating; new mutating ops add their gate there or they do not land.
- Read-only plane construction never seeds, migrates, or writes; anything that needs the data dir writable says so at construction.
- `control_plane.py` stays a single file. Readers who want it split should read the minority report first, then the F-001 residue note.

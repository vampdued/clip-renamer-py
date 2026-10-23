# Folders, not projects — headless scope boundary

Status: accepted (council 2026-10-23, Plan A Phase 0) — §2 decided by him 2026-10-23: all six grill answers follow the recommendations ("choose them for me").

## §1 — Decided

Headless consumers (CLI, MCP) plan folders on disk. They cannot open or save `.crproj` project files, and they do not see unsaved GUI edits (`docs/mcp-setup.md`: "MCP plans folders on disk…"). This is a deliberate boundary, not a missing feature: projects are a GUI working-set concept (ADR-0007, ADR-0009) with explicit-save lifecycle, lock files, relink dialogs, and session-scoped undo — none of which have headless equivalents, and inventing them would fork the project's meaning across two implementations.

The cache→codebook→live ordering stays as documented (F-086 residue): headless resolution consults the cache, then the codebook, then live sources, in that order, and the ordering is now written down instead of being emergent.

## §2 — Decided (his answers, 2026-10-23 — all six as recommended)

His 2026-10-19 proposal — a project load/unload feature so the MCP can get/edit/upload a project instead of the per-call instance-targeting complexity — drew a 6-question grill. He asked for the recommended option on each; the resulting seam contract:

1. **Load = session pointer to a data dir**, not a full project snapshot dump. A dumped snapshot is a stale-copy/merge risk the moment the GUI keeps editing.
2. **Coexists with per-call `instance_id`.** Load sets the session default; the param stays as explicit override.
3. **Unload = pointer drop only.** Edits already write through; there is nothing to flush.
4. **Validate on load.** The target must be a real data dir; reuse the ephemeral-root guards.
5. **`project.load` reports live-GUI attachment** — informative, not blocking. The caller deserves to know, not to be refused.
6. **MCP-only.** The CLI keeps `--data-dir`; it already has its scope mechanism.

Round 2 (session state in the stdio server, multi-client loads, feed/snapshot source for loaded state) is unblocked by these answers and is the next design step before implementation.

## Consequences

- §2 answered: ownership code moves are unblocked — plane changes may assume the loaded-project session pointer, and the GUI may expose project state headlessly, per the contract above.
- Round 2 (stdio session state, multi-client loads, feed/snapshot source) is the next design step before `project.load`/`project.unload` implementation.

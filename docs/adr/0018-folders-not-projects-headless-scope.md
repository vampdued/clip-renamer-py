# Folders, not projects — headless scope boundary

Status: proposed (council 2026-10-23, Plan A Phase 0) — decided except §2, which awaits the F-090 grill answers.

## §1 — Decided

Headless consumers (CLI, MCP) plan folders on disk. They cannot open or save `.crproj` project files, and they do not see unsaved GUI edits (`docs/mcp-setup.md`: "MCP plans folders on disk…"). This is a deliberate boundary, not a missing feature: projects are a GUI working-set concept (ADR-0007, ADR-0009) with explicit-save lifecycle, lock files, relink dialogs, and session-scoped undo — none of which have headless equivalents, and inventing them would fork the project's meaning across two implementations.

The cache→codebook→live ordering stays as documented (F-086 residue): headless resolution consults the cache, then the codebook, then live sources, in that order, and the ordering is now written down instead of being emergent.

## §2 — Awaiting the F-090 grill (his answers pending)

His 2026-10-19 proposal — a project load/unload feature so the MCP can get/edit/upload a project instead of the per-call instance-targeting complexity — drew a 6-question grill. The council's precondition (F-090): answer these, or explicitly re-defer with a trigger, and encode the resulting seam contract here before any ownership code moves. The grill's recommendations stand unless he overrules them:

1. **Load = session pointer to a data dir**, not a full project snapshot dump (recommendation: pointer — a dumped snapshot is a stale-copy/merge risk the moment the GUI keeps editing).
2. **Coexists with per-call `instance_id`** (recommendation: load sets the session default; the param stays as explicit override).
3. **Unload = pointer drop only** (recommendation: edits already write through; there is nothing to flush).
4. **Validate on load** (recommendation: the target must be a real data dir; reuse the ephemeral-root guards).
5. **`project.load` reports live-GUI attachment** (recommendation: informative, not blocking — the caller deserves to know, not to be refused).
6. **MCP-only** (recommendation: the CLI keeps `--data-dir`; it already has its scope mechanism).

Round 2 (session state in the stdio server, multi-client loads, feed/snapshot source for loaded state) is gated on these answers.

## Consequences

- Until §2 is answered, no ownership code moves: no plane changes that assume a loaded project, no GUI changes that expose project state headlessly.
- If he re-defers, the deferral names its trigger (e.g. "revisit when MCP needs multi-project workflows"), so it is a decision, not drift.
- If he answers, the answers are encoded here and the seam contract (pointer semantics, validation, attach reporting) becomes the spec for the implementation.
- Either way, §1 stands: folders on disk are the headless unit of work; `.crproj` stays a GUI concept.

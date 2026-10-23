# Data-edit undo routing — three scopes stay

Status: accepted (council 2026-10-23, Plan A Phase 0).

Undo stays three-scoped (council decision D-A3): the session command stack (ADR-0008), the rename-batch undo, and the data-edit undo are separate mechanisms with separate lifetimes, and unifying them would trade three understood behaviors for one surprising one. What was missing was not a unified undo but a documented routing: which edits go through which scope, and what each scope promises.

The routing is now explicit. Movie/enrichment edits: the enrichment coordinator becomes fetch-only and the panel's `editsApplied` keeps the single write path (F-060); `apply_movie` routes through the record+undo path so it is undoable like any other data edit (F-059). `HistoryRepository` keeps its file orchestration — `undo_batch`'s move+rekey+mark sequence is load-bearing atomicity, and relocating it would trade a tested unit for a distributed one (the F-105 relocation was contested and not adopted). Instead the per-item contract is documented in place, with filesystem callables injected so the state-marking seam is testable without a filesystem (F-105 residue).

The cross-seam case is pinned by test, not by prose: MCP data edit → GUI poll → assert Ctrl+Z undoes it (F-119). If the routing ever breaks across the seam, that test — not a bug report — is the first to know.

## Consequences

- New data-edit paths route through the record+undo path or document why they cannot; a write path that bypasses undo is a bug.
- The three undo scopes are never merged. A proposal to unify them must answer what happens to the session boundary and the batch atomicity first.
- `undo_batch` keeps its orchestration in `HistoryRepository`; its per-item contract (move, rekey, mark) is documented where it lives.
- Undo payloads never travel the activity feed (ADR-0015); the feed announces, undo acts.
- F-119 is the contract test for cross-seam undo. It stays green or the seam is broken.

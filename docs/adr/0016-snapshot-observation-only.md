# Snapshot is observation-only

Status: accepted (council 2026-10-23, Plan A Phase 0).

`gui.snapshot` is a read-only observation of GUI state for headless consumers. It never mutates, never plans, never executes — it reports. The snapshot path is the one place where the control plane is explicitly exempt from the read-only construction rules (ADR-0014): serving a snapshot must not seed, migrate, or write, and that exemption is declared once, in one place, rather than scattered as quiet exceptions.

The DB byte-purity assertion currently living in `tests/test_gui_snapshot.py` moves to a transport-level test with a stub provider (F-120): what the test pins is that the transport delivers bytes unchanged, not that any particular database happens to be pure. The snapshot's contract is bytes-in/bytes-out fidelity of the observation, and the test should say exactly that.

Nothing about the snapshot invites a write path later. If a future feature needs headless mutation of GUI-owned state, it goes through the activity feed (ADR-0015) and the op surface (ADR-0014) — the snapshot stays a window, not a door.

## Consequences

- `gui.snapshot` and its transport never gain mutating parameters. A "snapshot with intent" is a new tool, not an extended snapshot.
- The read-only exemption for snapshot serving is declared once at construction; new read paths inherit it instead of re-justifying it.
- The byte-purity test asserts transport fidelity with a stub, so it cannot rot when the database schema evolves.
- Observation and action stay in separate tools, separately gated, separately tested.

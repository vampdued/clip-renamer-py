# Activity feed as the cross-process seam

Status: accepted (council 2026-10-23, Plan A Phase 0).

> Note (2026-11-04): "the GUI skips its own instance's toasts" is imprecise as built — the GUI's own operations do toast (status-bar message) but are skipped for *rescan processing* (own-instance `actor="user"` events are already applied locally); see `docs/mcp-live-gui.md` Phase 2/4. The seam decision stands.

The GUI and the headless actors never call each other. They communicate through the activity feed: the plane emits typed affected-events, the GUI's `_poll_activity_events` (1 s tick) consumes them. This is the seam, and it is the only one — no direct GUI↔MCP or GUI↔CLI calls, in either direction.

Two defects in the seam are fixed by this decision. First, the poll watermark: `_last_activity_id` advances only past events the tick actually processed (F-073). Advancing it past failed ticks is silent data loss — the one live data-loss bug the council found — and it is fixed by per-event watermarking, with the tick split into named handlers so a failure is attributable. Second, the event contract: plane emitters and the GUI dispatch share one typed affected-event schema (dataclass/typed dict, F-010). Untyped dicts across a process boundary are how the three-actors-one-state tangle started; the schema is the pin.

The GUI skips its own instance's toasts (F-083) — it already knows what it did — and the MCP server resolves the instance registry once per call, threading the target through instead of re-resolving per op (F-007). The feed stays best-effort and informational: it is not a transaction log, not an undo source, and not a substitute for reading state. Consumers that need current state read it; the feed tells them *that* something changed, not *what* is true now.

## Consequences

- Every cross-actor notification travels as a typed affected-event through the feed. A new event kind adds its schema or it does not ship.
- The poll watermark is per-event. Any future batching must preserve the invariant: the watermark never passes an unprocessed event.
- The feed never carries undo payloads and never drives mutations directly; undo routing is ADR-0017's business.
- `activity_repo`'s contract is resolved once, in code and docstring — best-effort or may-raise, not both depending on the caller (F-101).
- Own-instance events are consumed silently; cross-instance events are the only ones that surface.

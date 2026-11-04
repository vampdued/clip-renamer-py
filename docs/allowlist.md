# Allowlist (Phase 3 authorize hook)

The dispatcher (`dispatcher.py`) routes every GUI, CLI, and MCP op call
through one funnel: authorize > read-only > confirm. The authorize
hook is driven by an allowlist file in the data directory.

## Safety default — read this first

**Without an allowlist file, the hook passes everything.** Phase 3
changes the funnel, not current behavior: no enforcement change for
existing use until an allowlist is adopted, and adoption is a manual
decision. There is no adoption UI and nothing auto-adopts: the
generator below is called by hand (or by a future admin verb), never
by the dispatcher, the CLI, or the MCP server on first run.

## File

`allowlist.json` in the data directory (same directory as the
databases), written atomically:

```json
{
  "version": 1,
  "entries": [
    {"actor": "cli", "op_id": "clip_edit", "surfaces": ["cli"]},
    {"actor": "mcp", "op_id": "templates", "surfaces": ["mcp"], "effect": "deny"}
  ]
}
```

- An entry permits that actor that op on those surfaces.
- `effect` defaults to `"allow"`. It exists so a read can be
  explicitly denied (see below); the draft's bare allow-list format
  has no deny representation, and this is the minimal extension that
  makes explicit read-deny implementable.
- Actors are closed: `cli`, `mcp`, `user`. `copilot` is a GUI-side
  activity literal, never a dispatcher actor.

## Evaluation rules

- **Mutations:** anything unlisted for that actor/op/surface is
  denied with `authorization_denied`.
- **Reads:** evaluated only when explicitly listed as denied. An
  unlisted read passes — observation ops are the agent's eyes, and
  denying them by default would break the snapshot/screenshot
  workflows the app deliberately supports.
- **Corrupt file:** a present file that fails to parse or validate
  denies ALL calls (mutations and reads) with
  `authorization_denied` until repaired.
- **Absent file:** not adopted — the hook passes everything. (The
  draft's "missing after adoption denies all" cannot be told apart
  from "never adopted" without an adoption marker the draft does not
  specify, so absence is treated as not-adopted rather than bricking
  fresh installs.)

## Adopting the permissive default

```python
from dispatcher import write_default_allowlist

write_default_allowlist(data_dir)  # data dir path or DataDirectory
```

This writes today's behavior exactly: `cli` and `user` may run all
ops; `mcp` may run every op reachable on the MCP surface (all except
GUI-only `codebook_delete` and the masked GUI-only group ops
`undo_data_edit_group` / `redo_data_edit_group`; `undo_data_edit` is
covered by the `undo` verb). After adopting, edit the file to narrow it — and keep a backup:
deleting the file returns the hook to pass-everything.

## Denial delivery

- CLI: stderr JSON `{"error": {"code": ..., "message": ...}}`,
  exit 2 for refusal codes (including `authorization_denied`).
- MCP: JSON error payload plus the target stamp.
- GUI: plain-language messages (see `dispatcher.gui_denial_message`).

Denial messages name the denied operation, never the missing
allowlist entry.

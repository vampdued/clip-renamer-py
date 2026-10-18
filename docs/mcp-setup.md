# MCP setup — Clip Renamer control plane

The Clip Renamer control plane exposes the app's headless modules to AI
agents two ways: a `cli/` command line and a `clip_mcp/` MCP server (stdio,
official `mcp>=2.3.0` `MCPServer`). Both are thin frontends over the same
`control_plane.py` implementation, so they can never disagree on behavior.
No Qt is involved — the control plane imports cleanly without a display.

## What the tools do

| Tool | What it does | Changes state? |
|---|---|---|
| `plan` | Dry-run: builds a Rename Plan for files/dirs as JSON | No — never touches files |
| `execute` | Runs a plan verbatim (from `plan_id` or `plan_file`) | Yes — needs `confirm: true` |
| `undo` | Rolls back a batch by stable id | Yes — needs `confirm: true` |
| `probe` | Media inspection (resolution, duration, HDR class) | No |
| `resolve_actress` | Performer names → Actress Codes (single rulebook) | No |
| `enrich_movie` | TMDB movie lookup, cache-first then network | No (user files untouched) |
| `history` | Lists recorded rename batches, newest first | No |
| `templates` | Lists naming template presets | No |
| `codebook_lookup` | Actress Codebook prefix search | No |
| `codebook_add` | Adds a codebook entry (code must be `HN<number>`/`TMDB<number>`) | Yes — needs `confirm: true` |

## Safety model

- **Plan freely, confirm destructively.** `plan` and all read tools always run.
  `execute`, `undo`, and `codebook_add` refuse without explicit confirmation
  (CLI: `--yes`; MCP: `confirm: true`).
- **Read-only mode.** `--read-only` (CLI) disables every state-changing
  operation entirely — even with confirmation. Hand this mode to an agent you
  don't fully trust yet.
- **Verbatim execution.** `execute` runs the exact plan JSON produced by
  `plan` (via `--plan-id` or `--plan-file`); it never re-derives destinations.
  A preview and its run can never disagree. Restored plans are validated:
  every destination must stay inside its source directory tree, and every
  item must carry a planner-marked status.
- **Shared state.** Both frontends default to the app's real Data Directory
  (same SQLite DBs, Clip Records, history, codebook as the GUI), so the AI
  sees exactly what the user sees. Override with `--data-dir` for testing.
- **Errors are JSON** (`{"error": {"code", "message"}}`), never tracebacks —
  including on `SQLITE_BUSY`.
- **Live GUI view.** Every mutation writes one row to the `activity_events`
  table. A running GUI polls it once a second, shows a toast
  (`[mcp] Renamed 12 file(s)`), and refreshes the History view and Actress
  Manager if open. If the GUI isn't running, events simply accumulate.

## Claude Desktop config

```json
{
  "mcpServers": {
    "clip-renamer": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "C:/path/to/clip-renamer-py",
        "python",
        "-m",
        "clip_mcp"
      ]
    }
  }
}
```

For a zero-risk setup, add `"--read-only"` to `args` — the agent can plan,
probe, resolve, and enrich, but cannot rename, undo, or edit the codebook.

## CLI quick start

```bash
# Dry-run a folder against a preset (saves plan, prints plan_id)
uv run python -m cli plan ./clips --template "Canonical (Default)" --pretty

# Attach a TMDB pick directly (no JSON hand-edits)
uv run python -m cli plan ./clips --movie "Dune" --year "2021"

# Execute the exact plan (confirmation required); --progress streams JSON lines on stderr
uv run python -m cli execute --plan-id <plan_id> --yes --progress

# Undo it again
uv run python -m cli undo --batch-id <id> --yes

# Read-only exploration
uv run python -m cli --read-only resolve-actress "Pooja Hegde"
```

Exit codes: `0` ok · `2` usage/safety refusal · `1` operational failure.

## Notes

- The package is named `clip_mcp` (not `mcp`): a local `mcp/` directory would
  shadow the `mcp` PyPI SDK on `sys.path` and break its imports.
- TMDB network lookups need the token the GUI stores in the OS keyring;
  cache hits work without it.
- `ffprobe`/`ffmpeg` on PATH unlock real media probing; without them, `probe`
  degrades gracefully with warnings.

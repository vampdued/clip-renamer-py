# MCP setup - Clip Renamer control plane

The Clip Renamer control plane exposes the app's headless modules to AI agents two ways: a
`cli/` command line and a `clip_mcp/` MCP server (stdio, official `mcp>=2.3.0` `MCPServer`).
Both are thin frontends over the same `control_plane.py` implementation, so they cannot
disagree on behavior. No Qt is involved; the control plane imports cleanly without a display.

This repository is wired for **OpenCode** and **Google Antigravity** out of the box. The
same `clip-renamer` server also works with Claude Desktop.

## Automated Universal Setup

Clip Renamer includes an automated configuration installer that configures your installed AI agents and IDEs in a single step:

```bash
# Auto-detect and configure all installed AI developer clients:
uv run python -m cli mcp-setup

# Or via clip_mcp install flag:
uv run python -m clip_mcp --install

# Target a specific client (claude, cursor, opencode, antigravity, vscode):
uv run python -m cli mcp-setup --client cursor

# Preview changes without modifying files:
uv run python -m cli mcp-setup --dry-run

# Run connection handshake verification:
uv run python -m cli mcp-setup --verify
```

Supported clients and auto-detected locations:
- **Claude Desktop**: OS AppData / Application Support / config
- **Cursor**: `~/.cursor/mcp.json`
- **Google Antigravity**: `.agents/mcp_config.json`
- **OpenCode**: `opencode.json`
- **VS Code**: `.vscode/mcp.json`

Safety features:
- Automatically creates `.bak` backups before modifying files.
- Strips JSONC comments and trailing commas before parsing.
- Preserves all other configured tools and servers.

## What the tools do

| Tool | What it does | Changes state? |
|---|---|---|
| `working_set.list` | Live GUI table read: in-memory clips, metadata, proposed names, dirty state | No |
| `working_set.update` | Live GUI table update: applies metadata changes with session undo (Ctrl+Z) | No disk/file changes; in-memory GUI only; confirm-gated like other mutations |
| `plan` | Dry-run: builds a Rename Plan for files/dirs as JSON; saves the plan under the Data Directory | No media changes |
| `execute` | Runs a plan verbatim (from `plan_id` or `plan_file`) | Yes - needs `confirm: true` |
| `undo` | Rolls back a batch by stable id | Yes - needs `confirm: true` |
| `probe` | Media inspection (resolution, duration, HDR class) | No |
| `resolve_actress` | Performer names -> Actress Codes (single rulebook) | No |
| `enrich_movie` | TMDB movie lookup, cache-first then network | No user files; may write the TMDB cache |
| `history` | Lists recorded rename batches, newest first | No |
| `templates` | Lists naming template presets | No |
| `codebook_lookup` | Actress Codebook prefix search | No |
| `codebook_add` | Adds a codebook entry (code must be `HN<number>`/`TMDB<number>`) | Yes - needs `confirm: true` |

`plan` also accepts `generate_nfo: true` to plan Kodi `.nfo` generation.

The table above is the introductory subset (original + working-set tools). The full surface is 30 tools: add `instances.list`, `gui.snapshot`, `gui.screenshot`, `tmdb.cache`, `templates.detail`, `settings.read`, `plans.saved`, `clips.list`, `clip.get`, `clip.edit`, `codebook.edit`, `template.edit`, `template.add`, `template.delete`, `clip.enrich`, `clip.publish`, `clip.backfill`, and `redo` (plus `undo` with `kind=batch|data_edit`); see `docs/mcp-live-gui.md` for the live-GUI tools and `docs/mcp-usage-guide.md` for the workflow.

## Safety model

- **Plan freely, confirm destructively.** `plan` and all read tools always run. `execute`,
  `undo`, and `codebook_add` refuse without explicit confirmation (CLI: `--yes`; MCP:
  `confirm: true`).
- **Read-only mode.** `--read-only` (both frontends) blocks all mutations entirely - even with confirmation: `execute`, `undo`, `redo`, `codebook_add`, `codebook.edit`, `template.edit`/`template.add`/`template.delete`, `clip.edit`, `clip.publish`, `clip.backfill` (apply), `clip.enrich` (apply), and `working_set.update`. It is not a true no-write mode: startup
  still initializes the Data Directory and database, `plan` still saves plan JSON, and
  `enrich_movie` may write the TMDB cache. It never changes media files. To register a
  read-only client, append `--read-only` to the command (OpenCode) or `args`
  (Antigravity/Claude Desktop).
- **Verbatim execution.** `execute` runs the exact plan JSON produced by `plan` (via
  `plan_id` or `plan_file`); it never re-derives destinations. A preview and its run cannot
  disagree. Restored plans are validated: every destination must stay inside its source
  directory tree, and every item must carry a planner-marked status.
- **Shared state.** Both frontends default to the app's real Data Directory (same SQLite DBs,
  Clip Records, history, codebook as the GUI), so the AI sees exactly what the user sees.
  Override with `--data-dir` for testing.
- **Errors are JSON** (`{"error": {"code", "message"}, "data_dir": "<path>"}`), never
  tracebacks - including on `SQLITE_BUSY`. Every successful result also echoes the effective
  `data_dir`.
- **Live GUI view.** Every destructive mutation writes one row to the `activity_events`
  table. A running GUI polls it once a second, shows a toast (`[mcp] Renamed 12 file(s)`), and
  refreshes the History view and Actress Manager if open. It does not replace the GUI's
  working set with the agent's files.
- **Folders + Live Working Set.** `plan`/`execute` operate on folders on disk (not `.crproj` files), while `working_set.list` and `working_set.update` inspect and edit a live GUI's in-memory table with session undo (`Ctrl+Z`). A project-aware `--project` flag is a
  separate feature (ADR-0007).

## OpenCode

The repository config at [`opencode.json`](../opencode.json) registers the server:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "clip-renamer": {
        "type": "local",
        "command": ["uv", "run", "--frozen", "python", "-m", "clip_mcp"],
        "cwd": ".",
        "timeout": {
          "startup": 60000
        }
      }
    }
  }
}
```

Verify it from the repository root:

```bash
opencode mcp list
```

In Code Mode, the tools are grouped under `tools["clip-renamer"]` (for example,
`tools["clip-renamer"].plan`). Use the exact path shown in the tool catalog; some versions
normalize it with underscores. With Code Mode disabled, use the normalized names such as
`clip_renamer_plan`. Reload the workspace or restart OpenCode after changing the config.

## Google Antigravity

The workspace config at [`.agents/mcp_config.json`](../.agents/mcp_config.json) is shared by
the Antigravity app, IDE, and CLI:

```json
{
  "mcpServers": {
    "clip-renamer": {
      "command": "uv",
      "args": ["run", "--frozen", "python", "-m", "clip_mcp"],
      "cwd": "."
    }
  }
}
```

Use **MCP Servers -> Manage MCP Servers** in the agent panel and refresh. Antigravity treats
new MCP tools as **Ask** by default; approve each tool as needed. In the Antigravity CLI, run
`/mcp` to inspect the connection.

A workspace config is the portable default. If your Antigravity CLI does not show the
workspace server, copy the same entry into the global config at
`~/.gemini/config/mcp_config.json` and set `cwd` to an absolute path to this repository.

## The shared skill

[`.agents/skills/clip-renamer-mcp/SKILL.md`](../.agents/skills/clip-renamer-mcp/SKILL.md) is a
single Agent Skill used by both OpenCode and Antigravity. It teaches the agent to:

1. Plan first.
2. Show the human the full plan.
3. Wait for explicit approval of that plan.
4. Call `execute` with `confirm: true` only after approval.
5. Report the batch id and offer `undo`.

Workspace `.agents/skills/` is the common discovery path: OpenCode supports it as a project
compatibility source, Antigravity defaults to it, and it is not ignored by this repository's
`.gitignore`. Do not move the skill to `.opencode/skills/`; that directory is ignored here.

Invoke the skill by name (or use the client's slash-command menu) when asking for a rename.

## Claude Desktop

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

For a zero-risk-to-media setup, add `"--read-only"` to `args` - the agent can plan, probe,
resolve, and enrich, but cannot rename, undo, or edit the codebook.

## CLI quick start

```bash
# Dry-run a folder against a preset (saves the plan, prints plan_id)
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

Exit codes: `0` = ok, `2` = usage/safety refusal, `1` = operational failure.

## Troubleshooting

- **Server not listed:** validate the JSON, run `opencode mcp list`, and reload the client.
  In Antigravity, use the MCP Servers panel and refresh.
- **`uv` not found:** ensure `uv` is on the client's `PATH`, or use its absolute path in the
  `command` field.
- **First start is slow:** `uv run --frozen` may need to sync the environment. The OpenCode
  config allows 60 seconds for startup; increase the timeout if needed.
- **`read_only` errors:** the server was started with `--read-only`; remove the flag and
  restart the client to enable mutations.
- **Plan succeeded but files did not change:** `plan` is a dry run. Review the plan, then call
  `execute` with `confirm: true`.

## Notes

- The package is named `clip_mcp` (not `mcp`): a local `mcp/` directory would shadow the
  `mcp` PyPI SDK on `sys.path` and break its imports.
- TMDB network lookups need the token the GUI stores in the OS keyring, or the Worker gateway;
  cache hits work without it.
- `ffprobe`/`ffmpeg` on PATH unlock real media probing; without them, `probe` degrades
  gracefully with warnings.

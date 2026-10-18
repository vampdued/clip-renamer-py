# MCP usage guide — Clip Renamer control plane

How an AI agent uses the Clip Renamer MCP server (or the CLI) to do the
boring rename work, with the human approving the destructive step — and
watching it happen live in the GUI.

Both frontends (`clip_mcp/` MCP server, `cli/` command line) are thin
wrappers over the same `control_plane.py` — same tools, same safety model,
same JSON. No Qt anywhere.

## The recommended agent loop

This is the workflow the tools were designed for:

```
1. probe / plan      → agent sees the files (dry-run, free)
2. enrich_movie      → agent searches TMDB, picks the movie
3. resolve_actress   → agent resolves performer names → Actress Codes
4. plan --movie      → agent builds the Rename Plan JSON with movie + heroines
5. HUMAN REVIEWS     → the user reads the plan (dst names, counts, collisions)
6. execute           → agent runs the exact plan, ONLY with confirm: true
7. history / undo    → audit trail; undo by batch id if something was wrong
```

Steps 1–4 are read-only and need no approval. Step 6 is destructive and
**refuses without explicit confirmation** (MCP: `confirm: true`; CLI: `--yes`).
Design your agent prompts so the agent always shows the plan and waits for
the human before calling `execute`.

**Live in the GUI:** every mutation is recorded in the `activity_events`
table. If the GUI is running, it polls once a second and shows a toast like
`[mcp] Renamed 12 file(s)`, and refreshes the History view and Actress
Manager when open — so you watch the agent work without switching windows.

## Tool reference

All tools return JSON strings. Errors are always
`{"error": {"code": "<code>", "message": "<text>"}}` — never tracebacks.

### `plan` — dry-run a rename (free, safe)

```json
{
  "files": ["D:/clips/batch-07"],
  "template": "Canonical (Default)",
  "probe": true,
  "heroines": ["HN37"],
  "movie": "Dune",
  "year": "2021",
  "scene": "Scene",
  "source": "NF",
  "recursive": false,
  "collision": "skip"
}
```

`movie`/`year` override the parsed title on every video — this is how the
`enrich_movie` pick flows directly into the plan. Returns a plan object and
**saves it** under `<data-dir>/plans/`:

```json
{
  "plan_id": "a3f9c1e2b4d6",
  "created_at": "2026-10-18T...",
  "template": "Canonical (Default)",
  "template_pattern": "...",
  "collision_strategy": "skip",
  "generate_nfo": false,
  "items": [
    {
      "src": "D:/clips/batch-07/clip01.mp4",
      "dst": "D:/clips/batch-07/Dune.2021.2160p.NF.HDR.HN37.Scene.mp4",
      "status": "will-rename",
      "original_name": "clip01.mp4",
      "proposed_name": "Dune.2021.2160p.NF.HDR.HN37.Scene.mp4",
      "movie": "Dune",
      "year": "2021",
      "heroines": ["HN37"],
      "scene_tag": "Scene",
      "source": "NF",
      "resolution": "2160p",
      "media_format": "HDR",
      "ext": ".mp4"
    }
  ],
  "counts": {"total": 1, "will_rename": 1, "unchanged": 0, "exists": 0, "duplicate": 0}
}
```

Item `status` is one of the planner-marked values (`will-rename`,
`unchanged`, `exists`, `will-rename, duplicate-name`).

### `execute` — run a plan verbatim (confirm-gated)

```json
{"plan_id": "a3f9c1e2b4d6", "confirm": true}
```

or `{"plan_file": "path/to/plan.json", "confirm": true}`. Without
`confirm: true` it refuses with a `confirmation_required` error and touches
nothing. Returns per-file results plus the stable `batch_id` for `history`
and `undo`. Reports per-file progress over the MCP progress channel; the CLI
`--progress` flag streams `{"progress": {...}}` JSON lines on stderr.

Restored plans are validated before anything runs: every destination must
stay inside its source directory tree, and every item must carry a
planner-marked status — a hand-edited plan can't smuggle in new moves.

### `undo` — roll back a batch (confirm-gated)

```json
{"batch_id": 12, "confirm": true}
```

Renames the files back and marks the batch undone in history.

### `probe` — media inspection (free, safe)

```json
{"files": ["D:/clips/batch-07"], "recursive": false}
```

Resolution, duration, codec, HDR class per file. Needs `ffprobe`/`ffmpeg` on
PATH for real data; degrades gracefully with warnings otherwise.

### `resolve_actress` — names → Actress Codes (free, safe)

```json
{"names": ["Pooja Hegde", "some new name"]}
```

Single rulebook (TMDB cache → codebook → fuzzy ≥ 0.75). Unresolved names
come back with the fallback code so the agent can ask the human or add them
via `codebook_add`.

### `enrich_movie` — TMDB movie lookup (free, safe)

```json
{"query": "Dune", "year": "2021", "limit": 5}
```

Cache-first, then network. Saves the top hit to the movie cache. TMDB
network lookups need the token the GUI stores in the OS keyring; cache hits
work without it. No user files are touched. Feed the chosen title/year into
`plan`'s `movie`/`year` parameters.

### `history` — list rename batches (free, safe)

```json
{"limit": 20}
```

Newest first: batch id, timestamp, file count, undone status.

### `templates` — list naming presets (free, safe)

Returns the preset profiles and their patterns. Apply one with
`plan`'s `template` parameter.

### `codebook_lookup` / `codebook_add`

`codebook_lookup`: prefix search over the Actress Codebook.
`codebook_add`: inserts an entry — **confirm-gated** like `execute`, and the
code must match `HN<number>` or `TMDB<number>`.

## Safety model (the short version)

| | No confirmation | With confirmation | `--read-only` mode |
|---|---|---|---|
| plan, probe, resolve, enrich, history, templates, lookup | ✅ runs | ✅ runs | ✅ runs |
| execute, undo, codebook_add | ❌ refuses, touches nothing | ✅ runs | ❌ refuses, touches nothing |

- `execute` runs the **exact** plan from `plan` (by `plan_id` or `plan_file`);
  it never re-derives destinations. Preview and run cannot disagree.
- Everything shares the app's real Data Directory by default — the agent sees
  exactly what the GUI sees. `--data-dir` overrides it for testing.
- CLI exit codes: `0` ok · `2` usage/safety refusal · `1` failure.

## Wiring it up

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "clip-renamer": {
      "command": "uv",
      "args": ["run", "--directory", "C:/path/to/clip-renamer-py",
               "python", "-m", "clip_mcp"]
    }
  }
}
```

Zero-risk variant: add `"--read-only"` to `args` — the agent can plan, probe,
resolve, and enrich, but can never rename, undo, or edit the codebook.

CLI equivalent of the whole loop:

```bash
uv run python -m cli plan ./clips --template "Canonical (Default)" --probe --pretty
uv run python -m cli enrich-movie --query "Dune" --year 2021
uv run python -m cli resolve-actress "Pooja Hegde"
uv run python -m cli plan ./clips --movie "Dune" --year "2021" --heroines "HN37"
uv run python -m cli execute --plan-id <plan_id> --yes --progress
uv run python -m cli history --limit 5
```

See `docs/mcp-setup.md` for setup notes and `tests/test_cli.py` /
`tests/test_mcp.py` / `tests/test_activity_events.py` for executable examples
of every tool, including the safety refusals.

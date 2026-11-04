# MCP usage guide - Clip Renamer control plane

How an AI agent uses the Clip Renamer MCP server (or the CLI) to do the boring rename work,
with the human approving the destructive step - and watching it happen live in the GUI.

Both frontends (`clip_mcp/` MCP server, `cli/` command line) are thin wrappers over the same
`control_plane.py` - same operations, same safety model, same JSON. No Qt anywhere. See
[`docs/mcp-setup.md`](mcp-setup.md) for client configuration and the shared skill.

## The recommended agent loop

```text
1. probe / plan      -> agent sees the files (dry-run, free)
2. enrich_movie      -> agent searches TMDB, picks the movie
3. resolve_actress   -> agent resolves performer names -> Actress Codes
4. plan --movie      -> agent builds the Rename Plan JSON with movie + heroines
5. HUMAN REVIEWS     -> the user reads the plan (dst names, counts, collisions)
6. execute           -> agent runs the exact plan, ONLY with confirm: true
7. history / undo    -> audit trail; undo by batch id if something was wrong
```

Steps 1-4 do not change media files and need no approval. Step 6 is destructive and
**refuses without explicit confirmation** (MCP: `confirm: true`; CLI: `--yes`). Design your
agent prompts so the agent always shows the plan and waits for the human before calling
`execute`.

For metadata repair on existing Clip Records, use `clip.enrich` instead of rebuilding a
Rename Plan: show its read-only proposals, then call it again with `apply: true` and the
human's approval. It updates records only and never touches the media file. See
[`clip.enrich`](#clipenrich---record-only-metadata-enrichment-proposal-first) below.

The shared skill
[`.agents/skills/clip-renamer-mcp/SKILL.md`](../.agents/skills/clip-renamer-mcp/SKILL.md)
encodes this loop for both OpenCode and Antigravity. Load it when doing Clip Renamer work.

**Live in the GUI:** every destructive mutation is recorded in the `activity_events` table.
If the GUI is running, it polls once a second and shows a toast like
`[mcp] Renamed 12 file(s)`, and refreshes the History view and Actress Manager when open - so
you watch the agent work without switching windows. The GUI does not adopt the agent's files
into its working set.

## Tool reference

All tools return JSON strings. Every result - success or error - echoes the effective
target it operated on: `data_dir` (the directory the call actually ran against, so a call
that silently landed on the wrong Data Directory is visible immediately) and `instance_id`
(the live GUI instance the call targeted, or `null` when the call was not instance-targeted -
the server process is not itself a registered instance). Errors are always
`{"error": {"code": "<code>", "message": "<text>"}, "data_dir": "<path>", "instance_id": "<targeted instance id, or null>"}` - never tracebacks.

### `plan` - dry-run a rename (free, safe for media)

```json
{
  "files": ["D:/clips/batch-07"],
  "template": "Canonical (Default)",
  "probe": true,
  "heroines": ["HN37"],
  "movie": "Dune",
  "year": "2021",
  "scene": "Scene",
  "source": "WEB-DL",
  "recursive": false,
  "collision": "skip",
  "generate_nfo": true
}
```

`movie`/`year` override the parsed title on every video - this is how the `enrich_movie` pick
flows directly into the plan. `generate_nfo` plans Kodi `.nfo` generation.

The plan is **saved** under `<data-dir>/plans/`:

```json
{
  "plan_id": "a3f9c1e2b4d6",
  "created_at": "2026-10-18T...",
  "template": "Canonical (Default)",
  "template_pattern": "...",
  "collision_strategy": "skip",
  "generate_nfo": true,
  "items": [
    {
      "src": "D:/clips/batch-07/clip01.mp4",
      "dst": "D:/clips/batch-07/Dune.2021.2160p.WEB-DL.HDR.HN37.Scene.mp4",
      "status": "will-rename",
      "original_name": "clip01.mp4",
      "proposed_name": "Dune.2021.2160p.WEB-DL.HDR.HN37.Scene.mp4",
      "movie": "Dune",
      "year": "2021",
      "heroines": ["HN37"],
      "scene_tag": "Scene",
      "source": "WEB-DL",
      "resolution": "2160p",
      "media_format": "HDR",
      "ext": ".mp4"
    }
  ],
  "counts": {
    "total": 1,
    "will_rename": 1,
    "unchanged": 0,
    "exists": 0,
    "missing": 0,
    "duplicate": 0
  }
}
```

Item `status` is one of the planner-marked values (`will-rename`, `unchanged`, `exists`,
`missing`, `will-rename, duplicate-name`, `exists, duplicate-name`).

### `execute` - run a plan verbatim (confirm-gated)

```json
{"plan_id": "a3f9c1e2b4d6", "confirm": true}
```

or `{"plan_file": "path/to/plan.json", "confirm": true}`. Without `confirm: true` it refuses
with a `confirmation_required` error and touches nothing. Returns per-file results plus the
stable `batch_id` for `history` and `undo`. `operations` reports every considered item with
its outcome - `renamed`, `error`, `skipped` (with a `reason`), or `cancelled` - so a skipped
collision is never invisible. Each record carries `src`, `dst`, `original_name`, `new_name`,
and `status`; the remaining fields depend on the status:

| status | `dst` | extra fields |
| --- | --- | --- |
| `renamed` | applied destination | `nfo_path` (may be null) |
| `error` | `""` - the move did not happen | `error` (message) |
| `skipped` | proposed destination, never applied | `reason` |
| `cancelled` | proposed destination, never applied | `reason` (`batch cancelled`) |

Reports per-file progress over the MCP progress
channel; the CLI `--progress` flag streams `{"progress": {...}}` JSON lines on stderr.

Restored plans are validated before anything runs: every destination must stay inside its
source directory tree, and every item must carry a planner-marked status - a hand-edited plan
cannot escape the source tree or invent a status.

### `undo` - roll back a batch (confirm-gated)

```json
{"batch_id": 12, "confirm": true}
```

Renames the files back and marks the batch undone in history.

With `kind: "data_edit"` (CLI `--kind data_edit`) it undoes one captured data edit by id, stack-ordered per record (undo the newer edit first); `kind` omitted with an id present in both tables raises `ambiguous`. Bulk data edits undo as one History step via their `undo_group_id` group (GUI History dialog only; there is no headless group verb). `redo` is the companion for data edits.

### `probe` - media inspection (free, safe)

```json
{"files": ["D:/clips/batch-07"], "recursive": false}
```

Resolution, duration, codec, HDR class per file. Needs `ffprobe`/`ffmpeg` on PATH for real
data; degrades gracefully with warnings otherwise.

### `resolve_actress` - names -> Actress Codes (free, safe)

```json
{"names": ["Pooja Hegde", "some new name"]}
```

Single rulebook (TMDB cache -> codebook -> fuzzy >= 0.75). Unresolved names come back with
`"code": null` so the agent can ask the human or add them via `codebook_add`.

### `enrich_movie` - TMDB movie lookup (free, safe for user files)

```json
{"query": "Dune", "year": "2021", "limit": 5}
```

Cache-first, then network. Saves the top hit to the movie cache. TMDB network lookups need the
token the GUI stores in the OS keyring, or the Worker gateway; cache hits work without it. No
user files are touched. Feed the chosen title/year into `plan`'s `movie`/`year` parameters.

### `history` - list rename batches (free, safe)

```json
{"limit": 20}
```

Newest first: batch id, timestamp, file count, undone status.

### `working_set.list` / `working_set.update` - Live Desktop GUI Copilot

When running Clip Renamer side-by-side with an agent, the agent can inspect and enrich the user's active table working set in real time without touching files on disk or waiting for manual saves:

- **Single-Instance Exclusivity**: Each data directory allows only one running GUI instance. Secondary launches automatically focus the primary window.
- **`working_set.list`**: Returns the list of clips loaded in the GUI table, their parsed fields, proposed filenames, and project dirty state.
- **`working_set.update`**: Pushes in-memory metadata updates (`movie`, `year`, `heroines`, `source`, `scene`, `tmdb_movie_id`) directly to the GUI table, immediately regenerating filename previews.
- **Human Session Undo**: Every update batch is pushed onto the GUI session undo stack — the human user can press `Ctrl+Z` (or Edit -> Undo) in the window to revert the copilot's changes instantly.
- **Confirmation:** `working_set.update` is confirm-gated (`confirm: true` / `--yes`) and refused in `--read-only` mode, like other mutations — it no longer bypasses GUI-side confirms.
- **Focus Protection**: If `preserve_focused=true` (the default) and the human user is actively typing in a field in the inspector panel, the copilot skips that clip and reports it in `preserved_conflicts`.
- **Modal Safety**: If a modal dialog is open (e.g. Actress Hub or Settings), the GUI returns `gui_busy`.

#### Example `working_set.list` invocation:
```json
{}
```
Response:
```json
{
  "instance_id": "4242-1700000000",
  "project_path": "C:/videos/my_project.crproj",
  "is_dirty": false,
  "total_count": 1,
  "clips": [
    {
      "row_index": 0,
      "path": "C:/videos/Varisu.2023.1080p.mp4",
      "clip_id": "cr_1234567890",
      "movie": "Varisu",
      "year": "2023",
      "heroines": ["Rashmika Mandanna"],
      "source": "WEB-DL",
      "format": "AVC",
      "resolution": "1080p",
      "scene": "",
      "proposed_name": "Varisu.2023.1080p.WEB-DL.AVC.RM0.cr_1234567890.mp4"
    }
  ]
}
```

#### Example `working_set.update` invocation:
```json
{
  "updates": [
    {
      "clip_id": "cr_1234567890",
      "scene": "Opening",
      "source": "BDREMUX"
    }
  ],
  "preserve_focused": true
}
```
Response:
```json
{
  "status": "success",
  "updated_count": 1,
  "preserved_conflicts": [],
  "unmatched_items": [],
  "undo_available": true
}
```

### `clips.list` / `clip.get` - clip identity (free, safe)

Clip Records carry an immutable **Clip ID** (`cr_` plus ten lowercase Crockford Base32
characters) minted the first time a clip is recorded. The ID survives renames: a move
rekeys the same row instead of inserting a second one. It is the join key for the future
V.FaP library and for agents that must not parse a filename.

```json
{"path_filter": "D:/clips", "limit": 50, "offset": 0}
```

`clips.list` returns `clips` with `clip_id`, `path`, `original_path`, `filename`, movie/cast
metadata, `size_bytes`, `mtime`, and the integer `revision` used by `clip.edit`. It is
read-only, pageable, and works in `--read-only` mode.

```json
{"clip_id": "cr_7k3m2q9xrt"}
```

or `{"path": "D:/clips/Dune.2021.2160p.NF.HDR.Scene.cr_7k3m2q9xrt.mkv"}`. Exactly one of
`clip_id` or `path` is required; an ID lookup is a direct unique-key query and never parses
the path. Both tools accept `instance_id` to target a live GUI instance's Data Directory.
CLI equivalents: `clip list --path-filter ...` and `clip get --clip-id ...` / `clip get --path ...`.

### `clip.enrich` - record-only metadata enrichment (proposal first)

Builds one or more proposals from TMDB and the media probe, then - only when explicitly
told - commits the accepted fields to Clip Records. It **never renames, moves, or deletes a
media file**; the filename is not a writable field. The primitive is batch-first: pass a
`targets` list, or address one clip with exactly one of `src`, `record_id`, or `clip_id`.

```json
{
  "targets": [
    {
      "src": "D:/clips/clip.mp4",
      "query": "Dune",
      "year": "2021",
      "media_type": "movie",
      "overrides": {"source": "WEB-DL", "scene": "Scene"}
    }
  ]
}
```

A proposal is read-only by default:

```json
{
  "applied": false,
  "count": 1,
  "proposals": [
    {
      "status": "ready",
      "record_revision": 3,
      "fields": [
        {"field": "title", "current": "Old", "proposed": "Dune", "source": "tmdb", "accepted": true, "reason": "fills the empty value from tmdb"}
      ],
      "accepted_fields": ["title"],
      "candidates": [],
      "warnings": []
    }
  ]
}
```

`status` is `ready`, `ambiguous`, `no_match`, `invalid`, or `missing`. Only exact/unique TMDB
matches or an explicit `tmdb_id` auto-select; an ambiguous or missing match returns candidates
and writes nothing. Each field's `source` (`tmdb`, `probe`, or `override`) is transient
provenance, not a stored column.

TMDB supplies title, year, cast, `tmdb_movie_id`, `media_type`, and the derived
`content_type`; the probe supplies resolution, media format, and duration. A non-empty
existing value is treated as manual and preserved unless an explicit `overrides` entry
replaces it. `source`/`scene` are only written from an override - never guessed.

Apply is a separate, confirmation-gated mutation:

```json
{"clip_id": "cr_7k3m2q9xrt", "overrides": {"source": "WEB-DL"}, "apply": true, "confirm": true}
```

Each item is revision-checked against the exact `record_revision` from proposal time. A stale,
conflicting, unknown-revision, ambiguous, or invalid item writes nothing; the batch is
best-effort, so one refusal does not block the other clips. Successful items commit through
`clip.edit`, so they keep its data-edit undo record and activity event. Omitting `apply` is
free; `apply: true` without `confirm: true` is refused.

There is deliberately **no refresh tool**. The Clip Record is canonical; a saved project or
crash-recovery sidecar is reconciled by the GUI, where the user can explicitly choose
**Refresh from records** for stale rows.

CLI: `clip enrich --src ... --override source=WEB-DL` proposes,
`clip enrich --src ... --apply --yes` applies, and `clip-enrich` is an equivalent top-level
alias. Batch CLI uses `--targets-file targets.json`.

### `clip.publish` - publish to the V.FaP library (confirm-gated, best-effort)

Projects one Clip Record (or every record with `all_clips: true`) into V.FaP's
`catalogue.sqlite`: one title and one scene carrying the Clip ID, idempotently. A legacy
scene (same path, no ID yet) adopts the ID; a path already carrying a *different* Clip ID is
skipped and reported, never merged. The full projection also upserts the cast (TMDB person
ID first, then name), replaces the scene's Clip Cast Assignment, writes or updates the TMDB
movie link when a movie ID is known (no scene link is ever deleted), marks same-file copies
`duplicate_pending` against the oldest scene, and tracks `missing_since`. Omit
`library_path` and the publish is a no-op.

```json
{"clip_id": "cr_7k3m2q9xrt", "library_path": "D:/v-fap/data/catalogue.sqlite", "confirm": true}
```

```json
{"all_clips": true, "library_path": "D:/v-fap/data/catalogue.sqlite", "confirm": true}
```

`all_clips` returns a summary (`total`, `published`, `conflicts`, `errors`) plus a
per-record `results` list. A failed publish is recorded in the activity feed and returned as
`{"published": false, "reason": "error", ...}` — it never raises, so it can never fail a
rename. CLI equivalents: `clip publish --clip-id ... --library ... --yes` and
`clip publish --all --library ... --yes`.

### `clip.backfill` - mint missing Clip IDs (dry-run by default)

The dry-run reports `to_mint`, `to_rename` (including preview filenames for records without
an ID), and `to_publish` without changing anything. With `apply: true` and `confirm: true` it
mints IDs only where missing (an existing ID is never re-minted), optionally renames files so
the filename carries the ID, and optionally publishes each record. Rename and publish are
idempotent; publishing is best-effort per record.

```json
{"apply": false}
```

```json
{"apply": true, "rename": true, "publish": true, "library_path": "D:/v-fap/data/catalogue.sqlite", "confirm": true}
```

CLI equivalent: `clip backfill` (dry-run) or `clip backfill --apply --yes`.

### `templates` - list naming presets (free, safe)

Returns the preset profiles and their patterns. Apply one with `plan`'s `template` parameter.

### `codebook_lookup` / `codebook_add`

`codebook_lookup`: prefix search over the Actress Codebook.
`codebook_add`: inserts an entry - **confirm-gated** like `execute`, and the code must match
`HN<number>` or `TMDB<number>`.

## Safety model (the short version)

| | No confirmation | With confirmation | `--read-only` mode |
|---|---|---|---|
| plan, probe, resolve, enrich, history, templates, lookup, clips.list, clip.get, clip.enrich (proposal) | runs | runs | runs |
| execute, undo, redo, codebook_add, codebook.edit, template.edit, template.add, template.delete, clip.edit, clip.publish, clip.backfill (apply), clip.enrich (apply), working_set.update | refuses, touches nothing | runs | refuses, touches nothing |

- `execute` runs the **exact** plan from `plan` (by `plan_id` or `plan_file`); it never
  re-derives destinations. Preview and run cannot disagree.
- `plan` does not change media files, but it does save a plan JSON under the Data Directory.
- `--read-only` blocks destructive operations, but it still initializes the Data Directory,
  saves plan JSON, and may write the TMDB cache. It is not a no-write mode.
- Everything shares the app's real Data Directory by default - the agent sees exactly what
  the GUI sees. `--data-dir` overrides it for testing.
- MCP works on folders on disk. It cannot open a `.crproj` project or see unsaved GUI edits.
- CLI exit codes: `0` = ok, `2` = usage/safety refusal, `1` = failure.

## Wiring it up

Client configuration lives in [`docs/mcp-setup.md`](mcp-setup.md). The repository includes:

- `opencode.json` for OpenCode;
- `.agents/mcp_config.json` for Google Antigravity (workspace scope);
- `.agents/skills/clip-renamer-mcp/SKILL.md` for both clients.

The same server also works with Claude Desktop using the `mcpServers` snippet in the setup
guide.

## CLI equivalent of the whole loop

```bash
uv run python -m cli plan ./clips --template "Canonical (Default)" --probe --pretty
uv run python -m cli enrich-movie --query "Dune" --year 2021
uv run python -m cli resolve-actress "Pooja Hegde"
uv run python -m cli plan ./clips --movie "Dune" --year "2021" --heroines "HN37" --nfo
uv run python -m cli execute --plan-id <plan_id> --yes --progress
uv run python -m cli history --limit 5
uv run python -m cli clip publish --all --library "D:/v-fap/data/catalogue.sqlite" --yes
uv run python -m cli clip backfill --apply --rename --publish --library "D:/v-fap/data/catalogue.sqlite" --yes
```

See `docs/mcp-setup.md` for setup notes and `tests/test_cli.py` / `tests/test_mcp.py` /
`tests/test_activity_events.py` for executable examples of every tool, including the safety
refusals.

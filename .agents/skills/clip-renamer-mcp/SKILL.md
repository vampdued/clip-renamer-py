---
name: clip-renamer-mcp
description: Use Clip Renamer's MCP server to plan, review, execute, and undo media renames, inspect media, enrich movies, resolve performer codes, and inspect rename history. Use when the user asks to rename video clips or work with Clip Renamer data through MCP.
---

# Clip Renamer MCP

Use the `clip-renamer` MCP server for headless Clip Renamer work. The server is a thin
frontend over `control_plane.py`; it shares the app's real Data Directory unless the server
was started with `--data-dir`.

## Before using a tool

- In OpenCode Code Mode, the server is grouped as `tools["clip-renamer"]` (for example,
  `tools["clip-renamer"].plan`). Some versions normalize the path; use the exact path shown
  in the tool catalog. With Code Mode disabled, use the normalized names such as
  `clip_renamer_plan`.
- In Antigravity, open the MCP Servers panel (or run `/mcp` in the CLI) and confirm
  `clip-renamer` is connected. Its tools are listed under that server.
- If the server is missing, check `opencode mcp list` (OpenCode) or the Antigravity MCP
  panel, then reload the client. Confirm `uv` is on `PATH`.
- If a tool returns a `read_only` error, the server was started with `--read-only`. Stop and
  tell the user; do not try to work around it.

## Safety contract

These rules are not optional:

1. **Plan first.** Use `plan` to produce a Rename Plan. Do not rename files directly.
2. **Show the plan to the human.** Include the file count, every `src -> dst`, the status of
   each item, collisions, and duplicate-name cases.
3. **Wait for explicit approval of that plan.** A general request such as "clean up this
   folder" is not approval to execute a specific plan.
4. **Only then call `execute`** with `confirm: true`. Never set `confirm` before the human
   has approved the exact plan.
5. `undo`, `codebook_add`, `clip.publish`, `clip.backfill` with `apply: true`, `clip.enrich`
   with `apply: true`, and the revision-checked `clip.edit`/`codebook.edit`/`template.edit`/
   `template.add` tools also change state. Ask before calling any of them.
6. If the plan is wrong, revise it with another `plan` call. Do not hand-edit a plan file
   unless the user explicitly asks you to and you can validate the result.

`plan` saves a plan JSON under the Data Directory. That is not a media-file change, and it
is how `execute` can address the plan by `plan_id`.

## Recommended loop

1. **Probe** when media facts are needed:
   `probe(files=["D:/clips/batch-07"], recursive=false)`
2. **Enrich the movie** when the title or year is missing:
   `enrich_movie(query="Dune", year="2021", limit=5)`
   If it returns a `no_token` error, ask the user to set the TMDB token in the GUI or Worker.
3. **Resolve performers** to Actress Codes:
   `resolve_actress(names=["Pooja Hegde"])`
   Use the returned `code` values in the plan's `heroines` list. Unresolved names return
   `code: null`; ask the user or use `codebook_add` only with approval.
4. **Plan** the batch:
   `plan(files=["D:/clips/batch-07"], template="Canonical (Default)", probe=true, movie="Dune", year="2021", heroines=["HN37"], generate_nfo=true)`
5. **Review** the returned plan with the human.
6. **Execute** the approved plan:
   `execute(plan_id="a3f9c1e2b4d6", confirm=true)`
7. **Report** `batch_id`, `renamed`, `skipped`, the error count, and any collisions. Offer
   `undo(batch_id=..., confirm=true)` if the user wants to roll it back.

## Reading a plan

- `counts.total`, `counts.will_rename`, `counts.unchanged`, `counts.exists`,
  `counts.missing`, and `counts.duplicate` are the quick summary.
- Each item has a `status`: `will-rename`, `unchanged`, `exists`, `missing`, or one of the
  duplicate-name variants. Surface anything that is not `will-rename` or `unchanged`.
- The plan is verbatim input to `execute`; destinations are not re-derived at execution time.
- `generate_nfo: true` plans Kodi `.nfo` generation. It is supported by the MCP `plan` tool.

## Tool map

| Tool | Purpose | Confirmation |
|---|---|---|
| `plan` | Build a Rename Plan; saves plan JSON | No |
| `execute` | Run an approved plan verbatim | `confirm: true` |
| `undo` | Roll back a batch by `batch_id` | `confirm: true` |
| `probe` | Inspect resolution, duration, HDR class | No |
| `resolve_actress` | Names -> Actress Codes | No |
| `enrich_movie` | TMDB lookup, cache-first | No |
| `history` | List recorded rename batches | No |
| `templates` | List naming presets | No |
| `codebook_lookup` | Prefix search the Actress Codebook | No |
| `codebook_add` | Add an Actress Codebook entry | `confirm: true` |
| `clip.edit` | Edit Clip Record metadata, revision-checked | `confirm: true` |
| `clip.enrich` | Record-only TMDB + probe enrichment; proposals by default | `confirm: true` to apply |
| `clip.publish` | Publish one Clip Record (or all with `all_clips`) to the V.FaP library catalogue (idempotent, best-effort) | `confirm: true` |
| `clip.backfill` | Mint missing Clip IDs; dry-run by default; optionally rename and publish | `confirm: true` to apply |

## Gotchas

- `--read-only` blocks `execute`, `undo`, `codebook_add`, `clip.edit`, `clip.publish`,
  `clip.backfill` with `apply: true`, and `clip.enrich` with `apply: true`, but it still
  initializes the Data Directory, saves plan JSON, and may write the TMDB cache. It is not a
  no-write mode.
- MCP works on folders on disk. It does not open the GUI's `.crproj` project or see unsaved
  GUI edits. Do not assume the GUI's current table is the source of truth.
- `clip.enrich` is record-only. Proposals are free and write nothing; applying needs
  `confirm: true` and an exact revision. There is no refresh tool - project/recovery
  reconciliation and **Refresh from records** belong to the GUI.
- `enrich_movie` is cache-first. A cache hit works without a TMDB token; a network lookup
  needs the token stored by the GUI or the Worker gateway.
- `plan` accepts `collision` values `skip`, `suffix`, and `overwrite`. Do not use `ask`:
  it is interactive and is not available to the control plane.
- `codebook_add` requires an `HN<number>` or `TMDB<number>` code.

## References

- `docs/mcp-setup.md` - client configuration and safety notes.
- `docs/mcp-usage-guide.md` - full tool examples and JSON shapes.

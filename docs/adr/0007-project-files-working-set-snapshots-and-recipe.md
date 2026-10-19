# Project Files — working-set snapshots with a recipe

Status: accepted

The application has no unit of durable work between "a Clip Record" and "the whole database". A session's working set — the clips staged for the next batch, their edited metadata, the active naming template, the collision strategy, the NFO flag — lives only in the table, and quitting the window discards it. Re-running the same workflow means re-adding the same files and re-entering the same decisions. The rename plan itself is deliberately ephemeral (it is derived state); what needs to survive a session is the *input* to planning.

We decided that a **Project** is a JSON file (`.crproj`) holding the working set plus the **Recipe**: `schema_version`, `app_version`, `saved_at`, `recipe` (template preset and pattern, collision strategy, NFO generation, include-media-format), `view` (filter text, sort column and order), and `clips[]` (absolute `path`, stored `file_size`, movie/year/source/scene tag, heroines, the probed media-info subset, thumbnail path). Writes are atomic (`.tmp` → `os.replace`), and a `schema_version` newer than the build understands is refused rather than guessed at. Durable artefacts — databases, thumbnails, settings, logs — stay in the Data Directory and are never copied into a project, so projects stay small, diffable, and safe to hand around.

Projects are explicit: *Save Project As…* names one, *Open Project…* loads one, and the last five live in the menu. Alongside them a **Scratch Session** (`projects\scratch.crproj`) autosaves the unnamed working set after a ~1.2 s debounce, so day-to-day use needs no discipline; the last-used project (scratch included) reopens on launch, and a non-empty scratch is archived to `scratch-backup.crproj` (rolling) before *File > New* resets it. Each project file is guarded by a `QLockFile` (`<name>.crproj.lock`), scratch included: two instances may work on different projects in parallel, and the second instance to open the same project is refused with the holder's PID.

Opening a project is authoritative: the file's working set replaces the table, and the project's recipe replaces the session's naming decisions (global settings stay untouched; saving a project never rewrites another project's defaults). There are no unsaved-change prompts — edits are autosaved, and closing flushes settings and the project before the lock is released. The undo stack is session-scoped and dies with a project switch (see the command-stack decision).

File identity across saves is a known weak point: paths are absolute and the file may have moved or been renamed since. On load, each clip whose path is gone is chased through rename history recorded after the project's `saved_at`: the stored path is chained through `src → dst` entries (to a fixpoint, case-insensitively) until a file that exists is found. Only then does the **Relink Dialog** appear for the rest, offering per-clip *Locate*, *Remove from project*, or *Keep as missing*; a folder search matches by filename plus the stored `file_size`, so same-named files of a different size are never guessed into place. Relink decisions are load-time resolutions, not edits: they are never undoable, and removing a clip here simply means it is not re-added. Clips kept as missing stay listed (muted, with a tooltip) and are inert: planning marks them `missing` — never pending — and probing skips them, so one vanished file cannot hold a rename batch hostage.

Headless consumers are deliberately out of scope for now: `project_store.py` is the schema and helper layer (no Qt), while CLI/MCP remain unable to open or save projects until the control plane grows a `--project` flag.

## Consequences

- The rename plan is still never persisted: it is derived state, and re-deriving it on load is cheaper than keeping two sources of truth.
- Autosave is debounced, coalesced, and best-effort: a failed write logs and goes quiet; the next mutation schedules another attempt rather than raising into the UI.
- Selection, preview filenames, and the undo stack are not part of the file.
- `saved_at` has second precision to line up with the rename-history timestamps; same-second batches are deliberately included when chasing renames (only missing paths are chased, so a false match cannot corrupt a live path).
- A project that references a preset this install no longer has keeps working: its stored pattern is applied for that session and is not silently persisted into global settings.
- Two instances can only corrupt the same project by defeating its lock; a refused lock shows the holder's PID instead of retrying.

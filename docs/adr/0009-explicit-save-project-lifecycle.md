# Explicit-save project lifecycle — launch blank, save on purpose, recover from crashes

Status: accepted. Supersedes the lifecycle parts of ADR-0007 (autosave, Scratch Sessions, reopen-last, prompt-free closing); ADR-0007's schema, atomic writes, locking, rename-following, and relink still stand.

Projects used to autosave every ~1.2 seconds into a scratch file, reopen the last-used session on launch, and close without asking. That made the file on disk an implementation detail: the application decided when to write, the user could not tell what "the saved project" contained, and *File > New* silently archived a scratch file nobody had ever named. Editors like Premiere Pro and Resolve work the other way around: a launch is a new document, a project changes only on an explicit save, unsaved work is guarded at every exit, and a crash offers recovery instead of quietly persisting.

We decided:

- **Launch always starts a fresh untitled session.** Nothing auto-reopens; the recent list and *Open Project…* are the only ways back into a file.
- **Explicit saves only.** Ctrl+S saves in place (untitled → Save As), Ctrl+Shift+S is *Save Project As…*, *File > New* starts a fresh untitled session. No autosave ever touches a `.crproj`.
- **Dirty state is content-level and visible.** The title shows `name *` while the working set differs from the file. Clips added/removed/edited, renames applied, and recipe changes mark dirty; browsing (filter, search, sort, column layout) never does, and probe results never do. Opening a project and closing it untouched never prompts.
- **The unsaved-changes prompt (Save / Don't Save / Cancel) guards close, Open, and New.** Cancel aborts the action; Save on an untitled session routes through Save As, and cancelling that dialog cancels the action too.
- **A crash-recovery sidecar** (`recovery.crproj` in the Data Directory) is kept warm — debounced — while a session is dirty. It never replaces a project file and is deleted on a clean close or the moment the state is saved or abandoned. After an unclean exit the next launch offers *Recover* / *Discard*; a recovered named project comes back as itself, still dirty — nothing is written until Ctrl+S. The sidecar records the session's identity (`session_path`, empty for untitled).
- **Opening restores the snapshot exactly.** Stored clip metadata, probe data, thumbnails, recipe, and view are displayed as saved; only clips that carry no probe data at all are probed, and probe results update the working set in memory without marking it dirty. Rename-following and the relink dialog still resolve moved or renamed files (ADR-0007 unchanged).

## Consequences

- The "Scratch Session" concept is retired: `scratch.crproj` / `scratch-backup.crproj` are no longer written. An existing scratch file remains an ordinary project the user can open.
- Load-time relink decisions no longer schedule a "corrective save": the working set may differ from the file until the next explicit save, and rename-following re-resolves on every open.
- Settings no longer carry `last_project`; `recent_projects` stays. Existing settings files keep the value in the preserved unknown-key set.
- The recovery sidecar write is best-effort and debounced; a failure logs and goes quiet, exactly like any other display-adjacent background work.
- Undo history stays session-scoped (ADR-0008) and dies on any project switch, Open, New, or recovery adoption.
- Dirty tracking is deliberately raw-signal-driven (commands pushed, clip-set changes) rather than a diff against the last snapshot: cheap, explainable, and immune to probe refresh noise.

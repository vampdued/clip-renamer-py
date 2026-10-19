# Session Undo/Redo — a command stack per project working set

Status: accepted

Undo used to mean one thing: *Undo Last Rename Batch*, a menu item that reverted the newest row of the history table and then rebuilt the clip list from disk. It could not undo an edit, an add, or a removal; it addressed `rename_history[-1]` rather than a specific batch; and a rollback that moved even one file marked the whole batch undone, so files that failed to move back (a missing renamed file, an occupied original name) were sealed away from every later attempt. Nothing about the session's working set — cell edits, inspector applies, cast chips, staged clips — was reversible at all.

We decided on one **Session Command Stack** (`undo_stack.UndoStack`, headless, cap 100) behind Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z and the File menu. Every made change is recorded as a small command object exposing `undo()` and `redo()`: field edits (`ClipFieldsCommand` — table cells, inspector Apply, bulk apply, Quick-Add Cast Chips), working-set membership (`ClipsCommand` — add, remove, clear), and rename batches (`RenameBatchCommand`). A command carries its own captured data and the callables it needs, so the whole mechanism is unit-testable without a window. View state (sort, filter, column visibility) is never recorded, and neither are load-time rebuilds (project open, relink, `refresh_file_list`). The stack is session-scoped and dies with a project switch: a command addresses the clips of exactly one working set.

Rename batches became genuinely reversible in the database. A schema migration (`rename_item_undo_state`) adds `rename_items.undo_state` (`applied` | `undone`) as the per-item truth and demotes `rename_batches.is_undone` to a **rollup** that seals a batch only when every successful item is undone (`undone_at` set on seal, NULL on unseal). A partial rollback — one file missing, one already moved — no longer seals anything: the remaining items stay addressable, and the same action can finish the job once the files are available. Batches sealed before the migration migrate as fully undone. Because the ledger is shared with feature branches whose numbering diverged (a live database already carried versions 4-6 under other names, silently skipping a version-based check), `MigrationEngine` now tracks migrations **by name** and takes the next free number when one is occupied. The engine records each item's NFO path at rename time (`rename_items.nfo_path`) so undo and re-apply move the exact file instead of deriving a guess, and `RenameEngine.reapply_batch` is the redo of `undo_batch`: it moves the undone items back to their renamed paths in the original order and un-seals the batch.

External batches join the stack. A rename executed by the CLI/MCP announces itself on the activity feed; the GUI's one-second poll adopts it as a `RenameBatchCommand`, so Ctrl+Z reverts a batch the GUI never ran, and an external undo of the same batch drops matching commands from both stack branches so they cannot replay.

The History dialog grew a **State** column (`Applied` / `Partial (n/m undone)` / `Undone`), per-item `(undone)` markers, and count-based enablement: *Undo Selected Batch* is available while any item is applied, *Re-apply Selected…* while any is undone — the latter confirm-gated because the files may have changed since the undo. The old "Undo Last Rename Batch" menu item is gone; Ctrl+Z covers it.

## Consequences

- Ctrl+Z never rebuilds the table. Rows retarget in place (`VideoFile.retarget`) on both undo and re-apply, so selection, previews, probing, and later renames stay coherent.
- One stack, one window; closing a project discards it. Undo across a project switch is impossible by design — commands capture clip objects, not paths.
- The activity feed stays append-only and one-way: the GUI adopts external events, never writes them.
- Undo is not a transaction log: it replays narrow operations with the data captured at record time. If a file changed outside the application, the replay reports an issue and leaves that item's per-item state unchanged.
- A failed `undo()` / `redo()` restores its command to the stack (exception-safe), so history is never silently lost; redo catches up from the menu at any time.
- The 100-command cap bounds memory; the oldest commands fall off silently, and the action labels stay honest about what the next step will do.

# MCP live-GUI integration — Clip Renamer

How the MCP/CLI reach the **live GUI**: which instances are running, their
in-memory state, a unified activity feed, and — new — editing the app's data
through the same confirmation-gated model as the existing mutations.

Built in 8 phases on `main` (base `4b64d19`). This doc grows phase by phase;
the build plan lives at `~/workspace/handoffs/mcp-live-gui-build-plan.md`.

## Tool inventory

Existing tools (unchanged): `plan`, `execute`, `undo`, `probe`,
`resolve_actress`, `enrich_movie`, `history`, `templates`, `codebook_lookup`,
`codebook_add`.

New tools:

| Tool | Phase | Kind |
|---|---|---|
| `instances.list` | 1 | read: live GUI instances |
| `gui.snapshot` | 3 | read: in-memory GUI state (observation only) |
| `tmdb.cache` | 5 | read: cached TMDB actress/movie entries |
| `templates.detail` | 5 | read: full preset definitions |
| `settings.read` | 5 | read: current settings (read-only, forever) |
| `plans.saved` | 5 | read: saved plan files in the data dir |
| `clip.edit` | 6 | **mutation** (confirm + revision-checked) |
| `codebook.edit` | 6 | **mutation** (confirm + revision-checked) |
| `template.edit` / `template.add` | 6 | **mutation** (confirm + revision-checked) |

CLI mirrors each (`clip list-instances`, `clip clip-edit --src … --set title=… --yes`, …).

## Instance model (Phase 1)

Each running GUI registers one JSON file under the well-known location
`<default_root>/instances/` (the *default* root — not the process's data dir —
so two GUIs on two data dirs and an MCP on a third all see the same registry):

```json
{
  "instance_id": "12345-1729290000",
  "pid": 12345,
  "data_dir": "D:\\clip-data",
  "started_at": 1729290000.12,
  "argv_label": "rename_app.py",
  "snapshot_port": null,
  "snapshot_token": null
}
```

`instance_id` is `<pid>-<started_at seconds>` — unique per process launch and
filename-safe. `snapshot_port`/`snapshot_token` are the Phase 3 loopback
snapshot listener's endpoint (populated on GUI startup; `null` when the
listener could not bind).

**Lifecycle:** written on GUI startup (`rename_app.main` →
`_register_gui_instance`), removed on clean shutdown via
`QApplication.aboutToQuit`. Registration is best-effort — a failure logs a
warning and never stops the GUI from starting. A hard-killed GUI (e.g.
`taskkill /F`) skips the shutdown hook; its orphaned file is reaped on the
next `instances.list` / `get_instance` by the PID-liveness check below.

**PID liveness (Windows-correct):** Windows aggressively recycles PIDs, so a
live PID alone proves nothing. The check uses `ctypes.windll.kernel32`
(stdlib, sub-millisecond, only ever runs on Windows):

1. `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)` succeeds,
2. `GetExitCodeProcess` returns `STILL_ACTIVE` (259),
3. `GetProcessTimes` creation time matches the registry's `started_at` within 1s.

All three, or the entry is stale and its file is deleted. Deliberately NOT
`os.waitpid` (Windows: child processes only, `ChildProcessError` on siblings)
and NOT `tasklist.exe` (150–400ms, console-handle hazards). Registration
records the process's *exact* `GetProcessTimes` creation time so the 1s
tolerance compares like with like. On POSIX the check is `os.kill(pid, 0)`
(`EPERM` counts as alive); `started_at` is informational there.

**Instance targeting (wired, Phase 1):** every control-plane op except
`op_instances_list` accepts an optional `instance_id` keyword. Each op
resolves it first thing via `resolve_instance_plane()` and runs the whole
call against the effective plane — reads and mutations alike. `None` (the
default) keeps the caller's own startup data dir; a live id re-roots the
plane at that instance's data dir (same data dir reuses the caller's plane,
tagged with the id). Re-rooted planes are closed after the call
(`control_plane.targeted_plane()`) so a long-running MCP server does not
leak connections. Mutations still require `confirm:true`/`--yes` and are
recorded against the *target* instance's feed; the resolver inherits
`read_only`/`actor`, so `--read-only` stays airtight per call. Unknown or
stale ids raise `NotFoundError` (the stale registry file is reaped first) —
surfaced as the `{"error": {"code": "not_found", ...}}` JSON envelope, CLI
exit code 2, no traceback.

Surfaces: every MCP tool (all except `instances.list`) accepts an optional
`instance_id` parameter; the CLI takes a global `--instance-id` flag
(`clip --instance-id <id> history`, works before or after the subcommand),
resolved once per invocation so `plan`/`execute` share the target's plan
store and feed.

## Unified activity feed (Phase 2)

Schema v4 of `activity_events` adds two columns:

- `instance_id TEXT` — the live-GUI instance that performed the action.
  NULL for CLI/MCP rows (unless the call targeted a GUI instance's data
  dir, in which case the target instance's id is stamped).
- `affected_json TEXT` — structured rescan targets for Phase 4, so the
  rescan never has to regex-parse toast strings:
  `{"paths": [...]}`, `{"codebook_ids": [...]}`, `{"templates": [...]}`,
  and for `execute`/`undo` `{"moves": [{"old": "…", "new": "…"}]}`
  (undo moves run in the restored direction: `old` = the renamed name,
  `new` = the original). `summary` stays human-readable — the feed is also
  his glanceable history.

**Writers.** `control_plane._record_activity()` gained a keyword-only
`affected` dict and stamps the plane's `instance_id` automatically; the
GUI gained `ClipRenamerApp._record_user_activity()` with the same
never-breaks-the-operation contract. The user's own GUI actions now log the
same shape, `actor="user"` + the GUI's `instance_id` (registered at
startup by `_register_gui_instance` → `main_window.gui_instance_id`):

| GUI action | operation | affected |
|---|---|---|
| Rename button / dry-run "Rename Now" | `gui.execute` | `{"moves": […]}` |
| Menu / History-dialog undo | `gui.undo` | `{"moves": […]}` (reversed) |
| TMDB person pick → new entry | `gui.codebook_add` | `{"codebook_ids": […]}` |
| TMDB person pick → lazy HN→TMDB upgrade | `gui.codebook_edit` | `{"codebook_ids": […]}` |
| Actress Manager → Save | `gui.codebook_edit` | `{}` |
| Template dialog → Apply | `gui.template_save` | `{"templates": [name]}` |
| Inspector single/bulk edit → apply | `gui.clip_edit` | `{"paths": […]}` |

The existing 1s poll is unchanged: `gui.*` operations toast (so his own
actions are visible in the feed agents poll) but don't rebuild this
window's cached state — it already knows its own actions.

**Retention.** `ActivityRepository.record()` prunes amortized: only when the
new row id is a multiple of 500, as `DELETE FROM activity_events WHERE id <=
(? - 10000);` — outside the operation's transaction, never a `NOT IN`
scan. Bound at 10k rows per data dir (`FEED_RETENTION_ROWS`).

**Concurrency (decision, Phase 2).** The plan's §3.2 called for
`busy_timeout=5000`. Recon found every main-DB connection already sets
WAL + `busy_timeout=30000` (both the `sqlite3.connect(timeout=30.0)` arg and
an explicit `PRAGMA busy_timeout = 30000;` in `database/connection.py`).
**Decision: keep 30000, do not downgrade to 5000** — 30s is strictly safer
for the GUI's 1s poller vs. MCP writers and costs nothing (it only ever
waits on a contended lock). Audit of every connection path: the only other
SQLite connection in the app is `TmdbCache` (`tmdb.py`), which had WAL + a
30s connect-timeout but no explicit pragma — Phase 2 adds the explicit
`PRAGMA busy_timeout = 30000;` next to its WAL pragma. `instance_registry`
reads JSON files only (no SQLite). All targeted planes close their handles
after the call (`targeted_plane`).

## Read-only live GUI snapshot (Phase 3)

New read tool `gui.snapshot(instance_id?)` (op `op_gui_snapshot`, CLI
`clip gui-snapshot [--instance-id …]`) returning the GUI's live in-memory
state:

```json
{
  "selection": ["<src paths currently selected>"],
  "open_dialogs": ["history", "actress_manager"],
  "staged_edits": {"<src>": {"field": "value"}},
  "probe_queue": {"pending": 3, "active": "file…"},
  "focused_table": "clips"
}
```

`staged_edits` are the inspector form's typed-but-unapplied values, keyed by
clip src path (in bulk mode blank fields keep each clip's own value, so
blanks are not reported). `probe_queue.active` is the first active filepath
(sorted) or `null`; `focused_table` is `"clips"` when the clip table (or a
child widget) holds keyboard focus, else `null`.

**Transport design (locked, §3.3):** loopback TCP, not a sidecar file. On GUI
startup `rename_app.main()` starts a `SnapshotServer`
(`snapshot_transport.py` — stdlib only: `socket`, `threading`, `secrets`,
`hmac`; **no Qt**, so it imports cleanly in headless MCP/CLI processes),
which binds `127.0.0.1:0` on a daemon thread and records the ephemeral
`snapshot_port` + per-launch `snapshot_token` in the registry entry.
`QApplication.aboutToQuit` closes the listener (socket close unblocks
`accept()` immediately; the thread is a daemon and the join is time-bounded —
it can never wedge GUI shutdown) and removes the registry entry.

The GUI main thread publishes ONE dict on `window._latest_snapshot`
(reference swap, atomic in CPython) — rebuilt on selection change, inspector
`formChanged`, dialog open/close, and probe-queue progress/drain. The
listener thread only reads that reference and serializes it; it never
touches the DB, the registry, or any widget.

**Client:** `fetch_snapshot("127.0.0.1", port, token, timeout_ms=500)` —
sends the token as one line, reads one JSON line back. The whole call is
bounded by the 500ms timeout; refused/timed-out/bad-token/undecodable all
raise `SnapshotError` and surface as a clean `{"error": {"code":
"not_found", …}}` envelope (CLI exit 2) — no traceback, no hang past the
timeout.

**Token trust boundary:** the token is a per-launch
`secrets.token_urlsafe(32)` value, compared with `hmac.compare_digest`,
stored only in the registry file — the same trust boundary as the data dir
itself (local, single-user machine). The listener binds `127.0.0.1` only and
is unreachable off-machine. A wrong token gets a `bad_token` error and the
connection is closed.

**Purity guarantee:** no code path in the snapshot pipeline mutates
anything — not the DB, not the GUI state, and not the registry beyond the
registry's own documented reaping: `get_instance()`/`list_instances()` delete
stale dead-PID registry files (a Phase 1 side effect), so a snapshot read
against a stale id may delete that stale file. Concretely:
`op_gui_snapshot` resolves the target via `instance_registry` directly and
deliberately does NOT use `targeted_plane` — building a plane would open
the target GUI's live SQLite file (lock contention with the GUI's 1s feed
poll, and first-run actress seeding would *write* to it). The listener
serves a pre-built dict; the client performs zero writes. Covered by
`tests/test_gui_snapshot.py`: a 100× snapshot-purity test (DB content hash
and registry file bytes identical before/after), a 100× live-window variant,
and timeout/unreachable/wrong-token tests.

**Observation only:** there is no code path by which `gui.snapshot` (or the
listener) clicks, focuses, types, or otherwise drives the UI — the listener
is strictly request → JSON-response.

## Safety model

1. Read tools always run; mutations need `confirm:true`/`--yes`; `--read-only`
   kills all mutations at the op layer.
2. Agents never drive the GUI — `gui.snapshot` (Phase 3) is observation only;
   no focus/click/type path exists.
3. Revision-checked edits (Phase 6); refuse on mismatch — no last-writer-wins.
4. No hard deletes via MCP in v1, enforced in the op layer (Phase 6).
5. Settings are read-only to agents, period — no `settings.edit` tool exists.
6. Every mutation lands in `activity_events` with the agent label — the GUI
   toasts it, so he always sees what agents did.
7. `rename_engine.py` untouched unless a phase justifies it in writing.

# MCP live-GUI integration — Clip Renamer

How the MCP/CLI reach the **live GUI**: which instances are running, their
in-memory state, a unified activity feed, and — new — editing the app's data
through the same confirmation-gated model as the existing mutations.

Built in 7 phases on a divergent base (`4b64d19`), then landed on the main
lineage by replaying the phase commits onto it (branch `land/mcp-live-gui`):
the essentials (.crproj projects, session undo stack, by-name migrations)
and this integration now coexist, and the duplicate Windows PID-liveness
probe was deduplicated onto `project_store._pid_alive` (see below). This doc summarizes the live-GUI integration phases and safety model.

## Tool inventory

Existing tools (unchanged): `plan`, `execute`, `probe`,
`resolve_actress`, `enrich_movie`, `history`, `templates`, `codebook_lookup`,
`codebook_add`. `undo` is extended in Phase 7 (rename batches + data edits).

New tools:

| Tool | Phase | Kind |
|---|---|---|
| `instances.list` | 1 | read: live GUI instances |
| `gui.snapshot` | 3 | read: in-memory GUI state (observation only) |
| `gui.screenshot` | Tier 2 | read: PNG capture of the GUI's main window (visual inspect) |
| `tmdb.cache` | 5 | read: cached TMDB actress/movie entries |
| `templates.detail` | 5 | read: full preset definitions |
| `settings.read` | 5 | read: current settings (read-only, forever) |
| `plans.saved` | 5 | read: saved plan files in the data dir |
| `clips.list` | 6 | read: clip records + integer revisions (the token-acquisition path for `clip.edit`) |
| `clip.edit` | 6 | **mutation** (confirm + revision-checked) |
| `codebook.edit` | 6 | **mutation** (confirm + revision-checked) |
| `template.edit` / `template.add` | 6 | **mutation** (confirm + revision-checked) |

CLI: `clips-list [--path-filter …] [--limit N] [--offset N]`,
`clip edit (--src … | --record-id …) --set title=… --expected-revision N --yes`,
`codebook edit (--id … | --name …) --set code=… --expected-revision N --yes`,
`template add --name … --pattern … --yes`,
`template edit --name … --pattern … --expected-revision … --yes`.

This table covers the live-GUI phases only; for the full 30-tool surface see `docs/mcp-usage-guide.md` and the registry (`registry.py`).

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
live PID alone proves nothing. The check is `project_store._pid_alive` — the
ONE liveness implementation in the headless layer, shared with the project
recovery-sidecar probe (the registry's `is_pid_alive` is a thin adapter that
converts its epoch-seconds `started_at` to FILETIME ticks at the boundary;
the registry file format is unchanged). It uses `ctypes` kernel32 (stdlib,
sub-millisecond, only ever runs on Windows):

1. `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)` succeeds —
   or fails with `ERROR_ACCESS_DENIED`, which proves the process exists and
   counts as ALIVE (a protected live GUI must never be reaped as stale),
2. `GetExitCodeProcess` returns `STILL_ACTIVE` (259),
3. `GetProcessTimes` creation time matches the recorded creation time within 1s.

All three, or the entry is stale and its file is deleted. Deliberately NOT
`os.waitpid` (Windows: child processes only, `ChildProcessError` on siblings),
NOT `os.kill` on Windows (it would `TerminateProcess` the probe target), and
NOT `tasklist.exe` (150–400ms, console-handle hazards). Registration records
the process's *exact* `GetProcessTimes` creation time so the 1s tolerance
compares like with like. On POSIX the check is `os.kill(pid, 0)`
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

**Target echo (`data_dir` + `instance_id`):** every MCP tool result —
success AND error, all 30 tools (29 generated `_TOOL_SPECS` entries
plus the separately registered `execute` in `clip_mcp/server.py`) —
carries two top-level stamps naming the
*effective* target the call ran against: `data_dir` (the targeted
instance's directory when `instance_id` is given, otherwise the server
process's own) and `instance_id` (the targeted instance's id, or `null`
when the call was not instance-targeted — the MCP server process is not
itself a registered GUI instance, so there is no honest id to stamp for
an untargeted call). Both stamps come from the one `_target()` lookup in
`clip_mcp/server.py`, applied by the single `_call`/`_ok`/`_err`
stamping point — never per-tool. (The `data_dir` half is the Issue #2
Tier 1 contract from the main lineage, extended to the live-GUI tools
when they landed; `instance_id` is the Tier 2 completion of the item.)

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
| Rename button / dry-run "Rename Now" | `execute` | `{"moves": […]}` |
| Menu / History-dialog undo | `undo` | `{"moves": […]}` (reversed) |
| TMDB person pick → new entry | `codebook_add` | `{"codebook_ids": […]}` |
| TMDB person pick → lazy HN→TMDB upgrade | `codebook.edit` | `{"codebook_ids": […]}` |
| Actress Manager → Save | `codebook_add` / `codebook.edit` / `codebook.delete` (one row per entry) | `{"codebook_ids": […]}` |
| Template dialog → Apply | `template.add` / `template.edit` / `template.delete` (one row per preset) | `{"templates": [name]}` |
| Inspector single/bulk edit → apply | `clip.edit` | `{"paths": […]}` |

The existing 1s poll is unchanged: this window's own operations toast (so his own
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

## Visual inspect — `gui.screenshot` (Issue #2 Tier 2)

New read tool `gui.screenshot(instance_id?)` (op `op_gui_screenshot`, CLI
`clip gui-screenshot [--instance-id …]`) returning a PNG capture of the
running GUI's **own main window**, so an agent can *see* the window during
Windows QA instead of asking for a human eyeball:

```json
{"format": "png", "encoding": "base64", "width": 1920, "height": 1200, "data": "<base64>"}
```

`width`/`height` are the image's dimensions in **device pixels** —
`QWidget.grab()` renders at the window's device pixel ratio, so on a
125%-scaled desktop the capture is the logical window size × 1.25. The
payload travels as base64 inside the standard JSON envelope (every tool
in this server returns a JSON string, and the envelope's `data_dir` /
`instance_id` stamps require it) — decode `data` to view the image.

**Privacy — app window only, structurally.** The only capture in the
path is `ClipRenamerApp.grab()` on the main window widget. No `QScreen`
or desktop-capture API exists anywhere in the screenshot path, so
nothing outside the application window can ever be served; if the
window cannot be rendered, the tool errors instead of widening the
capture. (A modal dialog is a separate top-level window: it is *not*
composited into the capture, and it does not block it — see the hop
below.) The capture renders the widget itself rather than reading the
screen, so it serves the window's own rendering in every window state —
visible, occluded, minimized, or not yet shown — and never a picture of
the desktop.

**Transport:** a sibling request type on the Phase 3 listener. The
request line becomes `<token> screenshot` (a bare `<token>` remains a
snapshot request, byte-identical to the original protocol). The request
kind is examined only *after* the token matches. Mixed versions degrade
cleanly: an old client against a new GUI keeps working (bare token); a
new client against an old GUI gets `bad_token` → the usual `not_found`
envelope, because screenshot support simply doesn't exist there. A
listener wired without a capture provider answers `not_found`. Error
discipline matches `gui.snapshot` throughout: unknown or stale
instances, unreachable listeners, wrong tokens, and GUI-side capture
failures all surface from the op as the same clean `not_found`
envelope, never a traceback.

**GUI-thread hop:** `grab()` must run on the Qt main thread, but the
listener serves from handler threads. The window owns a `_ScreenshotBridge`
(`QObject` + `Signal`): the provider callable emits (holder, `threading.Event`)
from the handler thread, the window's slot grabs on the GUI thread and
sets the event, and the provider waits — bounded at 4s, inside the
client's 5s screenshot budget (`SCREENSHOT_TIMEOUT_MS`, longer than the
snapshot's 500ms because a grab + PNG encode legitimately takes longer).
A modal dialog's nested event loop still delivers the queued slot, so
captures land while dialogs are open. If the hop times out, the
provider flags the request abandoned before raising, so when the queued
slot is eventually delivered it skips the grab instead of burning
GUI-thread time on a payload nobody is waiting for.

**Bounds:** windows larger than 2560px on a side are scaled down
proportionally before encoding; the base64 payload is capped at 7 MiB
(one halving retry, then a clean error) — comfortably under the
transport client's 8 MiB response bound.

**Purity:** rendering the window into a pixmap mutates nothing — no DB,
no registry, no widget state, and the published snapshot dict is
untouched. The op resolves the instance through the registry exactly
like `op_gui_snapshot` (never `targeted_plane`), so a screenshot performs
zero data-dir access. Covered by `tests/test_gui_screenshot.py`:
transport request-kind + token discipline (including non-UTF-8 request
lines), op targeting and error shapes, decodable-PNG/dimension/content
pins against a real offscreen window, a second-top-level-window
exclusion test (a solid-red window next to the app contributes no
pixels and no size), a modal-open capture through a real `exec()`
nested event loop, the downscale and payload-cap branches, the
hop-timeout/abandoned path, and DB/snapshot purity across repeated
captures.

**Not verified headlessly (owner's Windows QA):** real-desktop DPI
scaling behavior and multi-monitor placement. Occlusion is not on this
list: the capture is a widget render, not a screen read, so other
windows cannot intrude by construction (and the two-window case is
pinned headlessly above). The mixed-version degradation described
above is reasoned from the pre-Tier-2 handler code — which compared
the whole request line to the token — not fixture-tested against an
old build.

## Cross-instance live rescan (Phase 4)

The GUI's 1s activity poll (`_poll_activity_events` in `rename_app.py`)
now detects `execute`/`undo`/data-edit events from **other instances** and
**targeted CLI/MCP calls**, and refreshes only what changed — affected paths,
never a whole-table rebuild.

**Filtering rule:** skip only events this GUI already applied as its own
user actions where both `event.instance_id == self.gui_instance_id` and
`event.actor == "user"`. Everything else is processed. The actor check is
deliberate: a targeted CLI/MCP call is recorded in this GUI's feed with the
targeted instance id, but it is still external work this window has not
applied, so it must rescan. Two GUIs on one data dir remain covered by the
instance_id check: GUI #1's `actor="user"` edit carries a different id and
live-refreshes GUI #2. Own-instance user events are already applied locally
and are skipped (they still toast).

**Rename moves:** for `execute`/`undo` events, `affected_json.moves` carries
`[{"old": "…", "new": "…"}]` pairs (undo moves are reversed: old=dst,
new=src). The controller swaps the row's path reference old→new
**before** re-probing — the old src path no longer exists on disk, so it is
never marked "missing". The swap goes through the controller's public
interface only (`relocate_video`, which mirrors what
`RenameEngine.execute_plan` does to the domain model, then `refresh_row`);
the window never touches the table widget directly. Re-probing is async via
the existing `MediaProbeQueue` (which dedupes already-pending paths, so a
rescan racing an in-flight probe is a safe no-op); probe completion repaints
the media cells and regenerates the preview through the normal
`_on_async_probe_complete` path.

**Other surfaces** (generic dispatch on the `affected_json` keys present, so
Phase 6/7 tools plug in with no new wiring):
- `{"paths": [...]}` (`clip_edit`-shaped) → reload the Clip Record into the
  row's in-memory clip, `refresh_row` + re-probe those paths. Reloading is
  load-bearing: the feed carries paths only, so `refresh_row` alone would
  repaint the stale in-memory metadata.
- `{"codebook_ids": [...]}` → rebuild the in-memory Codebook working set and
  push it into the open Actress Manager via `refresh_from_repo()` (which
  refuses when the user has staged edits — the dialog keeps its view, the
  cache underneath is fresh, and the GUI toasts that edits were kept).
- `{"templates": [...]}` → re-read custom presets from the settings file,
  refresh the preset combo, re-sync controller format options, regenerate
  previews (the same post-save treatment the local template dialog uses).

**Staged-edit conflict rule:** if the user has staged (unsaved) inspector
edits on a row the rescan touches (detected via the same
`_snapshot_staged_edits()` diff the Phase 3 snapshot publishes), the row is
**not** stomped — it gets a translucent-amber "stale" badge (controller
`mark_row_stale`, path-keyed so sorting/removal can't misattribute it) and
the status bar offers one-click **"Reload stale row(s)"**. Clicking applies
the deferred change (path swap or in-place re-probe), re-probes, clears the
badge, and rebinds the inspector — the previously protected staged view is
discarded only by this explicit consent. This mirrors the existing "staged
edits never stomped" rule for dialog refresh hooks.

**No-op safety:** events with empty/unknown `affected_json` shapes toast
only (the poll's status-bar toast) — a rescan never wipes the table on a
malformed event. Every dispatch step is guarded; a failed rescan is logged,
never raised.

Covered by `tests/test_live_rescan.py` (20 test functions, 27 collected
with parametrization, offscreen Qt, feed rows recorded directly against the
poll handler — no second GUI needed): instance_id filtering (own user events
skipped; targeted CLI/MCP events, untargeted CLI/MCP events, and other-GUI
`actor="user"` events rescanned, including an end-to-end targeted
`op_execute`), moves swap-then-reprobe and reversed undo moves, staged-row
stale badge + one-click reload round-trip, codebook/template surface refresh
with open/closed/staged dialogs, and malformed-shape toast-only cases.

## New read tools (Phase 5)

Four new read-only tools, each with a control-plane op, an MCP tool, and a
CLI verb. All accept `instance_id?` and never require confirmation:

| Tool | Reads | Revision token |
|---|---|---|
| `tmdb.cache` | cached TMDB actress/movie entries (what the resolver hits) | none — cache-only, not agent-editable |
| `templates.detail` | full preset definitions (name, pattern, factory/custom) | SHA-256 per preset + whole-set |
| `settings.read` | current settings — READ ONLY (no `settings.edit` will ever exist) | SHA-256 of canonical content |
| `plans.saved` | saved plan files in the data dir | SHA-256 per file (contents never parsed) |

CLI: `tmdb-cache [--query …] [--limit N]`, `templates-detail`,
`settings-read`, `plans-saved`.

### The revision model (Phase 6's staleness guard depends on this)

Every read tool that surfaces **editable** data returns the token an agent
must spend on the matching Phase 6 edit — acquired here, in Phase 5.

- **DB tables** (`actresses` codebook entries, `clip_records`): an explicit
  integer `revision` column, added by schema migration **v5**
  (`revision INTEGER NOT NULL DEFAULT 1`). It starts at 1 on creation and
  is incremented on **every** update path. The bump lives in exactly one
  place per table — `ActressRepository.upsert` and `ClipRepository.upsert`
  (explicit repo code with `revision = revision + 1` evaluated at write
  time, fed back via `RETURNING`; chosen over DB triggers because triggers
  are invisible to tests). Audited writers: GUI codebook saves
  (`apply_codebook_entry`), `toggle_favorite` (funnelled through `upsert`),
  the TMDB import worker, the migrator seeder, `op_codebook_add`, and
  `ClipRecorder.record` (the GUI's clip-record writer). Old rows backfill
  to revision 1 via the column default.
- **JSON/file-backed editable data** (templates, settings, saved plans):
  revision = **SHA-256 hex of the canonical content** — never a bare
  `updated_at` timestamp, which sub-second tool calls can collide on.
  Stable for identical content; any byte of change yields a new hash.
- **TMDB cache**: no revision. It is a read-through cache, not
  agent-editable data, so there is no staleness to guard against.
- The existing `codebook_lookup` (and every clip-record read path via
  `ClipRecordModel.to_dict()`) now returns `revision` per item.

## Data edit tools (Phase 6)

Five new tools, each a control-plane op + MCP tool + CLI verb, each accepting
`instance_id?`. `clips.list` is read-only; the other four are mutations gated
exactly like the existing ones.

| Tool | Edits | Token | Inverse op for undo |
|---|---|---|---|
| `clips.list` | nothing (read) | returns integer `revision` + stable `record_id` per record; path-substring filter, limit/offset paging | — |
| `clip.edit` | clip record fields by `src` path XOR `record_id` | `expected_revision: int` from `clips.list` | previous field values |
| `codebook.edit` | codebook entry (name/aliases/code) by `entry_id` XOR `name` | `expected_revision: int` from `codebook_lookup` | previous entry values |
| `template.edit` | a custom preset's pattern | `expected_revision`: per-preset SHA-256 from `templates.detail` | previous pattern |
| `template.add` | creates a custom preset (no revision — creation, not an edit) | — | preset name (undo removes exactly the preset this call created) |

Field mapping for `clip.edit`: `title` → `movie_title`, `year` → `year`,
`cast` → the cast assignment (a list of performer names/codes resolved through
the ActressResolver — the same rulebook as the GUI's recorder; unresolvable
entries keep a visible gap, never silently dropped; full
`{code, name, tmdb_person_id}` dicts pass through verbatim, which is the form
the undo inverse carries), `manual_name` → `filename` (the manually-assigned
display name; the on-disk path stays the record's identity and is never
editable here), `source` → `source`, `scene` → `scene_tag`, `resolution` →
`resolution`, `media_format` → `media_format`, `duration` → `duration`.

### Confirmation model

Every edit requires `confirm:true` (MCP) / `--yes` (CLI) via the existing
`_require_writable` gate — the same gate as `execute`/`undo`/`codebook_add`.
`--read-only` disables all five at the op layer (`ReadOnlyError` even when
confirmed). Missing confirmation is `ConfirmationRequiredError`.

### Staleness contract

- **Compare-then-write in the repo method (single choke point).** DB-backed
  edits run one statement — `UPDATE … WHERE <identity> AND revision = ?` with
  `revision = revision + 1` evaluated at write time — so two racing writers can
  never both succeed and neither silently clobbers the other
  (`ClipRepository.update_checked`, `ActressRepository.update_checked`).
  Templates are file-backed, so their choke point is the single
  `_checked_template_write` function: load, constant-time SHA-256 compare,
  mutate only `custom_naming_presets`, atomic save. (Residual race documented
  in code: the SHA check catches every change the caller *observed* via
  `templates.detail`.)
- **Refuse on mismatch, echo current values.** A stale token raises
  `revision_mismatch` carrying `current_revision` + `current_values` so the
  agent can re-read and retry. No last-writer-wins, ever.
- **Tokens are never coerced.** A non-integer `expected_revision` for
  clips/codebook, or a non-64-hex SHA for templates, is a clean `usage` error.
- **Staged-edit conflict.** If the target GUI holds staged (unsaved) edits on
  the row, the DB still updates and the feed still fires; the GUI applies the
  Phase 4 rule (stale badge + "reload row" toast), never overwriting in-memory
  edits. The ops emit the affected shape Phase 4's dispatch reads:
  `{"paths": [...]}` for clips, `{"codebook_ids": [...]}` for codebook,
  `{"templates": [...]}` for templates.

### No-delete rule (op layer, structural)

There is deliberately no `clip.delete` or `codebook.delete` MCP tool (`template.delete` removes only custom presets with SHA-256 revision checks), and the edit tools cannot be bent into one:

- `clip.edit`: no delete flag exists; the path identity is not editable; a call
  that would leave the record with no title, year, cast, or manual name at all
  is rejected as a content wipe. (Clearing a single field is a legitimate edit.)
- `codebook.edit`: emptying the required `name`/`code` is rejected — an entry
  without a name or code is a removal, not an edit. (Emptying `aliases` is
  allowed: aliases are optional.)
- `template.edit`: an empty pattern is rejected (a preset with an empty pattern
  is a deleted preset); factory presets are immutable.
- `template.add`: fails cleanly when the name already exists (factory or
  custom) — no silent overwrite, ever.

### Inverse-op row shape (Phase 7 consumes this)

Every data edit also writes one `kind="data_edit"` row to the history store
(schema **v6**, `data_edit_history` table) — the capture side of undo. The row
is load-bearing, not observability: if the capture write fails, the edit is
rolled back rather than left un-undoable.

Schema v10 adds one column, `undo_group_id` (non-unique): rows from one
bulk edit share a group id, so the History dialog collapses them to a
single step undone via the masked GUI-only `op_undo_data_edit_group`
(redo companion `op_redo_data_edit_group` exists, no GUI caller yet).
The v6 columns above are unchanged.

| Column | Meaning |
|---|---|
| `id` | the stable undo id Phase 7's `undo` addresses |
| `kind` | always `'data_edit'` |
| `operation` | `clip.edit` / `codebook.edit` / `template.edit` / `template.add` |
| `target` | stable identity: clip `path_key`, `codebook:<entry id>`, `template:<name>` |
| `revision_type` | `'int'` (clips, codebook) / `'sha256'` (templates) |
| `revision_before` | token before the edit (`NULL` for `template.add`) |
| `revision_after` | token immediately after the edit |
| `inverse_json` | previous values — applying them restores prior state |
| `forward_json` | values the edit applied (audit display) |
| `is_undone` / `undone_at` | mirrors `rename_batches`, for the History dialog |

Inverse payloads: `clip.edit` → `{"fields": {name: previous}}` (cast as member
dicts, applicable verbatim); `codebook.edit` → `{"fields": {...}}`;
`template.edit` → `{"pattern": previous}`; `template.add` → `{"name": name}`
(undo removes exactly the added preset — the only sanctioned preset removal;
there is no public delete tool). Phase 7's out-of-order contract: undoing a
row applies its inverse with `expected_revision = revision_after`; a mismatch
means a later edit landed first and must be undone first — undo is a stack per
record, not a time machine.

### Phase 7 contract notes

Two capture-side details Phase 7's `undo` must honor — they are **not**
encoded in the rows themselves:

- **Reconstruct column writes from `inverse_fields`.** The `inverse_json`
  for `clip.edit` / `codebook.edit` stores the agent-facing *field* names
  (`{"fields": {...}}`). The per-column variant (`inverse_columns`, e.g.
  `title`→`movie_title`, `cast`→JSON-encoded `cast_json`) exists only in the
  op-layer locals and is **not persisted** — capture-failure rollback is the
  only consumer that ever sees it. Phase 7's undo must re-map
  `inverse["fields"]` through `_CLIP_EDIT_FIELDS` (and the codebook
  equivalent): `cast`/`aliases` get `json.dumps`ed, everything else writes
  direct — the mirror of how the forward write was built. The undo write is
  itself revision-checked with `expected_revision = revision_after`, so the
  out-of-order contract above still holds: undo is a stack per record.
- **`template.add` undo re-checks the SHA before removing.** The inverse for
  `template.add` is just `{"name": name}`; `_remove_custom_template` removes
  the preset with **no revision check, by design** (it is the only sanctioned
  preset removal: capture-failure rollback and undo). Phase 7's undo for
  `template.add` must therefore compute the preset's *current* SHA itself and
  compare it against the captured `revision_after` before calling
  `_remove_custom_template` — a mismatch means the preset was edited after
  creation (there will be a `template.edit` row to undo first, per the
  stack rule), and removing it anyway would silently delete the user's
  newer pattern.

### Settings

No `settings.edit` exists and none may be added. The template ops are the only
agent settings-writing path, and a defensive diff inside the choke point
asserts `custom_naming_presets` is the *only* settings key they change — the
path cannot be abused to write settings.

## Undo extension (Phase 7)

`op_undo` now undoes rename batches **and** captured data edits, consuming the
`data_edit_history` rows Phase 6 writes. The MCP `undo` tool and the CLI `undo`
verb inherit the behavior unchanged.

### ID routing (the explicit decision)

`rename_batches` and `data_edit_history` have **independent id sequences** —
id 1 can legitimately exist in both tables. Routing is therefore an explicit
`kind` discriminator, never positional priority:

- `kind="batch"` → `rename_batches`; `kind="data_edit"` → `data_edit_history`
  (MCP: optional `kind` param; CLI: `--kind batch|data_edit`).
- `kind` omitted: the id is looked up in **both** tables. Exactly one hit
  routes there; hits in **both** raise `ambiguous` ("pass kind=...") — a
  rename batch is never silently mistaken for a data edit or vice versa; no
  hit is a clean `not_found`.
- The GUI History dialog always passes `kind` explicitly (its rows are
  kind-tagged), so GUI undo can never hit the ambiguity error.

Rejected as positional priority because it would misroute: with "batches
first", a data edit whose id collides with a batch id would be unreachable
(or, worse, the wrong thing would be undone).

### Out-of-order contract (undo is a stack per record)

Undoing edit E (`revision_before`=B, `revision_after`=A) applies E's inverse
with `expected_revision` = A, and the write lands the record back at **B —
values and token**:

- `clip.edit` / `codebook.edit`: the new `undo_checked` repo path (one atomic
  `UPDATE ... WHERE <key> AND revision = ?`, but setting an explicit revision
  instead of `revision + 1`). `update_checked` stays the single choke point
  for *forward* edits; the undo write is a distinct operation with distinct
  semantics, documented at the call site.
- `template.edit`: the SHA-256 token is content-derived, so restoring the old
  pattern through `_checked_template_write` restores the old token naturally.
- `template.add`: the preset's **current** SHA is computed and compared
  against the captured `revision_after` *before* `_remove_custom_template`
  (which has no revision check by design). Mismatch → refuse: the preset was
  edited after creation and removing it would silently delete newer content.

Consequence: after undoing the newer edit, the older edit's expected token
matches again, so it can be undone next. Record A edited rev 1→2 (id 10) then
rev 2→3 (id 11): `undo(10)` fails the revision check (expected 2, found 3)
with an error naming id 11 ("undo data edit #11 first — undo is a stack per
record, not a time machine"); `undo(11)` then `undo(10)` both succeed. The
newer id comes from `HistoryRepository.newer_data_edit_for` (the non-undone
row whose `revision_before` is the failed edit's `revision_after`); when the
record changed outside the edit stack (e.g. a direct GUI edit), the error
says so explicitly instead of naming an id.

Inverse reconstruction (per the Phase 6 contract notes): `inverse_columns`
was never persisted, so the undo re-maps `inverse["fields"]` through
`_CLIP_EDIT_FIELDS` / `_CODEBOOK_EDIT_FIELDS` — `cast`/`aliases` get
`json.dumps`ed, everything else writes direct, mirroring the forward build.
`template.edit` inverse is `{"pattern": old}` through the SHA-checked choke
point; `template.add` inverse is `{"name": name}`.

### Bookkeeping

- Double-undo is refused with `already_undone` (no double-apply); `is_undone`
  / `undone_at` are set on the `data_edit_history` row on success.
- Every data-edit undo emits an `activity_events` row (actor = the undoing
  actor) with the Phase 4 dispatcher's affected keys — `{"paths": [...]}` for
  clip edits, `{"codebook_ids": [...]}` for codebook edits, `{"templates":
  [...]}` for template edits/adds — so the GUI live-refreshes the affected
  surface. Operation is `"undo"`, like batch undo.
- Undo itself is confirm-gated (`confirm:true` / `--yes`) and refused in
  `--read-only`, like all mutations.

### GUI History dialog

Data edits appear below the rename batches (each section newest first):
single edits as their own actor-tagged rows (operation/target/summary),
and bulk-edit groups collapsed to one row (`"{actor}: {N} edits
(grouped)"`, undone as one step via `op_undo_data_edit_group`);
one-member groups render as plain singles. The selection model stays id-based: every row carries `(kind,
undo_id)` in `UserRole`, never a list index. Selecting a non-undone data-edit
row enables the Undo button; the details pane shows operation, target, actor,
summary, and the applied forward values. The undo callback now receives
`(undo_id, kind)`; the window's `_undo_data_edit_entry` routes data edits
through `op_undo_data_edit` on a plane built from the window's own repo
handles (confirmed=True — the dialog already asked), then refreshes the
affected surface with the same per-key treatment as the Phase 4 dispatcher.
An open dialog also refreshes when data-edit ops land in the feed.

## Safety model

1. Read tools always run; mutations need `confirm:true`/`--yes`; `--read-only`
   kills all mutations at the op layer.
2. Agents never drive the GUI — `gui.snapshot` (Phase 3) and
   `gui.screenshot` (Tier 2) are observation only; no focus/click/type
   path exists, and the screenshot can only ever show the app's own
   main window.
3. Revision-checked edits (Phase 6); refuse on mismatch — no last-writer-wins.
4. No hard deletes via MCP in v1, enforced in the op layer (Phase 6).
5. Settings are read-only to agents, period — no `settings.edit` tool exists.
6. Every mutation lands in `activity_events` with the agent label — the GUI
   toasts it, so he always sees what agents did.
7. `rename_engine.py` untouched unless a phase justifies it in writing.

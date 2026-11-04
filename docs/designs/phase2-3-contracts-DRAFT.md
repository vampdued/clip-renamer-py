# Phase 2/3 contracts — APPROVED 2026-11-04

*   **Status:** APPROVED 2026-11-04 (commit `b041f81`, recorded in the plan
    document's Recorded decisions). Phases 2–3 were built on this approval
    and pushed: registry `e3e1658`, dispatcher `f0f3a75`; grouped History
    undo `4a36bf6` followed. The gate-evidence assessment in §C ("not met")
    is historical: approval rested on the user's explicit word, not on gate
    evidence, as the plan document records. §C is retained as that record,
    not as a live verdict.
*   **Date:** 2026-11-04 (approved same day; §0 counts updated to the 34-op tree)
*   **Verified against:** tree at `fb27657`. Live counts from code:
    **34 `op_*` functions** (`grep -c "def op_" control_plane.py`),
    **30 MCP tools** (29 generated specs plus the separately registered
    async `execute`), **36 CLI parsers** (24 root + 12 nested verbs).
*   **Scope note (Q1):** Python is interim until the RS rewrite succeeds it.
    That interim status does not retract this approval; it is the reason
    the plan document's stop-after-Phase-1 gate was revisited explicitly.

## 0. Transcription inventory (the diff gate's ground truth)

Every hand-written shell surface that generation must reproduce, counted
from code on 2026-11-04. The diff gate compares generated output against
this inventory; anything missing from it is not covered by the gate.

*   CLI: 36 `add_parser` calls (root verbs, nested `codebook` / `clip` /
    `template` subcommands, aliases), the parser epilog, the global flags
    (`--data-dir`, `--read-only`, `--pretty`, `--yes`, `--instance-id`) and
    their help strings, and the `mcp-setup` helper verb (not an op — see
    §A.7).
*   MCP: 29 `_TOOL_SPECS` entries (name + description, including the
    `_TARGETING_TAIL` suffix on all but `instances.list`), the separately
    registered async `execute` tool and its description, and the
    `_SERVER_INSTRUCTIONS` mutation list (which names the confirm-gated
    tools in prose and must be regenerated or hand-checked when tools change).
*   Shared: the JSON stdout / JSON stderr / exit 0 / 2 / 1 contract, the
    `REFUSAL_CODES` exit-2 set, and the `_ok` / `_err` envelope shapes.

### 0.1 Full mapping table: op → CLI name → MCP tool name

Canonical id = the `op_*` stem in snake_case (column 1). The mapping rule
is **table-driven, not a string transform** (§A.2 lists the default
transforms and every exception). "—" means the surface has no verb/tool
for that op today; §A.5 states how each absence survives generation.

| canonical id | CLI verb | MCP tool | notes |
|---|---|---|---|
| `instances_list` | `list-instances` | `instances.list` | word order flips on CLI; dot on MCP |
| `gui_snapshot` | `gui-snapshot` | `gui.snapshot` | `targeted_plane` skip (§A.8) |
| `gui_screenshot` | `gui-screenshot` | `gui.screenshot` | `targeted_plane` skip (§A.8) |
| `working_set_list` | `working-set-list` | `working_set.list` | underscore+dot on MCP |
| `working_set_update` | `working-set-update` | `working_set.update` | confirm-gated |
| `templates` | `templates` | `templates` | read |
| `plan` | `plan` | `plan` | read (saves plan JSON, never mutates media) |
| `execute` | `execute` | `execute` | special: async MCP wrapper; plan-based, NOT generic (§A.8) |
| `undo` | `undo` | `undo` | `--kind batch\|data_edit` / `kind` param |
| `undo_data_edit` | `undo --kind data_edit` (shared verb) | — (reachable via `undo` + `kind="data_edit"`) | no dedicated shell on either surface |
| `redo_data_edit` | `redo` | `redo` | clip.edit rows only |
| `undo_data_edit_group` | — | — | masked GUI-only (History dialog group undo); no dedicated shell on either surface |
| `redo_data_edit_group` | — | — | masked GUI-only companion; no GUI caller yet (dialog group redo is future work); no dedicated shell on either surface |
| `probe` | `probe` | `probe` | read |
| `resolve_actress` | `resolve-actress` | `resolve_actress` | read |
| `enrich_movie` | `enrich-movie` | `enrich_movie` | read |
| `history` | `history` | `history` | read |
| `codebook_lookup` | `codebook lookup` | `codebook_lookup` | nested CLI group; underscore on MCP |
| `codebook_add` | `codebook add` | `codebook_add` | confirm-gated |
| `codebook_edit` | `codebook edit` | `codebook.edit` | dot on MCP vs underscore siblings |
| `codebook_delete` | — | — | GUI-only today (Actress Manager dialog); see §A.5 |
| `tmdb_cache` | `tmdb-cache` | `tmdb.cache` | read |
| `templates_detail` | `templates-detail` | `templates.detail` | read |
| `settings_read` | `settings-read` | `settings.read` | read; no `settings.edit` will ever exist |
| `plans_saved` | `plans-saved` | `plans.saved` | read |
| `clips_list` | `clips-list`, alias `clip list` | `clips.list` | two CLI spellings, one op |
| `clip_get` | `clip get` | `clip.get` | read |
| `clip_edit` | `clip edit` | `clip.edit` | worked example §A.3 |
| `clip_enrich` | `clip enrich` | `clip.enrich` | proposals dry-run; `--apply`/`apply=true` writes |
| `clip_publish` | `clip publish` | `clip.publish` | confirm-gated, best-effort |
| `clip_backfill` | `clip backfill` | `clip.backfill` | dry-run; `--apply` writes |
| `template_add` | `template add` | `template.add` | confirm-gated |
| `template_edit` | `template edit` | `template.edit` | confirm-gated, SHA-256 revision |
| `template_delete` | `template delete` | `template.delete` | confirm-gated, SHA-256 revision |

Correction to the plan document's glossary claim ("one operation has no
MCP tool"): **four** `op_*` functions have no dedicated MCP tool —
`op_codebook_delete`, `op_undo_data_edit`, and `op_undo_data_edit_group` /
`op_redo_data_edit_group`. They differ in kind, and the
registry must not conflate them:

*   `op_undo_data_edit` — capability reachable on both headless surfaces
    through the shared `undo` verb/tool with `kind="data_edit"`. Mask
    semantics: **aliased**, not absent. Generation must not mint a second
    `undo_data_edit` tool/verb; the registry entry for `undo` carries the
    kind parameter, and the `undo_data_edit` entry (if one exists for
    documentation) is marked `alias_of: undo`.
*   `op_codebook_delete` — reachable on **neither** headless surface. Its
    only callers today are the GUI: `ui/dialogs/actress_manager_dialog.py`
    (snapshot deletes on dialog save) and the GUI's own dialog-save path.
    Mask semantics: **absent on CLI and MCP**. Generation must not invent
    a headless delete verb/tool; adding one is a new surface needing its
    own approval (open question §D.5).
*   `op_undo_data_edit_group` / `op_redo_data_edit_group` — masked on
    **both** headless surfaces, like `op_codebook_delete`, but for a
    different reason: they are History-dialog-only operations (grouped
    History undo, schema v10 `undo_group_id`). No headless group verb
    exists; adding one would unmask the registry entries and needs its
    own approval.

## A. Registry contract (Phase 2)

### A.1 Entry shape (authored, per Alternative G — never introspected alone)

One entry per op, authored in `registry.py` (built in `e3e1658`).
Introspection may *assist* the self-test (§A.9) by checking
authored schemas against live `op_*` signatures, but it never replaces
authored entries: help text, masks, stability, and tombstones do not exist
in function signatures.

```text
entry {
  id: str,                    # canonical id, §A.2 (e.g. "clip_edit")
  op: Callable,               # reference to the op_* function
  cli_name: str,              # e.g. "clip edit" (nested verbs space-separated)
  mcp_name: Optional[str],   # None = masked on MCP (§A.5)
  cli_help: str,              # transcribed verbatim, §A.6
  mcp_description: str,       # transcribed verbatim, §A.6
  data_params: Schema,        # DATA parameters only — never call parameters
  confirm_required: bool,     # metadata for help text + dispatcher default
  read_only: bool,            # True = observation op (never mutating)
  visibility: {cli: bool, mcp: bool},   # §A.5
  stability: "stable" | "experimental" | "deprecated",
  deprecated_in: Optional[str],        # version string, if deprecated
  removed_in: Optional[str],           # version string, if tombstoned
  use_instead: Optional[str],          # canonical id, if tombstoned
  targeted_plane_skip: bool,  # §A.8 (snapshot, screenshot, mcp-setup only)
}
```

At registry adoption, all 34 current ops are marked `stable` (they are
shipped, tested surfaces). New ops default to `experimental` until they
have survived one release green. `execute` has **no generated entry**: it
stays hand-registered (§A.8).

Note (live tree): `registry.py`'s `Entry` implements this shape except
`deprecated_in` / `removed_in` / `use_instead`, which do not exist in
code. Those three fields are a future contract for tombstoning, not a
current mechanism; no op is tombstoned today.

### A.2 Canonical id scheme and mapping rule

*   **Canonical id:** the `op_*` function name with the `op_` prefix
    stripped, in snake_case: `op_clip_edit` → `clip_edit`,
    `op_codebook_delete` → `codebook_delete`, `op_undo_data_edit` →
    `undo_data_edit`. Ids are unique across the registry; a duplicate id
    fails the self-test (§A.9).
*   **Default transforms** (applied only where the table in §0.1 does not
    already fix the name — the table wins over the transform, always):
    *   CLI root verb: snake_case → kebab-case (`resolve_actress` →
        `resolve-actress`).
    *   CLI nested verbs: the family prefix becomes a group
        (`codebook`, `clip`, `template`) and the remainder becomes the
        subverb (`codebook_edit` → `codebook edit`).
    *   MCP tool: the canonical id, except the families the table fixes
        with dots (§0.1).
*   **Enumerated exceptions the transform must NOT "fix"** (the
    underscore/dot/hyphen inconsistencies the plan document requires the
    contract to name, preserved verbatim by the diff gate):
    *   `instances.list` (MCP dot) vs `list-instances` (CLI kebab, word
        order flipped).
    *   `codebook_lookup` / `codebook_add` (MCP underscore) vs
        `codebook.edit` (MCP dot) — inconsistent within one family.
    *   `templates` (MCP/CLI plural, list) vs `templates.detail` (dot)
        vs `template.edit` / `template.add` / `template.delete`
        (singular, dot).
    *   `clips.list` (MCP dot) vs CLI `clips-list` **and** alias
        `clip list` (two CLI spellings, one op — the alias is part of the
        entry, not a second entry).
    *   `working_set.list` / `working_set.update` (underscore + dot) vs
        CLI `working-set-list` / `working-set-update`.
    *   `gui.snapshot` / `gui.screenshot` (dot) vs CLI hyphenated forms.
    *   `undo` covers two ops (`undo`, `undo_data_edit`) via `kind`;
        `undo_data_edit` gets no separate name on either surface.
*   **Aliases** are entry fields (`cli_aliases: ["clip list"]` on
    `clips_list`), never separate entries, so the diff gate sees one op
    with two spellings rather than two ops.

### A.3 Worked example end to end: clip edit

The plan document requires one worked example before any registry work;
this is it. Every string below is transcribed from today's code, not
invented.

**1. The op** (`control_plane.py`, `op_clip_edit`):

```python
op_clip_edit(
    cp: ControlPlane,
    *,
    src: Optional[str] = None,            # XOR record_id: path identity
    record_id: Optional[int] = None,      # stable id from clips.list
    expected_revision: Optional[int] = None,  # integer token from clips.list
    fields: Optional[Dict[str, Any]] = None,  # agent field names only
    confirmed: bool = False,              # CALL parameter, never schema (§A.4)
    instance_id: Optional[str] = None,    # CALL parameter, never schema
) -> Dict[str, Any]  # includes "data_edit_id" on every edit
```

`fields` maps agent-facing names — `title`, `year`, `cast` (list of
performer names/codes), `manual_name`, `source`, `scene`, `resolution`,
`media_format`, `duration`, `tmdb_movie_id`, `media_type`,
`content_type` — to new values. Omitted fields are left unchanged. A
mismatch on `expected_revision` refuses with code
`revision_mismatch` and echoes `current_revision` + `current_values`
(no last-writer-wins, ever). A call that would leave the record with no
title, year, cast, or manual name at all is rejected as a content wipe.

**2. The CLI form** (today's hand-written verb, to be generated):

```text
clip edit --src <path> | --record-id <id>
        --set title=<title> --set cast=a,b [--set ...]
        --expected-revision <N>   (required)
        --yes                     (required; global flag, §A.4)
```

Help strings that must survive verbatim: verb help `"Edit a clip record,
revision-checked. Requires --yes."`; `--set` help `"Field edit:
title=..., year=..., cast=a,b, manual_name=..., source=..., scene=...,
resolution=..., media_format=..., duration=... Repeatable."`;
`--expected-revision` help `"Integer revision from 'clips-list'."`;
identity group help (`--src` `"Clip path (the record's identity)."`,
`--record-id` `"Stable record id from 'clips-list'."`). The CLI parses
`--set` pairs via `_parse_sets` (`cast` split on commas) into the
`fields` dict, then calls `op_clip_edit(cp, src=..., record_id=...,
expected_revision=..., fields=sets, confirmed=args.yes)`. Note the CLI
passes **no `instance_id` to `op_clip_edit`** — instance targeting for
CLI happens once per invocation via `targeted_plane` in `main()`
(§A.8); the op's own `instance_id` parameter is the MCP/GUI path.

**3. The MCP form** (today's hand-written tool, to be generated):

```text
tool "clip.edit" (tool_clip_edit):
  params: src?, record_id?, expected_revision?,
          title?, year?, cast[]?, manual_name?, source?, scene?,
          resolution?, media_format?, duration?,
          tmdb_movie_id?, media_type?, content_type?,
          confirm=false, instance_id?
  description (verbatim, plus _TARGETING_TAIL):
    "Edit a clip record (title/year/cast/manual_name/source/scene/
     resolution/media_format/duration/tmdb_movie_id/media_type/
     content_type), revision-checked. Requires confirm=true.
     Optional instance_id targets a live GUI instance's data dir
     (default: startup dir)."
```

The tool expands its per-field parameters into the op's `fields` dict
and calls `op_clip_edit(cp, src, record_id, expected_revision,
fields={...}, confirmed=confirm, instance_id=instance_id)` through the
`_call` wrapper (target stamping + error envelope, §B.5). The MCP
schema therefore has **one parameter per field** (flat), while the CLI
has **one repeatable `--set FIELD=value`** — the registry entry's
`data_params` must describe the field set once, with per-surface
rendering rules (flat params on MCP, `--set` pairs on CLI). That
rendering rule is part of this contract: a field set is not two schemas.

**4. Confirm handling per surface** (same op, three attestations):

*   CLI: `--yes` → `confirmed=True`. Absent `--yes` → op raises
    `confirmation_required` via `_require_writable`, CLI exits 2.
*   MCP: `confirm=true` → `confirmed=True`. Absent/false → same
    `confirmation_required` JSON error payload.
*   GUI: dialog Accept/Save or direct pick click → `confirmed=True`
    (recorded Q4: explicit user gesture = confirmation). Bridged agent
    calls are never stamped as user gestures; they carry their own
    confirmation path. The GUI plane is built with `actor="user"`,
    `read_only=False`, `instance_id=<window id>` (§B.3).

**5. Return shape:** the op returns a dict including `data_edit_id`
(the stable id the `undo`/`redo` verbs and tools take). The registry
does not invent return schemas: generated specs describe parameters;
return shapes are pinned by the existing tests, not by the registry.

### A.4 `confirmed` placement: injected, never schema

**Decided:** `confirmed` is a call parameter handled by the dispatcher
(Phase 3) / the shell (Phase 2), never a data-schema field.

Evidence from code: every mutating op takes `confirmed: bool = False`
and enforces it in `_require_writable` (read-only first, then confirm);
the CLI exposes it as the global `--yes` flag, MCP as `confirm`, the
GUI as the dialog gesture. No data schema (`fields`, `--set` pairs,
tool field params) contains confirmation. The registry entry therefore
carries `confirm_required: bool` as *metadata* — used to render help
text ("Requires --yes" / "Requires confirm=true") and to tell the
dispatcher the op's default — but generated parameter schemas contain
only data parameters. An entry whose data parameters cannot be split
from its call parameters (callbacks, confirmation, targeting) stays out
of the registry, per the plan document; no current op fails that split
except `execute` (§A.8), which is excluded for a different reason (its
async progress wrapper).

### A.5 Per-surface visibility masks

*   Mask = generation-time absence on that surface. A masked op's verb /
    tool is simply not generated there.
*   `codebook_delete`: `visibility = {cli: false, mcp: false}`. It exists
    in the registry (so the GUI path and the op reference stay auditable)
    but generates nothing headless. This is how today's absence survives
    generation without inventing a surface.
*   `undo_data_edit`: `visibility = {cli: true (via undo --kind),
    mcp: true (via undo kind)}`, `alias_of: undo`. No separate verb/tool
    is generated; the `undo` entry carries the `kind` parameter on both
    surfaces.
*   `undo_data_edit_group` / `redo_data_edit_group`:
    `visibility = {cli: false, mcp: false}`. History-dialog-only ops
    (grouped History undo, schema v10); they exist in the registry so
    the dispatcher can authorize the GUI path, but generate nothing
    headless.
*   **Masked-name calls:** a client calling a masked or removed name gets
    an explicit error, never silent absence. For names the registry still
    knows (tombstones, §A.7), the error code is `not_available` with a
    message naming the denied operation and, for tombstones, the
    replacement (`use_instead`). For names the registry never knew, the
    platform's own unknown-command error applies (CLI argparse error,
    MCP unknown-tool error) — the registry does not invent names to
    reject them. Mask ownership: the registry entry owns its mask; a
    mask change is a versioned entry change, not a silent edit.
*   **Reads are never masked by default.** All 17 observation ops
    (`instances_list`, `gui_snapshot`, `gui_screenshot`,
    `working_set_list`, `templates`, `plan`, `probe`, `resolve_actress`,
    `enrich_movie`, `history`, `codebook_lookup`, `tmdb_cache`,
    `templates_detail`, `settings_read`, `plans_saved`, `clips_list`,
    `clip_get`) are visible on both headless surfaces today and stay so;
    masking a read is a versioned decision, not a default.

### A.6 Help-text survival rule

Transcription inventory first (§0), then generation: **every**
hand-written help string in the inventory must appear verbatim in
generated output. Concretely: all 36 `add_parser` help strings, the
parser description and epilog, the five global-flag help strings, all
29 `_TOOL_SPECS` descriptions (including the `_TARGETING_TAIL` suffix
where present), the async `execute` description, and the
`_SERVER_INSTRUCTIONS` mutation list. The diff gate (§A.7) fails on any
missing or altered string unless the change is explicitly versioned in
the entry with a migration note. "Requires --yes" / "Requires
confirm=true" hints are part of the strings, not decorations, and
survive for the same reason.

### A.7 Diff-gate rule, stability markers, tombstones

*   **Diff gate:** generated CLI subcommands (argparse help output) and
    MCP tool specs (canonical JSON, sorted keys) must be **byte-identical**
    to today's hand-written ones, or explicitly versioned with a
    migration note in the entry and in `docs/`. Any unversioned diff
    fails the gate. "Byte-identical" for MCP means canonical JSON bytes
    with sorted keys; for CLI it means the rendered `--help` output for
    every verb, not just the parser construction code.
*   **Stability markers:** `stable` (default at adoption for all 34 ops),
    `experimental` (new ops until one release green; generated help text
    carries an "(experimental)" suffix), `deprecated` (still generated,
    help text carries "(deprecated, removed in <version>)").
*   **Tombstones:** a renamed or removed name becomes a tombstone entry:
    `{old_name, removed_in, use_instead, message}`. A tombstoned name
    returns code `not_available` naming the replacement. **Retention
    (decision for the user, §D.4):** this draft proposes tombstones are
    retained until the next major version bump of the app and are never
    reused within retention; after retention they may be dropped (then
    the name becomes simply unknown). The retention rule must be
    confirmed before Phase 2 starts — the diff gate cannot test a rule
    that is undecided.
*   **Version pinning:** registry versions are pinned to matching op
    code (plan-document risk mitigation for correlated failure): the
    registry carries the op set's version stamp, and the self-test
    (§A.9) fails if the registry's op references do not resolve to the
    current `op_*` functions.

### A.8 The `execute` special case and the generic-execute decision

*   **Carried from the plan document, confirmed against code:**
    *   CLI plan-execution: **yes** — `execute` is the CLI's
        plan-execution path today (`execute --plan-id/--plan-file`
        → `load_plan` → `op_execute`), and generation preserves it as a
        hand-written special, not a generated entry.
    *   New generic MCP tool (execute-by-registry-id): **no** — named
        tools stay the agent-facing surface (Alternative E, rejected).
*   **Code agreement check:** the MCP `execute` tool is also plan-based
    (async wrapper around the same `_execute_core`, with `force` and
    per-file progress streaming) — it is not a registry dispatch, and
    neither surface today dispatches by op id. A generic execute-by-id
    tool would therefore be a **new surface**, not a rename, and needs
    its own approval; it is not part of Phase 2. No flag is raised
    against the plan document here — the code agrees with the proposal.
*   **`targeted_plane` skip (distinct rule, not a special case to
    delete):** `gui-snapshot`, `gui-screenshot`, and `mcp-setup` bypass
    the CLI's per-invocation `targeted_plane` wrap, because wrapping
    them would open (and first-run-seed) the target GUI's live database
    file. Generation must preserve this skip as a named rule on those
    entries (`targeted_plane_skip: true`), with the reason recorded in
    the entry. The MCP side has the same shape: snapshot/screenshot ops
    resolve the instance themselves through the registry and perform
    zero data-dir access.

### A.9 Fault isolation per surface + registry self-test

*   **Fault isolation:** a bad entry disables **that entry on that
    surface** with a logged warning, never aborts construction of the
    surface. "Bad" means: unresolvable op reference, duplicate id/name,
    data/call parameter split failure, or a mask referencing an unknown
    surface.
*   **Self-test (runs before any surface serves commands):**
    1.  Every entry's `op` reference resolves to a current `op_*`
        function (version pin, §A.7).
    2.  No duplicate canonical ids, CLI names (including aliases), or
        MCP names.
    3.  Authored data schemas check against live `op_*` signatures
        (introspection assist, Alternative G): every schema parameter
        maps to a real op parameter or a documented surface rendering
        (flat MCP params vs CLI `--set` pairs, §A.3).
    4.  Mask sanity: every masked entry still resolves its op; every
        tombstone names an existing replacement id.
    5.  Help-text inventory: every string in §0 is present in generated
        output (feeds the diff gate).
*   **Self-test failure action (from the plan document's risk
    mitigation):** fail closed for MCP (refuse to serve), refuse with a
    stderr diagnostic for CLI. A surface that cannot prove its registry
    does not serve.

## B. Dispatcher contract (Phase 3)

### B.1 Dispatcher function signature

```python
@dataclass(frozen=True)
class RequestContext:
    actor: str  # "cli" | "mcp" | "user" (§B.3)
    surface: str  # "cli" | "mcp" | "gui"
    confirmed: bool  # top-level attestation (§B.2)
    read_only: bool  # plane safety mode (§B.2)
    instance_id: Optional[str]  # live-GUI targeting, None = own dir
    op_id: str  # canonical id (§A.2)
    parent: Optional["RequestContext"] = None  # nested chain (§B.6)


def dispatch(
    cp: ControlPlane,
    fn: Callable[..., Any],
    *,
    ctx: Optional[RequestContext] = None,
    **params: Any,
) -> Any:
    """Route one op call through the authorize + safety funnel.

    ``fn`` must be a registered op_* function: the dispatcher resolves
    its canonical id via the registry (fn.__name__ minus "op_") and
    fails closed (authorization_denied) on an unregistered function,
    except that `dispatcher._resolve_op_id` accepts an `_op_id` hint for
    a function whose name does not resolve (threaded by registry-generated
    tools and GUI call sites for patched doubles); a hint never overrides
    a resolvable real op name.
    ``ctx=None`` means "nested call": inherit the ambient context (§B.6).
    ``ctx=None`` with no ambient context means "direct-call fallback":
    build a context from the plane (actor=cp.actor,
    read_only=cp.read_only, confirmed=False) — mutations then fail the
    confirm gate, reads pass. That fallback is what keeps direct op_*
    calls valid for trusted local use (§B.7) without silently granting
    them a funnel they did not enter.
    """
```

The dispatcher lives in `dispatcher.py` (built in `f0f3a75`).
It wraps, never replaces, the ops: the authorize hook, the
read-only block, and the confirm gate all run inside `dispatch`, and the
op itself keeps its own `_require_writable` enforcement as defense in
depth (an op called directly still refuses unconfirmed writes on a
read-only plane — the funnel adds authorization, it does not remove
existing gates).

### B.2 Request-context fields and types

| field | type | source at top level | notes |
|---|---|---|---|
| `actor` | `str`, one of `"cli"`, `"mcp"`, `"user"` | CLI → `ACTOR_CLI`; MCP server → `ACTOR_MCP`; GUI plane → `"user"` | §B.3; `"copilot"` is NOT a dispatcher actor |
| `surface` | `str`, one of `"cli"`, `"mcp"`, `"gui"` | the calling frontend | distinguishes delivery (§B.5) from identity (`actor`) |
| `confirmed` | `bool` | CLI `--yes`; MCP `confirm`; GUI dialog gesture | explicit attestation, never inferred |
| `read_only` | `bool` | CLI/MCP `--read-only`; GUI always `False` | plane safety mode, copied from `cp.read_only` at dispatch |
| `instance_id` | `Optional[str]` | CLI `--instance-id` / per-invocation targeting; MCP `instance_id` param; GUI window id | `None` = caller's own startup data dir |
| `op_id` | `str` | resolved from `fn` via the registry | fail-closed on unknown fn |
| `parent` | `Optional[RequestContext]` | set automatically on nested dispatch | the inheritance chain (§B.6) |

Context propagation mechanism (**decided**: context variable, not
parameter threading and not plane mutation). Rationale, stated so the
user can overrule it (§D.7): parameter threading (Alternative I) touches
all 34 op signatures plus every caller and test; plane mutation
(`cp.actor` / `cp.read_only` reassignment per call) is not thread-safe
for the GUI's worker threads and poll loop, and it would smuggle
request state into a long-lived object. A `contextvars.ContextVar`
carrying the ambient `RequestContext` gives nested calls inheritance
without signature churn and without mutating the plane. Interaction
with existing plane fields: `cp.actor` and `cp.read_only` remain the
fallback defaults (§B.1) and the activity-stamping source; the
dispatcher does not rewrite them per call. Hardcoded nested
confirmations (today's enrich-apply commit closure passes
`confirmed=True` to `op_clip_edit` internally) are replaced by
inherited context under §B.6 — the closure dispatches with `ctx=None`
and inherits the outer confirmation instead of asserting its own.

### B.3 Actor vocabulary with per-frontend assignment

Vocabulary (closed): `"cli"`, `"mcp"`, `"user"`. Nothing else is a
dispatcher actor.

| actor | assigned to | plane construction today |
|---|---|---|
| `"cli"` | every CLI invocation | `build_control_plane(..., actor=ACTOR_CLI)` (the default) |
| `"mcp"` | every MCP tool call | `build_control_plane(..., actor=ACTOR_MCP)` in `clip_mcp` `main()` |
| `"user"` | every GUI call | `build_control_plane_from_handles(..., actor="user", read_only=False, instance_id=<window id>)` |

Rules:

*   A bridged agent call entering the GUI session keeps its `"mcp"` (or
    `"cli"`) actor — it is never re-stamped `"user"`. Re-stamping would
    launder an agent action into a user gesture and break the poll's
    own-instance skip (which keys on actor + instance id).
*   `"copilot"` is a GUI-side activity literal, not a dispatcher actor.
    The copilot row is written by the GUI after a plane-gated
    `op_working_set_update`, never through the dispatcher, and the
    dispatcher rejects `actor="copilot"` as a `usage` error if one is
    ever passed. This preserves the undo-migration decision verbatim.
*   Unknown actor strings fail closed (`authorization_denied`): the
    dispatcher never invents an actor.

### B.4 Gate precedence and denial codes

**Precedence (recorded Q4, carried unchanged): authorize denial >
read-only > confirm.** Confirm never overrides an authorize denial,
and a bridge token never waives confirmation (dormant until a bridge
exists; not a Phase 3 test).

**Enumerated denial codes** (existing vocabulary plus one new code):

| code | meaning | exit / delivery |
|---|---|---|
| `authorization_denied` | **NEW.** Allowlist denies this actor this op (§B.8) | CLI exit 2 (must be added to `REFUSAL_CODES`); MCP JSON error payload; GUI plain-language message |
| `read_only` | plane is read-only | CLI exit 2; MCP payload; GUI message |
| `confirmation_required` | mutation without confirmation | CLI exit 2; MCP payload; GUI message |
| `not_found` | unknown id / stale instance | CLI exit 2; MCP payload; GUI message |
| `revision_mismatch` | record changed; current values echoed | CLI exit 2; MCP payload; GUI message |
| `already_undone` | data edit already undone | CLI exit 2; MCP payload; GUI message |
| `ambiguous` | id exists in both undo tables, no kind | CLI exit 2; MCP payload; GUI message |
| `invalid_plan` | plan fails validation | CLI exit 2; MCP payload; GUI message |
| `usage` | malformed call (incl. unknown actor, unknown fn) | CLI exit 2; MCP payload; GUI message |
| `not_undone` | redo of a never-undone edit | MCP payload; **CLI exit 1 today** — see flag below |
| `not_available` | **NEW, registry only.** masked/tombstoned name (§A.5, §A.7) | CLI exit 2 (add to `REFUSAL_CODES`); MCP payload; GUI n/a |
| `operational` | catch-all (default `ControlPlaneError.code`) | CLI exit 1; MCP payload; GUI message |

**Flag (open question §D.1):** `not_undone` is the one refusal code
*not* in today's `REFUSAL_CODES`, so a CLI `redo` of a never-undone
edit exits 1 while every sibling refusal exits 2. The dispatcher
contract must either add `not_undone` to `REFUSAL_CODES` (a versioned
delivery change, recommended for consistency) or document exit 1 for it
as intentional. The draft recommends adding it, but the change is
versioned either way — the diff gate (§A.7) catches it if forgotten.
Still unresolved at the live tree: `not_undone` remains absent from
`REFUSAL_CODES`, so CLI redo of a never-undone edit exits 1. This is a
deferred open decision, not a documented-as-intentional exit code;
adding it to `REFUSAL_CODES` (exit 2) or documenting exit 1 as
intentional both remain open.

### B.5 Per-frontend delivery (never raw codes, never the missing entry)

*   **CLI:** stderr JSON `{"error": {"code": ..., "message": ...}}`,
    exit 2 for `REFUSAL_CODES` (plus `authorization_denied` and
    `not_available` once added), exit 1 otherwise, exit 0 on success.
    JSON on stdout is unchanged. The message names the denied
    **operation**, never the missing allowlist entry (plan-document
    risk mitigation, which supersedes the earlier draft sentence).
*   **MCP:** JSON error payload `{"error": {"code": ..., "message": ...}}`
    plus the target stamp, via the existing `_err` envelope. No exit
    code concept exists on stdio; the code travels in the payload. Same
    message rule as CLI: operation named, policy entry never named.
*   **GUI:** plain-language message through the per-surface translation
    function (recorded Q6: status-bar text, activity row, dialog —
    never raw error codes). Worked mappings the contract requires
    before Phase 3 ships (at least one per surface; the dispatcher
    contract requires the full set, the plan document's Q6 minimum is
    one):
    *   `authorization_denied` → "This action isn't allowed for the
        current caller." (dialog for mutations; status bar otherwise)
    *   `read_only` → "The app is in read-only mode, so this change
        can't be saved."
    *   `confirmation_required` → "This change needs your confirmation
        first." (GUI mutations always carry a gesture, so this fires
        only for bridged calls — which is the point.)
    *   `revision_mismatch` → "This record changed since you opened it.
        Refresh and try again." (recorded Q6 example, carried verbatim)
    *   `not_found` → "That item couldn't be found. It may have been
        removed or the window may have closed."

### B.6 Nested-call inheritance rule with the actor-boundary exception

*   **Rule:** gates fire once per top-level call. A nested dispatch
    (`ctx=None`) inherits the ambient context — actor, confirmation,
    read-only, instance targeting — and is **not** re-gated. This is
    load-bearing for today's nested calls: the clip-enrich apply
    commit closure calls `op_clip_edit` internally with hardcoded
    `confirmed=True` and no `instance_id` (`control_plane.py`, in the
    enrich-apply path); re-running the confirm gate inside would fail
    spuriously, and re-running authorize without the outer actor
    context would deny spuriously. Under this contract the closure
    dispatches with inherited context instead of asserting its own.
*   **Actor-boundary exception:** a nested call that crosses an actor
    boundary re-evaluates fully (authorize + read-only + confirm
    against the new actor). Two defined examples, as the plan document
    requires:
    *   **Crossing (re-evaluate):** a bridged agent call (`actor="mcp"`)
        entering the GUI session (`actor="user"`) — e.g. an agent-driven
        working-set application that the GUI then records. The GUI-side
        leg is gated as `"user"` only if a genuine user gesture attests
        it; otherwise it stays `"mcp"` and is gated as an agent call.
    *   **Not crossing (inherit):** enrich-apply internally calling
        clip-edit under the same actor — same actor, same confirmation,
        no re-gate, no re-prompt.
*   **What counts as a nested call:** any `dispatch` executed while an
    ambient context is set. The dispatcher records the chain via
    `RequestContext.parent` so a denial can name the top-level op as
    well as the nested one (message names operations, never policy
    entries — §B.5).

### B.7 Call-site inventory with completeness check

Verified by grep on 2026-11-04 (production code only; tests exempt):

| group | direct `op_*` call sites | must become |
|---|---|---|
| GUI `rename_app.py` | 13: `op_undo` (batch undo helper), `op_undo_data_edit` + `op_redo_data_edit` (field undo/redo helper), `op_codebook_add`, `op_codebook_edit`, `op_templates_detail` ×2, `op_template_delete`, `op_template_add`, `op_template_edit`, `op_clip_edit` (inspector), `op_execute` (rename), `op_undo_data_edit` (History dialog) | `dispatch()` with GUI context (`actor="user"`, window instance id) |
| GUI dialogs + worker | 7: `clip_database_dialog.py` `op_clip_edit` ×1; `actress_manager_dialog.py` `op_codebook_delete` ×1, `op_codebook_add` ×2, `op_codebook_edit` ×1; `tmdb_worker.py` `op_codebook_edit` ×2 | `dispatch()` with GUI context |
| CLI `run_command` | 31 dispatch sites (every verb; `clips-list` and `clip list` share `op_clips_list`; `undo` covers `op_undo` + `op_undo_data_edit` via `kind`) | registry-generated shells calling `dispatch()` |
| MCP tools | 30 tool functions + the async `execute` wrapper, each calling one op through `_call` | registry-generated specs calling `dispatch()` (the `_call` wrapper's target-stamping + envelope semantics are preserved inside `dispatch`'s MCP delivery, §B.5) |
| Internal nested | 2: enrich-apply commit closure → `op_clip_edit` ×2 (by record id, by path) | `dispatch(ctx=None)` inheriting ambient context (§B.6) |
| **Total to reroute** | **84 sites** (20 GUI + 31 CLI + 31 MCP + 2 nested, counting shared-verb sites once per call expression) | |

**Completeness check (mechanical, part of the contract):** after the
reroute, the following search must return zero unmarked production
call sites:

```text
grep -rn "op_[a-z_0-9]*(" --include="*.py" rename_app.py ui/ cli/ clip_mcp/
  excluding: control_plane.py internals (helpers below the funnel),
             dispatcher.py itself, registry.py, and tests/
```

Every remaining hit must either be a `dispatch(...)` call or carry a
`# direct-op-exception: <reason>` comment naming why it stays direct.
The check fails on any unmarked hit. **Initial exception list
(production): none.** The compatibility rule below is permission to
keep direct calls where justified, not a blanket exemption — each one
must be named.

### B.8 Compatibility rule

**The dispatcher wraps, it does not replace, direct `op_*` calls for
trusted local use.** Direct calls stay valid: tests calling ops
directly, `control_plane.py` internal helpers (e.g. the undo inverse
appliers), and one-off local scripts keep working, running under
`cp.actor` / `cp.read_only` plus their own `confirmed` parameter and
the ops' own `_require_writable` enforcement. What the dispatcher
guarantees is the **frontend funnel**: every GUI, CLI, and MCP call
site routes through `dispatch`. A direct call from frontend code is a
completeness-check failure (§B.7), not a supported alternative.

### B.9 Phase 2 shells re-gate after any reroute

Phase 2 output is **provisional**: generated shells initially call
`op_*` directly (the registry generates shells; the dispatcher does
not exist yet in Phase 2 ordering). After the Phase 3 reroute, every
generated shell calls `dispatch()` instead, and the following re-run
before Phase 3 is declared done: the diff gate (§A.7, generated output
still byte-identical in schema/help terms), the cross-frontend
equivalence tests, and the authorize-hook tests (§B.10). A Phase 3
that skips the re-gate has not proven its own reroute.

### B.10 Authorize-hook tests (what Phase 3 must prove)

From the plan document's item 23, stated as contract requirements:
gate precedence (§B.4) per frontend; denial codes per frontend with
per-frontend delivery (§B.5); denial reasons naming the operation, not
the policy entry; nested-call inheritance (§B.6) with both defined
examples; the actor-boundary re-evaluation example; and the dormant
bridge-token rule kept out of Phase 3 tests (it belongs to bridge
revival criteria, not to this phase).

### B.11 Allowlist: storage, format, management, fail-closed rule

*   **Storage:** `allowlist.json` in the data directory, written
    atomically (write-replace, as `settings_store.py` does), carrying a
    version field. It is data-dir state, not code, so per-machine
    policy does not ship with the app.
*   **Format:** `{version, entries: [{actor, op_id, surfaces[], effect?}]}` —
    an allow-list per actor. An entry permits that actor that op on
    those surfaces; anything unlisted is denied for **mutations**.
    Reads: evaluated only if explicitly listed as denied (§B.12).
    `effect` is optional, `"allow"` by default, `"deny"` for explicit
    denial (the mechanism §B.12's explicit-deny reads rely on).
*   **Management path (decision for the user, §D.2):** no admin UI or
    admin verb exists today. Until one is built, the file is edited
    manually (documented in `docs/`), and Phase 3 ships
    `write_default_allowlist`, but it is never called automatically;
    adoption is manual (a future admin verb may call it). No first-run
    seeding exists. A future admin verb is out of Phase 3 scope unless
    the user adds it.
*   **Fail-closed rule (from the plan document's risk mitigation, kept
    verbatim in spirit):** a missing or corrupt allowlist denies, never
    allows. Concretely: if the file is present but fails to
    parse/validate, the dispatcher denies **all** calls (mutations and
    reads) with `authorization_denied` until the file is repaired; if
    the file is absent, the dispatcher passes everything, because no
    adoption marker distinguishes "never adopted" from "deleted after
    adoption" — the draft's "missing after adoption denies all" is
    therefore unimplemented for the absent case and remains an open
    decision (§D, new item). To avoid bricking upgrades, adoption
    would seed a default allowlist that permits today's behavior
    exactly (all 34 ops for `cli` and `user`; all currently exposed
    tools/verbs for `mcp`); adoption is manual, not first-run.
*   **Disclosure rule:** denial messages name the denied operation,
    never the missing allowlist entry (§B.5).

### B.12 Observation operations and the hook (decided)

**Decided:** all ops route through the dispatcher (completeness,
§B.7), but the authorize hook evaluates **mutations always** and
**reads only when the allowlist explicitly lists the read op as
denied**. Default: reads pass authorize. Rationale: observation ops
(`gui.snapshot`, `gui.screenshot`, `clips.list`, `settings.read`,
etc.) are the agent's eyes; denying them by default breaks the
snapshot/screenshot workflows the app deliberately supports, while
explicit-deny preserves the hook's power for a read the user wants
closed. This decision is flagged for user confirmation (§D.3) because
the plan document left it undecided.

### B.13 Cost comparison: dispatcher vs Alternative I (context threading)

So the user can judge the two candidate Phase 3 shapes on cost, not
just on principle:

| dimension | Dispatcher (this contract) | Alternative I (context param through `op_*`) |
|---|---|---|
| New module | One (`dispatcher.py`) + `RequestContext` + contextvar | None, but 34 signatures change |
| Call sites touched | 84 rerouted mechanically to `dispatch()` (§B.7) | 34 op signatures + 84 call sites + every nested call + every test that calls an op |
| Funnel guarantee | Structural: unregistered fn fails closed; completeness check is mechanical (§B.7) | Conventional: every caller must pass context correctly; a missed caller is a silent hole unless the default is fail-closed |
| Fail-closed default | Built in: unknown fn, unknown actor, missing/corrupt allowlist → deny | Must be designed in: direct calls omitting context need a fail-closed default, which changes existing callers and tests (the plan document's own objection) |
| Nested calls | Ambient contextvar inheritance; actor-boundary exception is one rule (§B.6) | Threaded parameter through nested calls; each nested signature changes too |
| GUI impact | Adapters pass a context; GUI code otherwise unchanged | Every GUI call site gains a parameter |
| Re-gate cost | Phase 2 shells re-gated once (§B.9) | No Phase 2 shells exist to re-gate, but every op test is touched by signature changes |
| Risk shape | Concentrated: one funnel bug breaks all frontends (mitigated by §B.8 compatibility rule + re-gate) | Diffuse: a missed caller or a wrong default breaks one op silently |

**Draft recommendation (not approval):** if Phase 3 ever proceeds, the
dispatcher is the cheaper and more provable shape — its cost is
concentrated in one module and one mechanical reroute, while
Alternative I spreads cost across every op and relies on convention
where the dispatcher relies on structure. The user still decides; this
comparison exists so the decision is costed.

## C. Gate-evidence assessment (stated honestly)

The plan document's Phase 1 gate criteria (Recorded decisions): evidence
that would *open* a Phase 2/3 proposal — any one suffices to open it,
none suffices to approve it without the contracts in §§A–B. The two
criteria are: (a) a second real drift bug attributable to a missing
registry or hook, or (b) a named agent task blocked without the hook.
Decider: the user. Fail action: stop after Phase 1 permanently unless
the user revisits it; Phases 2–3 are not revisited on enthusiasm.

### C.1 Is there a second real drift bug attributable to a missing registry or hook?

**No — not on anything in this session.**

*   The undo-migration findings (session/History batch undos emitting
    `gui.undo` instead of plane `undo` rows; field-edit undo restoring
    memory only while the record stayed edited; the copilot row's
    GUI-side status) were **Phase-1 routing gaps**: GUI paths that had
    not yet been routed onto existing plane ops. They were fixed by
    routing through existing ops (`op_undo`, `op_undo_data_edit`,
    `op_redo_data_edit`) with no registry and no hook involved, and the
    copilot row deliberately stayed GUI-side. A gap fixed without the
    proposed mechanism is not evidence for the proposed mechanism.
    These findings therefore do **not** count toward criterion (a).
*   The closest thing to registry-class drift in this session: the
    full-suite gate caught `tests/test_mcp.py::test_stdio_wire_lists_all_tools`
    failing because its hardcoded tool list missed `template.delete`
    after the template-delete shells landed. That is the exact
    duplication cost a registry would remove (hand-written shells
    drifting from each other) — but it is **not** a real drift bug
    under the criterion: the shipped stdio wire was correct (the tool
    was registered and listed), only the test's expected list was
    stale, the gate caught it before push, and it was fixed in the same
    commit. No user-facing behavior was wrong, nothing shipped
    drifted. A near-miss in the test suite is not a shipped drift bug.
*   No other drift bug surfaced in this session. The plan document's
    own problem statement is candid that the audit "cites no
    user-facing bug caused by" the duplication; this session adds none.

### C.2 Is any named agent task blocked without the hook?

**No.** No agent task has been named in this thread that cannot
proceed without per-actor authorization. Agent access today is
confirm-gated (`working_set.update` included) and read-only-blocked;
nothing in this session failed for lack of an allowlist. A hypothetical
("an agent that must be denied specific mutations while others are
allowed") is not a named blocked task.

### C.3 Conclusion

*   **Gate evidence is NOT met by anything in this session.**
*   **These contracts alone do not approve anything.** They satisfy the
    plan document's "contracts must be supplied before any approval"
    precondition; approval itself still needs gate evidence **and**
    the user's word.
*   **Decider: the user**, per the recorded decisions.
*   **What would change the verdict:**
    1.  A real shipped drift bug traceable to hand-written shells — e.g.
        a tool or verb shipping wrong parameters, a missing op on one
        surface while its sibling surface is correct, or a help-text /
        schema divergence that reaches a user or an agent (not merely a
        test expectation).
    2.  A named agent task that cannot proceed without the hook — e.g. an
        agent that must be denied specific mutations while other agents
        or the user keep them, or a multi-actor deployment where
        confirm-gating alone is insufficient.
    3.  The user revisiting the plan explicitly (Q1 interim status
        notwithstanding) and directing Phase 2 or 3 to proceed — the
        recorded fail action allows exactly this, by the user's word.

## D. Open questions the draft could not settle from code alone

1.  **`not_undone` exit code (§B.4):** CLI `redo` of a never-undone edit
    exits 1 today because `not_undone` is absent from `REFUSAL_CODES`,
    while every sibling refusal exits 2. Add it (recommended,
    versioned) or document exit 1 as intentional? Still unresolved at
    the live tree — see the §B.4 flag.
2.  **Allowlist management (§B.11):** manual JSON edit until an admin
    verb exists — acceptable, or should Phase 3 include the admin verb?
    Is the permissive default allowlist (today's behavior, seeded on
    adoption) the right default?
3.  **Reads through the hook (§B.12):** the draft decides
    explicit-deny-only for reads. Confirm, or should reads be denied by
    default when an allowlist exists?
4.  **Tombstone retention (§A.7):** proposed retention until the next
    major version bump, no reuse within retention. Confirm the duration
    and the reuse rule.
5.  **Headless `codebook_delete` (§A.5):** generation preserves today's
    absence (GUI-only). Should Phase 2 instead mint a `codebook delete`
    verb + `codebook.delete` tool — a new surface needing its own
    approval — or keep the mask?
6.  **Generic execute-by-id (§A.8):** carried as no-new-MCP-tool,
    CLI plan-execution only. Confirm that no generic dispatch tool is
    wanted even as an experimental addition.
7.  **Context propagation (§B.2):** the draft picks a context variable
    over parameter threading and plane mutation. Confirm, or prefer
    explicit threading despite its cost?
8.  **GUI denial delivery (§B.5):** the draft proposes dialog for
    mutation denials, status bar otherwise. Confirm the per-class
    delivery (dialog vs status bar vs activity row only).
9.  **Registry adoption order:** the plan document sequences registry
    (Phase 2) before dispatcher (Phase 3), with shells re-gated after
    the reroute (§B.9). If the user wants only one phase, Alternative H
    (registry only) and Alternative I (hook only) remain the candidate
    shapes — which, if either, is wanted first?
10. **Allowlist adoption marker (§B.11):** absent allowlist currently
    means "not adopted" and passes everything, so "missing after
    adoption denies all" cannot be implemented without a marker
    distinguishing the two states. Adopt a marker (e.g. a versioned
    adoption flag), or keep absent = not-adopted?

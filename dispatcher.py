"""dispatcher — Phase 3 authorize + safety funnel (contracts draft §B).

Every GUI, CLI, and MCP call site routes through :func:`dispatch`. The
dispatcher wraps, never replaces, the ops: the authorize hook, the
read-only block, and the confirm gate run inside ``dispatch``, and each
op keeps its own ``_require_writable`` enforcement as defense in depth
(a direct ``op_*`` call still refuses unconfirmed writes on a read-only
plane — the funnel adds authorization, it does not remove existing
gates). Direct calls stay valid for trusted local use (§B.8); a direct
call from frontend code is a completeness-check failure, not a
supported alternative.

Gate precedence (recorded Q4, carried unchanged): authorize denial >
read-only > confirm. Confirm never overrides an authorize denial.

Allowlist (draft §B.11) — SAFETY DEFAULT, stated plainly: without an
explicitly adopted allowlist (no ``allowlist.json`` in the data dir)
the hook passes everything, so Phase 3 changes the funnel, not current
behavior. Adoption is a separate, manual decision: :func:`write_default_allowlist`
writes the permissive default (today's behavior exactly), and it is
NOT invoked automatically anywhere — no auto-adoption, no adoption UI.
Once adopted (the file exists), a missing-or-corrupt distinction the
draft leaves ambiguous is resolved conservatively: a present but
unparseable/invalid file denies ALL calls (mutations and reads) until
repaired; an absent file means "not adopted" and passes everything
(the draft's "missing after adoption denies all" cannot be told apart
from "never adopted" without an adoption marker the draft does not
specify, so absence is treated as not-adopted rather than bricking
fresh installs).

Reads through the hook (draft §B.12, decided): the authorize hook
evaluates mutations always and reads only when the allowlist
explicitly lists the read op as denied. Entries may carry an optional
``"effect": "deny"`` (default ``"allow"``) so a read can be explicitly
denied; the draft's bare allow-list format has no deny representation,
and this extension is the minimal one that makes §B.12 implementable.
Denial messages name the denied operation, never the missing
allowlist entry.
"""

from __future__ import annotations

import contextvars
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import registry
from control_plane import (
    ACTOR_CLI,
    ACTOR_MCP,
    ControlPlane,
    ControlPlaneError,
)

__all__ = [
    "AuthorizationDeniedError",
    "RequestContext",
    "allowlist_path",
    "ambient_context",
    "current_context",
    "dispatch",
    "gui_context",
    "gui_denial_message",
    "load_allowlist",
    "write_default_allowlist",
]

#: Actors the dispatcher accepts. "copilot" is a GUI-side activity
#: literal, not a dispatcher actor (draft §B.3) — it is rejected as a
#: usage error, while any other unknown actor fails closed as
#: authorization_denied.
ACTORS = ("cli", "mcp", "user")

#: Surface for a fallback context derived from a plane actor.
_ACTOR_SURFACE = {"cli": "cli", "mcp": "mcp", "user": "gui"}

#: Ops whose mutation-ness is conditional on a parameter: a dry run
#: (apply falsy) is a read, so it must keep working without
#: confirmation — exactly as it does today.
_CONDITIONAL_MUTATIONS = {"clip_enrich": "apply", "clip_backfill": "apply"}

#: Allowlist file name inside the data directory.
ALLOWLIST_FILENAME = "allowlist.json"


class AuthorizationDeniedError(ControlPlaneError):
    """The authorize hook denied this actor this op (draft §B.4)."""

    code = "authorization_denied"


@dataclass(frozen=True)
class RequestContext:
    """One top-level call's attestation (draft §B.2).

    ``op_id`` is always derived by :func:`dispatch` from the op
    function (or the ``_op_id`` hint for patched test doubles) — a
    caller-supplied ``op_id`` is overwritten, never trusted, so a
    caller cannot authorize one op as another. ``read_only`` is
    likewise normalized to ``cp.read_only`` at dispatch: the plane is
    the safety-mode authority.
    """

    actor: str  # "cli" | "mcp" | "user"
    surface: str  # "cli" | "mcp" | "gui"
    confirmed: bool  # top-level attestation, never inferred
    read_only: bool  # plane safety mode (normalized at dispatch)
    instance_id: Optional[str]  # live-GUI targeting, None = own dir
    op_id: str = ""  # canonical id, resolved by dispatch
    parent: Optional["RequestContext"] = None  # nested chain (§B.6)


def gui_context(instance_id: Optional[str]) -> RequestContext:
    """The GUI call-site context: a user gesture attests every call.

    Per the recorded Q4 contract, a dialog Accept/Save or a direct
    pick click is the explicit user gesture, so GUI calls always carry
    ``confirmed=True`` — exactly as the pre-dispatcher GUI op calls
    already passed ``confirmed=True``.
    """
    return RequestContext(
        actor="user",
        surface="gui",
        confirmed=True,
        read_only=False,
        instance_id=instance_id,
        op_id="",
    )


# ---------------------------------------------------------------------------
# Ambient context (draft §B.2: context variable, not parameter threading
# and not plane mutation).
# ---------------------------------------------------------------------------

_ambient: contextvars.ContextVar[Optional[RequestContext]] = contextvars.ContextVar(
    "clip_renamer_request_context", default=None
)


def current_context() -> Optional[RequestContext]:
    """The ambient context for this task/thread, if any."""
    return _ambient.get()


class ambient_context:
    """Set the ambient context for a block, restoring it afterwards.

    Used by :func:`dispatch` itself (every dispatched call runs with
    its child context ambient, so deeper nested calls inherit) and by
    ``op_clip_enrich``'s apply path: a direct (non-dispatched) enrich
    call sets ambient context from its own invocation so its nested
    clip-edit commits inherit the outer attestation instead of hitting
    the no-ambient fallback.
    """

    def __init__(self, ctx: RequestContext) -> None:
        self._ctx = ctx
        self._token: Optional[contextvars.Token] = None

    def __enter__(self) -> RequestContext:
        self._token = _ambient.set(self._ctx)
        return self._ctx

    def __exit__(self, *exc: Any) -> None:
        if self._token is not None:
            _ambient.reset(self._token)
            self._token = None


# ---------------------------------------------------------------------------
# Allowlist (draft §B.11).
# ---------------------------------------------------------------------------


def allowlist_path(data_dir: Any) -> Path:
    """The allowlist file for a data directory (a DataDirectory or path)."""
    root = data_dir.root if hasattr(data_dir, "root") else Path(data_dir)
    return Path(root) / ALLOWLIST_FILENAME


def load_allowlist(data_dir: Any) -> Optional[Dict[str, Any]]:
    """Load the adopted allowlist, or ``None`` when not adopted.

    ``None`` means the file is absent: no adoption, the hook passes
    everything. A present file must parse and validate, or the caller
    gets :class:`AllowlistCorrupt` — which the dispatcher turns into
    deny-all (draft §B.11 fail-closed rule).
    """
    path = allowlist_path(data_dir)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AllowlistCorrupt(f"allowlist file {path} is unreadable: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
        raise AllowlistCorrupt(f"allowlist file {path} has no 'entries' list")
    for entry in raw["entries"]:
        if not isinstance(entry, dict) or "actor" not in entry or "op_id" not in entry:
            raise AllowlistCorrupt(f"allowlist file {path} has a malformed entry: {entry!r}")
        surfaces = entry.get("surfaces", [])
        if not isinstance(surfaces, list):
            raise AllowlistCorrupt(f"allowlist file {path} has a malformed entry: {entry!r}")
        if entry.get("effect", "allow") not in ("allow", "deny"):
            raise AllowlistCorrupt(f"allowlist file {path} has a malformed entry: {entry!r}")
    return raw


class AllowlistCorrupt(Exception):
    """A present allowlist file failed to parse or validate."""


def write_default_allowlist(data_dir: Any) -> Path:
    """Adopt the permissive default: today's behavior, exactly.

    Writes ``allowlist.json`` atomically (write-replace, as
    ``settings_store`` does). ``cli`` and ``user`` may run all 32 ops;
    ``mcp`` may run every op reachable on the MCP surface (all except
    GUI-only ``codebook_delete``; ``undo_data_edit`` is covered by the
    ``undo`` verb). This function is NOT called automatically anywhere:
    adoption is a manual decision (a future admin verb may call it).
    """
    entries: List[Dict[str, Any]] = []
    all_ids = [entry.id for entry in registry.ENTRIES]
    mcp_ids = [
        entry.id
        for entry in registry.ENTRIES
        if entry.mcp_visible and entry.mcp_generated and entry.mcp_name is not None
    ]
    # undo_data_edit is reachable via undo + kind, not as its own tool.
    if "undo" in mcp_ids and "undo_data_edit" not in mcp_ids:
        mcp_ids.append("undo_data_edit")
    for op_id in all_ids:
        entries.append({"actor": "cli", "op_id": op_id, "surfaces": ["cli"]})
        entries.append({"actor": "user", "op_id": op_id, "surfaces": ["gui"]})
    for op_id in mcp_ids:
        entries.append({"actor": "mcp", "op_id": op_id, "surfaces": ["mcp"]})
    payload = {"version": 1, "entries": entries}
    path = allowlist_path(data_dir)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------
# Gate evaluation.
# ---------------------------------------------------------------------------

_ENTRIES_BY_ID = {entry.id: entry for entry in registry.ENTRIES}
_ENTRIES_BY_OP = {entry.op_name: entry for entry in registry.ENTRIES}


def _resolve_op_id(fn: Callable[..., Any], hint: Optional[str]) -> str:
    """Resolve a function to its registry id, or fail closed.

    A real op resolves by name. A patched test double (e.g. the MCP
    ``boom`` stub standing in for ``op_templates``) has no registered
    name, so the ``_op_id`` hint threaded by the registry-generated
    tools is accepted as a fallback — but only when the name does NOT
    resolve: a real op can never be authorized as another op via hint.
    """
    name = getattr(fn, "__name__", "")
    if name in _ENTRIES_BY_OP:
        return _ENTRIES_BY_OP[name].id
    if hint is not None and hint in _ENTRIES_BY_ID:
        return hint
    raise AuthorizationDeniedError(f"Operation {name!r} is not a registered control-plane operation.")


def _is_mutation(op_id: str, params: Dict[str, Any]) -> bool:
    """True when this call changes state (draft §B.12).

    Conditional ops (enrich/backfill) are reads when their ``apply``
    flag is falsy — dry runs keep working without confirmation.
    """
    entry = _ENTRIES_BY_ID.get(op_id)
    if entry is None:
        return True  # unknown op: fail closed on the mutation side
    if entry.read_only:
        return False
    flag = _CONDITIONAL_MUTATIONS.get(op_id)
    if flag is not None and not params.get(flag, False):
        return False
    return True


def _authorize(ctx: RequestContext, op_id: str, mutation: bool, data_dir: Any) -> None:
    """The authorize hook: allowlist evaluation (draft §B.11/§B.12)."""
    try:
        allowlist = load_allowlist(data_dir)
    except AllowlistCorrupt:
        # Present but broken: deny everything until repaired.
        raise AuthorizationDeniedError(_denial_message("authorization_denied", op_id, ctx.actor, ctx.surface)) from None
    if allowlist is None:
        return  # not adopted: the hook passes everything
    for entry in allowlist["entries"]:
        if entry.get("actor") == ctx.actor and entry.get("op_id") == op_id and ctx.surface in entry.get("surfaces", []):
            if entry.get("effect", "allow") == "deny":
                raise AuthorizationDeniedError(_denial_message("authorization_denied", op_id, ctx.actor, ctx.surface))
            return
    # No matching allow entry: mutations are denied; reads pass unless
    # explicitly denied (and an explicit deny above would have fired).
    if mutation:
        raise AuthorizationDeniedError(_denial_message("authorization_denied", op_id, ctx.actor, ctx.surface))


#: GUI plain-language denial wordings (draft §B.5). The funnel formats
#: its own denials through this table when the surface is "gui"; the
#: helper is also exported so GUI sites presenting op-level errors can
#: share the same wordings.
_GUI_DENIAL_MESSAGES = {
    "authorization_denied": "This action isn't allowed for the current caller.",
    "read_only": "The app is in read-only mode, so this change can't be saved.",
    "confirmation_required": "This change needs your confirmation first.",
    "revision_mismatch": "This record changed since you opened it. Refresh and try again.",
    "not_found": "That item couldn't be found. It may have been removed or the window may have closed.",
}


def gui_denial_message(code: str) -> str:
    """Plain-language wording for a denial code on the GUI surface."""
    return _GUI_DENIAL_MESSAGES.get(code, "That action couldn't be completed.")


def _denial_message(code: str, op_id: str, actor: str, surface: str) -> str:
    """Format a funnel denial for its surface (draft §B.5).

    CLI/MCP messages name the denied operation, never the missing
    allowlist entry. GUI messages use the plain-language table.
    """
    if surface == "gui":
        return gui_denial_message(code)
    if code == "authorization_denied":
        return f"Operation '{op_id}' is not allowed for actor '{actor}'."
    if code == "read_only":
        return f"Operation '{op_id}' is disabled in read-only mode."
    if code == "confirmation_required":
        return f"Operation '{op_id}' changes state: pass explicit confirmation (CLI: --yes, MCP: confirm=true)."
    return f"Operation '{op_id}' was refused ({code})."


def _fallback_context(cp: ControlPlane, op_id: str) -> RequestContext:
    """The no-ambient fallback (draft §B.1): plane-derived, unconfirmed.

    Mutations fail the confirm gate under this context; reads pass.
    That is what keeps direct ``op_*`` calls valid for trusted local
    use (they do not enter the funnel at all) without silently
    granting a funnelled call an attestation it never made.
    """
    actor = getattr(cp, "actor", ACTOR_CLI)
    return RequestContext(
        actor=actor,
        surface=_ACTOR_SURFACE.get(actor, "cli"),
        confirmed=False,
        read_only=bool(getattr(cp, "read_only", False)),
        instance_id=getattr(cp, "instance_id", None),
        op_id=op_id,
    )


def _run_gates(cp: ControlPlane, ctx: RequestContext, op_id: str, params: Dict[str, Any]) -> bool:
    """Run authorize > read-only > confirm; return whether mutating."""
    if ctx.actor == "copilot":
        # A GUI-side activity literal, never a dispatcher actor (§B.3).
        raise ControlPlaneError(
            "Actor 'copilot' is not a dispatcher actor.",
            code="usage",
        )
    if ctx.actor not in ACTORS:
        raise AuthorizationDeniedError(_denial_message("authorization_denied", op_id, ctx.actor, ctx.surface))
    mutation = _is_mutation(op_id, params)
    _authorize(ctx, op_id, mutation, cp.data_dir)
    if cp.read_only and mutation:
        from control_plane import ReadOnlyError

        raise ReadOnlyError(_denial_message("read_only", op_id, ctx.actor, ctx.surface))
    if mutation and not ctx.confirmed:
        from control_plane import ConfirmationRequiredError

        raise ConfirmationRequiredError(_denial_message("confirmation_required", op_id, ctx.actor, ctx.surface))
    return mutation


def dispatch(
    cp: ControlPlane,
    fn: Callable[..., Any],
    *,
    ctx: Optional[RequestContext] = None,
    _op_id: Optional[str] = None,
    **params: Any,
) -> Any:
    """Route one op call through the authorize + safety funnel.

    ``ctx=None`` means "nested call": inherit the ambient context
    (§B.6) without re-gating. ``ctx=None`` with no ambient context
    means the direct-call fallback: a plane-derived, unconfirmed
    context under which mutations fail the confirm gate and reads
    pass. An explicit ``ctx`` always runs the gates — including when
    it crosses an actor boundary relative to the ambient context
    (the actor-boundary exception, §B.6): the GUI leg of a bridged
    agent call is gated as its own actor, never laundered.

    ``_op_id`` is the registry-generated tools' hint — and the GUI
    call sites' hint — for patched test doubles (see
    :func:`_resolve_op_id`); it never overrides a resolvable real op
    name.
    """
    ambient = _ambient.get()
    op_id = _resolve_op_id(fn, _op_id)
    if ctx is None and ambient is not None:
        # Nested call: inherit everything, do not re-gate (§B.6).
        child = replace(ambient, op_id=op_id, parent=ambient)
        with ambient_context(child):
            return fn(cp, **params)
    if ctx is None:
        ctx = _fallback_context(cp, op_id)
    else:
        # op_id is derived, never caller-supplied; read_only is the
        # plane's, never the context's claim (§B.2).
        ctx = replace(ctx, op_id=op_id, read_only=bool(getattr(cp, "read_only", False)))
    _run_gates(cp, ctx, op_id, params)
    child = replace(ctx, parent=ambient)
    with ambient_context(child):
        return fn(cp, **params)


# Keep the public actor constants importable from the funnel module.
__all__ += ["ACTOR_CLI", "ACTOR_MCP"]

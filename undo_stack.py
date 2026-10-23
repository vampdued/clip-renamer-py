"""undo_stack.py — The session command stack behind Undo/Redo (Ctrl+Z / Ctrl+Y).

A working-set change (a cell edit, an inspector apply, adding or removing
clips, a rename batch) is recorded as a small command object exposing
``undo()`` and ``redo()``. The stack itself is deliberately Qt-free: commands
carry their own data and the callables they need, so the whole mechanism is
unit-testable without a window.

Scope: one stack per session and per project. The window clears it on every
project switch — a command addresses the clips of exactly one working set.
View state (sorting, filtering, column visibility) is never recorded.
"""

from __future__ import annotations

import logging
from typing import Callable, List, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 100


@runtime_checkable
class Command(Protocol):
    """One reversible working-set change."""

    label: str

    def undo(self) -> None:  # pragma: no cover - protocol
        ...

    def redo(self) -> None:  # pragma: no cover - protocol
        ...


class UndoStack:
    """A capped undo/redo history with labels and a change callback.

    ``push`` records a completed change and discards the redo branch. ``undo``
    and ``redo`` move one command across and return it so the caller can report
    what happened (labels, per-command results). A command that raises is
    restored to its stack before the exception propagates, so the history never
    silently loses an entry.
    """

    def __init__(self, limit: int = DEFAULT_LIMIT) -> None:
        self.limit = max(1, int(limit))
        self._undo: List[Command] = []
        self._redo: List[Command] = []
        self._on_changed: Optional[Callable[[], None]] = None

    # ------------------------------------------------------------- querying ---

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    def has(self, predicate: Callable[[Command], bool]) -> bool:
        """True if any stacked command (undo or redo branch) matches."""
        return any(predicate(cmd) for cmd in (*self._undo, *self._redo))

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    @property
    def undo_label(self) -> Optional[str]:
        return getattr(self._undo[-1], "label", None) if self._undo else None

    @property
    def redo_label(self) -> Optional[str]:
        return getattr(self._redo[-1], "label", None) if self._redo else None

    # ------------------------------------------------------------- mutating ---

    def set_changed_callback(self, callback: Optional[Callable[[], None]]) -> None:
        """Registers a no-argument callable invoked after every stack change."""
        self._on_changed = callback

    def push(self, command: Command) -> None:
        """Records a completed change; the redo branch is discarded."""
        self._undo.append(command)
        if len(self._undo) > self.limit:
            # Oldest first: drop the entries the cap pushes out.
            del self._undo[: len(self._undo) - self.limit]
        self._redo.clear()
        self._notify()

    def undo(self) -> Optional[Command]:
        """Runs the newest command's undo and moves it to the redo branch."""
        if not self._undo:
            return None
        command = self._undo.pop()
        try:
            command.undo()
        except Exception:
            self._undo.append(command)
            self._notify()
            raise
        self._redo.append(command)
        self._notify()
        return command

    def redo(self) -> Optional[Command]:
        """Runs the newest redoable command again and moves it back."""
        if not self._redo:
            return None
        command = self._redo.pop()
        try:
            command.redo()
        except Exception:
            self._redo.append(command)
            self._notify()
            raise
        self._undo.append(command)
        self._notify()
        return command

    def drop(self, predicate: Callable[[Command], bool]) -> int:
        """Removes every command matching ``predicate`` from both branches.

        Used when a change is reverted (or re-applied) by another actor — the
        history dialog, the CLI — so the stack cannot replay it again. Returns
        the number of dropped commands.
        """
        before = len(self._undo) + len(self._redo)
        self._undo = [c for c in self._undo if not predicate(c)]
        self._redo = [c for c in self._redo if not predicate(c)]
        dropped = before - len(self._undo) - len(self._redo)
        if dropped:
            self._notify()
        return dropped

    def clear(self) -> None:
        """Forgets all history (project switch, session reset)."""
        if not self._undo and not self._redo:
            return
        self._undo.clear()
        self._redo.clear()
        self._notify()

    # ------------------------------------------------------------ internals ---

    def _notify(self) -> None:
        if self._on_changed is None:
            return
        try:
            self._on_changed()
        except Exception as exc:  # a broken listener must never break history
            logger.warning("Undo stack change callback failed: %s", exc)

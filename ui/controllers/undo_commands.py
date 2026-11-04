"""ui/controllers/undo_commands.py — Commands recorded on the session UndoStack.

Each command carries the data of one working-set change plus the narrow
callables it needs to play that change backwards or forwards. Nothing here
touches widgets directly: the window supplies the apply/add/remove callbacks,
so these objects stay unit-testable with plain functions (see tests/test_undo_stack.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from rename_engine import UndoResult, VideoFile

# The clip fields any command may carry. Shared vocabulary with
# ClipEdit (ui/inspector_panel.py) and the table controller.
EditFields = Dict[str, Any]


@dataclass
class ClipFieldState:
    """One clip's field values captured at the moment of a change."""

    video: VideoFile
    fields: EditFields


@dataclass
class ClipFieldsCommand:
    """A reversible field edit over one or more clips.

    One command shape covers every field change that is not a rename: a table
    cell commit, an inspector Apply (single or bulk), and the Quick-Add Cast
    Chips. ``before``/``after`` hold the same clips in the same order; the
    window's ``applier`` writes one state onto a clip and its table row.

    Step 3: ``data_edit_ids`` holds one captured data-edit id per clip,
    aligned with ``before``/``after`` (None for a clip with no data-edit
    row). When it is set, ``undo_fn``/``redo_fn`` route through the plane
    (``op_undo_data_edit`` / ``op_redo_data_edit`` + hydrate) instead of
    the memory applier; without it the command stays memory-only, exactly
    as before.
    """

    label: str
    before: List[ClipFieldState]
    after: List[ClipFieldState]
    applier: Callable[[VideoFile, EditFields], None]
    data_edit_ids: Optional[List[Optional[int]]] = None
    undo_fn: Optional[Callable[["ClipFieldsCommand"], UndoResult]] = None
    redo_fn: Optional[Callable[["ClipFieldsCommand"], UndoResult]] = None
    last_result: Optional[UndoResult] = None

    def undo(self) -> None:
        if self.undo_fn is not None:
            self.last_result = self.undo_fn(self)
        else:
            self._apply(self.before)

    def redo(self) -> None:
        if self.redo_fn is not None:
            self.last_result = self.redo_fn(self)
        else:
            self._apply(self.after)

    def _apply(self, states: List[ClipFieldState]) -> None:
        for state in states:
            self.applier(state.video, state.fields)


@dataclass
class ClipsCommand:
    """A reversible add or removal of clips in the working set.

    ``entries`` holds (row index, clip) pairs in ascending row order; the
    ascending re-add reconstructs the original layout exactly. ``was_add``
    tells which direction the recorded change went, so undo/redo just play it
    backwards or forwards.
    """

    label: str
    entries: List[Tuple[int, VideoFile]]
    was_add: bool
    adder: Callable[[int, VideoFile], None]
    remover: Callable[[VideoFile], None]
    last_result: Optional[UndoResult] = None

    def undo(self) -> None:
        if self.was_add:
            self._remove_all()
        else:
            self._add_all()

    def redo(self) -> None:
        if self.was_add:
            self._add_all()
        else:
            self._remove_all()

    def _add_all(self) -> None:
        for index, video in self.entries:
            self.adder(index, video)

    def _remove_all(self) -> None:
        for _, video in reversed(self.entries):
            self.remover(video)


@dataclass
class RenameBatchCommand:
    """A recorded rename batch: undo restores the originals, redo re-applies them.

    ``undo_fn`` / ``redo_fn`` are the engine's batch undo / re-apply; ``sync_fn``
    retargets the affected table rows after the files moved, so previews and
    later renames keep working without a full table rebuild.
    """

    label: str
    batch_id: int
    undo_fn: Callable[[int], UndoResult]
    redo_fn: Callable[[int], UndoResult]
    sync_fn: Optional[Callable[[int], None]] = None
    last_result: Optional[UndoResult] = None

    def undo(self) -> None:
        self._run(self.undo_fn)

    def redo(self) -> None:
        self._run(self.redo_fn)

    def _run(self, fn: Callable[[int], UndoResult]) -> None:
        self.last_result = fn(self.batch_id)
        if self.sync_fn is not None:
            self.sync_fn(self.batch_id)

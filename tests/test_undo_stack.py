"""tests/test_undo_stack.py — Unit tests for the session command stack and commands."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from rename_engine import UndoResult, VideoFile
from ui.controllers.undo_commands import (
    ClipFieldsCommand,
    ClipFieldState,
    ClipsCommand,
    RenameBatchCommand,
)
from undo_stack import UndoStack


class _FakeCommand:
    def __init__(self, label, log, explode_on_undo=False):
        self.label = label
        self.log = log
        self.explode_on_undo = explode_on_undo

    def undo(self):
        if self.explode_on_undo:
            raise RuntimeError("boom")
        self.log.append(("undo", self.label))

    def redo(self):
        self.log.append(("redo", self.label))


def test_push_undo_redo_order_and_labels():
    log = []
    stack = UndoStack()
    stack.push(_FakeCommand("first", log))
    stack.push(_FakeCommand("second", log))

    assert stack.can_undo and not stack.can_redo
    assert stack.undo_label == "second"

    command = stack.undo()
    assert command is not None and command.label == "second"
    assert log == [("undo", "second")]
    assert stack.redo_label == "second"
    assert stack.undo_label == "first"

    stack.redo()
    assert log == [("undo", "second"), ("redo", "second")]
    assert stack.undo_label == "second"
    assert not stack.can_redo


def test_empty_stack_undo_and_redo_return_none():
    stack = UndoStack()
    assert stack.undo() is None
    assert stack.redo() is None
    assert stack.undo_label is None and stack.redo_label is None


def test_push_clears_the_redo_branch():
    log = []
    stack = UndoStack()
    stack.push(_FakeCommand("first", log))
    stack.undo()
    assert stack.can_redo

    stack.push(_FakeCommand("changed-mind", log))
    assert not stack.can_redo
    assert stack.undo_label == "changed-mind"


def test_limit_drops_the_oldest_commands_first():
    log = []
    stack = UndoStack(limit=3)
    for name in ("a", "b", "c", "d"):
        stack.push(_FakeCommand(name, log))

    labels = []
    while stack.can_undo:
        labels.append(stack.undo().label)
    assert labels == ["d", "c", "b"]  # "a" fell off the cap


def test_failed_undo_stays_on_the_stack():
    log = []
    stack = UndoStack()
    stack.push(_FakeCommand("breaks", log, explode_on_undo=True))

    with pytest.raises(RuntimeError):
        stack.undo()
    assert stack.can_undo
    assert not stack.can_redo
    assert stack.undo_label == "breaks"


def test_drop_removes_matching_commands_from_both_branches():
    log = []
    stack = UndoStack()
    stack.push(_FakeCommand("keep", log))
    stack.push(_FakeCommand("kill", log))
    stack.undo()  # "kill" is now in the redo branch

    dropped = stack.drop(lambda command: command.label == "kill")
    assert dropped == 1
    assert stack.can_undo and not stack.can_redo
    assert stack.undo_label == "keep"


def test_clear_and_changed_callback_fire():
    notifications = []
    stack = UndoStack()
    stack.set_changed_callback(lambda: notifications.append(True))
    stack.push(_FakeCommand("x", []))
    stack.clear()
    assert not stack.can_undo and not stack.can_redo
    assert len(notifications) == 2


def test_clip_fields_command_round_trip():
    video = VideoFile("clip.mkv")
    attrs = {"movie": "movie_name", "heroines": "heroines"}

    def applier(v, fields):
        for name, value in fields.items():
            setattr(v, attrs[name], value)

    command = ClipFieldsCommand(
        label="Cast edit",
        before=[ClipFieldState(video, {"movie": "Old", "heroines": ["A"]})],
        after=[ClipFieldState(video, {"movie": "New", "heroines": ["A", "B"]})],
        applier=applier,
    )
    command.redo()
    assert video.movie_name == "New" and video.heroines == ["A", "B"]
    command.undo()
    assert video.movie_name == "Old" and video.heroines == ["A"]


def test_clips_command_round_trips_add_and_remove():
    table = []
    first, second = VideoFile("a.mkv"), VideoFile("b.mkv")

    def adder(index, video):
        table.insert(index, video)

    def remover(video):
        table.remove(video)

    added = ClipsCommand(
        label="Add 2 clip(s)",
        entries=[(0, first), (1, second)],
        was_add=True,
        adder=adder,
        remover=remover,
    )
    table.extend([first, second])
    added.undo()
    assert table == []
    added.redo()
    assert table == [first, second]

    removed = ClipsCommand(
        label="Remove 2 clip(s)",
        entries=[(0, first), (1, second)],
        was_add=False,
        adder=adder,
        remover=remover,
    )
    removed.redo()
    assert table == []
    removed.undo()
    assert table == [first, second]


def test_rename_batch_command_runs_callbacks_and_reports_results():
    synced = []
    first = UndoResult(success_count=2, issues=[])
    second = UndoResult(success_count=1, issues=["one missing"])

    command = RenameBatchCommand(
        label="Rename 2 file(s)",
        batch_id=7,
        undo_fn=lambda batch_id: first,
        redo_fn=lambda batch_id: second,
        sync_fn=lambda batch_id: synced.append(batch_id),
    )
    command.undo()
    assert command.last_result is first
    assert synced == [7]

    command.redo()
    assert command.last_result is second
    assert synced == [7, 7]

"""End-to-end tests for the rename flow: plan once, then execute that plan.

The window has two entry points into execution — the Rename button (plan then
confirm) and the dry run's "Rename Now" (preview then execute the same plan).
These tests pin both onto a single planned object.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

app = QApplication.instance() or QApplication([])

import rename_app as rename_app_module
from rename_app import ClipRenamerApp, VideoFile
from rename_engine import RenamePlan


@pytest.fixture
def renamer_app(tmp_path):
    from data_directory import DataDirectory

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield window
    window.close()


@pytest.fixture
def no_modals(monkeypatch):
    """Silence the confirmation and summary modals so a rename runs to completion."""

    class SilentSummaryDialog:
        def __init__(self, payload, parent=None):
            self.payload = payload

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(rename_app_module, "RenameSummaryDialog", SilentSummaryDialog)


def _stage_clip(window, directory, filename, movie, year="2024", source="SRC"):
    """Put a real file on disk and its clip row in the table, as a user edit would."""
    path = directory / filename
    path.write_text("video")
    video = VideoFile(str(path))
    video.media_info = {"resolution": "1080p"}
    window._add_video_to_table(video)
    row = video._table_row
    window.file_table.item(row, window.COL_MOVIE).setText(movie)
    window.file_table.item(row, window.COL_YEAR).setText(year)
    window.file_table.item(row, window.COL_SOURCE).setText(source)
    return video


def _count_plans(window):
    """Wrap plan_batch so a test can assert how many times a run planned."""
    calls = []
    original = window.rename_engine.plan_batch

    def counting_plan_batch(files, options=None):
        calls.append(list(files))
        return original(files, options)

    window.rename_engine.plan_batch = counting_plan_batch
    return calls


def test_rename_files_plans_once_then_moves_the_file(renamer_app, no_modals, tmp_path):
    calls = _count_plans(renamer_app)

    video = _stage_clip(renamer_app, tmp_path, "rough cut.mp4", "My Movie")
    renamer_app.file_table.selectRow(video._table_row)

    renamer_app.rename_files()

    assert len(calls) == 1, "the direct rename path must plan exactly once"
    expected = tmp_path / "My.Movie.2024.1080p.SRC.HN0.mp4"
    assert expected.exists()
    assert video.filepath == str(expected)
    assert not (tmp_path / "rough cut.mp4").exists()
    # The table now carries the new name as the clip's identity.
    assert renamer_app.file_table.item(video._table_row, renamer_app.COL_ORIGINAL).text() == expected.name


class _RecordingPlanDialog:
    """Stands in for the modal dry-run dialog: records the plan, then approves it."""

    instances = []

    def __init__(self, plan, parent=None):
        self.plan = plan
        self.execute_plan = True
        _RecordingPlanDialog.instances.append(self)

    def exec(self):
        return QDialog.DialogCode.Accepted


def test_dry_run_executes_the_very_plan_it_showed(renamer_app, no_modals, monkeypatch, tmp_path):
    calls = _count_plans(renamer_app)

    executed = []
    original_execute = renamer_app._execute_plan

    def recording_execute(plan, confirm=True):
        executed.append(plan)
        return original_execute(plan, confirm)

    renamer_app._execute_plan = recording_execute
    _RecordingPlanDialog.instances = []
    monkeypatch.setattr(rename_app_module, "RenamePlanDialog", _RecordingPlanDialog)

    video = _stage_clip(renamer_app, tmp_path, "rough cut.mp4", "My Movie")
    renamer_app.file_table.clearSelection()

    renamer_app.show_dry_run_dialog()

    assert len(calls) == 1, "the dry run must not plan a second time"
    assert len(_RecordingPlanDialog.instances) == 1
    shown_plan = _RecordingPlanDialog.instances[0].plan
    assert isinstance(shown_plan, RenamePlan)
    assert executed == [shown_plan], "the plan shown must be the plan executed"

    expected = tmp_path / "My.Movie.2024.1080p.SRC.HN0.mp4"
    assert video.filepath == str(expected)
    assert expected.exists()
    # Approving a dry run must not rewrite the table selection.
    assert not renamer_app.file_table.selectionModel().hasSelection()


def test_build_rename_plan_scopes_to_selection_or_all_rows(renamer_app, tmp_path):
    first = _stage_clip(renamer_app, tmp_path, "one.mp4", "First Movie")
    second = _stage_clip(renamer_app, tmp_path, "two.mp4", "Second Movie")

    renamer_app.file_table.clearSelection()
    whole_table = renamer_app.build_rename_plan(True)
    assert [item.video for item in whole_table.items] == [first, second]

    renamer_app.file_table.selectRow(second._table_row)
    selected_only = renamer_app.build_rename_plan(True)
    assert [item.video for item in selected_only.items] == [second]

    everything = renamer_app.build_rename_plan(False)
    assert [item.video for item in everything.items] == [first, second]

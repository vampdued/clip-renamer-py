"""tests/test_undo_app.py — Session undo/redo across the window (Ctrl+Z / Ctrl+Y)."""

import os
import sys

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import rename_app as rename_app_module
from rename_app import ClipRenamerApp, VideoFile
from ui.inspector_panel import ClipEdit

app = QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path):
    from data_directory import DataDirectory

    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    win._queue_probe_batch = lambda filepaths: None
    yield win
    win.close()


@pytest.fixture
def no_modals(monkeypatch):
    class SilentSummaryDialog:
        def __init__(self, payload, parent=None):
            self.payload = payload

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(rename_app_module, "RenameSummaryDialog", SilentSummaryDialog)


def _add_clip(win, path):
    video = VideoFile(str(path))
    video.media_info = {"resolution": "1080p"}
    win._add_video_to_table(video)
    return video


def _clip_files(win):
    return [v.filepath for v in win.table_controller.clips]


def test_cell_edit_undo_and_redo_mirror_model_and_row(window, tmp_path):
    clip = tmp_path / "clip.mkv"
    clip.write_text("x")
    video = _add_clip(window, clip)
    assert not window.undo_stack.can_undo

    window.file_table.item(0, window.COL_MOVIE).setText("Edited Movie")
    assert video.movie_name == "Edited Movie"
    assert window.undo_stack.can_undo
    assert window.undo_stack.undo_label == "Movie edit"

    window.undo_session_command()
    assert video.movie_name == "clip"
    assert window.file_table.item(0, window.COL_MOVIE).text() == "clip"
    assert window.undo_stack.can_redo

    window.redo_session_command()
    assert video.movie_name == "Edited Movie"
    assert window.file_table.item(0, window.COL_MOVIE).text() == "Edited Movie"


def test_cast_cell_edit_round_trips_lists(window, tmp_path):
    clip = tmp_path / "cast.mkv"
    clip.write_text("x")
    video = _add_clip(window, clip)

    window.file_table.item(0, window.COL_HEROINES).setText("Alice, Bea")
    assert video.heroines == ["Alice", "Bea"]

    window.undo_session_command()
    assert video.heroines == []

    window.redo_session_command()
    assert video.heroines == ["Alice", "Bea"]


def test_inspector_apply_undoes_all_changed_fields(window, tmp_path, monkeypatch):
    clip = tmp_path / "insp.mkv"
    clip.write_text("x")
    video = _add_clip(window, clip)
    window.file_table.selectRow(0)

    monkeypatch.setattr(
        window.inspector_panel,
        "collect",
        lambda: ClipEdit(movie="Refined", year="2020", heroines=["Ann"]),
    )
    window.update_selected_from_form()

    assert (video.movie_name, video.year, video.heroines) == ("Refined", "2020", ["Anna Ben"])
    assert window.undo_stack.undo_label == "Inspector edit"

    window.undo_session_command()
    assert video.movie_name == "insp"
    assert (video.year, video.heroines) == ("", [])
    assert window.file_table.item(0, window.COL_MOVIE).text() == "insp"

    window.redo_session_command()
    assert (video.movie_name, video.year, video.heroines) == ("Refined", "2020", ["Anna Ben"])


def test_bulk_edit_records_one_command_for_all_clips(window, tmp_path, monkeypatch):
    first = _add_clip(window, tmp_path / "a.mkv")
    (tmp_path / "a.mkv").write_text("x")
    second = _add_clip(window, tmp_path / "b.mkv")
    (tmp_path / "b.mkv").write_text("x")
    window.file_table.selectAll()

    monkeypatch.setattr(window.inspector_panel, "collect", lambda: ClipEdit(source="SRC"))
    window.apply_bulk_edit()

    assert first.source == "SRC" and second.source == "SRC"
    assert window.undo_stack.undo_label == "Bulk edit (2 clips)"

    window.undo_session_command()
    assert first.source == "" and second.source == ""

    window.redo_session_command()
    assert first.source == "SRC" and second.source == "SRC"


def test_added_clips_undo_removes_and_redo_restores(window, tmp_path):
    paths = []
    for name in ("one.mkv", "two.mkv"):
        path = tmp_path / name
        path.write_text("x")
        paths.append(path)

    window.process_selected_files([str(p) for p in paths])
    assert window.table_controller.row_count() == 2
    added_order = _clip_files(window)
    assert sorted(added_order) == sorted(str(p) for p in paths)
    assert window.undo_stack.undo_label == "Add 2 clip(s)"

    window.undo_session_command()
    assert window.table_controller.row_count() == 0

    window.redo_session_command()
    assert _clip_files(window) == added_order


def test_removed_clip_undo_restores_its_position(window, tmp_path):
    paths = []
    for name in ("one.mkv", "two.mkv", "three.mkv"):
        path = tmp_path / name
        path.write_text("x")
        paths.append(path)
    window.process_selected_files([str(p) for p in paths])
    original_order = _clip_files(window)

    window.file_table.selectRow(1)
    window.remove_selected_files()
    assert window.table_controller.row_count() == 2
    assert window.undo_stack.undo_label == "Remove 1 clip(s)"

    window.undo_session_command()
    assert window.table_controller.row_count() == 3
    assert _clip_files(window) == original_order

    window.redo_session_command()
    assert window.table_controller.row_count() == 2


def test_rename_batch_undo_retargets_rows_and_redo_reapplies(window, no_modals, tmp_path):
    clip = tmp_path / "rough cut.mp4"
    clip.write_text("video")
    video = _add_clip(window, clip)
    window.file_table.item(0, window.COL_MOVIE).setText("My Movie")
    window.file_table.selectRow(0)

    window.rename_files()
    renamed = video.filepath
    assert renamed != str(clip) and os.path.exists(renamed)
    assert video.original_basename_no_ext == "rough cut"
    assert window.undo_stack.undo_label.startswith("Rename")

    window.undo_session_command()
    assert os.path.exists(str(clip)) and not os.path.exists(renamed)
    assert video.filepath == str(clip)
    assert video.original_basename_no_ext == "rough cut"
    assert window.file_table.item(video._table_row, window.COL_ORIGINAL).text() == clip.name
    assert window.undo_stack.undo_label == "Movie edit"  # only the edit remains undoable

    window.redo_session_command()
    assert os.path.exists(renamed) and not os.path.exists(str(clip))
    assert video.filepath == renamed
    assert video.original_basename_no_ext == "rough cut"
    assert window.file_table.item(video._table_row, window.COL_ORIGINAL).text() == os.path.basename(renamed)


def test_external_batch_joins_the_stack_and_external_undo_drops_it(window, tmp_path):
    clip = tmp_path / "external.mkv"
    clip.write_text("x")
    _add_clip(window, clip)

    # A rename performed by the CLI/MCP: the engine records the batch, the
    # activity feed announces it — the window adopts it via the 1 s poll.
    plan = window._plan_rows([0])
    result = window.rename_engine.execute_plan(plan, window._rename_options())
    assert result.renamed == 1 and result.batch_id is not None
    assert not window.undo_stack.can_undo  # not yet: no poll, no GUI action

    window.activity_repo.record(
        actor="cli",
        operation="execute",
        summary=f"Renamed {result.renamed} file(s)",
        details={"batch_id": result.batch_id},
    )
    window._poll_activity_events()
    assert window.undo_stack.can_undo
    assert "cli" in window.undo_stack.undo_label

    window.undo_session_command()
    assert os.path.exists(str(clip))
    assert window.undo_stack.can_redo

    # The CLI undoes the same batch: the stale command must not replay.
    window.activity_repo.record(
        actor="cli",
        operation="undo",
        summary="undid",
        details={"batch_id": result.batch_id},
    )
    window._poll_activity_events()
    assert not window.undo_stack.can_redo


def test_project_switch_clears_the_stack(window, tmp_path):
    clip = tmp_path / "s.mkv"
    clip.write_text("x")
    _add_clip(window, clip)
    window.file_table.item(0, window.COL_MOVIE).setText("Movie X")
    assert window.undo_stack.can_undo

    window.new_project()
    assert not window.undo_stack.can_undo
    assert not window.undo_stack.can_redo
    assert window.table_controller.row_count() == 0


def test_refresh_file_list_is_not_an_undoable_change(window, tmp_path):
    clip = tmp_path / "r.mkv"
    clip.write_text("x")
    _add_clip(window, clip)
    assert not window.undo_stack.can_undo

    window.refresh_file_list()
    assert window.table_controller.row_count() == 1
    assert not window.undo_stack.can_undo

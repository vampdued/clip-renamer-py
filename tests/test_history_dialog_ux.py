"""tests/test_history_dialog_ux.py — Unit tests for the responsive History & Undo dialog UX."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from design_system import DSMasterDetailView
from ui.dialogs.history_dialog import (
    RenameHistoryDialog,
)


def _sample_history_data():
    return [
        {
            "id": 101,
            "timestamp": "2026-10-27T19:22:06",
            "renames": [
                {
                    "src": "C:/Movies/Source.Movie.2024.mkv",
                    "dst": "C:/Movies/Target.Movie.2024.cr_yg0112f9mn.mkv",
                    "clip_id": "cr_yg0112f9mn",
                    "undo_state": "renamed",
                }
            ],
            "applied_items": 1,
            "undone_items": 0,
        }
    ]


def _sample_data_edits():
    return [
        {
            "id": 201,
            "created_at": "2026-10-27T20:15:00",
            "actor": "GUI",
            "operation": "clip.edit",
            "target": "cr_yg0112f9mn",
            "summary": "Updated movie year to 2024",
            "forward": {"year": 2024},
            "is_undone": False,
            "undo_group_id": None,
        }
    ]


def test_history_dialog_structure_and_components():
    _ = QApplication.instance() or QApplication([])
    history = _sample_history_data()
    edits = _sample_data_edits()

    dialog = RenameHistoryDialog(history, undo_callback=lambda *a: None, data_edits=edits)
    try:
        # Check master-detail view
        assert isinstance(dialog.master_detail, DSMasterDetailView)
        assert dialog.master_detail.master_widget is not None
        assert dialog.master_detail.detail_widget is not None

        # Check total rows
        assert dialog.summary_table.rowCount() == 2

        # Check filter segment pill counts
        assert "All (2)" in dialog.btn_filter_all.text()
        assert "Batches (1)" in dialog.btn_filter_batches.text()
        assert "Data Edits (1)" in dialog.btn_filter_edits.text()

        # Check icons on action buttons
        assert dialog.reapply_button._icon_name == "redo"
        assert dialog.undo_button._icon_name == "undo"
        assert dialog.undo_button._variant == "danger"
    finally:
        dialog.close()


def test_history_dialog_category_filtering():
    _ = QApplication.instance() or QApplication([])
    dialog = RenameHistoryDialog(
        _sample_history_data(),
        undo_callback=lambda *a: None,
        data_edits=_sample_data_edits(),
    )
    try:
        # Filter to Batches only
        dialog._set_filter_mode("batch")
        assert not dialog.summary_table.isRowHidden(0)  # batch row
        assert dialog.summary_table.isRowHidden(1)  # data edit row

        # Filter to Data Edits only
        dialog._set_filter_mode("data_edit")
        assert dialog.summary_table.isRowHidden(0)  # batch row
        assert not dialog.summary_table.isRowHidden(1)  # data edit row

        # Reset to All
        dialog._set_filter_mode("all")
        assert not dialog.summary_table.isRowHidden(0)
        assert not dialog.summary_table.isRowHidden(1)
    finally:
        dialog.close()


def test_history_dialog_search_filtering():
    _ = QApplication.instance() or QApplication([])
    dialog = RenameHistoryDialog(
        _sample_history_data(),
        undo_callback=lambda *a: None,
        data_edits=_sample_data_edits(),
    )
    try:
        # Search by Clip ID in the batch
        dialog.search_input.setText("cr_yg0112f9mn")
        # Both batch and edit have cr_yg0112f9mn
        assert not dialog.summary_table.isRowHidden(0)
        assert not dialog.summary_table.isRowHidden(1)

        # Search by operation
        dialog.search_input.setText("clip.edit")
        assert dialog.summary_table.isRowHidden(0)
        assert not dialog.summary_table.isRowHidden(1)

        # Search non-matching text
        dialog.search_input.setText("non_existent_token_xyz")
        assert dialog.summary_table.isRowHidden(0)
        assert dialog.summary_table.isRowHidden(1)
        assert "No matching history records" in dialog.details_text.toPlainText()

        # Clear search
        dialog.search_input.clear()
        assert not dialog.summary_table.isRowHidden(0)
        assert not dialog.summary_table.isRowHidden(1)
    finally:
        dialog.close()


def test_history_dialog_copy_interactions():
    _ = QApplication.instance() or QApplication([])
    dialog = RenameHistoryDialog(
        _sample_history_data(),
        undo_callback=lambda *a: None,
        data_edits=_sample_data_edits(),
    )
    try:
        dialog.summary_table.selectRow(0)
        dialog._on_copy_details()
        clipboard_text = QApplication.clipboard().text()
        assert "Rename Batch #101" in clipboard_text
        assert "Target.Movie.2024.cr_yg0112f9mn.mkv" in clipboard_text

        # Test clicking copy anchor
        dialog._on_anchor_clicked(QUrl("copy:cr_yg0112f9mn"))
        assert QApplication.clipboard().text() == "cr_yg0112f9mn"
    finally:
        dialog.close()

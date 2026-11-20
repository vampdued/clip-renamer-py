"""tests/test_history_dialog_ux.py — Unit tests for the responsive History & Undo dialog UX."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from design_system import DSMasterDetailView
from design_system.tokens import SpatialTokens
from ui.dialogs.history_dialog import (
    RenameHistoryDialog,
)


def _sample_history_data():
    return [
        {
            "id": 101,
            "timestamp": "2026-10-27T19:22:06.627458",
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
            "created_at": "2026-10-27T20:15:00.123456",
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
        assert "Data edits (1)" in dialog.btn_filter_edits.text()

        # Check icons on action buttons
        assert dialog.reapply_button._icon_name == "redo"
        assert dialog.undo_button._icon_name == "undo"
        assert dialog.undo_button._variant == "danger"

        # Check table and splitter styling
        assert dialog.summary_table.objectName() == "HistoryTable"
        assert dialog.master_detail.splitter.handleWidth() == 1
        assert dialog.btn_filter_all.property("active") == "true"
        assert dialog.btn_filter_batches.property("active") == "false"

        # Check unified heights (SpatialTokens.CONTROL_HEIGHT = 28)
        assert dialog.search_input.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.btn_filter_all.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.btn_filter_batches.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.btn_filter_edits.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.copy_details_button.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.reapply_button.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.undo_button.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.close_button.maximumHeight() == SpatialTokens.CONTROL_HEIGHT
        assert dialog.summary_table.verticalHeader().defaultSectionSize() == SpatialTokens.CONTROL_HEIGHT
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


def test_history_dialog_copy_and_formatting():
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
        assert "Rename batch #101" in clipboard_text
        assert "Target.Movie.2024.cr_yg0112f9mn.mkv" in clipboard_text

        # Verify consistent timestamp formatting (2026-10-27 19:22:06 in both list and details)
        list_ts = dialog.summary_table.item(0, 0).text()
        assert list_ts == "2026-10-27 19:22:06"
        assert "2026-10-27 19:22:06" in dialog.details_text.toPlainText()
        assert "T19:22:06.627458" not in dialog.details_text.toPlainText()

        # Check fixed-width label column and proper spacing in generated HTML
        raw_html = dialog._batch_details_html(dialog.history_data[0])
        assert f"width: {SpatialTokens.LABEL_COL_WIDTH}px" in raw_html
        assert "Clip ID:" in raw_html
        assert "[Copy ID]" in raw_html

        # Test clicking copy anchor
        dialog._on_anchor_clicked(QUrl("copy:cr_yg0112f9mn"))
        assert QApplication.clipboard().text() == "cr_yg0112f9mn"
    finally:
        dialog.close()


def test_history_fixed_columns_fit_timestamp_and_kind():
    """Eyeball 2026-11-06: Date & Time showed "2026-10-27 ..." and Kind
    "Rename ..." — the old hardcoded 145/95 left no slack for the
    timestamp or the kind label. Both columns must fit their content."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetrics

    from design_system.font_config import get_ui_font

    _ = QApplication.instance() or QApplication([])
    dialog = RenameHistoryDialog(_sample_history_data(), undo_callback=lambda *a: None, data_edits=_sample_data_edits())
    try:
        table = dialog.summary_table
        fm = QFontMetrics(get_ui_font(13))
        for col, sample in [(0, "2026-10-27 12:14:16"), (1, "Rename batch"), (1, "Data edit")]:
            area = table.columnWidth(col) - 2 * 8  # QSS HistoryTable item padding
            assert fm.elidedText(sample, Qt.TextElideMode.ElideMiddle, area) == sample
    finally:
        dialog.close()

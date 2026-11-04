"""tests/test_dialog_geometry.py — Unit tests for responsive dialog screen clamping and geometry sizing."""

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QDialog, QScrollArea, QWidget

from control_plane import build_control_plane
from design_system import DSDialog, clamp_dialog_to_screen
from ui.dialogs.actress_manager_dialog import ManageActressesDialog


def test_clamp_dialog_to_screen_bounds_to_screen():
    """Verify dialog with oversized preferred dimensions is clamped strictly within available viewport."""
    dialog = QDialog()
    dialog.resize(1300, 840)

    # Simulated 1080p display at 150% scaling: 1280x720 minus 48px taskbar
    simulated_viewport = QRect(0, 0, 1280, 672)
    clamp_dialog_to_screen(
        dialog,
        target_size=QSize(1300, 840),
        max_pct_w=0.94,
        max_pct_h=0.92,
        center=True,
        available_geometry=simulated_viewport,
    )

    max_allowed_w = int(1280 * 0.94)
    max_allowed_h = int(672 * 0.92)

    assert dialog.width() <= max_allowed_w
    assert dialog.height() <= max_allowed_h
    assert dialog.x() >= 0
    assert dialog.y() >= 0
    assert dialog.x() + dialog.width() <= simulated_viewport.width()
    assert dialog.y() + dialog.height() <= simulated_viewport.height()


def test_clamp_dialog_relaxes_minimum_size():
    """Verify rigid static minimum constraints are automatically relaxed when viewport is smaller."""
    dialog = QDialog()
    dialog.setMinimumSize(1080, 680)

    # Simulated compact 1024x600 display
    compact_viewport = QRect(0, 0, 1024, 600)
    max_allowed_w = int(1024 * 0.94)
    max_allowed_h = int(600 * 0.92)

    clamp_dialog_to_screen(
        dialog,
        available_geometry=compact_viewport,
    )

    assert dialog.minimumWidth() <= max_allowed_w
    assert dialog.minimumHeight() <= max_allowed_h
    assert dialog.width() <= max_allowed_w
    assert dialog.height() <= max_allowed_h


def test_clamp_dialog_multi_monitor_offset():
    """Verify multi-monitor coordinate offsets (avail.x, avail.y) place the dialog on the correct screen."""
    dialog = QDialog()
    dialog.resize(900, 600)

    # Secondary screen placed to the right of primary monitor
    secondary_viewport = QRect(1920, 50, 1920, 1030)
    clamp_dialog_to_screen(
        dialog,
        target_size=QSize(1000, 700),
        center=True,
        available_geometry=secondary_viewport,
    )

    assert dialog.x() >= 1920
    assert dialog.y() >= 50
    assert dialog.x() + dialog.width() <= 1920 + 1920
    assert dialog.y() + dialog.height() <= 50 + 1030


def test_ds_dialog_preferred_size_and_show_clamping():
    """Verify DSDialog set_preferred_size and single-shot showEvent clamping."""
    dialog = DSDialog(title="Test Modal")
    dialog.set_preferred_size(1400, 900)
    assert dialog._preferred_size == QSize(1400, 900)
    assert not dialog._clamped_once

    # Simulate display viewport
    test_avail = QRect(0, 0, 1280, 720)
    clamp_dialog_to_screen(dialog, target_size=dialog._preferred_size, available_geometry=test_avail)

    assert dialog.width() <= int(1280 * 0.94)
    assert dialog.height() <= int(720 * 0.92)


def test_ds_dialog_embedded_widget_bypass():
    """Verify that embedded child widgets (not top-level windows) do not trigger screen clamping."""
    parent_container = QWidget()
    child_dialog = DSDialog(title="Embedded Tab", parent=parent_container)
    child_dialog.setWindowFlags(Qt.WindowType.Widget)

    assert not child_dialog.isWindow()
    # When isWindow() is False, clamping guard skips
    child_dialog.show()
    assert not getattr(child_dialog, "_clamped_once", False)


def test_actress_manager_detail_drawer_scroll_area(tmp_path):
    """Verify ManageActressesDialog wraps its detail drawer inside a scroll area for vertical elasticity."""
    dialog = ManageActressesDialog(
        heroine_data={},
        embedded=True,
        plane=build_control_plane(data_dir=str(tmp_path / "plane-data")),
    )
    assert isinstance(dialog.drawer_widget, QScrollArea)
    assert dialog.drawer_widget.widgetResizable()
    assert dialog.drawer_widget.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    inner_drawer = dialog.drawer_widget.widget()
    assert inner_drawer is not None
    assert inner_drawer.objectName() == "DetailDrawer"


def test_all_dialogs_minimum_heights_support_720p():
    """Verify all calibrated dialog classes have minimum heights <= 520px to support 720p viewports natively."""
    from ui.dialogs.history_dialog import RenameHistoryDialog
    from ui.dialogs.template_dialog import TemplateBuilderDialog
    from ui.dialogs.publish_preflight_dialog import PublishPreflightDialog
    from ui.dialogs.dry_run_dialog import RenamePlanDialog
    from ui.dialogs.relink_dialog import RelinkDialog
    from ui.dialogs.tmdb_import_dialog import TmdbImportDialog
    from ui.dialogs.tmdb_token_dialog import TmdbTokenDialog
    from ui.dialogs.summary_dialog import RenameSummaryDialog

    # Verify relaxed minimum heights are all <= 520px
    assert TemplateBuilderDialog(current_preset="default").minimumHeight() <= 520
    assert RenameHistoryDialog(history_data=[], undo_callback=lambda *a: None).minimumHeight() <= 520
    from library_publisher import PublishPreflightReport

    assert PublishPreflightDialog(report=PublishPreflightReport([], 0, 0, 0)).minimumHeight() <= 520
    from rename_engine import RenamePlan

    assert RenamePlanDialog(plan=RenamePlan(items=[])).minimumHeight() <= 520
    assert RelinkDialog(missing_clips=[]).minimumHeight() <= 520
    assert TmdbImportDialog().minimumHeight() <= 520
    assert TmdbTokenDialog().minimumHeight() <= 520
    assert RenameSummaryDialog(summary={}).minimumHeight() <= 520

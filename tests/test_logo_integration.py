"""Tests for application logo and icon integration."""

import os
import sys
import pytest
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

app = QApplication.instance() or QApplication([])

from rename_app import get_app_icon, get_app_logo_pixmap, ClipRenamerApp


@pytest.fixture
def renamer_app(tmp_path):
    from data_directory import DataDirectory

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield window
    window.close()


def test_logo_files_exist():
    assert os.path.exists("assets/icons/app_icon.png")
    assert os.path.exists("assets/icons/app.ico")
    assert os.path.getsize("assets/icons/app_icon.png") > 1000
    assert os.path.getsize("assets/icons/app.ico") > 1000


def test_get_app_icon_and_pixmap():
    icon = get_app_icon()
    assert isinstance(icon, QIcon)
    assert not icon.isNull()

    pixmap = get_app_logo_pixmap(32, 32)
    assert isinstance(pixmap, QPixmap)
    assert not pixmap.isNull()
    assert pixmap.width() <= 32
    assert pixmap.height() <= 32


def test_window_icon_and_brand_elements(renamer_app):
    # Window icon
    win_icon = renamer_app.windowIcon()
    assert isinstance(win_icon, QIcon)
    assert not win_icon.isNull()

    # Empty drop zone hero logo
    assert hasattr(renamer_app, "empty_drop_zone")
    drop_pixmap = renamer_app.empty_drop_zone.icon_label.pixmap()
    assert drop_pixmap is not None
    assert not drop_pixmap.isNull()
    assert drop_pixmap.width() > 0

    # Test dynamic icon refresh on theme change
    renamer_app.theme_manager.apply(app, "dark")
    renamer_app.empty_drop_zone.refresh_icons()
    dark_pixmap = renamer_app.empty_drop_zone.icon_label.pixmap()
    assert dark_pixmap is not None and not dark_pixmap.isNull()

    renamer_app.theme_manager.apply(app, "light")
    renamer_app.empty_drop_zone.refresh_icons()
    light_pixmap = renamer_app.empty_drop_zone.icon_label.pixmap()
    assert light_pixmap is not None and not light_pixmap.isNull()


def test_brand_assets_and_about_dialog():
    from design_system.brand import get_brand_mark_pixmap, get_brand_lockup_pixmap
    from ui.dialogs.about_dialog import AboutDialog

    # Mark pixmaps for both themes
    light_mark = get_brand_mark_pixmap(theme="light", size=72)
    assert light_mark is not None and not light_mark.isNull()
    assert light_mark.width() > 0

    dark_mark = get_brand_mark_pixmap(theme="dark", size=72)
    assert dark_mark is not None and not dark_mark.isNull()
    assert dark_mark.width() > 0

    # Lockup pixmaps
    light_lockup = get_brand_lockup_pixmap(theme="light", width=240, height=75)
    assert light_lockup is not None and not light_lockup.isNull()

    dark_lockup = get_brand_lockup_pixmap(theme="dark", width=240, height=75)
    assert dark_lockup is not None and not dark_lockup.isNull()

    # About dialog instantiation
    dlg = AboutDialog(
        ffmpeg_available=True,
        ffprobe_available=True,
        log_path="test.log",
        settings_path="settings.json",
        batch_count=5,
        thread_count=4,
    )
    assert dlg.windowTitle() == "About Clip Renamer"
    assert dlg.lockup_lbl.pixmap() is not None
    dlg.close()


def test_compact_mark_below_32px():
    """Kit section 10: below 32 px the compact mark is used, not the full mark."""
    from design_system.brand import get_brand_mark_pixmap, resolve_brand_asset_path

    assert resolve_brand_asset_path("clip-renamer-mark-compact-primary.svg") is not None
    assert resolve_brand_asset_path("clip-renamer-mark-compact-reversed.svg") is not None

    small_light = get_brand_mark_pixmap(theme="light", size=24)
    assert small_light is not None and not small_light.isNull()
    small_dark = get_brand_mark_pixmap(theme="dark", size=24)
    assert small_dark is not None and not small_dark.isNull()

    # At 32 px and above the full mark still applies.
    full = get_brand_mark_pixmap(theme="light", size=32)
    assert full is not None and not full.isNull()

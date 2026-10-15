"""Tests for application logo and icon integration."""
import os
import sys
import pytest
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

app = QApplication.instance() or QApplication([])

from rename_app import get_app_icon, get_app_logo_pixmap, get_app_logo_path, ClipRenamerApp


@pytest.fixture
def renamer_app(tmp_path, monkeypatch):
    test_settings = tmp_path / "test_settings.json"
    monkeypatch.setattr("rename_app.SETTINGS_FILE", str(test_settings))
    window = ClipRenamerApp()
    window.history_file = str(tmp_path / "test_history.json")
    yield window
    window.close()


def test_logo_files_exist():
    assert os.path.exists("app_icon.png")
    assert os.path.exists("app.ico")
    assert os.path.getsize("app_icon.png") > 1000
    assert os.path.getsize("app.ico") > 1000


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

    # Command bar brand chip
    assert hasattr(renamer_app, "brand_badge")
    assert hasattr(renamer_app, "brand_logo_label")
    assert renamer_app.brand_logo_label.pixmap() is not None
    assert not renamer_app.brand_logo_label.pixmap().isNull()

    # Empty drop zone hero logo
    assert hasattr(renamer_app, "empty_drop_zone")
    drop_pixmap = renamer_app.empty_drop_zone.icon_label.pixmap()
    assert drop_pixmap is not None
    assert not drop_pixmap.isNull()
    assert drop_pixmap.width() > 0

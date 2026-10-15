"""Pytest configuration and Qt application lifecycle fixtures."""

import gc
import os
import pytest
from PySide6.QtWidgets import QApplication

# Set offscreen platform for headless, stable execution if not explicitly specified
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Ensure single application instance for the entire test session
_qapp = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def clean_qt_widgets():
    """Autouse fixture to clean up top-level Qt widgets and flush event loops after every test."""
    yield
    app = QApplication.instance()
    if app is not None:
        app.processEvents()
        for widget in app.topLevelWidgets():
            widget.close()
            widget.deleteLater()
        app.processEvents()
        gc.collect()


def pytest_sessionfinish(session, exitstatus):
    """Clean up QApplication and event loops before interpreter shutdown."""
    app = QApplication.instance()
    if app is not None:
        app.processEvents()
        for widget in app.topLevelWidgets():
            widget.close()
            widget.deleteLater()
        app.processEvents()
        gc.collect()

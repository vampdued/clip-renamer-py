"""Pytest configuration and Qt application lifecycle fixtures."""

import gc
import os
import tempfile

import pytest
from PySide6.QtWidgets import QApplication

# Set offscreen platform for headless, stable execution if not explicitly specified
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Force every test run into a throwaway Data Directory. This is deliberately an
# assignment rather than a setdefault: a test run must never read or write the
# developer's real data directory, whatever the ambient environment says.
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="clip-renamer-tests-")
os.environ["CLIP_RENAMER_DATA_DIR"] = _TEST_DATA_DIR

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

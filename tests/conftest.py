"""Pytest configuration and Qt application lifecycle fixtures."""

import gc
import os
import tempfile

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from design_system.font_config import configure_font_engine

# Force offscreen platform for headless, stable execution across all pytest runs and xdist workers
os.environ["QT_QPA_PLATFORM"] = "offscreen"

# Force every test run into a throwaway Data Directory. This is deliberately an
# assignment rather than a setdefault: a test run must never read or write the
# developer's real data directory, whatever the ambient environment says.
_TEST_DATA_DIR = tempfile.mkdtemp(prefix=f"clip-renamer-tests-{os.getpid()}-")
os.environ["CLIP_RENAMER_DATA_DIR"] = _TEST_DATA_DIR
os.environ["APPDATA"] = _TEST_DATA_DIR
os.environ["XDG_DATA_HOME"] = _TEST_DATA_DIR

# Ensure single application instance for the entire test session with configured font engine
configure_font_engine()
_qapp = QApplication.instance() or QApplication([])
configure_font_engine()


@pytest.fixture(autouse=True)
def clean_qt_widgets():
    """Autouse fixture to clean up top-level Qt widgets and flush event loops after every test."""
    app = QApplication.instance()
    # Theme state is app-global: windows and design-system tests apply a
    # stylesheet/palette that would otherwise leak into later tests (e.g. a
    # themed min-height overriding the inspector's own 28px). Snapshot here so
    # this test's own teardown undoes its own pollution.
    old_sheet = app.styleSheet() if app is not None else ""
    old_palette = app.palette() if app is not None else None
    yield
    app = QApplication.instance()
    if app is not None:
        app.processEvents()
        for widget in app.topLevelWidgets():
            if hasattr(widget, "shutdown") and callable(widget.shutdown):
                try:
                    widget.shutdown()
                except Exception:
                    pass
            try:
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass
        app.processEvents()
        gc.collect()
        app.setStyleSheet(old_sheet)
        if old_palette is not None:
            app.setPalette(old_palette)


@pytest.fixture(scope="session", autouse=True)
def silent_message_boxes():
    """Answer every message box instead of waiting for a click that never comes.

    ``clean_qt_widgets`` flushes the Qt event loop after every test, which fires
    deferred startup work — for example the missing-ffmpeg alert raised by
    ``ClipRenamerApp.detect_backend_tools_once``.  A modal dialog then waits for a
    click no headless machine can deliver, which is how CI hung: it has no ffmpeg,
    so the alert appeared and never went away.

    Session-scoped on purpose: a per-test ``monkeypatch`` is undone *before* the
    fixture teardown that flushes the event loop, which would let the real dialog
    appear right at the end of every test.  Tests that assert on a dialog install
    their own stub on top of this one.
    """
    ok = QMessageBox.StandardButton.Ok

    def _answer(*_args, **_kwargs):
        return ok

    patcher = pytest.MonkeyPatch()
    for method in ("warning", "information", "critical", "about", "question"):
        patcher.setattr(QMessageBox, method, staticmethod(_answer))

    # The unsaved-changes prompt is a real modal (custom buttons + exec). Answer
    # it with "Don't Save" so teardown closes never hang and never write a save.
    def _exec(_box):
        return 0

    def _clicked_button(box):
        for button in box.buttons():
            if button.text() == "Don't Save":
                return button
        buttons = box.buttons()
        return buttons[0] if buttons else None

    patcher.setattr(QMessageBox, "exec", _exec)
    patcher.setattr(QMessageBox, "clickedButton", _clicked_button)
    yield
    patcher.undo()


def pytest_sessionfinish(session, exitstatus):
    """Clean up QApplication and event loops before interpreter shutdown."""
    app = QApplication.instance()
    if app is not None:
        app.processEvents()
        for widget in app.topLevelWidgets():
            if hasattr(widget, "shutdown") and callable(widget.shutdown):
                try:
                    widget.shutdown()
                except Exception:
                    pass
            try:
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass
        app.processEvents()
        gc.collect()

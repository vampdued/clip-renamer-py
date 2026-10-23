"""tests/test_poll_timer_wiring.py — Phase 1 pin (F-115): the 1s activity-poll timer wiring.

rename_app.py:442-444 connects QTimer.timeout to _poll_activity_events and
starts it at 1000 ms — the actual trigger of the MCP/CLI<->GUI live seam.
Existing tests (test_live_rescan.py) invoke the handler directly, so a
disconnected timer or a changed interval would go unnoticed. This pins the
wiring itself: the timer exists, is active, is connected exactly once, and
runs at the documented 1 s interval.

The slot *identity* (_poll_activity_events) is pinned by code inspection at
rename_app.py:443; the receivers() count guards against disconnects and
accidental double-connects (which would double-fire the poll).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtCore import QTimer

from data_directory import DataDirectory
from rename_app import ClipRenamerApp


def test_activity_timer_is_wired_to_the_poll_handler(tmp_path):
    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    try:
        timer = window._activity_timer
        assert isinstance(timer, QTimer), "expected the live activity QTimer"
        assert timer.isActive(), "activity poll timer is not running"
        assert timer.interval() == 1000, f"activity poll interval changed: {timer.interval()} ms (documented: 1000)"
        # Exactly one connection: the _poll_activity_events slot.
        # Zero -> the live seam is dead; two -> every tick polls twice.
        # receivers() takes Qt's normalized signal signature ("2" = signal).
        assert timer.receivers("2timeout()") == 1
    finally:
        window.close()

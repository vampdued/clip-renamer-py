"""Pytest configuration enforcing offscreen Qt platform for Windows xdist safety."""

from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

"""TEMPORARY CI diagnostic: if pytest hangs, dump every thread's stack, then exit.

Delete this file and restore the plain ``uv run pytest`` step once the hang is fixed.
"""

import faulthandler
import sys

import pytest

# 3 minutes is far beyond the ~10s the suite needs to reach the point where CI hangs.
faulthandler.dump_traceback_later(180, exit=True)
sys.exit(pytest.main(["-v"]))

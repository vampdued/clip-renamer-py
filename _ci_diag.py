"""TEMPORARY CI diagnostic.

Two things CI can tell us that a local run cannot:

1. A timestamped trace of every test phase, written to ``ci_trace.txt`` with the
   elapsed time *inside the line* (so GitHub's log ingestion latency cannot hide
   which test eats the time).
2. If the run stalls, ``faulthandler`` dumps every thread's stack to
   ``ci_hang_stacks.txt`` and exits instead of hanging forever.

Both files are printed by an ``if: always()`` workflow step.
Delete this file and restore the plain ``uv run pytest`` step once fixed.
"""

import faulthandler
import sys
import time

import pytest

T0 = time.monotonic()


def _log(message: str) -> None:
    line = f"[T+{time.monotonic() - T0:8.1f}s] {message}"
    print(line, flush=True)
    with open("ci_trace.txt", "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


class TracePlugin:
    """Prints when each test phase starts, so a stall names the culprit."""

    def pytest_runtest_setup(self, item):
        _log(f"setup    START {item.nodeid}")

    def pytest_runtest_call(self, item):
        _log(f"call     START {item.nodeid}")

    def pytest_runtest_teardown(self, item):
        _log(f"teardown START {item.nodeid}")

    def pytest_runtest_logreport(self, report):
        _log(f"report   {report.when:8s} {report.outcome:4s} {report.nodeid}")


def main() -> int:
    open("ci_trace.txt", "w", encoding="utf-8").close()
    with open("ci_hang_stacks.txt", "w", encoding="utf-8") as stacks:
        # 7 minutes is far beyond a healthy run; a stall dumps stacks and exits.
        faulthandler.dump_traceback_later(420, exit=True, file=stacks)
        return pytest.main(["-q", *sys.argv[1:]], plugins=[TracePlugin()])


if __name__ == "__main__":
    sys.exit(main())

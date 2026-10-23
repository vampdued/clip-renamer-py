"""tests/test_headless_imports.py — Phase 1 pin (F-092): the headless layer imports Qt-free.

The "no Qt in the headless layer" rule is the load-bearing premise of the whole
control-plane/MCP design (control_plane.py:1-7 states it; nothing enforced it).
Every module below is imported in a FRESH interpreter — an in-process check is
meaningless because conftest.py already imports PySide6 for the Qt suite — and
the test fails if PySide6/PyQt appears in sys.modules afterwards.

Deterministic: no display, no network, no keyring writes, no DB.
"""

import json
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Every module the CLI and MCP server may import. ui/, design_system/ and
# rename_app.py are deliberately absent: they are the Qt side of the seam.
# database/__init__ re-exports every repository, so one entry covers the layer.
HEADLESS_MODULES = [
    "control_plane",
    "clip_mcp.server",
    "cli.__main__",
    "database",
    "rename_engine",
    "template_engine",
    "media_utils",
    "tmdb",
    "actress_resolver",
    "settings_store",
    "project_store",
    "data_directory",
    "undo_stack",
    "snapshot_transport",
    "instance_registry",
    "clip_identity",
    "clip_enrichment",
    "clip_metadata_reconciler",
    "library_publisher",
    "version",
    "source_tags",
]

_PROBE = r"""
import importlib, json, sys
modules = json.loads(sys.argv[1])
failed = []
for name in modules:
    try:
        importlib.import_module(name)
    except Exception as exc:  # noqa: BLE001 - reported, not swallowed
        failed.append({"module": name, "error": f"{type(exc).__name__}: {exc}"})
qt = sorted(
    m for m in sys.modules
    if m == "PySide6" or m.startswith("PySide6.") or m.startswith("PyQt")
)
print(json.dumps({"failed_imports": failed, "qt_modules": qt}))
"""


def _probe_headless_imports():
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE, json.dumps(HEADLESS_MODULES)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=180,
    )
    assert proc.returncode == 0, f"import probe crashed:\n{proc.stderr[-2000:]}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_headless_modules_import_cleanly():
    """Every headless module imports without error in a bare interpreter."""
    result = _probe_headless_imports()
    assert not result["failed_imports"], (
        "headless modules failed to import:\n"
        + "\n".join(f"  {f['module']}: {f['error']}" for f in result["failed_imports"])
    )


def test_headless_imports_pull_no_qt():
    """F-092: importing the headless layer must not import PySide6/PyQt."""
    result = _probe_headless_imports()
    assert not result["qt_modules"], (
        "Qt leaked into the headless layer via:\n  " + "\n  ".join(result["qt_modules"])
    )

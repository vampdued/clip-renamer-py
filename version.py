"""Single-source application version.

The canonical version lives in ``pyproject.toml`` (``[project] version``);
this module reads it at import so there is exactly one place to bump.
Mirrors the ``tomllib``-with-regex-fallback reader in ``scripts/build_exe.py``
(Python 3.10 has no ``tomllib``).
"""

from __future__ import annotations

import re
from pathlib import Path

_FALLBACK_VERSION = "0.11.0"


def _read_version() -> str:
    """Read ``project.version`` from the adjacent ``pyproject.toml``."""
    try:
        text = Path(__file__).with_name("pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return _FALLBACK_VERSION
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10 has no tomllib
        tomllib = None  # type: ignore[assignment]
    if tomllib is not None:
        try:
            return str(tomllib.loads(text)["project"]["version"])
        except (KeyError, ValueError):
            pass
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if match is not None:
        return match.group(1)
    return _FALLBACK_VERSION


__version__ = _read_version()

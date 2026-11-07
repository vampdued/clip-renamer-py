#!/usr/bin/env python
"""Build the Windows executable (PyInstaller).

Run from the repository root::

    uv run --extra dev python scripts/build_exe.py          # onefile (default)
    uv run --extra dev python scripts/build_exe.py --onedir # onedir folder

The script cleans ``build/``, regenerates ``build/version_info.txt`` from
``pyproject.toml`` (so Windows file properties show the real version), then
invokes PyInstaller on ``clip_renamer.spec``.

Default output: ``dist/ClipRenamer.exe`` (single standalone executable).
With ``--onedir``: ``dist/ClipRenamer/ClipRenamer.exe`` (portable folder).

ffmpeg/ffprobe are NOT bundled: ``media_utils`` resolves them from PATH and
the app shows a tool-availability dialog when they are missing.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC_FILE = REPO_ROOT / "clip_renamer.spec"
BUILD_DIR = REPO_ROOT / "build"
DIST_DIR = REPO_ROOT / "dist"
VERSION_INFO_PATH = BUILD_DIR / "version_info.txt"
DIST_ONEFILE_EXE = DIST_DIR / "ClipRenamer.exe"
DIST_ONEDIR_EXE = DIST_DIR / "ClipRenamer" / "ClipRenamer.exe"

VERSION_INFO_TEMPLATE = """\
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({v0}, {v1}, {v2}, {v3}),
    prodvers=({v0}, {v1}, {v2}, {v3}),
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          "040904B0",
          [
            StringStruct("CompanyName", "Clip Renamer"),
            StringStruct("FileDescription", "Clip Renamer"),
            StringStruct("FileVersion", "{version}"),
            StringStruct("InternalName", "ClipRenamer"),
            StringStruct("OriginalFilename", "ClipRenamer.exe"),
            StringStruct("ProductName", "Clip Renamer"),
            StringStruct("ProductVersion", "{version}"),
          ],
        )
      ]
    ),
    VarFileInfo([VarStruct("Translation", [1033, 1200])]),
  ],
)
"""


def _project_version() -> str:
    """Read ``project.version`` from pyproject.toml."""
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10 has no tomllib
        tomllib = None  # type: ignore[assignment]
    if tomllib is not None:
        return str(tomllib.loads(text)["project"]["version"])
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if match is None:
        raise SystemExit("Could not read project.version from pyproject.toml")
    return match.group(1)


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    """Turn ``0.10.0`` into the 4-tuple PyInstaller's version resource needs."""
    parts = [int(p) for p in re.findall(r"\d+", version)][:4]
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def _write_version_info(version: str) -> None:
    v0, v1, v2, v3 = _version_tuple(version)
    VERSION_INFO_PATH.parent.mkdir(parents=True, exist_ok=True)
    VERSION_INFO_PATH.write_text(
        VERSION_INFO_TEMPLATE.format(version=version, v0=v0, v1=v1, v2=v2, v3=v3),
        encoding="utf-8",
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the Windows executable for Clip Renamer.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--onefile",
        dest="mode",
        action="store_const",
        const="onefile",
        default="onefile",
        help="Build a single standalone executable (dist/ClipRenamer.exe, default).",
    )
    group.add_argument(
        "--onedir",
        dest="mode",
        action="store_const",
        const="onedir",
        help="Build a portable folder (dist/ClipRenamer/ClipRenamer.exe).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    build_mode: str = args.mode

    dist_target = DIST_ONEDIR_EXE if build_mode == "onedir" else DIST_ONEFILE_EXE

    try:
        from PyInstaller import __version__ as pyinstaller_version
    except ImportError:
        print(
            "PyInstaller is not installed. Run: uv run --extra dev python scripts/build_exe.py",
            file=sys.stderr,
        )
        return 1
    if not SPEC_FILE.exists():
        print(f"Spec file not found: {SPEC_FILE}", file=sys.stderr)
        return 1

    version = _project_version()
    print(f"Clip Renamer {version} (PyInstaller {pyinstaller_version}) [{build_mode}]: preparing build...")
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    # Clean existing target
    if build_mode == "onefile" and DIST_ONEFILE_EXE.exists():
        DIST_ONEFILE_EXE.unlink()
    elif build_mode == "onedir" and (DIST_DIR / "ClipRenamer").exists():
        shutil.rmtree(DIST_DIR / "ClipRenamer")

    _write_version_info(version)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        str(SPEC_FILE),
        "--noconfirm",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
    ]
    print("Running:", " ".join(command))
    env = os.environ.copy()
    env["CLIP_RENAMER_BUILD_MODE"] = build_mode
    result = subprocess.run(command, cwd=REPO_ROOT, env=env)
    if result.returncode != 0:
        print("PyInstaller build failed.", file=sys.stderr)
        return result.returncode
    if not dist_target.exists():
        print(f"Build finished but {dist_target} is missing.", file=sys.stderr)
        return 1

    size_mb = dist_target.stat().st_size / (1024 * 1024)
    print(f"Build complete: {dist_target} ({size_mb:.1f} MB)")
    if build_mode == "onedir":
        folder_size = sum(f.stat().st_size for f in dist_target.parent.rglob("*") if f.is_file())
        print(f"Total folder size: {folder_size / (1024 * 1024):.1f} MB")
        from data_directory import PORTABLE_TEXT_CONTENT

        portable_txt_path = dist_target.parent / "portable.txt"
        portable_txt_path.write_text(PORTABLE_TEXT_CONTENT, encoding="utf-8")
        print(f"Generated portable mode marker: {portable_txt_path}")
    print("ffmpeg/ffprobe are not bundled; keep them on PATH.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

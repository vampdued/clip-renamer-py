#!/usr/bin/env python
"""Build the Windows onedir release bundle for Clip Renamer v2.0 (PyInstaller).

Run from the repository root::

    uv run --extra dev python packaging/build_exe.py             # onedir + zip + SHA256SUMS (default)
    uv run --extra dev python packaging/build_exe.py --portable  # include portable.txt marker
    uv run --extra dev python packaging/build_exe.py --installer # also build Windows Inno Setup installer (.exe)
    uv run --extra dev python packaging/build_exe.py --upx       # enable optional UPX compression (off by default)
    uv run --extra dev python packaging/build_exe.py --no-zip    # skip creating the release zip archive

Produces ``dist/ClipRenamer/`` containing three sibling executables sharing ``_internal/``:
  - ``ClipRenamer.exe`` (PySide6 desktop GUI)
  - ``clip-renamer.exe`` (headless CLI)
  - ``clip-renamer-mcp.exe`` (stdio MCP server)
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SPEC_FILE = REPO_ROOT / "packaging" / "clip_renamer.spec"
INSTALLER_SPEC = REPO_ROOT / "packaging" / "installer.iss"
BUILD_DIR = REPO_ROOT / "build"
DIST_DIR = REPO_ROOT / "dist"
VERSION_INFO_PATH = BUILD_DIR / "version_info.txt"
DIST_ONEDIR_DIR = DIST_DIR / "ClipRenamer"
DIST_ONEDIR_EXE = DIST_ONEDIR_DIR / "ClipRenamer.exe"
CHECKSUM_FILE = DIST_DIR / "SHA256SUMS.txt"

PORTABLE_TEXT_CONTENT = (
    "# Clip Renamer Portable Mode marker.\n"
    "# When this file sits beside ClipRenamer.exe, all settings, SQLite data,\n"
    "# thumbnails, and TMDB photos are stored inside ./data/.\n"
)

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
    except ModuleNotFoundError:  # Python 3.10 fallback
        tomllib = None  # type: ignore[assignment]
    if tomllib is not None:
        return str(tomllib.loads(text)["project"]["version"])
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if match is None:
        raise SystemExit("Could not read project.version from pyproject.toml")
    return match.group(1)


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    """Turn ``2.0.0`` into the 4-tuple PyInstaller's version resource needs."""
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


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _create_release_zip(folder: Path, zip_path: Path) -> Path:
    """Compress the built onedir folder using high-level Deflate compression."""
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                zf.write(f, Path(folder.name) / f.relative_to(folder))
    return zip_path


def _write_checksums(artifacts: list[Path], checksum_file: Path | None = None) -> Path:
    """Merge SHA-256 digests for ``artifacts`` into ``SHA256SUMS.txt`` without clobbering existing entries."""
    target = checksum_file or CHECKSUM_FILE
    dist_dir = target.parent
    entries: dict[str, str] = {}

    if target.is_file():
        for raw_line in target.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            digest, filename = parts[0].lower(), parts[1].lstrip("*").strip()
            if filename and (dist_dir / filename).is_file():
                entries[filename] = digest

    for path in artifacts:
        if path.is_file():
            entries[path.name] = _sha256(path)

    if entries:
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{digest}  {name}" for name, digest in entries.items()]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def _find_iscc() -> Path | None:
    """Locate the Inno Setup 6 command-line compiler (ISCC.exe)."""
    for exe_name in ("iscc", "ISCC.exe"):
        found = shutil.which(exe_name)
        if found:
            return Path(found)

    candidates: list[Path] = []
    for env_var, default_base in (
        ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ("ProgramFiles", r"C:\Program Files"),
    ):
        base = os.environ.get(env_var) or default_base
        candidates.append(Path(base) / "Inno Setup 6" / "ISCC.exe")

    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(Path(local_appdata) / "Programs" / "Inno Setup 6" / "ISCC.exe")

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _build_installer(version: str, iscc_path: Path) -> Path:
    """Compile ``packaging/installer.iss`` against the non-portable onedir bundle."""
    for marker_name in ("portable.txt", "clip-renamer.portable"):
        marker = DIST_ONEDIR_DIR / marker_name
        if marker.exists():
            raise RuntimeError(f"Refusing to build standard installer while Portable Mode marker exists: {marker}")

    cmd = [
        str(iscc_path),
        f"/DMyAppVersion={version}",
        str(INSTALLER_SPEC),
    ]
    print("Running Inno Setup:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=REPO_ROOT)
    if res.returncode != 0:
        raise RuntimeError(f"Inno Setup compiler failed with exit code {res.returncode}.")

    setup_exe = DIST_DIR / f"ClipRenamer-{version}-setup.exe"
    if not setup_exe.is_file():
        raise RuntimeError(f"Installer build finished but {setup_exe} is missing.")
    return setup_exe


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the Windows onedir release bundle for Clip Renamer v2.0.")
    parser.add_argument(
        "--upx",
        action="store_true",
        help="Enable UPX binary compression (off by default to avoid Windows Defender false positives).",
    )
    parser.add_argument(
        "--portable",
        action="store_true",
        help="Write portable.txt beside ClipRenamer.exe to enable Portable Mode.",
    )
    parser.add_argument(
        "--installer",
        action="store_true",
        help="Build the Windows Inno Setup installer (dist/ClipRenamer-<version>-setup.exe; non-portable only).",
    )
    parser.add_argument(
        "--no-zip",
        action="store_true",
        help="Skip creating the compressed release .zip archive.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.installer and args.portable:
        print(
            "Error: --installer cannot be combined with --portable (installer targets standard %APPDATA% installs).",
            file=sys.stderr,
        )
        return 1

    iscc_path: Path | None = None
    if args.installer:
        if not INSTALLER_SPEC.exists():
            print(f"Installer script not found: {INSTALLER_SPEC}", file=sys.stderr)
            return 1
        iscc_path = _find_iscc()
        if iscc_path is None:
            print(
                "Inno Setup 6 (ISCC.exe) not found. Install via: winget install JRSoftware.InnoSetup",
                file=sys.stderr,
            )
            return 1

    try:
        from PyInstaller import __version__ as pyinstaller_version
    except ImportError:
        print(
            "PyInstaller is not installed. Run: uv run --extra dev python packaging/build_exe.py",
            file=sys.stderr,
        )
        return 1
    if not SPEC_FILE.exists():
        print(f"Spec file not found: {SPEC_FILE}", file=sys.stderr)
        return 1

    version = _project_version()
    started = time.monotonic()
    print(
        f"Clip Renamer {version} (PyInstaller {pyinstaller_version}) "
        f"[mode=onedir, upx={'on' if args.upx else 'off'}]: preparing build..."
    )

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    if DIST_ONEDIR_DIR.exists():
        shutil.rmtree(DIST_ONEDIR_DIR)

    _write_version_info(version)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        str(SPEC_FILE),
        "--noconfirm",
        "--clean",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
    ]
    print("Running:", " ".join(command))
    env = os.environ.copy()
    env["CLIP_RENAMER_UPX"] = "1" if args.upx else "0"
    result = subprocess.run(command, cwd=REPO_ROOT, env=env)
    if result.returncode != 0:
        print("PyInstaller build failed.", file=sys.stderr)
        return result.returncode
    if not DIST_ONEDIR_EXE.exists():
        print(f"Build finished but {DIST_ONEDIR_EXE} is missing.", file=sys.stderr)
        return 1

    elapsed = time.monotonic() - started
    exe_mb = DIST_ONEDIR_EXE.stat().st_size / (1024 * 1024)
    print(f"Build complete in {elapsed:.1f}s: {DIST_ONEDIR_EXE} ({exe_mb:.1f} MB)")

    for sibling_name in ("clip-renamer.exe", "clip-renamer-mcp.exe"):
        sibling = DIST_ONEDIR_DIR / sibling_name
        if sibling.exists():
            mb = sibling.stat().st_size / (1024 * 1024)
            print(f"Console sibling: {sibling} ({mb:.1f} MB)")
        else:
            print(f"Warning: expected console sibling {sibling} is missing.", file=sys.stderr)

    if args.portable:
        portable_txt_path = DIST_ONEDIR_DIR / "portable.txt"
        portable_txt_path.write_text(PORTABLE_TEXT_CONTENT, encoding="utf-8")
        print(f"Enabled Portable Mode marker: {portable_txt_path}")

    folder_size = sum(f.stat().st_size for f in DIST_ONEDIR_DIR.rglob("*") if f.is_file())
    print(f"Unpacked folder size: {folder_size / (1024 * 1024):.1f} MB")

    release_artifacts: list[Path] = []
    if not args.no_zip:
        suffix = "portable" if args.portable else "win64"
        zip_path = DIST_DIR / f"ClipRenamer-{version}-{suffix}.zip"
        _create_release_zip(DIST_ONEDIR_DIR, zip_path)
        zip_mb = zip_path.stat().st_size / (1024 * 1024)
        print(f"Release archive: {zip_path} ({zip_mb:.1f} MB)")
        release_artifacts.append(zip_path)

    if args.installer:
        assert iscc_path is not None
        try:
            setup_exe = _build_installer(version, iscc_path)
        except RuntimeError as exc:
            print(f"Installer error: {exc}", file=sys.stderr)
            return 1
        setup_mb = setup_exe.stat().st_size / (1024 * 1024)
        print(f"Windows installer: {setup_exe} ({setup_mb:.1f} MB)")
        release_artifacts.append(setup_exe)

    if release_artifacts:
        checksums = _write_checksums(release_artifacts)
        print(f"SHA-256 checksums: {checksums}")

    print("Note: ffmpeg/ffprobe are not bundled; keep them available on system PATH.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

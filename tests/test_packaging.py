"""tests/test_packaging.py — Phase 1 packaging & distribution contract tests.

Verifies:
  1. pyproject.toml declares hatchling build-system, console scripts, split
     [gui]/[mcp] optional extras, and explicit flat-layout wheel inclusion.
  2. packaging/clip_renamer.spec defines both ClipRenamer (console=False) and
     clip-renamer (console=True) executables in one shared COLLECT().
  3. packaging/build_exe.py only writes portable.txt when --portable is set.
  4. clip_renamer_cli.py routes `mcp` to clip_mcp and other verbs to cli.
"""

from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_pyproject() -> dict:
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert tomllib is not None, "Python 3.11+ tomllib required for pyproject parsing test"
    return tomllib.loads(text)


def test_pyproject_has_hatchling_scripts_and_split_extras():
    data = _load_pyproject()
    assert data["build-system"]["build-backend"] == "hatchling.build"

    core_deps = data["project"]["dependencies"]
    assert not any(d.lower().startswith("pyside6") for d in core_deps), "PySide6 must be optional [gui]"
    assert not any(d.lower().startswith("mcp") for d in core_deps), "mcp must be optional [mcp]"

    extras = data["project"]["optional-dependencies"]
    assert "PySide6" in extras["gui"]
    assert any(d.startswith("mcp") for d in extras["mcp"])
    assert "PySide6" in extras["dev"]

    scripts = data["project"]["scripts"]
    assert scripts["clip-renamer"] == "clip_renamer_cli:main"
    assert scripts["clip-renamer-cli"] == "cli.__main__:main"
    assert scripts["clip-renamer-mcp"] == "clip_mcp.__main__:main"
    assert scripts["clip-renamer-gui"] == "rename_app:main"


def test_pyproject_wheel_only_include_covers_all_root_modules():
    data = _load_pyproject()
    included = set(data["tool"]["hatch"]["build"]["targets"]["wheel"]["only-include"])

    root_pys = {f for f in os.listdir(REPO_ROOT) if f.endswith(".py")}
    missing_pys = root_pys - included
    assert not missing_pys, f"Root .py modules missing from wheel only-include: {sorted(missing_pys)}"

    for pkg in ("cli", "clip_mcp", "database", "design_system", "ui"):
        assert pkg in included, f"Package {pkg} missing from wheel only-include"


def test_pyinstaller_spec_defines_dual_exe_shared_collect():
    spec_text = (REPO_ROOT / "packaging" / "clip_renamer.spec").read_text(encoding="utf-8")
    assert "clip_renamer_cli.py" in spec_text
    assert "cli_name = 'clip-renamer'" in spec_text
    assert "console=False" in spec_text
    assert "console=True" in spec_text
    assert re.search(r"COLLECT\(\s*exe,\s*a\.binaries,\s*a\.datas,\s*cli_exe,", spec_text, re.S)


def test_build_exe_only_writes_portable_txt_with_portable_flag():
    build_text = (REPO_ROOT / "packaging" / "build_exe.py").read_text(encoding="utf-8")
    # portable.txt must only be written inside the `if args.portable:` branch
    portable_idx = build_text.find("if args.portable:")
    marker_idx = build_text.find('DIST_ONEDIR_DIR / "portable.txt"')
    assert portable_idx != -1 and marker_idx != -1
    assert marker_idx > portable_idx, "portable.txt must not be written unconditionally before `if args.portable:`"


def test_clip_renamer_cli_routes_mcp_and_cli(monkeypatch):
    import clip_renamer_cli
    import cli.__main__ as cli_mod
    import clip_mcp.server as mcp_mod

    seen = {}

    def fake_mcp_main(argv=None):
        seen["mcp"] = argv
        return 0

    def fake_cli_main(argv=None):
        seen["cli"] = argv
        return 0

    monkeypatch.setattr(mcp_mod, "main", fake_mcp_main)
    monkeypatch.setattr(cli_mod, "main", fake_cli_main)

    assert clip_renamer_cli.main(["mcp", "--read-only"]) == 0
    assert seen["mcp"] == ["--read-only"]

    assert clip_renamer_cli.main(["list-instances", "--pretty"]) == 0
    assert seen["cli"] == ["list-instances", "--pretty"]


def _load_build_exe():
    path = REPO_ROOT / "packaging" / "build_exe.py"
    spec = importlib.util.spec_from_file_location("clip_renamer_build_exe", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_write_checksums_merges_and_updates_without_clobbering(tmp_path, monkeypatch):
    build_exe = _load_build_exe()

    checksum_file = tmp_path / "SHA256SUMS.txt"
    win64 = tmp_path / "ClipRenamer-0.11.0-win64.zip"
    portable = tmp_path / "ClipRenamer-0.11.0-portable.zip"
    setup = tmp_path / "ClipRenamer-0.11.0-setup.exe"
    win64.write_bytes(b"win64-v1")
    portable.write_bytes(b"portable-v1")
    setup.write_bytes(b"setup-v1")

    monkeypatch.setattr(build_exe, "CHECKSUM_FILE", checksum_file)
    build_exe._write_checksums([win64, setup])
    build_exe._write_checksums([portable])

    # Updating an existing file refreshes only its hash while preserving siblings
    win64.write_bytes(b"win64-v2")
    build_exe._write_checksums([win64])

    lines = checksum_file.read_text(encoding="utf-8").splitlines()
    parsed = {name: digest for digest, name in (line.split("  ", 1) for line in lines)}
    assert set(parsed.keys()) == {win64.name, setup.name, portable.name}
    assert parsed[win64.name] == build_exe._sha256(win64)
    assert parsed[setup.name] == build_exe._sha256(setup)
    assert parsed[portable.name] == build_exe._sha256(portable)


def test_build_exe_installer_refuses_portable_flag_and_marker(tmp_path, monkeypatch, capsys):
    build_exe = _load_build_exe()

    assert build_exe.main(["--installer", "--portable"]) == 1
    assert "cannot be combined with --portable" in capsys.readouterr().err

    assert build_exe.main(["--onefile", "--installer"]) == 1
    assert "--onedir" in capsys.readouterr().err

    onedir = tmp_path / "ClipRenamer"
    onedir.mkdir()
    (onedir / "portable.txt").write_text("marker", encoding="utf-8")
    monkeypatch.setattr(build_exe, "DIST_ONEDIR_DIR", onedir)

    called = False

    def fake_run(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("iscc must not be invoked when portable.txt exists")

    monkeypatch.setattr(build_exe.subprocess, "run", fake_run)
    try:
        build_exe._build_installer("0.11.0", Path("iscc.exe"))
        raise AssertionError("Expected RuntimeError when portable.txt exists")
    except RuntimeError as exc:
        assert "portable.txt" in str(exc)
    assert not called


def test_installer_iss_and_release_workflow_contract():
    iss = (REPO_ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "DefaultDirName={autopf}\\ClipRenamer" in iss
    assert "PrivilegesRequired=lowest" in iss
    assert "PrivilegesRequiredOverridesAllowed=dialog" in iss
    assert "ChangesEnvironment=yes" in iss
    assert "CloseApplications=yes" in iss
    assert 'Excludes: "portable.txt,*.portable"' in iss
    assert "AddAppToUserPath" in iss
    assert "RemoveAppFromUserPath" in iss
    assert "[UninstallDelete]" not in iss

    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "packaging/build_exe.py --installer" in workflow
    assert "ClipRenamer-${{ env.VERSION }}-setup.exe" in workflow
    assert "dist/ClipRenamer-$v-setup.exe" in workflow

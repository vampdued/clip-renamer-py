# -*- mode: python -*-
"""PyInstaller spec for Clip Renamer v2.0 (Windows onedir bundle).

Builds a unified ``dist/ClipRenamer/`` folder sharing ``_internal/`` across three
sibling executables:

  - ``ClipRenamer.exe`` (``console=False``): PySide6 desktop studio
  - ``clip-renamer.exe`` (``console=True``): headless CLI
  - ``clip-renamer-mcp.exe`` (``console=True``): stdio MCP server

Pass ``--portable`` to ``packaging/build_exe.py`` to drop ``portable.txt`` beside
``ClipRenamer.exe`` so durable state stays inside ``data/``.
"""

import os

from PyInstaller.utils.hooks import copy_metadata

REPO_ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
gui_entry_script = os.path.join(REPO_ROOT, "clip_renamer", "ui", "app.py")
cli_entry_script = os.path.join(REPO_ROOT, "clip_renamer", "adapters", "cli.py")
mcp_entry_script = os.path.join(REPO_ROOT, "clip_renamer", "adapters", "mcp_server.py")

app_name = "ClipRenamer"
cli_name = "clip-renamer"
mcp_name = "clip-renamer-mcp"

seed_asset = os.path.join(REPO_ROOT, "clip_renamer", "storage", "assets", "seed_actresses.json")
ds_root = os.path.join(REPO_ROOT, "clip_renamer", "design_system")

shared_datas = [
    (seed_asset, os.path.join("clip_renamer", "storage", "assets")),
    (os.path.join(REPO_ROOT, "THIRD_PARTY_NOTICES.md"), "."),
    (os.path.join(REPO_ROOT, "LICENSE"), "."),
]
gui_only_datas = [
    (os.path.join(REPO_ROOT, "assets", "icons", "app.ico"), os.path.join("assets", "icons")),
    (os.path.join(REPO_ROOT, "assets", "icons", "app_icon.png"), os.path.join("assets", "icons")),
    (os.path.join(ds_root, "fonts"), os.path.join("clip_renamer", "design_system", "fonts")),
    (os.path.join(ds_root, "brand"), os.path.join("clip_renamer", "design_system", "brand")),
    (os.path.join(ds_root, "icons"), os.path.join("clip_renamer", "design_system", "icons")),
]

gui_datas = [(src, dest) for (src, dest) in shared_datas + gui_only_datas if os.path.exists(src)]
gui_datas += copy_metadata("keyring")

headless_datas = [(src, dest) for (src, dest) in shared_datas if os.path.exists(src)]
headless_datas += list(copy_metadata("keyring"))
try:
    headless_datas += copy_metadata("mcp")
except Exception:
    pass

hidden_imports = ["keyring.backends.Windows", "keyring.backends.fail"]
headless_hidden_imports = list(hidden_imports) + [
    "clip_renamer.adapters.mcp_setup",
    "clip_renamer.adapters.mcp_server",
    "mcp.server.mcpserver",
]

version_file = os.path.join(REPO_ROOT, "build", "version_info.txt")
icon_file = os.path.join(REPO_ROOT, "assets", "icons", "app.ico")

excluded_modules = [
    "pytest",
    "_pytest",
    "ruff",
    "basedpyright",
    "unittest",
    "tkinter",
    "pdb",
    "pydoc",
    "doctest",
    "test",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtAxContainer",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtDBus",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHelp",
    "PySide6.QtHttpServer",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNetworkAuth",
    "PySide6.QtNfc",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtPrintSupport",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
]

# CLI and MCP server are strictly headless: never pull PySide6/shiboken6 into their PYZs.
headless_excluded_modules = excluded_modules + ["PySide6", "shiboken6"]

a = Analysis(
    [gui_entry_script],
    pathex=[REPO_ROOT],
    binaries=[],
    datas=gui_datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excluded_modules,
    noarchive=False,
)

a.datas = [
    item
    for item in a.datas
    if not (
        item[0].lower().endswith(".qm")
        or ("translations" in item[0].lower().replace("\\", "/").split("/"))
    )
]

unwanted_plugin_dirs = {
    "sqldrivers",
    "networkinformation",
    "tls",
    "multimedia",
    "geometryloaders",
    "renderers",
    "scenegraph",
    "virtualkeyboard",
    "sensorgestures",
    "sensors",
    "position",
    "qml",
    "designer",
    "texttospeech",
    "webview",
}
unwanted_dll_prefixes = (
    "qt63d",
    "qt6bluetooth",
    "qt6charts",
    "qt6dbus",
    "qt6designer",
    "qt6help",
    "qt6httpserver",
    "qt6location",
    "qt6multimedia",
    "qt6nfc",
    "qt6pdf",
    "qt6positioning",
    "qt6printsupport",
    "qt6qml",
    "qt6quick",
    "qt6remoteobjects",
    "qt6scxml",
    "qt6sensors",
    "qt6serial",
    "qt6spatialaudio",
    "qt6sql",
    "qt6statemachine",
    "qt6test",
    "qt6texttospeech",
    "qt6web",
    "qt6xml",
)


def _keep_binary(item: tuple) -> bool:
    dest = item[0].lower().replace("\\", "/")
    parts = set(dest.split("/"))
    if parts & unwanted_plugin_dirs:
        return False
    base = os.path.basename(dest)
    return not base.startswith(unwanted_dll_prefixes)


a.binaries = [item for item in a.binaries if _keep_binary(item)]
pyz = PYZ(a.pure)

cli_a = Analysis(
    [cli_entry_script],
    pathex=[REPO_ROOT],
    binaries=[],
    datas=headless_datas,
    hiddenimports=headless_hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=headless_excluded_modules,
    noarchive=False,
)
cli_pyz = PYZ(cli_a.pure)

mcp_a = Analysis(
    [mcp_entry_script],
    pathex=[REPO_ROOT],
    binaries=[],
    datas=headless_datas,
    hiddenimports=headless_hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=headless_excluded_modules,
    noarchive=False,
)
mcp_pyz = PYZ(mcp_a.pure)

use_upx = os.environ.get("CLIP_RENAMER_UPX", "0").strip() in ("1", "true", "yes")

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=app_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=use_upx,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_file if os.path.exists(icon_file) else None,
    version=version_file if os.path.exists(version_file) else None,
)

cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name=cli_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=use_upx,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_file if os.path.exists(icon_file) else None,
    version=version_file if os.path.exists(version_file) else None,
)

mcp_exe = EXE(
    mcp_pyz,
    mcp_a.scripts,
    [],
    exclude_binaries=True,
    name=mcp_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=use_upx,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_file if os.path.exists(icon_file) else None,
    version=version_file if os.path.exists(version_file) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    cli_exe,
    cli_a.binaries,
    cli_a.datas,
    mcp_exe,
    mcp_a.binaries,
    mcp_a.datas,
    strip=False,
    upx=use_upx,
    upx_exclude=["vcruntime140.dll", "python3*.dll"],
    name=app_name,
)

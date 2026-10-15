# -*- mode: python -*-
"""
PyInstaller spec file for Clip Renamer App.
Generated automatically. Adjust paths as needed.
Run with: pyinstaller clip_renamer.spec
"""

import os
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

# Application entry point
entry_script = 'rename_app.py'
app_name = 'ClipRenamer'

# Data files to include (source, destination relative to dist/app)
# Each tuple: (source_path, dest_subdir)
raw_datas = [
    ('heroine_codes.json', '.'),
    ('settings.json', '.'),
    ('app_icon.png', '.'),
    ('app.ico', '.'),
    ('modern_themes.py', '.'),
    ('modern_widgets.py', '.'),
    ('modern_icons.py', '.'),
    ('media_utils.py', '.'),
    ('rename_engine.py', '.'),
    ('template_engine.py', '.'),
    ('template_dialog.py', '.'),
    ('settings_store.py', '.'),
    ('tmdb.py', '.'),
    ('tmdb_widgets.py', '.'),
    ('ui', 'ui'),
    ('database', 'database'),
    ('design_system', 'design_system'),
]

# Collect PySide6 hidden imports (sometimes needed)
hidden_imports = collect_submodules('PySide6')
# keyring loads its OS backends via entry points, which PyInstaller
# does not bundle by default — without these the token save/read
# silently falls back to the fail backend on the packaged EXE.
hidden_imports += ['keyring.backends.windows', 'keyring.backends.fail']
keyring_datas = copy_metadata('keyring')

block_cipher = None

a = Analysis(
    [entry_script],
    pathex=[os.path.abspath('.')],
    binaries=[],
    datas=[(src, dest) for (src, dest) in raw_datas if os.path.exists(src)]
          + keyring_datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=app_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # set True for console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='app.ico' if os.path.exists('app.ico') else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name=app_name,
)

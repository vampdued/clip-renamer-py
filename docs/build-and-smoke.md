# Building and smoke-testing the Windows executable

Personal-use packaging: a fast-startup PyInstaller folder build (`--onedir`, default) plus a compressed release `.zip` and `SHA256SUMS.txt`, an optional Inno Setup 6 Windows installer (`--installer`, non-portable only), or an optional single-file build (`--onefile`) — unsigned. `ffmpeg` / `ffprobe` are **never bundled**; they must be on `PATH` for probing to work. Unused Qt subsystems, plugins, and `.qm` translations are pruned for a smaller footprint.

When `portable.txt` (written when `--portable` is passed) or legacy `clip-renamer.portable` sits beside `ClipRenamer.exe`, all application state (databases, settings, caches, logs, projects) is kept in the `ClipRenamerData/` subfolder beside the executable (`--data-dir` / `CLIP_RENAMER_DATA_DIR` override it; the TMDB token stays in the OS keyring; `ffmpeg`/`ffprobe` stay PATH-only).

## Build

```powershell
uv run --extra dev python packaging/build_exe.py             # onedir + compressed .zip + SHA256SUMS.txt (default)
uv run --extra dev python packaging/build_exe.py --installer # also build ClipRenamer-<version>-setup.exe (requires Inno Setup 6)
uv run --extra dev python packaging/build_exe.py --onefile   # single standalone dist/ClipRenamer.exe
uv run --extra dev python packaging/build_exe.py --portable  # write portable.txt beside ClipRenamer.exe for Portable Mode
uv run --extra dev python packaging/build_exe.py --upx       # optional UPX compression (off by default to avoid AV false positives)
uv run --extra dev python packaging/build_exe.py --no-zip    # skip creating the release .zip archive
```

- Runs PyInstaller against `packaging/clip_renamer.spec`; cleans `build/` first.
- Writes `build/version_info.txt` from `pyproject.toml`, so Windows file properties follow the project version (`0.11.1`).
- Default output: `dist/ClipRenamer/ClipRenamer.exe` + `dist/ClipRenamer/clip-renamer.exe`, `dist/ClipRenamer-<version>-win64.zip`, and `dist/SHA256SUMS.txt`. With `--installer`: also outputs `dist/ClipRenamer-<version>-setup.exe` (non-portable only). With `--portable`: adds `portable.txt` and outputs `dist/ClipRenamer-<version>-portable.zip`. With `--onefile`: `dist/ClipRenamer.exe` and `dist/SHA256SUMS.txt`.
- `build/` and `dist/` are gitignored: the exe and release archives are build artefacts, not source.

A cold build takes a couple of minutes.

## Automated checks (before every build)

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest
cd cloudflare-worker && node --test worker.test.js
```

## Frozen-exe smoke (after every build)

Run the exe against a throwaway Data Directory — never your real one:

```powershell
$smoke = Join-Path $env:TEMP "clip-renamer-exe-smoke"
Remove-Item -Recurse -Force $smoke -ErrorAction SilentlyContinue
$env:QT_QPA_PLATFORM = "offscreen"   # omit to watch the real window
dist\ClipRenamer\ClipRenamer.exe --data-dir $smoke
```

*(For an `--onefile` build, substitute `dist\ClipRenamer.exe` for `dist\ClipRenamer\ClipRenamer.exe` in the launch and version-check commands.)*

The `--onedir` build starts in ~1 second (no temp-folder extraction). Checklist:

1. The process stays alive, and `<smoke>\app.log` shows `Tool detect: ffmpeg_available=True ffprobe_available=True` with no `ERROR` / `Traceback` lines.
2. The Data Directory layout appears: `app.log`, `clip_renamer.db` (+ `-wal` / `-shm`), `tmdb_cache.db` (+ `-wal` / `-shm`), `thumbnails\`, and `projects\` (`settings.json` appears after the first clean close — this smoke kills the process). While a session has unsaved changes, `recovery.crproj` sits in the Data Directory root; it disappears on a clean close.
3. The frozen database carries the full migration ledger:

   ```powershell
   uv run python -c "import sqlite3; print(sqlite3.connect(r'$env:TEMP\clip-renamer-exe-smoke\clip_renamer.db').execute('SELECT version FROM schema_migrations ORDER BY version').fetchall())"
   # [(1,), (2,), (3,), (4,), (5,), (6,), (7,), (8,), (9,), (10,)]
   ```

4. Windows shows the packaged version: `(Get-Item dist\ClipRenamer\ClipRenamer.exe).VersionInfo.FileVersion` matches `pyproject.toml`.
5. Manual pass in the real window (no `QT_QPA_PLATFORM` override):
   - Launch is blank (`Untitled`); nothing auto-reopens.
   - Add clips → probe completes; rename a batch → **Ctrl+Z** restores the originals → **Ctrl+Y** re-applies them.
   - Edit a table cell and inspector fields → **Ctrl+Z** reverts both row and model; the title shows `Untitled *` while the session is dirty.
   - Remove a clip / clear the list → **Ctrl+Z** restores it in place.
   - *File > History* shows the **State** column; a partially undone batch enables both **Undo** and **Re-apply…**.
   - *File > Save Project As…* (Ctrl+S on an untitled session), keep editing, then close → the Save / Don't Save / Cancel prompt appears; Cancel keeps the window open.
   - Relaunch stays blank; *Open Project…* restores the working set, recipe, and filter/sort exactly as saved, and rename-following relinks moved paths.
   - Crash recovery: while dirty, kill the process and relaunch → *Recover Unsaved Changes* is offered; Recover brings the session back (a named project keeps its name and stays dirty — nothing is written until Ctrl+S); after a clean close no offer appears.

## Notes

- Existing databases migrate in place on first launch (the `rename_item_undo_state` migration adds `rename_items.undo_state` and backfills sealed batches; additive and safe). The ledger is tracked by migration **name**: a database shared with other feature branches — whose ledgers carry versions 4–6 under different names — still receives every migration it is missing.
- The legacy-migration pass is skipped when the Data Directory is under `%TEMP%`, so smoke tests never touch real data.

# Building and smoke-testing the Windows executable

Personal-use packaging: a lean, single-file PyInstaller build (`onefile`) by default, or an optional `onedir` folder — no signing, no installer. `ffmpeg` / `ffprobe` are **never bundled**; they must be on `PATH` for probing to work. Unused Qt subsystems and translations are pruned for minimum file footprint (~52 MB standalone executable).

> **Decided, not yet the script default (E1 + E3):** the release build is the onedir folder plus portable data — build with `uv run --extra dev python scripts/build_exe.py --onedir`, which automatically generates `dist/ClipRenamer/portable.txt`. When present, all application state (databases, settings, caches, logs) is kept in the dedicated `ClipRenamerData/` subfolder beside the executable (`--data-dir` / `CLIP_RENAMER_DATA_DIR` override it; the TMDB token stays in the OS keyring; ffmpeg/ffprobe stay PATH-only). Do not change the onefile-default lines above until `scripts/build_exe.py` itself changes its default; they describe the script as it stands.

## Build

```powershell
uv run --extra dev python scripts/build_exe.py          # onefile (default)
uv run --extra dev python scripts/build_exe.py --onedir # onedir folder (optional)
```

- Runs PyInstaller against `clip_renamer.spec`; cleans `build/` first.
- Writes the version resource from `pyproject.toml`, so packaged metadata follows the project version.
- Output: `dist/ClipRenamer.exe` (single standalone executable by default) or `dist/ClipRenamer/ClipRenamer.exe` (with `--onedir`).
- `build/` and `dist/` are gitignored: the exe is a build artefact, not source.

Expect the script to end with `Build complete: ...\dist\ClipRenamer.exe (52.2 MB)` and the ffmpeg reminder. A cold build takes a couple of minutes.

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
dist\ClipRenamer.exe --data-dir $smoke
```

The first frozen launch takes ~15–30 s (unpack + SQLite init); later launches are fast. Checklist:

1. The process stays alive, and `<smoke>\app.log` shows `Tool detect: ffmpeg_available=True ffprobe_available=True` with no `ERROR` / `Traceback` lines.
2. The Data Directory layout appears: `app.log`, `clip_renamer.db` (+ `-wal` / `-shm`), `tmdb_cache.db` (+ `-wal` / `-shm`), `thumbnails\`, and `projects\` (`settings.json` appears after the first clean close — this smoke kills the process). While a session has unsaved changes, `recovery.crproj` sits in the Data Directory root; it disappears on a clean close.
3. The frozen database carries the full migration ledger:

   ```powershell
   uv run python -c "import sqlite3; print(sqlite3.connect(r'$env:TEMP\clip-renamer-exe-smoke\clip_renamer.db').execute('SELECT version FROM schema_migrations ORDER BY version').fetchall())"
   # [(1,), (2,), (3,), (4,), (5,), (6,), (7,), (8,), (9,), (10,)]
   ```

4. Windows shows the packaged version: `(Get-Item dist\ClipRenamer.exe).VersionInfo.FileVersion` matches `pyproject.toml`. For an `--onedir` build, substitute `dist\ClipRenamer\ClipRenamer.exe` for `dist\ClipRenamer.exe` in this step and in the launch command above.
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

- Existing databases migrate in place on first launch (the `rename_item_undo_state` migration adds `rename_items.undo_state` and backfills sealed batches; additive and safe). The ledger is tracked by migration **name**: a database shared with other feature branches — whose ledgers carry versions 4-6 under different names — still receives every migration it is missing.
- The legacy-migration pass is skipped when the Data Directory is under `%TEMP%`, so smoke tests never touch real data.

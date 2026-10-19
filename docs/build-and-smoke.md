# Building and smoke-testing the Windows executable

Personal-use packaging: a plain PyInstaller onedir build — no signing, no installer. `ffmpeg` / `ffprobe` are **never bundled**; they must be on `PATH` for probing to work.

## Build

```powershell
uv run --extra dev python scripts/build_exe.py
```

- Runs PyInstaller 6 against `clip_renamer.spec`; cleans `build/` first.
- Writes the version resource from `pyproject.toml`, so packaged metadata follows the project version.
- Output: `dist/ClipRenamer/ClipRenamer.exe` (onedir — ship the whole `dist/ClipRenamer` folder, not just the exe).
- `build/` and `dist/` are gitignored: the exe is a build artefact, not source.

Expect the script to end with `Build complete: ...\dist\ClipRenamer\ClipRenamer.exe` and the ffmpeg reminder. A cold build takes a couple of minutes.

## Automated checks (before every build)

```powershell
uv run ruff check .
uv run pytest
```

## Frozen-exe smoke (after every build)

Run the exe against a throwaway Data Directory — never your real one:

```powershell
$smoke = Join-Path $env:TEMP "clip-renamer-exe-smoke"
Remove-Item -Recurse -Force $smoke -ErrorAction SilentlyContinue
$env:QT_QPA_PLATFORM = "offscreen"   # omit to watch the real window
dist\ClipRenamer\ClipRenamer.exe --data-dir $smoke
```

The first frozen launch takes ~30 s (unpack + SQLite init); later launches are fast. Checklist:

1. The process stays alive, and `<smoke>\app.log` shows `Tool detect: ffmpeg_available=True ffprobe_available=True` with no `ERROR` / `Traceback` lines.
2. The Data Directory layout appears: `app.log`, `clip_renamer.db` (+ `-wal` / `-shm`), `settings.json`, `tmdb_cache.db`, `thumbnails\`, and `projects\scratch.crproj` (the autosaved scratch session).
3. The frozen database carries the full migration ledger:

   ```powershell
   uv run python -c "import sqlite3; print(sqlite3.connect(r'$env:TEMP\clip-renamer-exe-smoke\clip_renamer.db').execute('SELECT version FROM schema_migrations ORDER BY version').fetchall())"
   # [(1,), (2,), (3,), (7,)]  — 7 is rename_item_undo_state; 4-6 belong to other branches' ledgers
   ```

4. Windows shows the packaged version: `(Get-Item dist\ClipRenamer\ClipRenamer.exe).VersionInfo.FileVersion` matches `pyproject.toml`.
5. Manual pass in the real window (no `QT_QPA_PLATFORM` override):
   - Add clips → probe completes; rename a batch → **Ctrl+Z** restores the originals → **Ctrl+Y** re-applies them.
   - Edit a table cell and inspector fields → **Ctrl+Z** reverts both row and model.
   - Remove a clip / clear the list → **Ctrl+Z** restores it in place.
   - *File > History* shows the **State** column; a partially undone batch enables both **Undo** and **Re-apply…**.
   - *File > Save Project As…* then *Open Project…* (or relaunch): working set, recipe, and filter/sort return; rename-following relinks moved paths.

## Notes

- Existing databases migrate in place on first launch (the `rename_item_undo_state` migration adds `rename_items.undo_state` and backfills sealed batches; additive and safe). The ledger is tracked by migration **name**: a database shared with other feature branches — whose ledgers carry versions 4-6 under different names — still receives every migration it is missing.
- The legacy-migration pass is skipped when the Data Directory is under `%TEMP%`, so smoke tests never touch real data.

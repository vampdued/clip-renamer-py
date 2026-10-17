# Stage 5 final capture set - re-shoots the baseline list against the final (post-redesign) build.
# Usage: app must be running under the pyside6-mcp bridge on $Port:
#   $env:PYTHONPATH="C:\Users\VampDued\AppData\Local\Temp\pyside6-mcp-inject"; $env:PYSIDE6_MCP_PORT="7901"
#   uv run python -u -m pyside6_mcp rename_app.py
#
# Output: docs/ui-redesign/stage-5/final/*.png  (names match docs/ui-redesign/baseline/ 1:1 so
#         make_final_sheet.ps1 can pair them by name).
# Widget shots use the bridge /screenshot?widget_id= endpoint (logical px). Menus are separate
# top-level windows; they are grabbed through the same endpoint after a non-blocking popup.
param([string]$Port = "7901")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$dir = $PSScriptRoot
$finalDir = Join-Path $dir "final"
New-Item -ItemType Directory -Force -Path $finalDir | Out-Null

Add-Type -AssemblyName System.Drawing

function PostEval([string]$code) {
    $body = @{ code = $code } | ConvertTo-Json
    return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body
}

function FindWidget([string]$classLike) {
    $ws = (Invoke-RestMethod "$base/widgets").widgets
    return $ws | Where-Object { $_.class -like $classLike } | Select-Object -Last 1
}

function SaveShot([string]$Out, $dlg) {
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($dlg.id)"
    [IO.File]::WriteAllBytes((Join-Path $finalDir "$Out.png"), [Convert]::FromBase64String($r.image))
    Write-Host "shot $Out (widget $($dlg.id))"
}

# --- Widget-grab shot (dialogs) ------------------------------------------------
function ShotWidget([string]$Out, [string]$Expr, [string]$Setup = "", [string]$Theme = "light", [string]$Post = "") {
    $code = @"
from PySide6.QtWidgets import QApplication as _QA
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.apply_theme('$Theme')
import ui.dialogs as D
$Setup
dlg = $Expr
dlg.show()
dlg.raise_()
_QA.setActiveWindow(dlg)
$Post
win._review_dlg = dlg
"@
    PostEval $code | Out-Null
    Start-Sleep -Milliseconds 1500
    $dlg = FindWidget "*Dialog*"
    if (-not $dlg) { Write-Host "NO DIALOG FOUND for $Out"; return }
    SaveShot $Out $dlg
    PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None" | Out-Null
    Start-Sleep -Milliseconds 400
}

# --- Window-grab shot (ClipRenamerApp top-level) --------------------------------
function ShotWindow([string]$Out, [string]$Code, [string]$Theme = "light") {
    $code = @"
from PySide6.QtWidgets import QApplication as _QA
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.apply_theme('$Theme')
win.show(); win.raise_(); win.activateWindow()
_QA.setActiveWindow(win)
$Code
app.processEvents()
"@
    PostEval $code | Out-Null
    Start-Sleep -Milliseconds 800
    $w = FindWidget "ClipRenamerApp"
    if (-not $w) { Write-Host "NO WINDOW FOUND for $Out"; return }
    SaveShot $Out $w
}

# --- Menu-grab shot (menu is its own top-level window) ---------------------------
function ShotMenu([string]$Out, [string]$Code) {
    $code = @"
import time as _time
from PySide6.QtCore import QPoint as _QPoint
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.apply_theme('light')
win.show(); win.raise_(); win.activateWindow()
app.processEvents()
$Code
_deadline = _time.time() + 0.4
while _time.time() < _deadline:
    app.processEvents()
"@
    PostEval $code | Out-Null
    Start-Sleep -Milliseconds 300
    $ws = (Invoke-RestMethod "$base/widgets").widgets
    $menu = $ws | Where-Object { $_.class -like "*DSMenu*" -or $_.class -eq "QMenu" } | Select-Object -Last 1
    if (-not $menu) { Write-Host "NO MENU FOUND for $Out"; return }
    SaveShot $Out $menu
    PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nfor w in list(app.topLevelWidgets()):`n    if w.__class__.__name__ == 'DSMenu': w.close()`nwin.table_controller.table.clearSelection()`napp.processEvents()" | Out-Null
    Start-Sleep -Milliseconds 300
}

# --- Shared blocks --------------------------------------------------------------
$seedClips = @'
from rename_engine import VideoFile
win.table_controller.clear()
specs = [
    ("C:/Media/Bollywood/Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "Fighter", "2024", "4K", "WEB-DL", "HDR10+", ["Kiara Advani"], "fight", "00:04:12"),
    ("C:/Media/Bollywood/Ananya_Panday_stage_dance_1080p.mp4", "Gehraiyaan", "2022", "1080p", "BLURAY", "SDR", ["Ananya Panday"], "dance", "00:01:47"),
    ("C:/Media/Bollywood/Disha_Patani_beach_720p_DoVi.mkv", "Ek Villain Returns", "2020", "720p", "HDTV", "DoVi", ["Disha Patani"], "beach", "00:00:58"),
    ("C:/Media/Bollywood/Samantha_Kushi_gym_4k.mp4", "Kushi", "2023", "4K", "WEB-DL", "HDR10+", ["Samantha Ruth Prabhu"], "gym", "00:03:33"),
    ("C:/Media/Bollywood/Deepika_Ranveer_rooftop_1080p.mp4", "Ram Leela", "2021", "1080p", "BLURAY", "SDR", ["Deepika Padukone"], "rooftop", "00:02:15"),
    ("C:/Media/Bollywood/Janhvi_Kapoor_pool_4k.mp4", "Mr and Mrs Mahi", "2022", "4K", "WEBRIP", "SDR", ["Janhvi Kapoor"], "pool", "00:05:01"),
    ("C:/Media/Bollywood/Rashmika_Animal_rain_1080p.mp4", "Animal", "2023", "1080p", "WEB-DL", "HDR", ["Rashmika Mandanna"], "rain", "00:00:42"),
    ("C:/Media/Bollywood/Alia_Gangubai_street_720p.mp4", "Gangubai", "2019", "720p", "HDTV", "SDR", ["Alia Bhatt"], "street", "00:01:19"),
]
videos = []
for path, movie, year, res, src, fmt, heroines, scene, dur in specs:
    v = VideoFile(path)
    v.movie_name = movie
    v.year = year
    v.source = src
    v.scene_tag = scene
    v.heroines = heroines
    v.media_info.update({"resolution": res, "media_format": fmt, "duration": dur})
    videos.append(v)
win.table_controller.add_videos(videos)
win.preview_all()
assert len(win.video_files) == 8
'@
$clearClips = @'
win.table_controller.clear()
if hasattr(win, "clear_inspector"):
    win.clear_inspector()
'@
$singleSelect = @'
win.file_table.clearSelection()
win.file_table.selectRow(0)
'@
$bulkSelect = @'
from PySide6.QtWidgets import QTableWidgetSelectionRange as _SR
_t = win.file_table
_t.clearSelection()
_t.setRangeSelected(_SR(0, 0, _t.rowCount() - 1, _t.columnCount() - 1), True)
'@
$histSetup = 'hist = [{"timestamp": "2026-10-15T21:14:03", "renames": [{"src": "C:/Media/Bollywood/Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "dst": "C:/Media/Bollywood/Fighter.2024.4K.WEB-DL.HDR10.TMDB1340978.fight.mp4"}, {"src": "C:/Media/Bollywood/Ananya_Panday_stage_dance_1080p.mp4", "dst": "C:/Media/Bollywood/Gehraiyaan.2022.1080p.BLURAY.TMDB1973077.dance.mp4"}, {"src": "C:/Media/Bollywood/Deepika_Ranveer_rooftop_1080p.mp4", "dst": "C:/Media/Bollywood/Ram.Leela.2021.1080p.BLURAY.TMDB53975.rooftop.mp4"}]}, {"timestamp": "2026-10-14T18:02:44", "renames": [{"src": "C:/Media/Web/Short_001.mp4", "dst": "C:/Media/Web/Mr.and.Mrs.Mahi.2022.4K.WEBRIP.Janhvi.pool.mp4"}, {"src": "C:/Media/Web/Short_002.mp4", "dst": "C:/Media/Web/Animal.2023.1080p.WEB-DL.Rashmika.rain.mp4"}]}, {"timestamp": "2026-10-12T09:41:10", "renames": [{"src": "C:/Media/TV/e01.mkv", "dst": "C:/Media/TV/Gangubai.2019.720p.HDTV.Alia.street.mp4"}]}]'
$summarySetup = 'summary = {"total_considered": 8, "renamed": 6, "skipped": 1, "collisions": 2, "safety_adjustments": 1, "path_too_long_skips": 0, "errors_count": 1, "errors": ["C:/Media/Bollywood/Disha_Patani_beach_720p_DoVi.mkv: Permission denied"], "operations": [{"original_name": "Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "new_name": "Fighter.2024.4K.WEB-DL.HDR10.TMDB1340978.fight.mp4", "status": "renamed", "src": "C:/Media/Bollywood/Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "dst": "C:/Media/Bollywood/Fighter.2024.4K.WEB-DL.HDR10.TMDB1340978.fight.mp4"}, {"original_name": "Ananya_Panday_stage_dance_1080p.mp4", "new_name": "Gehraiyaan.2022.1080p.BLURAY.TMDB1973077.dance.mp4", "status": "renamed", "src": "C:/Media/Bollywood/Ananya_Panday_stage_dance_1080p.mp4", "dst": "C:/Media/Bollywood/Gehraiyaan.2022.1080p.BLURAY.TMDB1973077.dance.mp4"}, {"original_name": "Disha_Patani_beach_720p_DoVi.mkv", "new_name": "", "status": "error", "src": "C:/Media/Bollywood/Disha_Patani_beach_720p_DoVi.mkv", "dst": ""}, {"original_name": "Janhvi_Kapoor_pool_4k.mp4", "new_name": "Mr.and.Mrs.Mahi.2022.4K.WEBRIP.TMDB1974970.pool.mp4", "status": "renamed (suffix added)", "src": "C:/Media/Bollywood/Janhvi_Kapoor_pool_4k.mp4", "dst": "C:/Media/Bollywood/Mr.and.Mrs.Mahi.2022.4K.WEBRIP.TMDB1974970.pool (1).mp4"}]}'
$hubPost = @'
dlg.table.selectRow(2)
dlg.drawer_fav_btn.setChecked(True)
dlg._refresh_fav_button()
'@
$importSetup = @'
people = [
    {"name": "Deepika Padukone", "tmdb_id": 53975, "thumb": "tmdb_photos/.thumbs/tmdb_53975.jpg", "known_for": "Jawan, Pathaan", "birthday": "1986-01-05", "place_of_birth": "Copenhagen, Denmark", "is_indian": True},
    {"name": "Alia Bhatt", "tmdb_id": 1108120, "thumb": "tmdb_photos/.thumbs/tmdb_1108120.jpg", "known_for": "Gangubai Kathiawadi", "birthday": "1993-03-15", "place_of_birth": "Mumbai, India", "is_indian": True},
    {"name": "Ananya Panday", "tmdb_id": 2020656, "known_for": "Gehraiyaan, Dream Girl 2", "birthday": "1998-10-30", "place_of_birth": "Mumbai, India", "is_indian": True},
    {"name": "Florence Pugh", "tmdb_id": 1373737, "known_for": "Oppenheimer, Dune: Part Two", "birthday": "1996-01-03", "place_of_birth": "Oxford, England"},
]
'@
$importPost = @'
for p in people:
    dlg._add_result_card(p)
dlg.results_count_label.setText("4 results")
dlg.selection_bar.show()
if dlg._cards:
    dlg._cards[0].set_checked(True)
if len(dlg._cards) > 1:
    dlg._cards[1].set_checked(True)
'@

# --- Normalize: light theme, final window size, 8 demo clips --------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.apply_theme('light')
win.resize(1920, 991)
win.show(); win.raise_(); win.activateWindow()
app.processEvents()
'@ | Out-Null
Start-Sleep -Milliseconds 1000

# =============================================================================
# LIGHT MAIN
# =============================================================================
ShotWindow "01-empty-light" $clearClips
ShotWindow "02-with-files-light" $seedClips
ShotWindow "03-single-select-light" "$seedClips`n$singleSelect"
ShotWindow "04-bulk-light" "$seedClips`n$bulkSelect"
ShotWindow "05-dark-bulk" "$seedClips`n$bulkSelect" "dark"

# Statusbar crops (bottom 90 px, same box as baseline)
foreach ($pair in @(@("04-bulk-light", "04b-light-statusbar-crop"), @("05-dark-bulk", "05b-dark-statusbar-crop"))) {
    $img = [System.Drawing.Image]::FromFile((Join-Path $finalDir ($pair[0] + ".png")))
    $w = $img.Width
    $h = [int]([math]::Min(90, $img.Height))
    $bmp = New-Object System.Drawing.Bitmap($w, $h)
    $gfx = [System.Drawing.Graphics]::FromImage($bmp)
    $gfx.DrawImage($img, (New-Object System.Drawing.Rectangle(0, 0, $w, $h)), (New-Object System.Drawing.Rectangle(0, ($img.Height - $h), $w, $h)), [System.Drawing.GraphicsUnit]::Pixel)
    $bmp.Save((Join-Path $finalDir ($pair[1] + ".png")), [System.Drawing.Imaging.ImageFormat]::Png)
    $gfx.Dispose(); $bmp.Dispose(); $img.Dispose()
    Write-Host "shot $($pair[1]) (crop)"
}

# =============================================================================
# DIALOGS - light, then dark
# =============================================================================
ShotWidget "06-template-light" 'D.TemplateBuilderDialog(current_preset=win.active_template_preset, current_pattern=win.active_template_pattern, custom_presets=win.custom_naming_presets, parent=win)'
ShotWidget "07-history-light" 'D.RenameHistoryDialog(hist, lambda i: None, win)' $histSetup
ShotWidget "08-dryrun-light" 'D.RenamePlanDialog(win.build_rename_plan(False), win)'
ShotWidget "09-summary-light" 'D.RenameSummaryDialog(summary, win)' $summarySetup
ShotWidget "10-actress-hub-light" 'D.ManageActressesDialog(win.heroine_data, win, tmdb_cache=getattr(win, "tmdb_cache", None), actress_repo=getattr(win, "actress_repo", None))' "" "light" $hubPost
ShotWidget "11-tmdb-import-light" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)' $importSetup "light" $importPost
ShotWidget "12-tmdb-token-light" 'D.TmdbTokenDialog(win)'

ShotWidget "06-template-dark" 'D.TemplateBuilderDialog(current_preset=win.active_template_preset, current_pattern=win.active_template_pattern, custom_presets=win.custom_naming_presets, parent=win)' "" "dark"
ShotWidget "07-history-dark" 'D.RenameHistoryDialog(hist, lambda i: None, win)' $histSetup "dark"
ShotWidget "08-dryrun-dark" 'D.RenamePlanDialog(win.build_rename_plan(False), win)' "" "dark"
ShotWidget "09-summary-dark" 'D.RenameSummaryDialog(summary, win)' $summarySetup "dark"
ShotWidget "10-actress-hub-dark" 'D.ManageActressesDialog(win.heroine_data, win, tmdb_cache=getattr(win, "tmdb_cache", None), actress_repo=getattr(win, "actress_repo", None))' "" "dark" $hubPost
ShotWidget "11-tmdb-import-dark" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)' $importSetup "dark" $importPost
ShotWidget "12-tmdb-token-dark" 'D.TmdbTokenDialog(win)' "" "dark"

# =============================================================================
# MENUS (light) - context menus need a non-blocking DSMenu.exec for the bridge
# =============================================================================
ShotMenu "15-context-menu-single-light" @'
import design_system.components.menu as _M
win._orig_dsmenu_exec = _M.DSMenu.exec
def _fake_exec(self, pos=None):
    self.ensurePolished()
    self.adjustSize()
    self.popup(pos if pos is not None else self.cursor().pos())
_M.DSMenu.exec = _fake_exec
from PySide6.QtGui import QContextMenuEvent as _EV
_t = win.table_controller.table
_t.clearSelection()
app.sendEvent(_t, _EV(_EV.Reason.Mouse, _QPoint(300, 120), _t.mapToGlobal(_QPoint(300, 120))))
'@

ShotMenu "16-context-menu-bulk-light" @'
from PySide6.QtWidgets import QTableWidgetSelectionRange as _SR
from PySide6.QtGui import QContextMenuEvent as _EV
_t = win.table_controller.table
_t.clearSelection()
for _r in (1, 3, 5):
    _t.setRangeSelected(_SR(_r, 0, _r, _t.columnCount() - 1), True)
app.sendEvent(_t, _EV(_EV.Reason.Mouse, _QPoint(300, 120), _t.mapToGlobal(_QPoint(300, 120))))
'@

ShotMenu "extra-toolbar-select-menu-light" @'
_m = win.select_menu
if _m.isVisible():
    _m.close()
_m.popup(win.select_btn.mapToGlobal(_QPoint(0, win.select_btn.height())))
'@

# --- Cleanup: restore DSMenu.exec, clear selection, light theme ------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
import design_system.components.menu as _M
if getattr(win, "_orig_dsmenu_exec", None) is not None:
    _M.DSMenu.exec = win._orig_dsmenu_exec
win.table_controller.table.clearSelection()
win.apply_theme('light')
app.processEvents()
print("clips:", len(win.video_files))
'@ | Out-Null
Write-Host "STAGE 5 FINAL SHOTS DONE"

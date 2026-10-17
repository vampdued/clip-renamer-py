# Stage 4 capture script - Finishing: empty state, menus/context menus, tooltips, focus, scrollbars.
# Usage: app must be running under the pyside6-mcp bridge on $Port:
#   $env:PYTHONPATH="C:\Users\VampDued\AppData\Local\Temp\pyside6-mcp-inject"; $env:PYSIDE6_MCP_PORT="7901"
#   uv run python -u -m pyside6_mcp rename_app.py
#
# Popup surfaces (menus, tooltips) are separate windows, so those shots grab the whole
# screen from inside the app (QScreen.grabWindow(0)), write raw pixels to $tmpDir, and
# crop to the union of window + popup in PowerShell. Widget shots use the bridge
# /screenshot?widget_id= endpoint like stages 1-3.
param([string]$Port = "7901")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$dir = $PSScriptRoot
$tmpDir = "C:\Users\VampDued\AppData\Local\Temp\opencode\stage4"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
$geomFile = "$tmpDir\geom.json"
$rawFile = "$tmpDir\raw.png"
$geomPy = $geomFile.Replace("\", "/")
$rawPy = $rawFile.Replace("\", "/")

Add-Type -AssemblyName System.Drawing

function PostEval([string]$code) {
    $body = @{ code = $code } | ConvertTo-Json
    return Invoke-RestMethod "$base/eval" -Method POST -ContentType "application/json" -Body $body
}

function FindWidget([string]$classLike) {
    $ws = (Invoke-RestMethod "$base/widgets").widgets
    return $ws | Where-Object { $_.class -like $classLike } | Select-Object -Last 1
}

function SaveShot([string]$Out, $dlg) {
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($dlg.id)"
    [IO.File]::WriteAllBytes((Join-Path $dir "$Out.png"), [Convert]::FromBase64String($r.image))
    Write-Host "shot $Out (widget $($dlg.id))"
}

# --- Widget-grab shot (dialogs, main window states) ---------------------------
function ShotWidget([string]$Out, [string]$Expr, [string]$Setup = "", [string]$Theme = "light", [string]$Post = "", [string]$Focus = "") {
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
    Start-Sleep -Milliseconds 500
    if ($Focus) {
        PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`n$Focus`napp.processEvents()" | Out-Null
    }
    Start-Sleep -Milliseconds 500
    $dlg = FindWidget "*Dialog*"
    if (-not $dlg) { Write-Host "NO DIALOG FOUND for $Out"; return }
    SaveShot $Out $dlg
    PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None" | Out-Null
    Start-Sleep -Milliseconds 300
}

# --- Window-grab shot (ClipRenamerApp top-level) ------------------------------
function ShotWindow([string]$Out, [string]$Code, [string]$Theme = "light", [string]$Focus = "") {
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
    Start-Sleep -Milliseconds 500
    if ($Focus) {
        PostEval "from PySide6.QtWidgets import QApplication as _QA`nwin = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`n_QA.setActiveWindow(win)`n$Focus`napp.processEvents()" | Out-Null
        Start-Sleep -Milliseconds 300
    }
    Start-Sleep -Milliseconds 300
    $w = FindWidget "ClipRenamerApp"
    if (-not $w) { Write-Host "NO WINDOW FOUND for $Out"; return }
    SaveShot $Out $w
}

# --- Popup shot: grab whole screen in-app, crop to window + popup union -------
function ShotPopup([string]$Out, [string]$Code, [string]$Theme = "light") {
    $code = @"
import json as _json, time as _time
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.apply_theme('$Theme')
win.show(); win.raise_(); win.activateWindow()
app.processEvents()
_menus = []
$Code
_deadline = _time.time() + 0.5
while _time.time() < _deadline:
    app.processEvents()
_rects = [win.frameGeometry()] + [m.geometry() for m in _menus]
_x0 = min(r.x() for r in _rects) - 12
_y0 = min(r.y() for r in _rects) - 12
_x1 = max(r.x() + r.width() for r in _rects) + 12
_y1 = max(r.y() + r.height() for r in _rects) + 12
open(r"$geomPy", "w").write(_json.dumps({"rect": [_x0, _y0, _x1 - _x0, _y1 - _y0]}))
_ok = app.primaryScreen().grabWindow(0).save(r"$rawPy", "PNG")
for _m in _menus:
    _m.close()
from PySide6.QtWidgets import QToolTip as _QTT
_QTT.hideText()
app.processEvents()
if not _ok:
    raise RuntimeError("screen grab failed")
"@
    PostEval $code | Out-Null
    Start-Sleep -Milliseconds 300
    $g = Get-Content $geomFile -Raw | ConvertFrom-Json
    $rect = $g.rect
    $img = [System.Drawing.Image]::FromFile($rawFile)
    $app = Invoke-RestMethod "$base/app"
    $sw = [double]$app.screens[0].geometry[2]
    $scale = $img.Width / $sw
    $x = [int]([math]::Max(0, [math]::Round($rect[0] * $scale)))
    $y = [int]([math]::Max(0, [math]::Round($rect[1] * $scale)))
    $w = [int]([math]::Min($img.Width - $x,  [math]::Round($rect[2] * $scale)))
    $h = [int]([math]::Min($img.Height - $y, [math]::Round($rect[3] * $scale)))
    $bmp = New-Object System.Drawing.Bitmap($w, $h)
    $gfx = [System.Drawing.Graphics]::FromImage($bmp)
    $gfx.DrawImage($img, (New-Object System.Drawing.Rectangle(0, 0, $w, $h)), (New-Object System.Drawing.Rectangle($x, $y, $w, $h)), [System.Drawing.GraphicsUnit]::Pixel)
    $bmp.Save((Join-Path $dir "$Out.png"), [System.Drawing.Imaging.ImageFormat]::Png)
    $gfx.Dispose(); $bmp.Dispose(); $img.Dispose()
    Write-Host "shot $Out (popup crop ${w}x${h} @ $x,$y)"
}

# --- Shared blocks ------------------------------------------------------------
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
'@
$clearClips = @'
win.table_controller.clear()
if hasattr(win, "clear_inspector"):
    win.clear_inspector()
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
'@

# =============================================================================
# LIGHT
# =============================================================================
ShotWindow "01-empty-light" $clearClips
ShotWindow "02-with-files-light" $seedClips
ShotWindow "07-focus-table-light" $seedClips "light" "win.file_table.setFocus()"
ShotWindow "08-focus-commit-light" "$seedClips`nwin.file_table.selectRow(0)" "light" "win.rename_btn.setFocus()"

ShotPopup "03-file-menu-light" @'
_mb = win.menuBar()
_a = _mb.actions()[0]
_r = _mb.actionGeometry(_a)
_m = _a.menu()
_m.popup(_mb.mapToGlobal(_r.bottomLeft()))
_menus.append(_m)
'@

ShotPopup "04-settings-theme-light" @'
from PySide6.QtCore import QPoint as _QPoint
_mb = win.menuBar()
_sa = _mb.actions()[2]
_sm = _sa.menu()
_r = _mb.actionGeometry(_sa)
_sm.popup(_mb.mapToGlobal(_r.bottomLeft()))
_menus.append(_sm)
app.processEvents()
_t = [a for a in _sm.actions() if a.menu()][0]
_ga = _sm.actionGeometry(_t)
_sm.setActiveAction(_t)
_tm = _t.menu()
_tm.popup(_sm.mapToGlobal(_QPoint(_ga.right() + 2, _ga.top())))
_menus.append(_tm)
'@

ShotPopup "05-column-context-light" @'
from PySide6.QtCore import QPoint as _QPoint
_hdr = win.file_table.horizontalHeader()
_m = win.table_controller._build_column_menu()
_m.popup(_hdr.mapToGlobal(_QPoint(30, _hdr.height() // 2)))
_menus.append(_m)
'@

ShotPopup "06-tooltip-light" @'
from PySide6.QtCore import QPoint as _QPoint
from PySide6.QtWidgets import QToolTip
_t = win.rename_btn
_txt = _t.toolTip() or "Rename the selected files using the current naming template"
QToolTip.showText(_t.mapToGlobal(_QPoint(10, -8)), _txt, _t)
'@

ShotWidget "09-checkbox-focus-light" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)' $importSetup "light" $importPost "win._review_dlg.female_only_check.setFocus()"

# 10 - scrollbar close-up: crop the right edge of the import dialog capture (dark-safe, shows context)
ShotWidget "10-scrollbar-import-light" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)' $importSetup "light" $importPost
$img10 = [System.Drawing.Image]::FromFile((Join-Path $dir "10-scrollbar-import-light.png"))
[int]$im10w = [int]$img10.Width
[int]$im10h = [int]$img10.Height
[int]$cw = [int]([math]::Min($im10w, 56 * ($im10w / 900)))
$crop = New-Object System.Drawing.Bitmap($cw, $im10h)
$gfx = [System.Drawing.Graphics]::FromImage($crop)
$srcRect = New-Object System.Drawing.Rectangle(($im10w - $cw), 0, $cw, $im10h)
$dstRect = New-Object System.Drawing.Rectangle(0, 0, $cw, $im10h)
$gfx.DrawImage($img10, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)
$crop.Save((Join-Path $dir "10b-scrollbar-crop-light.png"), [System.Drawing.Imaging.ImageFormat]::Png)
$gfx.Dispose(); $crop.Dispose(); $img10.Dispose()
Write-Host "shot 10b-scrollbar-crop-light"

# =============================================================================
# DARK
# =============================================================================
ShotWindow "01-empty-dark" $clearClips "dark"
ShotWindow "02-with-files-dark" $seedClips "dark"
ShotWindow "07-focus-table-dark" $seedClips "dark" "win.file_table.setFocus()"

ShotPopup "03-file-menu-dark" @'
_mb = win.menuBar()
_a = _mb.actions()[0]
_r = _mb.actionGeometry(_a)
_m = _a.menu()
_m.popup(_mb.mapToGlobal(_r.bottomLeft()))
_menus.append(_m)
'@ "dark"

ShotPopup "06-tooltip-dark" @'
from PySide6.QtCore import QPoint as _QPoint
from PySide6.QtWidgets import QToolTip
_t = win.rename_btn
_txt = _t.toolTip() or "Rename the selected files using the current naming template"
QToolTip.showText(_t.mapToGlobal(_QPoint(10, -8)), _txt, _t)
'@ "dark"

ShotWidget "09-checkbox-focus-dark" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)' $importSetup "dark" $importPost "win._review_dlg.female_only_check.setFocus()"

# restore light theme
PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nwin.apply_theme('light')" | Out-Null
Write-Host "STAGE 4 SHOTS DONE"

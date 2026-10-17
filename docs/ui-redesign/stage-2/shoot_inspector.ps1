# Stage 2 capture script — Clip Inspector Panel (single/bulk, light/dark, popups)
# Usage: app must be running under the pyside6-mcp bridge on $Port:
#   $env:PYTHONPATH="C:\Users\VampDued\AppData\Local\Temp\pyside6-mcp-inject"; $env:PYSIDE6_MCP_PORT="7901"
#   uv run python -u -m pyside6_mcp rename_app.py
param([string]$Port = "7901")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$dir = $PSScriptRoot
New-Item -ItemType Directory -Force -Path $dir | Out-Null

function PostEval([string]$code) {
    $body = @{ code = $code } | ConvertTo-Json -Compress
    return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body
}

function Shot([string]$Name) {
    $r = Invoke-RestMethod "$base/screenshot"
    [IO.File]::WriteAllBytes((Join-Path $dir "$Name.png"), [Convert]::FromBase64String($r.image))
    Write-Host "shot $Name"
}

function ShotWidget([string]$Name, [string]$ClassPattern = "*QListWidget*", [string]$ObjectName = "") {
    $roots = (Invoke-RestMethod "$base/widgets").widgets
    $node = $null
    if ($ObjectName) {
        $node = FindWidget $roots "" $ObjectName
    } else {
        $node = $roots | Where-Object { $_.class -like $ClassPattern } | Select-Object -Last 1
    }
    if ($node) {
        $r = Invoke-RestMethod "$base/screenshot?widget_id=$($node.id)"
        [IO.File]::WriteAllBytes((Join-Path $dir "$Name.png"), [Convert]::FromBase64String($r.image))
        Write-Host "shot $Name (widget $($node.id) $($node.geometry.w)x$($node.geometry.h))"
    } else {
        Write-Host "no widget found for $Name"
    }
}

function FindWidget($nodes, [string]$ClassPattern, [string]$ObjectName) {
    foreach ($n in $nodes) {
        if ($ClassPattern -and $n.class -like $ClassPattern) { return $n }
        if ($ObjectName -and $n.object_name -eq $ObjectName) { return $n }
        if ($n.children) {
            $hit = FindWidget $n.children $ClassPattern $ObjectName
            if ($hit) { return $hit }
        }
    }
    return $null
}

function WaitIdle([int]$Ms = 900) { Start-Sleep -Milliseconds $Ms }

# --- Normalize: light theme, load 8 demo clips -------------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
from rename_engine import VideoFile
win.apply_theme('light')
win.show(); win.raise_(); win.activateWindow()
win.table_controller.clear()  # idempotent: re-runs reload the same 8 clips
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
'@ | Out-Null
WaitIdle 1600

# --- 01: Single selection — inspector with cast bridge + quick-add chips ------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
t = win.file_table
t.clearSelection()
t.selectRow(0)
win.on_file_select_table()
win.inspector_panel.set_movie_cast([
    {"id": 101, "name": "Kiara Advani", "character": "Mini"},
    {"id": 102, "name": "Deepika Padukone", "character": "Ira"},
    {"id": 103, "name": "Ananya Panday", "character": "Sonali"},
])
win.inspector_panel.set_movie_link("https://www.themoviedb.org/movie/573435")
'@ | Out-Null
WaitIdle 1300
Shot "01-single-light"
ShotWidget "08-inspector-single-light" "" "SidebarWidget"

# --- 02: Bulk selection — fixed preview fallback + scope hint ------------------
PostEval @'
from PySide6.QtWidgets import QTableWidgetSelectionRange
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
t = win.file_table
t.clearSelection()
t.setRangeSelected(QTableWidgetSelectionRange(0, 0, t.rowCount() - 1, t.columnCount() - 1), True)
'@ | Out-Null
WaitIdle 1300
Shot "02-bulk-light"
ShotWidget "09-inspector-bulk-light" "" "SidebarWidget"

# --- 03: Bulk with "From Filename for all" checked -----------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.bulk_use_original_for_scene_checkbox.setChecked(True)
'@ | Out-Null
WaitIdle 1000
Shot "03-bulk-from-original-light"

PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.bulk_use_original_for_scene_checkbox.setChecked(False)
'@ | Out-Null

# --- 04: Dark theme, bulk state -------------------------------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.apply_theme('dark')
'@ | Out-Null
WaitIdle 1400
Shot "04-bulk-dark"

# --- 05: Dark theme, single state with chips ------------------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
t = win.file_table
t.clearSelection()
t.selectRow(0)
win.on_file_select_table()
win.inspector_panel.set_movie_cast([
    {"id": 101, "name": "Kiara Advani", "character": "Mini"},
    {"id": 102, "name": "Deepika Padukone", "character": "Ira"},
    {"id": 103, "name": "Ananya Panday", "character": "Sonali"},
])
win.inspector_panel.set_movie_link("https://www.themoviedb.org/movie/573435")
'@ | Out-Null
WaitIdle 1300
Shot "05-single-dark"
ShotWidget "10-inspector-single-dark" "" "SidebarWidget"

# --- 06: Heroine search popup (local codebook hits) -----------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.apply_theme('light')
p = win.inspector_panel
p.movie_popup.hide()
lst = p.heroines_edit
lst.setText('Ka')
lst.setCursorPosition(2)
lst._run_search()
'@ | Out-Null
WaitIdle 1500
ShotWidget "06-heroine-popup-light"
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.inspector_panel.heroines_edit._popup.hide()
'@ | Out-Null
WaitIdle 400

# --- 07: Movie candidates popup --------------------------------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.inspector_panel.show_movie_candidates([
    {"id": 573435, "title": "Fighter", "year": "2024", "media_type": "movie"},
    {"id": 1340978, "title": "Fighter: The Rage", "year": "2025", "media_type": "movie"},
    {"id": 999001, "title": "Fighter Legacy", "year": "2019", "media_type": "tv"},
])
'@ | Out-Null
WaitIdle 900
ShotWidget "07-movie-candidates-light" "*TmdbMoviePopup*"
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.inspector_panel.movie_popup.hide()
'@ | Out-Null

Write-Host "STAGE 2 INSPECTOR CAPTURE DONE"

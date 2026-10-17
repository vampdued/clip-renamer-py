# Stage 1 capture script — main window (command bar, dense table, status bar)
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

function WaitIdle([int]$Ms = 900) { Start-Sleep -Milliseconds $Ms }

# --- Normalize: light theme, main window frontmost --------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.apply_theme('light')
win.show()
win.raise_()
win.activateWindow()
'@ | Out-Null
WaitIdle 1400
Shot "01-empty-light"

# --- Populate 8 demo clips (metadata preset; no filesystem probing) ---------
PostEval @'
from rename_engine import VideoFile
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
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
Shot "02-with-files-light"

# --- Single selection (inspector single-edit mode) ---------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
t = win.file_table
t.clearSelection()
t.selectRow(0)
'@ | Out-Null
WaitIdle 1200
Shot "03-single-select-light"

# --- Multi selection (bulk inspector mode) -----------------------------------
PostEval @'
from PySide6.QtWidgets import QTableWidgetSelectionRange
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
t = win.file_table
t.clearSelection()
t.setRangeSelected(QTableWidgetSelectionRange(0, 0, t.rowCount() - 1, t.columnCount() - 1), True)
'@ | Out-Null
WaitIdle 1400
Shot "04-bulk-light"

# --- Dark theme, bulk state ---------------------------------------------------
PostEval @'
win = [w for w in app.topLevelWidgets() if type(w).__name__ == 'ClipRenamerApp'][0]
win.apply_theme('dark')
'@ | Out-Null
WaitIdle 1400
Shot "05-dark-bulk"

Write-Host "STAGE 1 MAIN WINDOW CAPTURE DONE"

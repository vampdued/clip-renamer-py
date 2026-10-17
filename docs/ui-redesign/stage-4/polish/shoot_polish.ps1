# Stage 4 polish after-shots: dialogs affected by the radius role-map and junction hairlines.
# Usage: app must be running under the pyside6-mcp bridge on $Port:
#   $env:PYTHONPATH="C:\Users\VampDued\AppData\Local\Temp\pyside6-mcp-inject"; $env:PYSIDE6_MCP_PORT="7901"
#   uv run python -u -m pyside6_mcp rename_app.py
param([string]$Port = "7901")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$dir = $PSScriptRoot
New-Item -ItemType Directory -Force -Path $dir | Out-Null

function PostEval([string]$code) {
    $body = @{ code = $code } | ConvertTo-Json
    return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body
}

function Shoot([string]$Out, [string]$Expr, [string]$Setup = "", [string]$Theme = "light", [string]$Post = "") {
    $code = @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.apply_theme('$Theme')
import ui.dialogs as D
$Setup
dlg = $Expr
dlg.show()
dlg.raise_()
$Post
win._review_dlg = dlg
"@
    PostEval $code | Out-Null
    Start-Sleep -Milliseconds 1500
    $ws = (Invoke-RestMethod "$base/widgets").widgets
    $dlg = $ws | Where-Object { $_.class -like "*Dialog*" } | Select-Object -Last 1
    if (-not $dlg) { Write-Host "NO DIALOG FOUND for $Out"; return }
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($dlg.id)"
    [IO.File]::WriteAllBytes((Join-Path $dir "$Out.png"), [Convert]::FromBase64String($r.image))
    $closeCode = "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None"
    PostEval $closeCode | Out-Null
    Start-Sleep -Milliseconds 400
    Write-Host "shot $Out (widget $($dlg.id))"
}

$histSetup = @'
hist = [{"timestamp": "2026-10-15T21:14:03", "renames": [{"src": "C:/Media/Bollywood/Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "dst": "C:/Media/Bollywood/Fighter.2024.4K.WEB-DL.HDR10.TMDB1340978.fight.mp4"}, {"src": "C:/Media/Bollywood/Ananya_Panday_stage_dance_1080p.mp4", "dst": "C:/Media/Bollywood/Gehraiyaan.2022.1080p.BLURAY.TMDB1973077.dance.mp4"}, {"src": "C:/Media/Bollywood/Deepika_Ranveer_rooftop_1080p.mp4", "dst": "C:/Media/Bollywood/Ram.Leela.2021.1080p.BLURAY.TMDB53975.rooftop.mp4"}]}, {"timestamp": "2026-10-14T18:02:44", "renames": [{"src": "C:/Media/Web/Short_001.mp4", "dst": "C:/Media/Web/Mr.and.Mrs.Mahi.2022.4K.WEBRIP.Janhvi.pool.mp4"}, {"src": "C:/Media/Web/Short_002.mp4", "dst": "C:/Media/Web/Animal.2023.1080p.WEB-DL.Rashmika.rain.mp4"}]}, {"timestamp": "2026-10-12T09:41:10", "renames": [{"src": "C:/Media/TV/e01.mkv", "dst": "C:/Media/TV/Gangubai.2019.720p.HDTV.Alia.street.mp4"}]}]
'@
$hubPost = @'
row = 2
dlg.table.selectRow(row)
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

Shoot "after-hub-light" 'D.ManageActressesDialog(win.heroine_data, win, tmdb_cache=getattr(win, "tmdb_cache", None), actress_repo=getattr(win, "actress_repo", None))' "" "light" $hubPost
Shoot "after-import-light" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)' $importSetup "light" $importPost
Shoot "after-history-light" 'D.RenameHistoryDialog(hist, lambda i: None, win)' $histSetup "light"
Shoot "after-template-light" 'D.TemplateBuilderDialog(current_preset=win.active_template_preset, current_pattern=win.active_template_pattern, custom_presets=win.custom_naming_presets, parent=win)'

# restore light theme
PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nwin.apply_theme('light')" | Out-Null
Write-Host "POLISH SHOTS DONE"

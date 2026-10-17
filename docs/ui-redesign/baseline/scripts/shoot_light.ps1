param([string]$Port = "7901")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$dir = "C:\Users\VampDued\AppData\Local\Temp\opencode\ui-review"

function Shoot([string]$Out, [string]$Expr, [string]$Setup = "", [string]$Theme = "light") {
    $themeLine = if ($Theme) { "win.set_theme('$Theme')" } else { "" }
    $code = @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
$themeLine
import ui.dialogs as D
$Setup
dlg = $Expr
dlg.show()
dlg.raise_()
win._review_dlg = dlg
"@
    $body = @{ code = $code } | ConvertTo-Json
    Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body | Out-Null
    Start-Sleep -Milliseconds 1000
    $ws = (Invoke-RestMethod "$base/widgets").widgets
    $dlg = $ws | Where-Object { $_.class -like "*Dialog*" } | Select-Object -Last 1
    if (-not $dlg) { Write-Host "NO DIALOG FOUND for $Out"; return }
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($dlg.id)"
    [IO.File]::WriteAllBytes("$dir\$Out.png", [Convert]::FromBase64String($r.image))
    $closeCode = "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None"
    $body2 = @{ code = $closeCode } | ConvertTo-Json
    Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body2 | Out-Null
    Start-Sleep -Milliseconds 400
    Write-Host "shot $Out (widget $($dlg.id))"
}

$histSetup = 'hist = [{"timestamp": "2026-10-15T21:14:03", "renames": [{"src": "C:/Media/Bollywood/Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "dst": "C:/Media/Bollywood/Fighter.2024.4K.WEB-DL.HDR10.TMDB1340978.fight.mp4"}, {"src": "C:/Media/Bollywood/Ananya_Panday_stage_dance_1080p.mp4", "dst": "C:/Media/Bollywood/Gehraiyaan.2022.1080p.BLURAY.TMDB1973077.dance.mp4"}, {"src": "C:/Media/Bollywood/Deepika_Ranveer_rooftop_1080p.mp4", "dst": "C:/Media/Bollywood/Ram.Leela.2021.1080p.BLURAY.TMDB53975.rooftop.mp4"}]}, {"timestamp": "2026-10-14T18:02:44", "renames": [{"src": "C:/Media/Web/Short_001.mp4", "dst": "C:/Media/Web/Mr.and.Mrs.Mahi.2022.4K.WEBRIP.Janhvi.pool.mp4"}, {"src": "C:/Media/Web/Short_002.mp4", "dst": "C:/Media/Web/Animal.2023.1080p.WEB-DL.Rashmika.rain.mp4"}]}, {"timestamp": "2026-10-12T09:41:10", "renames": [{"src": "C:/Media/TV/e01.mkv", "dst": "C:/Media/TV/Gangubai.2019.720p.HDTV.Alia.street.mp4"}]}]'
$summarySetup = 'summary = {"total_considered": 8, "renamed": 6, "skipped": 1, "collisions": 2, "safety_adjustments": 1, "path_too_long_skips": 0, "errors_count": 1, "errors": ["C:/Media/Bollywood/Disha_Patani_beach_720p_DoVi.mkv: Permission denied"], "operations": [{"original_name": "Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "new_name": "Fighter.2024.4K.WEB-DL.HDR10.TMDB1340978.fight.mp4", "status": "renamed", "src": "C:/Media/Bollywood/Kiara_Advani_vs_Hrithik_4k_HDR.mp4", "dst": "C:/Media/Bollywood/Fighter.2024.4K.WEB-DL.HDR10.TMDB1340978.fight.mp4"}, {"original_name": "Ananya_Panday_stage_dance_1080p.mp4", "new_name": "Gehraiyaan.2022.1080p.BLURAY.TMDB1973077.dance.mp4", "status": "renamed", "src": "C:/Media/Bollywood/Ananya_Panday_stage_dance_1080p.mp4", "dst": "C:/Media/Bollywood/Gehraiyaan.2022.1080p.BLURAY.TMDB1973077.dance.mp4"}, {"original_name": "Disha_Patani_beach_720p_DoVi.mkv", "new_name": "", "status": "error", "src": "C:/Media/Bollywood/Disha_Patani_beach_720p_DoVi.mkv", "dst": ""}, {"original_name": "Janhvi_Kapoor_pool_4k.mp4", "new_name": "Mr.and.Mrs.Mahi.2022.4K.WEBRIP.TMDB1974970.pool.mp4", "status": "renamed (suffix added)", "src": "C:/Media/Bollywood/Janhvi_Kapoor_pool_4k.mp4", "dst": "C:/Media/Bollywood/Mr.and.Mrs.Mahi.2022.4K.WEBRIP.TMDB1974970.pool (1).mp4"}]}'

Shoot "06-template-light" 'D.TemplateBuilderDialog(current_preset=win.active_template_preset, current_pattern=win.active_template_pattern, custom_presets=win.custom_naming_presets, parent=win)'
Shoot "07-history-light" 'D.RenameHistoryDialog(hist, lambda i: None, win)' $histSetup
Shoot "08-dryrun-light" 'D.RenamePlanDialog(win.build_rename_plan(False), win)'
Shoot "09-summary-light" 'D.RenameSummaryDialog(summary, win)' $summarySetup
Shoot "10-actress-hub-light" 'D.ManageActressesDialog(win.heroine_data, win, tmdb_cache=getattr(win, "tmdb_cache", None), actress_repo=getattr(win, "actress_repo", None))'
Shoot "11-tmdb-import-light" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)'
Shoot "12-tmdb-token-light" 'D.TmdbTokenDialog(win)'

# Diagnose the template pattern line edit text
$openCode = @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
import ui.dialogs as D
dlg = D.TemplateBuilderDialog(current_preset=win.active_template_preset, current_pattern=win.active_template_pattern, custom_presets=win.custom_naming_presets, parent=win)
dlg.show()
win._review_dlg = dlg
"@
$bodyO = @{ code = $openCode } | ConvertTo-Json
Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $bodyO | Out-Null
Start-Sleep -Milliseconds 700
$diagCode = @'
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
from PySide6.QtWidgets import QLineEdit
les = win._review_dlg.findChildren(QLineEdit)
print([(le.text(), le.font().family(), le.font().pointSize()) for le in les])
'@
$bodyD = @{ code = $diagCode; } | ConvertTo-Json
Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $bodyD | Out-Null
$closeCode = "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None"
$body2 = @{ code = $closeCode } | ConvertTo-Json
Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body2 | Out-Null
Write-Host "LIGHT RESHOOT DONE"
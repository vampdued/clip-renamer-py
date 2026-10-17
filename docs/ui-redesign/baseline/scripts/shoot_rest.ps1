param([string]$Port = "7901")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$dir = "C:\Users\VampDued\AppData\Local\Temp\opencode\ui-review"

function TryEval([string]$code, [int]$attempts = 3) {
    $body = @{ code = $code } | ConvertTo-Json
    for ($i = 1; $i -le $attempts; $i++) {
        try {
            $res = Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 30
            return $res
        } catch {
            Write-Host "  eval attempt $i failed: $($_.Exception.Message)"
            Start-Sleep -Milliseconds 800
        }
    }
    return $null
}

function Shoot([string]$Out, [string]$Expr, [string]$Setup = "", [string]$Theme = "light", [int]$WidgetId = 0) {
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
    TryEval $code | Out-Null
    Start-Sleep -Milliseconds 1200
    if ($WidgetId -eq 0) {
        $ws = (Invoke-RestMethod "$base/widgets").widgets
        $dlg = $ws | Where-Object { $_.class -like "*Dialog*" } | Select-Object -Last 1
        if ($dlg) { $WidgetId = $dlg.id }
    }
    if (-not $WidgetId) { Write-Host "NO DIALOG FOUND for $Out"; return }
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$WidgetId"
    [IO.File]::WriteAllBytes("$dir\$Out.png", [Convert]::FromBase64String($r.image))
    TryEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None" | Out-Null
    Start-Sleep -Milliseconds 500
    Write-Host "shot $Out (widget $WidgetId)"
}

# The summary dialog is already open (widget 447)
$r = Invoke-RestMethod "$base/screenshot?widget_id=447"
[IO.File]::WriteAllBytes("$dir\09-summary-light.png", [Convert]::FromBase64String($r.image))
Write-Host "shot 09-summary-light (widget 447)"
TryEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nfor d in app.topLevelWidgets():`n    if type(d).__name__ == 'RenameSummaryDialog': d.close()`nwin._review_dlg = None" | Out-Null
Start-Sleep -Milliseconds 500

Shoot "10-actress-hub-light" 'D.ManageActressesDialog(win.heroine_data, win, tmdb_cache=getattr(win, "tmdb_cache", None), actress_repo=getattr(win, "actress_repo", None))'
Shoot "11-tmdb-import-light" 'D.TmdbImportDialog(win, tmdb_cache=getattr(win, "tmdb_cache", None), existing_heroines=win.heroine_data)'
Shoot "12-tmdb-token-light" 'D.TmdbTokenDialog(win)'

# Template dialog diagnostic: read all QLineEdit texts
$openCode = @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
import ui.dialogs as D
dlg = D.TemplateBuilderDialog(current_preset=win.active_template_preset, current_pattern=win.active_template_pattern, custom_presets=win.custom_naming_presets, parent=win)
dlg.show()
win._review_dlg = dlg
"@
TryEval $openCode | Out-Null
Start-Sleep -Milliseconds 800
$diagCode = @'
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
from PySide6.QtWidgets import QLineEdit
les = win._review_dlg.findChildren(QLineEdit)
print([(le.text(), le.font().family(), le.font().pointSize()) for le in les])
'@
TryEval $diagCode | Out-Null
TryEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None" | Out-Null
Write-Host "REST DONE"
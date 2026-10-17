param([string]$Port = "7901")
$ErrorActionPreference = "Continue"
$base = "http://127.0.0.1:$Port"
$dir = "C:\Users\VampDued\AppData\Local\Temp\opencode\ui-review"

function PostEval([string]$code, [int]$timeoutSec = 30) {
    $body = @{ code = $code } | ConvertTo-Json
    try { return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body -TimeoutSec $timeoutSec }
    catch { return $null }
}

# A) screenshot the topmost actress hub (546)
$r = Invoke-RestMethod "$base/screenshot?widget_id=546"
[IO.File]::WriteAllBytes("$dir\10-actress-hub-light.png", [Convert]::FromBase64String($r.image))
Write-Host "shot 10-actress-hub-light (widget 546)"

# B) close all ManageActressesDialog instances
PostEval @"
closed = 0
for d in list(app.topLevelWidgets()):
    if type(d).__name__ == 'ManageActressesDialog':
        d.close()
        closed += 1
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win._review_dlg = None
"@ | Out-Null
Start-Sleep -Milliseconds 800

function WaitForWindow([string]$classLike, [int]$maxSec = 20) {
    $deadline = (Get-Date).AddSeconds($maxSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $ws = (Invoke-RestMethod "$base/widgets" -TimeoutSec 10).widgets
            $found = $ws | Where-Object { $_.class -like $classLike } | Select-Object -Last 1
            if ($found) { return $found }
        } catch { }
        Start-Sleep -Milliseconds 1000
    }
    return $null
}

# C) TmdbImportDialog light
PostEval @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.set_theme('light')
import ui.dialogs as D
dlg = D.TmdbImportDialog(win, tmdb_cache=getattr(win, 'tmdb_cache', None), existing_heroines=win.heroine_data)
dlg.show()
dlg.raise_()
win._review_dlg = dlg
"@ | Out-Null
$w = WaitForWindow "*TmdbImportDialog*"
if ($w) {
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($w.id)"
    [IO.File]::WriteAllBytes("$dir\11-tmdb-import-light.png", [Convert]::FromBase64String($r.image))
    Write-Host "shot 11-tmdb-import-light (widget $($w.id))"
    PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None" | Out-Null
    Start-Sleep -Milliseconds 500
} else { Write-Host "import dialog not found" }

# D) TmdbTokenDialog light
PostEval @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
win.set_theme('light')
import ui.dialogs as D
dlg = D.TmdbTokenDialog(win)
dlg.show()
dlg.raise_()
win._review_dlg = dlg
"@ | Out-Null
$w2 = WaitForWindow "*TmdbTokenDialog*"
if ($w2) {
    Start-Sleep -Milliseconds 500
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($w2.id)"
    [IO.File]::WriteAllBytes("$dir\12-tmdb-token-light.png", [Convert]::FromBase64String($r.image))
    Write-Host "shot 12-tmdb-token-light (widget $($w2.id))"
    PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None" | Out-Null
    Start-Sleep -Milliseconds 500
} else { Write-Host "token dialog not found" }

# E) template dialog line-edit diagnostic
PostEval @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
import ui.dialogs as D
dlg = D.TemplateBuilderDialog(current_preset=win.active_template_preset, current_pattern=win.active_template_pattern, custom_presets=win.custom_naming_presets, parent=win)
dlg.show()
win._review_dlg = dlg
"@ | Out-Null
Start-Sleep -Milliseconds 800
$diag = PostEval "(lambda w: [(le.text(), le.font().family(), le.font().pointSize()) for le in w.findChildren(__import__('PySide6.QtWidgets', fromlist=['QLineEdit']).QLineEdit)])([x for x in app.topLevelWidgets() if x.windowTitle() == 'Video Clip Renamer Pro'][0]._review_dlg)"
if ($diag) { Write-Host "LINE EDITS: $($diag | ConvertTo-Json -Compress)" }
PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nif getattr(win, '_review_dlg', None): win._review_dlg.close(); win._review_dlg = None" | Out-Null

# F) final state check
$app = Invoke-RestMethod "$base/app"
Write-Host "WINDOWS NOW: $($app.top_level_windows | ForEach-Object { $_.class } | Join-String -Separator ', ')"
Write-Host "ALL DONE"
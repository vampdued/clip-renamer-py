param([string]$Port = "7901")
$ErrorActionPreference = "Continue"
$base = "http://127.0.0.1:$Port"
$dir = "C:\Users\VampDued\AppData\Local\Temp\opencode\ui-review"

function PostEval([string]$code, [int]$timeoutSec = 30) {
    $body = @{ code = $code } | ConvertTo-Json
    try { return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body -TimeoutSec $timeoutSec }
    catch { Write-Host "eval failed: $($_.Exception.Message)"; return $null }
}

PostEval @"
import design_system.components.menu as M
def fake_exec(self, pos=None):
    self.show()
    if pos is not None:
        self.move(pos)
M.DSMenu.exec = fake_exec
"@ | Out-Null

PostEval @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtCore import QPoint
t = win.table_controller.table
t.clearSelection()
ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(300, 120), t.mapToGlobal(QPoint(300, 120)))
app.sendEvent(t, ev)
"@ | Out-Null
Start-Sleep -Milliseconds 500
$ws = (Invoke-RestMethod "$base/widgets").widgets
$menu = $ws | Where-Object { $_.class -like "*DSMenu*" } | Select-Object -Last 1
if ($menu) {
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($menu.id)"
    [IO.File]::WriteAllBytes("$dir\15-context-menu-single-light.png", [Convert]::FromBase64String($r.image))
    Write-Host "shot 15 (menu widget $($menu.id)) size $($menu.geometry.w)x$($menu.geometry.h)"
} else { Write-Host "no menu found" }
PostEval "for w in list(app.topLevelWidgets()):`n    if w.__class__.__name__ == 'DSMenu': w.close()`nwin = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nwin.table_controller.table.clearSelection()" | Out-Null
Start-Sleep -Milliseconds 300

PostEval @"
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QTableWidgetSelectionRange
t = win.table_controller.table
t.clearSelection()
for r in (1, 3, 5):
    t.setRangeSelected(QTableWidgetSelectionRange(r, 0, r, t.columnCount() - 1), True)
ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(300, 120), t.mapToGlobal(QPoint(300, 120)))
app.sendEvent(t, ev)
"@ | Out-Null
Start-Sleep -Milliseconds 500
$ws2 = (Invoke-RestMethod "$base/widgets").widgets
$menu2 = $ws2 | Where-Object { $_.class -like "*DSMenu*" } | Select-Object -Last 1
if ($menu2) {
    $r = Invoke-RestMethod "$base/screenshot?widget_id=$($menu2.id)"
    [IO.File]::WriteAllBytes("$dir\16-context-menu-bulk-light.png", [Convert]::FromBase64String($r.image))
    Write-Host "shot 16 (menu widget $($menu2.id)) size $($menu2.geometry.w)x$($menu2.geometry.h)"
} else { Write-Host "no menu found (bulk)" }
PostEval "for w in list(app.topLevelWidgets()):`n    if w.__class__.__name__ == 'DSMenu': w.close()`nwin = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nwin.table_controller.table.clearSelection()" | Out-Null
Write-Host "MENU SHOTS DONE"
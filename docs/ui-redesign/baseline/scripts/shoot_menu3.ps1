param([string]$Port = "7901")
$ErrorActionPreference = "Continue"
$base = "http://127.0.0.1:$Port"
$dir = "C:\Users\VampDued\AppData\Local\Temp\opencode\ui-review"

function PostEval([string]$code, [int]$timeoutSec = 30) {
    $body = @{ code = $code } | ConvertTo-Json
    try { return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body -TimeoutSec $timeoutSec }
    catch { Write-Host "eval failed: $($_.Exception.Message)"; return $null }
}

PostEval @'
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
import design_system.components.menu as M
held = {}
def fake_exec(self, pos=None):
    self.ensurePolished()
    self.adjustSize()
    held['menu'] = self
M.DSMenu.exec = fake_exec
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtCore import QPoint
t = win.table_controller.table
t.clearSelection()
ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(300, 120), t.mapToGlobal(QPoint(300, 120)))
app.sendEvent(t, ev)
m = held.get('menu')
if m is not None:
    pm = m.grab()
    ok = pm.save(r'C:\Users\VampDued\AppData\Local\Temp\opencode\ui-review\15-context-menu-single-light.png', 'PNG')
    win._dbg_saved = (ok, pm.width(), pm.height())
    win._dbg_items = [a.text() for a in m.actions() if not a.isSeparator()]
else:
    win._dbg_saved = (False, 0, 0)
'@ | Out-Null

PostEval @'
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
'@ | Out-Null

PostEval @'
win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]
import design_system.components.menu as M
held2 = {}
def fake_exec2(self, pos=None):
    self.ensurePolished()
    self.adjustSize()
    held2['menu'] = self
M.DSMenu.exec = fake_exec2
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtCore import QPoint
t = win.table_controller.table
ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(300, 120), t.mapToGlobal(QPoint(300, 120)))
app.sendEvent(t, ev)
m = held2.get('menu')
if m is not None:
    pm = m.grab()
    ok = pm.save(r'C:\Users\VampDued\AppData\Local\Temp\opencode\ui-review\16-context-menu-bulk-light.png', 'PNG')
    win._dbg_saved2 = (ok, pm.width(), pm.height())
    win._dbg_items2 = [a.text() for a in m.actions() if not a.isSeparator()]
else:
    win._dbg_saved2 = (False, 0, 0)
'@ | Out-Null

$diag = PostEval "(lambda w: {'single': (w._dbg_saved, w._dbg_items), 'bulk': (w._dbg_saved2, w._dbg_items2)})([x for x in app.topLevelWidgets() if x.windowTitle() == 'Video Clip Renamer Pro'][0])"
if ($diag) { Write-Host ($diag | ConvertTo-Json -Compress) }
PostEval "win = [w for w in app.topLevelWidgets() if w.windowTitle() == 'Video Clip Renamer Pro'][0]`nwin.table_controller.table.clearSelection()`nwin.set_theme('light')" | Out-Null
Write-Host "MENU GRAB DONE"
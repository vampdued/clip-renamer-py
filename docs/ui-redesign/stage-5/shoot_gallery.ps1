# Stage 5 gallery capture - re-shoots the Style Gallery (light + dark) on the cleaned build.
# Pre: bridge started with:  PYTHONPATH=<inject>; $env:PYSIDE6_MCP_PORT=7901; uv run python -u -m pyside6_mcp design_system/gallery.py
# Output: docs/ui-redesign/stage-5/final/gallery-light.png + gallery-dark.png
param([string]$Port = "7901")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$outDir = Join-Path $PSScriptRoot "final"
New-Item -ItemType Directory -Force $outDir | Out-Null
$outPosix = $outDir.Replace("\", "/")

function Eval([string]$code) {
    $body = @{ code = $code } | ConvertTo-Json
    return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body
}

Start-Sleep -Seconds 2

$find = @'
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
print('found', g.windowTitle(), '| root objectName:', g.root.objectName())
'@
Write-Host "eval1:" (Eval $find)

# Pump the event loop after theme+resize so the layout settles before grabbing.
$pump = @'
g.resize(1420, g.root.minimumHeight() + 2)
for _i in range(24):
    app.processEvents()
    _t.sleep(0.05)
g.resize(1420, g.root.minimumHeight() + 2)
for _i in range(8):
    app.processEvents()
    _t.sleep(0.05)
'@

$shotLight = @"
import time as _t
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
g.apply_theme('light')
app.processEvents()
$pump
pm = g.grab()
ok = pm.save('$outPosix/gallery-light.png')
print('light', ok, pm.width(), pm.height())
"@
Write-Host "eval2:" (Eval $shotLight)

$shotDark = @"
import time as _t
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
g.apply_theme('dark')
app.processEvents()
$pump
pm = g.grab()
ok = pm.save('$outPosix/gallery-dark.png')
print('dark', ok, pm.width(), pm.height())
"@
Write-Host "eval3:" (Eval $shotDark)

Write-Host "STAGE 5 GALLERY SHOTS DONE"

# Captures the Studio 2.0 Style Gallery (light + dark) on the running pyside6-mcp bridge.
# Pre: bridge started with:  PYTHONPATH=<inject>; $env:PYSIDE6_MCP_PORT=7901; uv run python -u -m pyside6_mcp design_system/gallery.py
param([string]$Port = "7901", [string]$RepoRoot = "C:\Users\VampDued\Downloads\clip-renamer-0.9-tmdb-0.10.0")
$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:$Port"
$outDir = "$RepoRoot\docs\ui-redesign\stage-0"
New-Item -ItemType Directory -Force $outDir | Out-Null
$outPosix = $outDir.Replace("\", "/")

function Eval([string]$code) {
    $body = @{ code = $code } | ConvertTo-Json
    return Invoke-RestMethod "$base/eval" -Method Post -ContentType "application/json" -Body $body
}

# Wait for the bridge to be ready
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try { Invoke-RestMethod "$base/widgets" | Out-Null; $ready = $true; break } catch { Start-Sleep -Milliseconds 500 }
}
if (-not $ready) { Write-Host "BRIDGE NOT READY"; exit 1 }
Start-Sleep -Seconds 3

$find = @'
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
g.resize(1420, 1780)
print('found', g.windowTitle(), g.size().width(), g.size().height())
'@
Write-Host "eval1:" (Eval $find)

# Light theme: apply, size the window to the content, then grab.
$prepLight = @'
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
g.apply_theme('light')
app.processEvents()
g.resize(1420, g.root.minimumHeight() + 2)
app.processEvents()
'@
Write-Host "eval2:" (Eval $prepLight)

$shotLight = @"
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
pm = g.grab()
ok = pm.save('$outPosix/gallery-light.png')
print('light', ok, pm.width(), pm.height())
"@
Write-Host "eval3:" (Eval $shotLight)

# Dark theme
$prepDark = @'
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
g.apply_theme('dark')
app.processEvents()
g.resize(1420, g.root.minimumHeight() + 2)
app.processEvents()
'@
Write-Host "eval4:" (Eval $prepDark)

$shotDark = @"
g = [w for w in app.topLevelWidgets() if w.__class__.__name__ == 'StyleGallery'][0]
pm = g.grab()
ok = pm.save('$outPosix/gallery-dark.png')
print('dark', ok, pm.width(), pm.height())
"@
Write-Host "eval5:" (Eval $shotDark)

Write-Host "GALLERY SHOTS DONE"

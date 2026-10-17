# Build BEFORE/AFTER zoom pairs + contact sheet for the Stage 4 polish pass.
# Sources:
#   before/          pre-polish main-window shots (snapshot of the previous stage-4 set)
#   ../../stage-3/   pre-polish dialogs (signed-off captures, untouched by the polish)
#   ..               refreshed stage-4 shots (post-polish)
#   after-*.png      post-polish dialog shots captured by shoot_polish.ps1
param()
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing

$here = $PSScriptRoot
$s4 = Split-Path $here -Parent
$s3 = Join-Path (Split-Path $s4 -Parent) "stage-3"
$before = Join-Path $here "before"

function Crop([System.Drawing.Image]$img, [int]$x, [int]$y, [int]$w, [int]$h, [int]$z) {
    $bw = $w * $z
    $bh = $h * $z
    $bmp = [System.Drawing.Bitmap]::new($bw, $bh)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
    $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::Half
    $srcRect = [System.Drawing.Rectangle]::new($x, $y, $w, $h)
    $dstRect = [System.Drawing.Rectangle]::new(0, 0, $bw, $bh)
    $g.DrawImage($img, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)
    $g.Dispose()
    return $bmp
}

$titleFont = [System.Drawing.Font]::new("Segoe UI", 10, [System.Drawing.FontStyle]::Bold)
$darkBrush = [System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml("#1F2328"))
$accentBrush = [System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml("#1D6FDB"))
$borderPen = [System.Drawing.Pen]::new([System.Drawing.ColorTranslator]::FromHtml("#C6CFD8"), 1)

$pairs = @(
    @{ n = "pair-01-chips-toggle.png"; t = "01 - '0 files' count chip + Inspector toggle  (6px controls)"; b = "$before\01-empty-light.png"; a = "$s4\01-empty-light.png"; x = 1650; y = 30; w = 262; h = 72; z = 4 },
    @{ n = "pair-02-junction.png";     t = "02 - Command bar junction: bar line is the single shared top edge"; b = "$before\01-empty-light.png"; a = "$s4\01-empty-light.png"; x = 1020; y = 64; w = 160; h = 55; z = 5 },
    @{ n = "pair-03-seam.png";         t = "03 - Table / inspector vertical seam: single line"; b = "$before\02-with-files-light.png"; a = "$s4\02-with-files-light.png"; x = 1155; y = 150; w = 200; h = 200; z = 3 },
    @{ n = "pair-04-hub-topbar.png";   t = "04 - Actress hub top bar: filter chips + counter (6px controls)"; b = "$s3\10-actress-hub-light.png"; a = "$here\after-hub-light.png"; x = 565; y = 4; w = 758; h = 58; z = 2 },
    @{ n = "pair-05-dropzone.png";     t = "05 - Drop-zone card corner (8px surface)"; b = "$before\01-empty-light.png"; a = "$s4\01-empty-light.png"; x = 340; y = 315; w = 260; h = 190; z = 3 },
    @{ n = "pair-06-menu.png";         t = "06 - Menu popup corner (8px surface)"; b = "$before\03-file-menu-light.png"; a = "$s4\03-file-menu-light.png"; x = 4; y = 60; w = 430; h = 160; z = 3 },
    @{ n = "pair-07-tooltip.png";      t = "07 - Tooltip (8px surface)"; b = "$before\06-tooltip-light.png"; a = "$s4\06-tooltip-light.png"; x = 1255; y = 890; w = 450; h = 80; z = 3 },
    @{ n = "pair-08-history-seam.png"; t = "08 - History dialog seam: notes view drops its left border"; b = "$s3\07-history-light.png"; a = "$here\after-history-light.png"; x = 270; y = 130; w = 130; h = 180; z = 4 },
    @{ n = "pair-09-import-card.png";  t = "09 - TMDB import: card corner, avatar + badges"; b = "$s3\11-tmdb-import-light.png"; a = "$here\after-import-light.png"; x = 25; y = 295; w = 460; h = 135; z = 3 },
    @{ n = "pair-10-template-chips.png"; t = "10 - Template dialog: token chips + preview inset"; b = "$s3\06-template-light.png"; a = "$here\after-template-light.png"; x = 28; y = 278; w = 480; h = 180; z = 3 },
    @{ n = "pair-11-hub-seam.png";     t = "11 - Actress hub drawer seam: single line"; b = "$s3\10-actress-hub-light.png"; a = "$here\after-hub-light.png"; x = 790; y = 375; w = 150; h = 150; z = 4 }
)

$pairPaths = @()
foreach ($p in $pairs) {
    $imgB = [System.Drawing.Image]::FromFile($p.b)
    $imgA = [System.Drawing.Image]::FromFile($p.a)
    $cropB = Crop $imgB $p.x $p.y $p.w $p.h $p.z
    $cropA = Crop $imgA $p.x $p.y $p.w $p.h $p.z
    $cw = $cropB.Width
    $ch = $cropB.Height
    $W = 8 + $cw + 6 + $cw + 8
    $H = 26 + $ch + 8
    $out = [System.Drawing.Bitmap]::new($W, $H)
    $g = [System.Drawing.Graphics]::FromImage($out)
    $g.Clear([System.Drawing.Color]::White)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::None
    $g.DrawImage($cropB, 8, 26)
    $g.DrawImage($cropA, (8 + $cw + 6), 26)
    $g.FillRectangle($accentBrush, (8 + $cw), 26, 6, $ch)
    $g.DrawRectangle($borderPen, 8, 26, ($cw - 1), ($ch - 1))
    $g.DrawRectangle($borderPen, (8 + $cw + 6), 26, ($cw - 1), ($ch - 1))
    $g.DrawString($p.t, $titleFont, $darkBrush, [single]8, [single]5)
    $path = Join-Path $here $p.n
    $out.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $out.Dispose(); $cropB.Dispose(); $cropA.Dispose(); $imgB.Dispose(); $imgA.Dispose()
    $pairPaths += ,@($path, $H)
    Write-Host "pair $($p.n)  ${cw}x${ch} each"
}

# Contact sheet: all pairs stacked
$maxW = 0
$totalH = 46
foreach ($pp in $pairPaths) {
    $bmp = [System.Drawing.Bitmap]::new($pp[0])
    if ($bmp.Width -gt $maxW) { $maxW = $bmp.Width }
    $totalH += $bmp.Height + 12
    $bmp.Dispose()
}
$sheetW = $maxW + 16
$sheet = [System.Drawing.Bitmap]::new($sheetW, $totalH)
$sg = [System.Drawing.Graphics]::FromImage($sheet)
$sg.Clear([System.Drawing.Color]::White)
$sheetTitleFont = [System.Drawing.Font]::new("Segoe UI", 13, [System.Drawing.FontStyle]::Bold)
$mutedBrush = [System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml("#6B7280"))
$sg.DrawString("Studio 2.0 - Stage 4 polish - before / after zooms (Studio Light)", $sheetTitleFont, $darkBrush, [single]8, [single]10)
$sg.DrawString("before (left)  |  after (right)", $titleFont, $mutedBrush, [single]8, [single]30)
$y = 46
foreach ($pp in $pairPaths) {
    $bmp = [System.Drawing.Bitmap]::new($pp[0])
    $sg.DrawImage($bmp, 8, $y)
    $y += $bmp.Height + 12
    $bmp.Dispose()
}
$sheetPath = Join-Path $here "before-after-sheet.png"
$sheet.Save($sheetPath, [System.Drawing.Imaging.ImageFormat]::Png)
$sg.Dispose(); $sheet.Dispose()
Write-Host "sheet $sheetPath  ($sheetW x $totalH)"
Write-Host "PAIRS DONE"

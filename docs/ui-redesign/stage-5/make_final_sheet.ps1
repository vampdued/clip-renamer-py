# Builds baseline-vs-final comparison rows + sheets for the Stage 5 closure review.
# Pairing is by filename: ../baseline/<name>.png  <->  ./final/<name>.png
# Output: pairs/row-*.png (individual rows) + baseline-vs-final-main.png + baseline-vs-final-dialogs.png
param()
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing

$here = $PSScriptRoot
$baselineDir = Join-Path (Split-Path $here -Parent) "baseline"
$finalDir = Join-Path $here "final"
$pairsDir = Join-Path $here "pairs"
New-Item -ItemType Directory -Force -Path $pairsDir | Out-Null

$titleFont = [System.Drawing.Font]::new("Segoe UI", 10, [System.Drawing.FontStyle]::Bold)
$sheetTitleFont = [System.Drawing.Font]::new("Segoe UI", 13, [System.Drawing.FontStyle]::Bold)
$darkBrush = [System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml("#1F2328"))
$mutedBrush = [System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml("#6B7280"))
$accentBrush = [System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml("#1D6FDB"))

function Open-Img([string]$path) { return [System.Drawing.Image]::FromFile($path) }

function New-Scaled([System.Drawing.Image]$img, [int]$targetW) {
    $w = $img.Width
    $h = $img.Height
    if ($w -gt $targetW) {
        $w = $targetW
        $h = [int][math]::Round($img.Height * $targetW / [double]$img.Width)
    }
    $bmp = [System.Drawing.Bitmap]::new($w, $h)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.DrawImage($img, 0, 0, $w, $h)
    $g.Dispose()
    return $bmp
}

# Two-image row: baseline | final (same single screenshot)
function Make-Row([string]$name, [int]$maxW) {
    $bSrc = Open-Img (Join-Path $baselineDir "$name.png")
    $aSrc = Open-Img (Join-Path $finalDir "$name.png")
    $b = New-Scaled $bSrc $maxW
    $a = New-Scaled $aSrc $maxW
    $contentH = [math]::Max($b.Height, $a.Height)
    $W = 8 + $b.Width + 6 + $a.Width + 8
    $H = 26 + $contentH + 8
    $row = [System.Drawing.Bitmap]::new($W, $H)
    $g = [System.Drawing.Graphics]::FromImage($row)
    $g.Clear([System.Drawing.Color]::White)
    $g.DrawString("$name   -   baseline (left) | final (right)", $titleFont, $darkBrush, [single]8, [single]4)
    $g.DrawImage($b, 8, 26)
    $g.FillRectangle($accentBrush, (8 + $b.Width), 26, 6, $contentH)
    $g.DrawImage($a, (8 + $b.Width + 6), 26)
    $path = Join-Path $pairsDir "row-main-$name.png"
    $row.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $row.Dispose(); $b.Dispose(); $a.Dispose(); $bSrc.Dispose(); $aSrc.Dispose()
    Write-Host "row $name  $($W)x$($H)"
    return @{ Path = $path; W = $W; H = $H }
}

# Four-image row: light pair + dark pair (baseline | final each)
function Make-DialogRow([string]$stem, [int]$maxW) {
    $blSrc = Open-Img (Join-Path $baselineDir "$stem-light.png")
    $alSrc = Open-Img (Join-Path $finalDir "$stem-light.png")
    $bdSrc = Open-Img (Join-Path $baselineDir "$stem-dark.png")
    $adSrc = Open-Img (Join-Path $finalDir "$stem-dark.png")
    $bl = New-Scaled $blSrc $maxW
    $al = New-Scaled $alSrc $maxW
    $bd = New-Scaled $bdSrc $maxW
    $ad = New-Scaled $adSrc $maxW
    $hL = [math]::Max($bl.Height, $al.Height)
    $hD = [math]::Max($bd.Height, $ad.Height)
    $contentH = [math]::Max($hL, $hD)
    $sep = 26
    $W = 8 + $bl.Width + 6 + $al.Width + $sep + $bd.Width + 6 + $ad.Width + 8
    $H = 26 + $contentH + 8
    $row = [System.Drawing.Bitmap]::new($W, $H)
    $g = [System.Drawing.Graphics]::FromImage($row)
    $g.Clear([System.Drawing.Color]::White)
    $g.DrawString("$stem   -   light: baseline | final   -   dark: baseline | final", $titleFont, $darkBrush, [single]8, [single]4)
    $x = 8
    $g.DrawImage($bl, $x, 26); $x += $bl.Width
    $g.FillRectangle($accentBrush, $x, 26, 6, $hL); $x += 6
    $g.DrawImage($al, $x, 26); $x += $al.Width + $sep
    $g.DrawImage($bd, $x, 26); $x += $bd.Width
    $g.FillRectangle($accentBrush, $x, 26, 6, $hD); $x += 6
    $g.DrawImage($ad, $x, 26)
    $path = Join-Path $pairsDir "row-dlg-$stem.png"
    $row.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $row.Dispose()
    $bl.Dispose(); $al.Dispose(); $bd.Dispose(); $ad.Dispose()
    $blSrc.Dispose(); $alSrc.Dispose(); $bdSrc.Dispose(); $adSrc.Dispose()
    Write-Host "row $stem  $($W)x$($H)"
    return @{ Path = $path; W = $W; H = $H }
}

function Build-Sheet([object[]]$rows, [string]$outPath, [string]$title, [string]$subtitle) {
    $maxW = 0
    $totalH = 60
    foreach ($r in $rows) {
        if ($r.W -gt $maxW) { $maxW = $r.W }
        $totalH += $r.H + 12
    }
    $sheet = [System.Drawing.Bitmap]::new(($maxW + 16), $totalH)
    $g = [System.Drawing.Graphics]::FromImage($sheet)
    $g.Clear([System.Drawing.Color]::White)
    $g.DrawString($title, $sheetTitleFont, $darkBrush, [single]8, [single]8)
    $g.DrawString($subtitle, $titleFont, $mutedBrush, [single]8, [single]34)
    $y = 60
    foreach ($r in $rows) {
        $bmp = [System.Drawing.Bitmap]::new($r.Path)
        $g.DrawImage($bmp, 8, $y)
        $y += $r.H + 12
        $bmp.Dispose()
    }
    $sheet.Save($outPath, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $sheet.Dispose()
    Write-Host "sheet $outPath  ($($maxW + 16)x$totalH)"
}

# --- Main window / status bar / menus -------------------------------------------
$mainNames = @(
    "01-empty-light",
    "02-with-files-light",
    "03-single-select-light",
    "04-bulk-light",
    "04b-light-statusbar-crop",
    "05-dark-bulk",
    "05b-dark-statusbar-crop",
    "15-context-menu-single-light",
    "16-context-menu-bulk-light",
    "extra-toolbar-select-menu-light"
)
$rowsA = @()
foreach ($n in $mainNames) { $rowsA += (Make-Row $n 720) }
Build-Sheet $rowsA (Join-Path $here "baseline-vs-final-main.png") "Studio 2.0 - Stage 5 final vs baseline - main window, status bar & menus" "baseline (pre-redesign) left  |  final right, paired by file name"

# --- Dialogs ---------------------------------------------------------------------
$dialogStems = @("06-template", "07-history", "08-dryrun", "09-summary", "10-actress-hub", "11-tmdb-import", "12-tmdb-token")
$rowsB = @()
foreach ($s in $dialogStems) { $rowsB += (Make-DialogRow $s 480) }
Build-Sheet $rowsB (Join-Path $here "baseline-vs-final-dialogs.png") "Studio 2.0 - Stage 5 final vs baseline - dialogs" "each dialog: light pair + dark pair  -  baseline (left) | final (right)"

Write-Host "STAGE 5 SHEETS DONE"

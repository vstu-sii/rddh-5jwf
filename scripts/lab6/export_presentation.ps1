param(
    [Parameter(Mandatory = $true)][string]$Pptx,
    [Parameter(Mandatory = $true)][string]$OutDir
)

$ErrorActionPreference = "Stop"
$Pptx = (Resolve-Path $Pptx).Path
$OutDir = [System.IO.Path]::GetFullPath($OutDir)
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$pp = New-Object -ComObject PowerPoint.Application
$pres = $null
try {
    $pres = $pp.Presentations.Open($Pptx, $true, $false, $false)
    $pdf = Join-Path $OutDir "presentation.pdf"
    $pres.SaveAs($pdf, 32)
    $slides = Join-Path $OutDir "slides"
    New-Item -ItemType Directory -Force -Path $slides | Out-Null
    $pres.Export($slides, "PNG", 1600, 900)
    Write-Output "PDF=$pdf"
    Write-Output "PNG=$slides"
}
finally {
    if ($null -ne $pres) { $pres.Close() }
    $pp.Quit()
}

# Build standalone Windows PeekPixel.exe
$ErrorActionPreference = "Stop"

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    $py = "python"
}

Write-Host "Generating high-contrast pixel-art application icon..." -ForegroundColor Cyan
& $py -m peekpixel.icon_gen

Write-Host "Building PeekPixel.exe via PyInstaller..." -ForegroundColor Cyan
& $py -m PyInstaller --noconfirm --clean PeekPixel.spec

Write-Host "`nBuild finished! Executable: dist\PeekPixel.exe" -ForegroundColor Green

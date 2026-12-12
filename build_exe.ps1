# Build standalone Windows PeekPixel.exe
$ErrorActionPreference = "Stop"

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    $py = "python"
}

Write-Host "Generating pixel-art application icon..." -ForegroundColor Cyan
& $py -c "from pathlib import Path; from PIL import Image; from peekpixel.pixelizer import build_preset_animation; anim = build_preset_animation('cat_wizard'); base = anim.frames[0]; Path('assets').mkdir(exist_ok=True); imgs = [base.resize((s, s), Image.Resampling.NEAREST) for s in (16, 24, 32, 48, 64, 128, 256)]; imgs[-1].save('assets/peekpixel.ico', format='ICO', sizes=[(i.width, i.height) for i in imgs])"

Write-Host "Building PeekPixel.exe via PyInstaller..." -ForegroundColor Cyan
& $py -m PyInstaller --noconfirm --clean PeekPixel.spec

Write-Host "`nBuild finished! Executable: dist\PeekPixel.exe" -ForegroundColor Green

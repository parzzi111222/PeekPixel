# Install PeekPixel.exe locally into %LOCALAPPDATA%\Programs\PeekPixel and create Desktop + Start Menu shortcuts
param(
    [string]$ExeSource = ".\dist\PeekPixel.exe"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $ExeSource)) {
    throw "PeekPixel.exe not found at '$ExeSource'. Run .\build_exe.ps1 first or pass -ExeSource."
}

$installDir = Join-Path $env:LOCALAPPDATA "Programs\PeekPixel"
New-Item -ItemType Directory -Force -Path $installDir | Out-Null

# Stop running PeekPixel instance if currently open
Get-Process -Name "PeekPixel" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

$destExe = Join-Path $installDir "PeekPixel.exe"
Copy-Item -Path $ExeSource -Destination $destExe -Force

$wsh = New-Object -ComObject WScript.Shell

# 1. Desktop shortcut
$desktopDir = [Environment]::GetFolderPath("Desktop")
$desktopLink = Join-Path $desktopDir "PeekPixel.lnk"
$sc = $wsh.CreateShortcut($desktopLink)
$sc.TargetPath = $destExe
$sc.WorkingDirectory = $installDir
$sc.IconLocation = "$destExe,0"
$sc.Description = "PeekPixel — Pixel Desktop English Companion"
$sc.Save()

# 2. Start Menu shortcut
$startPrograms = [Environment]::GetFolderPath("Programs")
$startLink = Join-Path $startPrograms "PeekPixel.lnk"
$sc2 = $wsh.CreateShortcut($startLink)
$sc2.TargetPath = $destExe
$sc2.WorkingDirectory = $installDir
$sc2.IconLocation = "$destExe,0"
$sc2.Description = "PeekPixel — Pixel Desktop English Companion"
$sc2.Save()

Write-Host "Installed to: $destExe" -ForegroundColor Green
Write-Host "Desktop shortcut: $desktopLink" -ForegroundColor Green
Write-Host "Start Menu shortcut: $startLink" -ForegroundColor Green

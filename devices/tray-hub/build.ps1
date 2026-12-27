$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) {
    throw "Missing venv interpreter: $py"
}

& $py -X utf8 (Join-Path $root 'tools\make_assets.py')
if ($LASTEXITCODE -ne 0) { throw 'asset generation failed' }

& $py -m PyInstaller `
    --noconfirm --clean --onedir --windowed `
    --name BatteryTrayHub `
    --icon (Join-Path $root 'assets\app_icon.ico') `
    --paths $root `
    --distpath (Join-Path $root 'dist') `
    --workpath (Join-Path $root 'build') `
    --specpath (Join-Path $root 'build') `
    --hidden-import pystray._win32 `
    --exclude-module numpy `
    --exclude-module pandas `
    --exclude-module tkinter `
    --exclude-module matplotlib `
    --exclude-module unittest `
    --exclude-module setuptools `
    (Join-Path $root 'battery_tray_hub.py')
if ($LASTEXITCODE -ne 0) { throw 'pyinstaller failed' }

$dist = Join-Path $root 'dist\BatteryTrayHub'
foreach ($name in 'profiles', 'bridges') {
    $target = Join-Path $dist $name
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $root "$name\README.md") -Destination (Join-Path $target 'README.md') -Force
    # Public/shell builds carry only the contract README.  Local protocol
    # rules and bridges live outside Git and must never be bundled by accident.
    Get-ChildItem -LiteralPath $target -File -Filter '*.json' -ErrorAction SilentlyContinue |
        Remove-Item -Force
    Get-ChildItem -LiteralPath $target -File -Filter '*.py' -ErrorAction SilentlyContinue |
        Remove-Item -Force
}

Write-Host "Built: $(Join-Path $dist 'BatteryTrayHub.exe')"

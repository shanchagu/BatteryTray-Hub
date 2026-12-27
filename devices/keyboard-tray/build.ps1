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
    --name KeyboardBatteryTray `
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
    (Join-Path $root 'keyboard_battery_tray.py')
if ($LASTEXITCODE -ne 0) { throw 'pyinstaller failed' }

Write-Host "Built: $(Join-Path $root 'dist\KeyboardBatteryTray\KeyboardBatteryTray.exe')"

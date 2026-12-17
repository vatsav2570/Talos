# Build a distributable Windows application (dist\DesktopAIAgent\DesktopAIAgent.exe).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Run .\scripts\setup.ps1 -Dev first." }
& $py -m pip install pyinstaller
& $py -m PyInstaller desktop_ai_agent.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# Safety net: never ship credentials.
Get-ChildItem -Path "dist\DesktopAIAgent" -Recurse -Force -Include ".env" | Remove-Item -Force
Copy-Item ".env.example" "dist\DesktopAIAgent\.env.example" -Force
Write-Host "Built dist\DesktopAIAgent\DesktopAIAgent.exe" -ForegroundColor Green
Write-Host "Copy .env.example to .env next to the executable and fill in your Azure settings."

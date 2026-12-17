param([switch]$Mock, [string]$Scenario = "notepad", [switch]$Mcp)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "No virtual environment found. Run .\scripts\setup.ps1 first." }
$argsList = @("main.py")
if ($Mock) { $argsList += @("--mock", "--scenario", $Scenario) }
if ($Mcp) { $argsList += "--mcp" }
& $py @argsList
exit $LASTEXITCODE

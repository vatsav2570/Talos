# Runs lint + the automated suite. Never moves the real mouse (the test fixtures forbid it).
# Add -Manual to also run the opt-in real-desktop tests (they WILL move your mouse).
param([switch]$Manual)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$env:QT_QPA_PLATFORM = "offscreen"
& $py -m ruff check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($Manual) {
    $env:DESKTOP_AGENT_MANUAL_TESTS = "1"
    Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
    & $py -m pytest tests -m manual -v
} else {
    & $py -m pytest tests -q
}
exit $LASTEXITCODE

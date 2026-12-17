<#
.SYNOPSIS  Create a virtual environment, install dependencies and the package, create .env if missing.
.PARAMETER Dev  Also install test/packaging tools (requirements-dev.txt).
#>
param([switch]$Dev)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Find-Python {
    foreach ($candidate in @(@("py", "-3.11"), @("py", "-3.12"), @("python"))) {
        try {
            $exe = $candidate[0]; $rest = @($candidate | Select-Object -Skip 1)
            $v = & $exe @rest -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -eq 0 -and $v -match '^3\.(11|12|13)$') { return ,$candidate }
        } catch { }
    }
    return $null
}

$py = Find-Python
if (-not $py) { throw "Python 3.11+ (3.11 recommended) was not found. Install it from https://www.python.org/downloads/ and re-run." }
$exe = $py[0]; $rest = @($py | Select-Object -Skip 1)
Write-Host "Using Python:" (& $exe @rest --version)

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment (.venv) ..."
    & $exe @rest -m venv .venv
}
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
& $venvPy -m pip install --upgrade pip
if ($Dev) { & $venvPy -m pip install -r requirements-dev.txt } else { & $venvPy -m pip install -r requirements.txt }
& $venvPy -m pip install -e . --no-deps

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example." -ForegroundColor Green
} else {
    Write-Host ".env already exists - left untouched."
}

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  1. Edit .env and set AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY and AZURE_OPENAI_DEPLOYMENT:  notepad .env"
Write-Host "  2. Verify the connection:   .\.venv\Scripts\python.exe scripts\check_azure.py"
Write-Host "  3. Try the safe simulation: .\scripts\run.ps1 -Mock"
Write-Host "  4. Run for real:            .\scripts\run.ps1"

# Run the local security scanners and write docs/security/scan-results.md. The work is in scan.py.
#   powershell -ExecutionPolicy Bypass -File scripts/security/scan.ps1 [--trivy-db] [--out FILE]
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw "No environment at $python. Create it from requirements/dev.txt first." }
Push-Location $root
try {
    & $python scripts/security/scan.py @args
    $status = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $status

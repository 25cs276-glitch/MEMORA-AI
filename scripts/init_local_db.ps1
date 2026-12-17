param(
    [Parameter(Mandatory = $true)]
    [string]$ConfirmTargetDatabase
)

$ErrorActionPreference = "Stop"
$backendDir = Join-Path $PSScriptRoot "..\backend"
Push-Location $backendDir
try {
    & .\venv\Scripts\python.exe .\init_db.py --confirm-target $ConfirmTargetDatabase
    if ($LASTEXITCODE -ne 0) {
        throw "Local database initialization failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

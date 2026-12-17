param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("upgrade", "current", "history")]
    [string]$Action,

    [string]$Revision = "head",

    [Parameter(Mandatory = $true)]
    [string]$ConfirmTargetDatabase
)

$ErrorActionPreference = "Stop"
if (-not $env:MEMORA_MIGRATION_DATABASE_URL) {
    throw "Set MEMORA_MIGRATION_DATABASE_URL through a protected environment or secret manager."
}
if (-not $env:MEMORA_MIGRATION_TARGET) {
    throw "Set MEMORA_MIGRATION_TARGET to the database name being targeted."
}
if ($ConfirmTargetDatabase -cne $env:MEMORA_MIGRATION_TARGET) {
    throw "Migration refused: confirmation does not match MEMORA_MIGRATION_TARGET."
}

$backendDir = Join-Path $PSScriptRoot "..\backend"
Push-Location $backendDir
try {
    & .\venv\Scripts\python.exe .\migrate_db.py $Action $Revision
    if ($LASTEXITCODE -ne 0) {
        throw "Alembic command failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

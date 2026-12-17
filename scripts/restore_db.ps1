param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFile,

    [Parameter(Mandatory = $true)]
    [string]$TargetDatabase,

    [Parameter(Mandatory = $true)]
    [string]$ConfirmTargetDatabase,

    [switch]$AllowNonTestTarget,
    [switch]$AllowConfiguredDatabaseTarget,
    [switch]$AllowProductionTarget
)

$ErrorActionPreference = "Stop"

if ($TargetDatabase -notmatch '^[A-Za-z0-9_]+$') {
    throw "TargetDatabase may contain only letters, digits, and underscores."
}
if ($ConfirmTargetDatabase -cne $TargetDatabase) {
    throw "Restore refused: ConfirmTargetDatabase must exactly match TargetDatabase."
}
if (-not (Test-Path -LiteralPath $BackupFile -PathType Leaf)) {
    throw "Backup file not found: $BackupFile"
}

$isProductionName = $TargetDatabase -match '(?i)(^|[_-])(prod|production)([_-]|$)'
$isTestNamed = $TargetDatabase -match '(?i)(^|[_-])(test|testing|dev|restore)([_-]|$)'
if ($isProductionName -and -not $AllowProductionTarget) {
    throw "Restore refused: production-like target requires -AllowProductionTarget and exact target confirmation."
}
if (-not $isTestNamed -and -not $AllowNonTestTarget) {
    throw "Restore refused: target is not clearly a test/dev/restore database. Use a separate test target or explicitly pass -AllowNonTestTarget."
}

$envFile = Join-Path $PSScriptRoot "..\backend\.env"
if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) {
    throw "backend\.env not found."
}

$envMap = @{}
Get-Content -LiteralPath $envFile | ForEach-Object {
    if ($_ -match '^([^#=]+)=(.*)$') {
        $envMap[$matches[1].Trim()] = $matches[2].Trim()
    }
}

$dbUser = $envMap["DB_USER"]
$dbHost = if ($envMap["DB_HOST"]) { $envMap["DB_HOST"] } else { "localhost" }
$dbPort = if ($envMap["DB_PORT"]) { $envMap["DB_PORT"] } else { "5432" }
$dbName = $envMap["DB_NAME"]
$dbPassword = $envMap["DB_PASSWORD"]
if (-not $dbUser -or -not $dbPassword) {
    throw "backend\.env must define DB_USER and DB_PASSWORD for this restore script."
}
if ($TargetDatabase -ceq $dbName -and -not $AllowConfiguredDatabaseTarget) {
    throw "Restore refused: target equals configured DB_NAME. Use a separate test database or explicitly pass -AllowConfiguredDatabaseTarget after review."
}

$resolvedBackup = (Resolve-Path -LiteralPath $BackupFile).Path
$psql = Get-Command psql -ErrorAction Stop
$pgRestore = Get-Command pg_restore -ErrorAction Stop
$previousPgPassword = $env:PGPASSWORD
try {
    $env:PGPASSWORD = $dbPassword

    # Validate the archive before connecting to or changing the target database.
    & pg_restore --list $resolvedBackup 1>$null 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "Backup archive is unreadable or invalid (pg_restore exit code $LASTEXITCODE)."
    }

    $actualDatabase = & $psql.Source -h $dbHost -p $dbPort -U $dbUser -d $TargetDatabase -w -Atqc "SELECT current_database()"
    if ($LASTEXITCODE -ne 0 -or $actualDatabase.Trim() -cne $TargetDatabase) {
        throw "Restore refused: database identity check did not confirm '$TargetDatabase'."
    }

    Write-Host "About to replace objects in target database '$TargetDatabase'."
    Write-Host "Archive readability check passed."
    & $pgRestore.Source -h $dbHost -p $dbPort -U $dbUser -d $TargetDatabase --no-password --clean --if-exists $resolvedBackup
    if ($LASTEXITCODE -ne 0) {
        throw "pg_restore failed with exit code $LASTEXITCODE. The target may be partially restored; inspect it before retrying."
    }

    Write-Host "Restore completed into '$TargetDatabase'."
}
finally {
    $env:PGPASSWORD = $previousPgPassword
    $dbPassword = $null
}

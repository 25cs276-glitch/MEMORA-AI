param(
    [Parameter(Mandatory = $true)]
    [string]$DatabaseName,

    [Parameter(Mandatory = $true)]
    [string]$ConfirmDatabaseName,

    [string]$OutputDir = "..\backups"
)

$ErrorActionPreference = "Stop"

if ($DatabaseName -notmatch '^[A-Za-z0-9_]+$' -or $ConfirmDatabaseName -cne $DatabaseName) {
    throw "Backup refused: database must be a safe identifier and match ConfirmDatabaseName exactly."
}

$envFile = Join-Path $PSScriptRoot "..\backend\.env"
if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) {
    throw "backend\.env not found. Copy backend\.env.example to backend\.env first."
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
$dbPassword = $envMap["DB_PASSWORD"]
if (-not $dbUser -or -not $dbPassword) {
    throw "backend\.env must define DB_USER and DB_PASSWORD."
}

$psql = Get-Command psql -ErrorAction Stop
$pgDump = Get-Command pg_dump -ErrorAction Stop
$pgRestore = Get-Command pg_restore -ErrorAction Stop
$outPath = Join-Path $PSScriptRoot $OutputDir
New-Item -ItemType Directory -Force -Path $outPath | Out-Null
$resolvedOut = (Resolve-Path -LiteralPath $outPath).Path
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss_fff"
$dumpFile = Join-Path $resolvedOut "${DatabaseName}_${timestamp}.dump"
$previousPgPassword = $env:PGPASSWORD

try {
    $env:PGPASSWORD = $dbPassword
    $actualDatabase = & $psql.Source -h $dbHost -p $dbPort -U $dbUser -d $DatabaseName -w -Atqc "SELECT current_database()"
    if ($LASTEXITCODE -ne 0 -or $actualDatabase.Trim() -cne $DatabaseName) {
        throw "Backup refused: database identity check did not confirm '$DatabaseName'."
    }

    Write-Host "Creating custom-format backup of '$DatabaseName' at $dumpFile ..."
    & $pgDump.Source -h $dbHost -p $dbPort -U $dbUser -F c -b -f $dumpFile $DatabaseName
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump failed with exit code $LASTEXITCODE."
    }

    & $pgRestore.Source --list $dumpFile 1>$null 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "pg_restore could not read the generated backup (exit code $LASTEXITCODE)."
    }

    Write-Host "Backup created and archive readability check passed for '$DatabaseName'."
    Write-Host "Backup file: $dumpFile"
}
catch {
    if (Test-Path -LiteralPath $dumpFile) {
        Remove-Item -LiteralPath $dumpFile -Force
    }
    throw
}
finally {
    $env:PGPASSWORD = $previousPgPassword
    $dbPassword = $null
}

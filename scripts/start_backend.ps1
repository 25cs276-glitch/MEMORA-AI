$ErrorActionPreference = "Stop"

$backendDir = Join-Path $PSScriptRoot "..\backend"
Set-Location $backendDir

Write-Host "Starting MEMORA AI FastAPI server..."
.\venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8000 --workers 1

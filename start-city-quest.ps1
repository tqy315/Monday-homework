param(
    [switch]$SkipBrowser
)

$ErrorActionPreference = "Stop"
$projectRoot = $PSScriptRoot
$frontendRoot = Join-Path $projectRoot "frontend"

function Test-PortInUse {
    param([int]$Port)

    $connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    return $null -ne $connection
}

function Wait-ForHttp {
    param(
        [string]$Uri,
        [string]$ServiceName,
        [int]$TimeoutSeconds = 60
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        & curl.exe --silent --fail --max-time 3 $Uri 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) {
            return
        }
        Start-Sleep -Seconds 1
    }

    throw "$ServiceName did not become ready within $TimeoutSeconds seconds."
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv was not found. Install uv and try again."
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "npm was not found. Install Node.js and try again."
}
if (-not (Get-Command curl.exe -ErrorAction SilentlyContinue)) {
    throw "curl.exe was not found. It is required for local service readiness checks."
}
if (-not (Test-Path (Join-Path $projectRoot ".env"))) {
    throw "Project .env is missing. Copy .env.example to .env and configure it first."
}
if (-not (Test-Path (Join-Path $frontendRoot ".env"))) {
    throw "Frontend .env is missing. Copy frontend/.env.example to frontend/.env and configure it first."
}
if (-not (Test-Path (Join-Path $frontendRoot "node_modules"))) {
    Write-Host "Installing frontend dependencies from package-lock.json..."
    npm ci --prefix $frontendRoot
    if ($LASTEXITCODE -ne 0) {
        throw "npm ci failed with exit code $LASTEXITCODE."
    }
}
$backendInUse = Test-PortInUse -Port 8000
$frontendInUse = Test-PortInUse -Port 5173
if ($backendInUse -and $frontendInUse) {
    Wait-ForHttp -Uri "http://127.0.0.1:8000/health/ready" -ServiceName "Backend"
    Wait-ForHttp -Uri "http://127.0.0.1:5173/" -ServiceName "Frontend"
    Write-Host "CITY QUEST is already running."
    if (-not $SkipBrowser) {
        Start-Process "http://127.0.0.1:5173/"
    }
    return
}
if ($backendInUse) {
    throw "Port 8000 is already in use while the frontend is stopped. Stop that process and retry."
}
if ($frontendInUse) {
    throw "Port 5173 is already in use while the backend is stopped. Stop that process and retry."
}

Set-Location -LiteralPath $projectRoot
Write-Host "Applying database migrations..."
uv run alembic upgrade head
if ($LASTEXITCODE -ne 0) {
    throw "Alembic upgrade failed with exit code $LASTEXITCODE."
}

Write-Host "Starting CITY QUEST backend..."
$uvCommand = Get-Command uv
Start-Process `
    -FilePath $uvCommand.Source `
    -ArgumentList @("run", "uvicorn", "city_quest.main:app", "--host", "127.0.0.1", "--port", "8000") `
    -WorkingDirectory $projectRoot

Write-Host "Starting CITY QUEST frontend..."
Start-Process `
    -FilePath "cmd.exe" `
    -ArgumentList @("/k", "npm run dev") `
    -WorkingDirectory $frontendRoot

Write-Host "Waiting for backend readiness..."
Wait-ForHttp -Uri "http://127.0.0.1:8000/health/ready" -ServiceName "Backend"
Write-Host "Waiting for frontend..."
Wait-ForHttp -Uri "http://127.0.0.1:5173/" -ServiceName "Frontend"

Write-Host "CITY QUEST is ready."
Write-Host "Backend:  http://127.0.0.1:8000"
Write-Host "Frontend: http://127.0.0.1:5173"

if (-not $SkipBrowser) {
    Start-Process "http://127.0.0.1:5173/"
}

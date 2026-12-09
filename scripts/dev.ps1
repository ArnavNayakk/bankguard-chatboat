# Local development on Windows: creates .env (with a random admin token) if missing, installs dependencies on
# first run, then starts the API (port 8000) and the UI (port 5173).  Usage:  .\scripts\dev.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path .env)) {
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_').TrimEnd('=')
    (Get-Content .env.example) -replace '^BANKGUARD_ADMIN_TOKEN=.*', "BANKGUARD_ADMIN_TOKEN=$token" | Set-Content -Encoding utf8 .env
    Write-Host "Created .env. Admin token (for the admin pages): $token"
}

if (-not (Test-Path backend\.venv)) {
    python -m venv backend\.venv
    & backend\.venv\Scripts\python.exe -m pip install -e "backend[dev]"
}
if (-not (Test-Path frontend\node_modules)) {
    Push-Location frontend; npm ci; Pop-Location
}

$api = Start-Process -PassThru -NoNewWindow -WorkingDirectory backend -FilePath backend\.venv\Scripts\python.exe `
    -ArgumentList '-m', 'uvicorn', 'app.main:create_app', '--factory', '--host', '127.0.0.1', '--port', '8000'
try {
    Write-Host 'API  http://127.0.0.1:8000  (docs at /docs)'
    Write-Host 'UI   http://localhost:5173'
    Push-Location frontend
    npm run dev
} finally {
    Pop-Location
    Stop-Process -Id $api.Id -ErrorAction SilentlyContinue
}

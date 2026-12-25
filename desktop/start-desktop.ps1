$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path "node_modules\electron")) {
    Write-Host "Installing desktop UI dependencies (first run only)..."
    npm install --no-fund --no-audit
}

npm start

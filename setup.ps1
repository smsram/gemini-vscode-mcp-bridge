$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "`n=== Gemini Web <-> VS Code MCP Bridge Setup (Windows) ===" -ForegroundColor Cyan

# 1. Check / Install Tailscale (Latest)
Write-Host "`n[1/5] Checking Tailscale..." -ForegroundColor Yellow
$tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
if (-not $tsCmd) {
    Write-Host "  Tailscale not found. Installing latest version via winget..."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Error "winget is not available. Please install Tailscale manually from https://tailscale.com/download/windows and re-run setup.ps1."
    }
    winget install --id Tailscale.Tailscale -e --source winget --accept-package-agreements --accept-source-agreements
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
    $tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
}
if ($tsCmd) {
    Write-Host "  [OK] Tailscale is installed." -ForegroundColor Green
} else {
    Write-Warning "Tailscale was installed, but 'tailscale' is not in PATH yet. Restart PowerShell after setup if needed."
}

# 2. Authenticate Tailscale & Detect Hostname
Write-Host "`n[2/5] Checking Tailscale login & hostname..." -ForegroundColor Yellow
$tsUrl = ""
if ($tsCmd) {
    $statusJson = & tailscale status --json 2>$null
    $needLogin = $true
    if ($LASTEXITCODE -eq 0 -and $statusJson) {
        try {
            $parsed = $statusJson | ConvertFrom-Json
            if ($parsed.BackendState -eq "Running" -and $parsed.Self.DNSName) {
                $needLogin = $false
                $dns = $parsed.Self.DNSName.TrimEnd(".")
                $tsUrl = "https://$dns"
            }
        } catch {}
    }
    if ($needLogin) {
        Write-Host "  Tailscale is not logged in. Opening Tailscale sign-in..."
        & tailscale up
        $statusJson = & tailscale status --json 2>$null
        if ($LASTEXITCODE -eq 0 -and $statusJson) {
            try {
                $parsed = $statusJson | ConvertFrom-Json
                if ($parsed.Self.DNSName) {
                    $dns = $parsed.Self.DNSName.TrimEnd(".")
                    $tsUrl = "https://$dns"
                }
            } catch {}
        }
    }
    if ($tsUrl) {
        Write-Host "  [OK] Detected Tailscale URL: $tsUrl" -ForegroundColor Green
    } else {
        Write-Warning "Could not auto-detect your *.ts.net URL yet. Make sure MagicDNS and Funnel are enabled in your Tailscale Admin Console."
    }
}

# 3. Install VS Code IDE MCP Extension
Write-Host "`n[3/5] Installing VS Code IDE MCP extension..." -ForegroundColor Yellow
$codeCmd = Get-Command code -ErrorAction SilentlyContinue
if (-not $codeCmd) {
    Write-Warning "'code' CLI not found in PATH. Install VS Code (with 'Add to PATH' enabled) and install extension 'nabheet.vscode-ide-mcp' manually."
} else {
    & code --install-extension nabheet.vscode-ide-mcp --force
    Write-Host "  [OK] Extension 'nabheet.vscode-ide-mcp' installed/updated." -ForegroundColor Green
}

# 4. Set up Python virtual environment & dependencies
Write-Host "`n[4/5] Setting up Python virtual environment..." -ForegroundColor Yellow
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    Write-Error "Python 3.10+ is required. Install Python from https://www.python.org/downloads/ and re-run setup.ps1."
}
if (-not (Test-Path ".venv")) {
    & python -m venv .venv
}
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r requirements.txt
Write-Host "  [OK] Python dependencies installed in .venv." -ForegroundColor Green

# 5. Create .env (secrets only) if missing
Write-Host "`n[5/5] Configuring secrets (.env)..." -ForegroundColor Yellow
$createdPassphrase = ""
if (Test-Path ".env") {
    Write-Host "  [OK] Existing .env found - keeping your current secrets." -ForegroundColor Green Green
} else {
    $bytes = New-Object byte[] 18
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $defaultPass = [Convert]::ToBase64String($bytes).Replace("+", "-").Replace("/", "_").TrimEnd("=")

    $inputPass = Read-Host "  Enter OAuth PASSPHRASE (press Enter to use generated: $defaultPass)"
    if ([string]::IsNullOrWhiteSpace($inputPass)) {
        $createdPassphrase = $defaultPass
    } else {
        $createdPassphrase = $inputPass.Trim()
    }

    $geminiKey = Read-Host "  Optional: Enter GEMINI_API_KEY for inspect_media (press Enter to skip)"
    $geminiKey = $geminiKey.Trim()

    @(
        "PASSPHRASE=$createdPassphrase"
        "GEMINI_API_KEY=$geminiKey"
        "VSCODE_TOKEN="
    ) | Set-Content -Path ".env" -Encoding UTF8

    Write-Host "  [OK] Created .env." -ForegroundColor Green
}

Write-Host "`n============================================================" -ForegroundColor Cyan
Write-Host "  Setup Complete!" -ForegroundColor Green
if ($tsUrl) {
    Write-Host "  Your Gemini MCP URL : $tsUrl/mcp"
} else {
    Write-Host "  Your Gemini MCP URL : (will be auto-detected when you run ./start.ps1)"
}
if ($createdPassphrase) {
    Write-Host "  OAuth Passphrase    : $createdPassphrase"
}
Write-Host "  Next step           : Run ./start.ps1"
Write-Host "  Gemini Web OAuth    : Use any Client ID/Secret (e.g. vscode-mcp / vscode-mcp-secret)"
Write-Host "============================================================`n" -ForegroundColor Cyan

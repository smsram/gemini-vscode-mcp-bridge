#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo ""
echo "=== Gemini Web <-> VS Code MCP Bridge Setup (macOS/Linux) ==="

# 1. Check / Install Tailscale
echo ""
echo "[1/5] Checking Tailscale..."
if ! command -v tailscale >/dev/null 2>&1; then
  echo "  Tailscale not found. Installing..."
  if [[ "$(uname -s)" == "Darwin" ]]; then
    if command -v brew >/dev/null 2>&1; then
      brew install --cask tailscale
    else
      echo "  Please install Tailscale from https://tailscale.com/download/mac and re-run ./setup.sh"
      exit 1
    fi
  else
    curl -fsSL https://tailscale.com/install.sh | sh
  fi
fi
echo "  [OK] Tailscale is available."

# 2. Authenticate Tailscale & Detect URL
echo ""
echo "[2/5] Checking Tailscale login & hostname..."
TS_URL=""
if command -v tailscale >/dev/null 2>&1; then
  if ! tailscale status >/dev/null 2>&1; then
    echo "  Tailscale is not logged in. Starting 'tailscale up'..."
    tailscale up
  fi
  DNS_NAME=$(tailscale status --json 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); print((d.get('Self') or {}).get('DNSName','').rstrip('.'))" 2>/dev/null || true)
  if [[ -n "$DNS_NAME" ]]; then
    TS_URL="https://${DNS_NAME}"
    echo "  [OK] Detected Tailscale URL: ${TS_URL}"
  fi
fi

# 3. Install VS Code IDE MCP Extension
echo ""
echo "[3/5] Installing VS Code IDE MCP extension..."
if command -v code >/dev/null 2>&1; then
  code --install-extension nabheet.vscode-ide-mcp --force
  echo "  [OK] Extension 'nabheet.vscode-ide-mcp' installed/updated."
else
  echo "  [WARN] 'code' CLI not found in PATH. Install extension 'nabheet.vscode-ide-mcp' in VS Code manually."
fi

# 4. Python venv & dependencies
echo ""
echo "[4/5] Setting up Python virtual environment..."
PYTHON_BIN=$(command -v python3 || command -v python || true)
if [[ -z "$PYTHON_BIN" ]]; then
  echo "  Error: Python 3.10+ is required."
  exit 1
fi
if [[ ! -d ".venv" ]]; then
  "$PYTHON_BIN" -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip --quiet
.venv/bin/python -m pip install -r requirements.txt
echo "  [OK] Python dependencies installed in .venv."

# 5. Create .env (secrets only) if missing
echo ""
echo "[5/5] Configuring secrets (.env)..."
CREATED_PASS=""
if [[ -f ".env" ]]; then
  echo "  [OK] Existing .env found — keeping your current secrets."
else
  DEFAULT_PASS=$(.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(18))")
  read -r -p "  Enter OAuth PASSPHRASE (press Enter to use generated: ${DEFAULT_PASS}): " INPUT_PASS
  CREATED_PASS="${INPUT_PASS:-$DEFAULT_PASS}"
  read -r -p "  Optional: Enter GEMINI_API_KEY for inspect_media (press Enter to skip): " GEMINI_KEY

  cat > .env <<EOF
PASSPHRASE=${CREATED_PASS}
GEMINI_API_KEY=${GEMINI_KEY}
VSCODE_TOKEN=
EOF
  echo "  [OK] Created .env."
fi

echo ""
echo "============================================================"
echo "  Setup Complete!"
if [[ -n "$TS_URL" ]]; then
  echo "  Your Gemini MCP URL : ${TS_URL}/mcp"
else
  echo "  Your Gemini MCP URL : (will be auto-detected when you run ./start.sh)"
fi
if [[ -n "$CREATED_PASS" ]]; then
  echo "  OAuth Passphrase    : ${CREATED_PASS}"
fi
echo "  Next step           : Run ./start.sh"
echo "  Gemini Web OAuth    : Use any Client ID/Secret (e.g. vscode-mcp / vscode-mcp-secret)"
echo "============================================================"
echo ""

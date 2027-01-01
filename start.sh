#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [[ -x ".venv/bin/python" ]]; then
  exec .venv/bin/python mcp_oauth_proxy.py
else
  exec python3 mcp_oauth_proxy.py
fi

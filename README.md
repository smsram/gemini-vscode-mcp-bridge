# Gemini Web ↔ VS Code MCP Bridge

Connect **Gemini Web** (`gemini.google.com`) directly to your local **VS Code** editor using the official Custom Apps (MCP) connector, **Tailscale Funnel**, and a lightweight local OAuth + Vision proxy.

## Features

- **Zero hardcoded URLs:** Automatically detects your `https://<machine>.<tailnet>.ts.net` hostname from Tailscale at startup.
- **One-command setup:** Installs Tailscale, installs the `VSCode IDE MCP` extension (`nabheet.vscode-ide-mcp`), creates an isolated `.venv`, and generates your `.env` secrets file.
- **Full VS Code control:** File read/write, multi-file `apply_workspace_edit`, LSP symbols/references, diagnostics, debugger, and integrated terminal.
- **Built-in `inspect_media` vision tool (optional):** Lets Gemini Web visually inspect local images (`.png`, `.jpg`, `.webp`, `.gif`) and videos (`.mp4`, `.mov`, `.webm`, `.mkv`) through the Gemini API (`gemini-3.5-flash-lite`) using a QA rubric + dynamic task prompt.
- **Passphrase-protected OAuth:** Protects your public Tailscale Funnel endpoint with PKCE OAuth and a local passphrase stored in `.env`.

---

## Prerequisites

- **VS Code** installed (with `code` available in `PATH`)
- **Python 3.10+**
- A free **Tailscale** account with **MagicDNS** and **Funnel** enabled in your [Tailscale Admin Console](https://login.tailscale.com/admin/dns)
- *(Optional)* A free **Google AI Studio** API key if you want to enable `inspect_media`

---

## Quickstart

### Windows (PowerShell)

```powershell
git clone https://github.com/smsram/gemini-vscode-mcp-bridge.git
cd gemini-vscode-mcp-bridge
.\setup.ps1
.\start.ps1
```

Or use the desktop UI (no terminal commands): double-click / run `desktop\start-desktop.ps1` (Node.js 18+ required). See [`desktop/README.md`](desktop/README.md).

### macOS / Linux

```bash
git clone https://github.com/smsram/gemini-vscode-mcp-bridge.git
cd gemini-vscode-mcp-bridge
chmod +x setup.sh start.sh
./setup.sh
./start.sh
```

When the proxy starts, it prints your ready-to-use Gemini MCP URL:

```text
Tailscale Host URL : https://<your-machine>.<tailnet>.ts.net
Gemini MCP URL     : https://<your-machine>.<tailnet>.ts.net/mcp
Local Proxy        : http://127.0.0.1:9877
Media Vision Tool  : ENABLED (gemini-3.5-flash-lite)
```

---

## Connect to Gemini Web

1. Open [gemini.google.com](https://gemini.google.com) → **Settings → Connected Apps → Custom apps → Add a custom app**.
2. Paste your printed **Gemini MCP URL** (`https://<your-machine>.<tailnet>.ts.net/mcp`).
3. Under **OAuth / Advanced settings**, enter any non-empty placeholder values:
   - **Client ID:** `vscode-mcp`
   - **Client Secret:** `vscode-mcp-secret`
4. Click **Next**, enter the `PASSPHRASE` from your `.env` file on the **Authorize VS Code MCP** page, and approve.
5. *(Recommended)* Create a **Gemini Gem** using [`prompts/vscode-agent-gem.md`](prompts/vscode-agent-gem.md) so Gemini automatically checks your workspace and parent `AGENTS.md` files on every new chat.

---

## Configuration

Only secrets live in `.env` (git-ignored):

| Variable | Required | Purpose |
| :--- | :---: | :--- |
| `PASSPHRASE` | Yes | Login passphrase for the OAuth `/authorize` screen |
| `GEMINI_API_KEY` | No | Enables `inspect_media` for local image/video visual QA |
| `VSCODE_TOKEN` | No | If set, auto-synced to VS Code's `vscode-mcp-server.authToken`; leave blank for no local auth |

Non-secret settings (`VSCODE_PORT = 9876`, `PROXY_PORT = 9877`, `GEMINI_VISION_MODEL = "gemini-3.5-flash-lite"`, `STOP_MCP_ON_EXIT = False`) live at the top of `mcp_oauth_proxy.py`.

---

## Security Notes

- **Never commit `.env` or `.mcp_oauth_tokens.json`** (both are in `.gitignore`).
- **Be cautious with `Always allow` on destructive tools:** Setting `read_file`, `list_files`, `search_files`, `get_diagnostics`, and `inspect_media` to **Always allow** is convenient, while keeping `execute_in_terminal` and `delete_file` on **Ask** prevents unintended shell commands or deletions.
- Press `Ctrl+C` in the proxy terminal when finished—it automatically shuts down Tailscale Funnel.

## License

MIT

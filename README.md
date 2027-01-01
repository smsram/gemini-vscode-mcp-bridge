# Gemini Web ↔ VS Code MCP Bridge

Connect **Gemini Web** (`gemini.google.com`) directly to your local **VS Code** editor using the official Custom Apps (MCP) connector, **Tailscale Funnel**, and a lightweight local OAuth + Vision proxy.

## Features

- **Zero hardcoded URLs:** Automatically detects your `https://<machine>.<tailnet>.ts.net` hostname from Tailscale at startup.
- **One-command setup:** Installs Tailscale, installs the `VSCode IDE MCP` extension (`nabheet.vscode-ide-mcp`), creates an isolated `.venv`, and generates your `.env` secrets file.
- **Full VS Code control:** File read/write, multi-file `apply_workspace_edit`, LSP symbols/references, diagnostics, debugger, and integrated terminal.
- **Multi-window workspace routing:** Open 2+ separate VS Code windows and work on different projects in parallel Gemini Web chats without collisions. The proxy exposes an optional `workspace` parameter on every VS Code tool, hoists it strictly to the cluster router (no silent wrong-window fallback), and resolves Windows drive-letter casing, `displayName`, and reloaded window PIDs automatically.
- **Long-running command support (up to 10 min):** Includes proxy-managed `run_background_command`, `wait_for_job`, `stop_background_job`, `wait_seconds`, and a 45-second soft-timeout checkpoint on `execute_in_terminal` so long builds/renders stay safely under Gemini Web's HTTP timeout and automatically poll only when needed.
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
VS Code Auth       : DISABLED (no auth — VSCODE_TOKEN not set)
Media Vision Tool  : ENABLED (gemini-3.5-flash-lite)
Multi-Window Route : ENABLED (workspace schema injection)
Long-Run Polling   : ENABLED (45s checks, max 10 min)
```

---

## Connect to Gemini Web

1. Open [gemini.google.com](https://gemini.google.com) → **Settings → Connected Apps → Custom apps → Add a custom app**.
2. Paste your printed **Gemini MCP URL** (`https://<your-machine>.<tailnet>.ts.net/mcp`).
3. Under **OAuth / Advanced settings**, enter any non-empty placeholder values:
   - **Client ID:** `vscode-mcp`
   - **Client Secret:** `vscode-mcp-secret`
4. Click **Next**, enter the `PASSPHRASE` from your `.env` file on the **Authorize VS Code MCP** page, and approve.
5. *(Recommended)* Create a **Gemini Gem** using [`prompts/vscode-agent-gem.md`](prompts/vscode-agent-gem.md) so Gemini automatically checks `list_workspaces`, pins the right VS Code window, loads parent `AGENTS.md` files, and follows long-running polling rules on every new chat.

---

## Working with Multiple VS Code Windows

Open as many VS Code windows as you want (for example, `project-a` in Window 1 and `project-b` in Window 2) and open a separate Gemini Web chat for each project:

1. Each chat calls `list_workspaces` and pins its target window's `id` via `workspace="<id>"` on every tool call.
2. Files, diagnostics, open editors, LSP navigation, terminals, and `run_background_command` working directories stay isolated per window.
3. If you close a window, the proxy rejects stale workspace calls with a live list of open windows instead of silently editing the wrong project.

---

## Configuration

Only secrets live in `.env` (git-ignored):

| Variable | Required | Purpose |
| :--- | :---: | :--- |
| `PASSPHRASE` | Yes | Login passphrase for the OAuth `/authorize` screen |
| `GEMINI_API_KEY` | No | Enables `inspect_media` for local image/video visual QA |
| `VSCODE_TOKEN` | No | If set, auto-synced to VS Code's `vscode-mcp-server.authToken`; leave blank for no local auth |

Non-secret settings (`VSCODE_PORT = 9876`, `PROXY_PORT = 9877`, `GEMINI_VISION_MODEL = "gemini-3.5-flash-lite"`, `JOB_MAX_TOTAL_WAIT_SECS = 600.0`, `STOP_MCP_ON_EXIT = False`) live at the top of `mcp_oauth_proxy.py`.

---

## Security Notes

- **Never commit `.env` or `.mcp_oauth_tokens.json`** (both are in `.gitignore`).
- **Be cautious with `Always allow` on destructive tools:** Setting `list_workspaces`, `read_file`, `list_files`, `search_files`, `get_diagnostics`, `inspect_media`, `wait_for_job`, and `wait_seconds` to **Always allow** is convenient, while keeping `execute_in_terminal`, `run_background_command`, and `delete_file` on **Ask** prevents unintended shell commands or deletions.
- Press `Ctrl+C` in the proxy terminal when finished—it automatically shuts down Tailscale Funnel and any active background jobs.

## License

MIT

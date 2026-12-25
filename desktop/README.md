# Desktop App (Electron + shadcn/ui)

A simple GUI for the Gemini Web <-> VS Code MCP Bridge. No terminal commands, no manual `.env` editing.

## Run

```powershell
cd C:\siddu\gemini-vscode-mcp-bridge\desktop
.\start-desktop.ps1
```

or:

```powershell
npm install
npm start          # builds the renderer (Vite) and launches Electron
```

> First run downloads the Electron runtime. Requires Node.js 18+ and the project's Python `.venv` (Run **Auto-Setup** in the app if `.venv` is missing).

## Stack

- **Electron 45** — desktop shell, window management, child-process control
- **React 19 + Vite 7** — renderer UI
- **Tailwind CSS v4 + shadcn/ui** — component library (`Button`, `Card`, `Badge`, `Input`, `Label`, `Separator`, `Tooltip`, plus **Sonner** toasts) on a dark zinc/blue token theme
- **Radix UI** primitives + **Lucide** icons
- **plain Node.js** in `main.js` — spawns the Python proxy, runs Tailscale/VS Code/setup commands, reads/writes `.env`, exposes IPC via `preload.js`

## What the UI does

- **Status cards** - live state of the Local Proxy (9877), VS Code MCP server (9876), and Tailscale Funnel, plus an overall "Bridge online" badge in the header.
- **MCP URL hero** - shows `https://<machine>.<tailnet>.ts.net/mcp` with a Copy button and Open Gemini.
- **Controls** - Start / Stop / Restart proxy, Open Folder in VS Code (launches `code --disable-workspace-trust <folder>` so the MCP extension always loads), Enable / Disable Funnel, live hint line.
- **Settings** - edit `PASSPHRASE`, `GEMINI_API_KEY`, `VSCODE_TOKEN`, `PUBLIC_URL` with validation and a Generate passphrase button; saved directly to `.env`.
- **Setup Checklist + Run Auto-Setup** - creates `.venv`, installs Python dependencies, installs the `nabheet.vscode-ide-mcp` extension, creates `.env` (with a generated passphrase if missing), and starts the Funnel.
- **Activity Log** - streaming, color-coded output from the proxy, Funnel and setup commands, with an auto-scrolling console.
- **Connect to Gemini Web** card - the 6-step guide is built into the window.
- **Auto-start** - on launch the app starts the proxy and enables the Funnel (when Tailscale is logged in). Closing the window stops both and turns the Funnel off. Launch with `--no-autostart` to disable this.

## Project layout

| Path | Purpose |
| :--- | :--- |
| `main.js` | Electron main process: spawns/monitors `../mcp_oauth_proxy.py`, runs setup, manages Funnel, reads/writes `.env`, IPC handlers |
| `preload.js` | Safe `window.bridge` API exposed to the renderer |
| `index.html` | Vite entry |
| `src/main.jsx`, `src/App.jsx` | React app shell, polling, actions, layout |
| `src/components/ui/*` | shadcn/ui components |
| `src/components/StatusCard.jsx`, `src/components/Panels.jsx` | App-specific composed sections |
| `src/index.css` | Tailwind v4 + shadcn dark theme tokens (oklch) |
| `dist/` | Vite build output loaded by Electron (generated) |

The app is a thin wrapper: the actual proxy, OAuth, MCP forwarding and vision tool remain in `../mcp_oauth_proxy.py`.

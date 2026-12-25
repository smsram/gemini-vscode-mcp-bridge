const { app, BrowserWindow, ipcMain, shell, clipboard } = require("electron");
const path = require("path");
const fs = require("fs");
const net = require("net");
const crypto = require("crypto");
const { spawn } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const ENV_FILE = path.join(ROOT, ".env");
const PROXY_PORT = 9877;
const VSCODE_PORT = 9876;
const IS_WIN = process.platform === "win32";

const logs = [];
let proxyChild = null;
let mainWindow = null;
let operation = null; // "setup" | null

// ---------- helpers ----------

function findTailscale() {
  const candidates = [
    "C:\\Program Files\\Tailscale\\tailscale.exe",
    "C:\\Program Files (x86)\\Tailscale\\tailscale.exe",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    "/usr/local/bin/tailscale",
    "/opt/homebrew/bin/tailscale",
  ];
  for (const c of candidates) {
    try {
      if (fs.existsSync(c)) return c;
    } catch {}
  }
  return null;
}

function tailscalePath() {
  return findTailscale() || "tailscale";
}

function envWithTailscale() {
  const env = { ...process.env };
  const ts = findTailscale();
  if (ts) {
    const dir = path.dirname(ts);
    const key = IS_WIN ? "Path" : "PATH";
    const cur = env[key] || env.PATH || "";
    if (!cur.toLowerCase().includes(dir.toLowerCase())) {
      env[key] = cur ? `${dir};${cur}` : dir;
    }
  }
  return env;
}

function appendLog(source, line) {
  const clean = String(line).replace(/\r$/, "");
  if (!clean.trim()) return;
  const entry = { t: Date.now(), source, line: clean };
  logs.push(entry);
  if (logs.length > 600) logs.splice(0, logs.length - 600);
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("log:line", entry);
  }
}

function run(file, args, opts = {}) {
  return new Promise((resolve) => {
    let stdout = "";
    let stderr = "";
    let done = false;
    const child = spawn(file, args, {
      cwd: opts.cwd || ROOT,
      env: envWithTailscale(),
      windowsHide: true,
      shell: false,
    });
    const timeout = setTimeout(() => {
      if (!done) {
        try {
          child.kill();
        } catch {}
      }
    }, opts.timeout || 15000);
    child.stdout.on("data", (d) => (stdout += d.toString()));
    child.stderr.on("data", (d) => (stderr += d.toString()));
    child.on("error", (err) => {
      if (done) return;
      done = true;
      clearTimeout(timeout);
      resolve({ code: -1, stdout, stderr: stderr + String(err.message || err) });
    });
    child.on("close", (code) => {
      if (done) return;
      done = true;
      clearTimeout(timeout);
      resolve({ code: code == null ? -1 : code, stdout, stderr });
    });
  });
}

function runShell(command) {
  return new Promise((resolve) => {
    let out = "";
    const child = spawn(command, {
      cwd: ROOT,
      env: envWithTailscale(),
      windowsHide: true,
      shell: true,
    });
    const onData = (d) => {
      const text = d.toString();
      out += text;
      for (const line of text.split(/\r?\n/)) appendLog("setup", line);
    };
    child.stdout.on("data", onData);
    child.stderr.on("data", onData);
    child.on("error", (err) => resolve({ code: -1, output: out + String(err) }));
    child.on("close", (code) => resolve({ code: code == null ? -1 : code, output: out }));
  });
}

function checkPort(port, timeout = 800) {
  return new Promise((resolve) => {
    const socket = net.createConnection({ host: "127.0.0.1", port });
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve(val);
    };
    socket.setTimeout(timeout);
    socket.once("connect", () => finish(true));
    socket.once("timeout", () => finish(false));
    socket.once("error", () => finish(false));
  });
}

// ---------- .env ----------

function readEnvMap() {
  const map = {};
  if (!fs.existsSync(ENV_FILE)) return map;
  try {
    const text = fs.readFileSync(ENV_FILE, "utf8").replace(/^\uFEFF/, "");
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim();
      if (!line || line.startsWith("#") || !line.includes("=")) continue;
      const idx = line.indexOf("=");
      const key = line.slice(0, idx).trim();
      let value = line.slice(idx + 1).trim();
      if (
        value.length >= 2 &&
        value[0] === value[value.length - 1] &&
        (value[0] === '"' || value[0] === "'")
      ) {
        value = value.slice(1, -1);
      }
      map[key] = value;
    }
  } catch {}
  return map;
}

function writeEnvMap(map) {
  const order = ["PASSPHRASE", "GEMINI_API_KEY", "VSCODE_TOKEN", "PUBLIC_URL"];
  const lines = [
    "# Managed by the VS Code MCP Bridge desktop app",
    `PASSPHRASE=${map.PASSPHRASE || ""}`,
    `GEMINI_API_KEY=${map.GEMINI_API_KEY || ""}`,
    `VSCODE_TOKEN=${map.VSCODE_TOKEN || ""}`,
    `PUBLIC_URL=${map.PUBLIC_URL || ""}`,
  ];
  // preserve any extra keys the user added manually
  for (const key of Object.keys(map)) {
    if (!order.includes(key)) lines.push(`${key}=${map[key]}`);
  }
  fs.writeFileSync(ENV_FILE, lines.join("\n") + "\n", "utf8");
}

function ensureEnvFile() {
  if (fs.existsSync(ENV_FILE)) return readEnvMap();
  const pass = crypto.randomBytes(18).toString("base64url");
  writeEnvMap({ PASSPHRASE: pass, GEMINI_API_KEY: "", VSCODE_TOKEN: "", PUBLIC_URL: "" });
  appendLog("app", `Created .env with generated passphrase: ${pass}`);
  return readEnvMap();
}

// ---------- python / venv ----------

function venvPython() {
  const candidates = IS_WIN
    ? [path.join(ROOT, ".venv", "Scripts", "python.exe")]
    : [path.join(ROOT, ".venv", "bin", "python3"), path.join(ROOT, ".venv", "bin", "python")];
  for (const c of candidates) if (fs.existsSync(c)) return c;
  return null;
}

// ---------- proxy control ----------

async function startProxy() {
  if (proxyChild) return { ok: true, message: "Proxy is already running." };
  if (await checkPort(PROXY_PORT)) {
    return { ok: true, message: `Port ${PROXY_PORT} is already in use by a running proxy.` };
  }
  let py = venvPython();
  if (!py) {
    return {
      ok: false,
      message: "Python environment not set up yet. Click 'Run auto-setup' first.",
    };
  }
  ensureEnvFile();
  appendLog("app", "Starting proxy...");
  const script = path.join(ROOT, "mcp_oauth_proxy.py");
  const child = spawn(py, ["-u", script], {
    cwd: ROOT,
    env: envWithTailscale(),
    windowsHide: true,
    shell: false,
  });
  proxyChild = child;
  let bufOut = "";
  let bufErr = "";
  child.stdout.on("data", (d) => {
    bufOut += d.toString();
    const parts = bufOut.split(/\r?\n/);
    bufOut = parts.pop();
    parts.forEach((l) => appendLog("proxy", l));
  });
  child.stderr.on("data", (d) => {
    bufErr += d.toString();
    const parts = bufErr.split(/\r?\n/);
    bufErr = parts.pop();
    parts.forEach((l) => appendLog("proxy", l));
  });
  child.on("exit", (code) => {
    if (bufOut.trim()) appendLog("proxy", bufOut);
    if (bufErr.trim()) appendLog("proxy", bufErr);
    appendLog("app", `Proxy process exited (code ${code}).`);
    if (proxyChild === child) proxyChild = null;
  });
  child.on("error", (err) => {
    appendLog("app", `Failed to launch proxy: ${err.message}`);
    if (proxyChild === child) proxyChild = null;
  });

  // Give it a brief moment to bind. On first launch the proxy may spend up to
  // ~50s waiting for the VS Code MCP extension; the UI keeps polling afterwards.
  for (let i = 0; i < 8; i++) {
    await new Promise((r) => setTimeout(r, 300));
    if (await checkPort(PROXY_PORT)) {
      appendLog("app", `Proxy listening on http://127.0.0.1:${PROXY_PORT}`);
      return { ok: true, message: "Proxy started." };
    }
    if (!proxyChild) break;
  }
  return {
    ok: !!proxyChild,
    message: "Proxy is starting… first launch can take up to a minute while VS Code wakes up.",
  };
}

async function stopProxy() {
  const ts = tailscalePath();
  if (proxyChild) {
    appendLog("app", "Stopping proxy...");
    const pid = proxyChild.pid;
    if (IS_WIN) {
      await run("taskkill", ["/PID", String(pid), "/T", "/F"], { timeout: 8000 });
    } else {
      try {
        proxyChild.kill("SIGTERM");
      } catch {}
    }
    proxyChild = null;
  }
  // shut down funnel so the endpoint is not left public without the proxy
  await run(ts, ["funnel", "--https=443", "off"], { timeout: 8000 }).catch(() => {});
  return { ok: true, message: "Proxy stopped." };
}

// ---------- state ----------

async function getState() {
  const proxyRunning = await checkPort(PROXY_PORT);
  const vscodeMcpRunning = await checkPort(VSCODE_PORT);
  const env = readEnvMap();
  const tsInstalled = !!findTailscale();
  let dnsName = "";
  let tailscaleLoggedIn = false;
  let funnelOn = false;
  let funnelPointsHere = false;

  if (tsInstalled) {
    const st = await run(tailscalePath(), ["status", "--json"], { timeout: 6000 });
    if (st.code === 0 && st.stdout.trim()) {
      try {
        const data = JSON.parse(st.stdout);
        dnsName = ((data.Self || {}).DNSName || "").replace(/\.$/, "");
        tailscaleLoggedIn = data.BackendState === "Running";
      } catch {}
    }
    const fsRun = await run(tailscalePath(), ["funnel", "status"], { timeout: 6000 });
    const out = (fsRun.stdout || "") + (fsRun.stderr || "");
    funnelOn = /Funnel on/i.test(out);
    funnelPointsHere = out.includes(`:${PROXY_PORT}`);
  }

  const publicUrl = (env.PUBLIC_URL || (dnsName ? `https://${dnsName}` : "")).replace(/\/+$/, "");
  const mcpUrl = publicUrl ? `${publicUrl}/mcp` : "";

  return {
    root: ROOT,
    ports: { proxy: PROXY_PORT, vscode: VSCODE_PORT },
    proxyRunning,
    proxyOwned: !!proxyChild,
    proxyLaunching: !!proxyChild && !proxyRunning,
    proxyStarting: !!operation,
    vscodeMcpRunning,
    venvReady: !!venvPython(),
    tailscale: {
      installed: tsInstalled,
      loggedIn: tailscaleLoggedIn,
      dnsName,
      funnelOn,
      funnelPointsHere,
    },
    env: {
      PASSPHRASE: env.PASSPHRASE || "",
      GEMINI_API_KEY: env.GEMINI_API_KEY || "",
      VSCODE_TOKEN: env.VSCODE_TOKEN || "",
      PUBLIC_URL: env.PUBLIC_URL || "",
    },
    publicUrl,
    mcpUrl,
    visionEnabled: !!(env.GEMINI_API_KEY && env.GEMINI_API_KEY.trim()),
  };
}

// ---------- setup ----------

async function runSetup() {
  if (operation) return { ok: false, message: "Setup is already running." };
  operation = "setup";
  const results = [];
  try {
    appendLog("setup", "=== Auto-setup started ===");

    // 1. venv
    if (!venvPython()) {
      appendLog("setup", "Creating Python virtual environment (.venv)...");
      const r = await runShell(`python -m venv "${path.join(ROOT, ".venv")}"`);
      results.push({ step: "Create .venv", ok: r.code === 0 });
      if (r.code !== 0) {
        appendLog("setup", "Failed to create .venv. Make sure Python 3.10+ is installed and in PATH.");
        return { ok: false, message: "Could not create Python virtual environment." };
      }
    } else {
      results.push({ step: "Create .venv", ok: true });
    }

    // 2. dependencies
    const py = venvPython();
    appendLog("setup", "Installing Python dependencies...");
    const pip = await runShell(`"${py}" -m pip install -q -r "${path.join(ROOT, "requirements.txt")}"`);
    results.push({ step: "Install Python dependencies", ok: pip.code === 0 });
    if (pip.code !== 0) {
      return { ok: false, message: "Failed to install Python dependencies." };
    }

    // 3. VS Code extension
    appendLog("setup", "Installing VS Code extension nabheet.vscode-ide-mcp...");
    const ext = await runShell(`code --install-extension nabheet.vscode-ide-mcp --force`);
    results.push({ step: "Install VS Code MCP extension", ok: ext.code === 0 });

    // 4. .env
    const before = fs.existsSync(ENV_FILE);
    const env = ensureEnvFile();
    results.push({ step: "Create .env", ok: true });
    appendLog("setup", before ? ".env already exists - kept your secrets." : ".env created.");

    // 5. funnel (best effort, only if tailscale is installed & logged in)
    const ts = findTailscale();
    if (ts) {
      appendLog("setup", "Starting Tailscale Funnel on port 9877...");
      const fr = await run(ts, ["funnel", "--bg", String(PROXY_PORT)], { timeout: 15000 });
      results.push({ step: "Start Tailscale Funnel", ok: fr.code === 0 });
      for (const l of (fr.stdout + fr.stderr).split(/\r?\n/)) appendLog("setup", l);
    } else {
      appendLog("setup", "Tailscale not found - skipping Funnel. Install Tailscale to connect Gemini Web.");
      results.push({ step: "Start Tailscale Funnel", ok: false });
    }

    appendLog("setup", "=== Auto-setup finished ===");
    return { ok: true, message: "Setup finished.", results, passphrase: env.PASSPHRASE };
  } finally {
    operation = null;
  }
}

// ---------- window ----------

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 880,
    minWidth: 980,
    minHeight: 660,
    backgroundColor: "#09090b",
    title: "VS Code MCP Bridge",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });
  mainWindow.loadFile(path.join(__dirname, "dist", "index.html"));
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

// ---------- IPC ----------

ipcMain.handle("state:get", async () => {
  const state = await getState();
  state.logs = logs.slice(-300);
  state.operation = operation;
  return state;
});

ipcMain.handle("env:save", async (_e, values) => {
  const map = readEnvMap();
  for (const key of ["PASSPHRASE", "GEMINI_API_KEY", "VSCODE_TOKEN", "PUBLIC_URL"]) {
    if (values && typeof values[key] === "string") map[key] = values[key].trim();
  }
  writeEnvMap(map);
  appendLog("app", "Saved .env settings. Restart the proxy for changes to take effect.");
  return { ok: true };
});

ipcMain.handle("proxy:start", async () => startProxy());

ipcMain.handle("proxy:stop", async () => stopProxy());

ipcMain.handle("proxy:restart", async () => {
  await stopProxy();
  await new Promise((r) => setTimeout(r, 500));
  return startProxy();
});

ipcMain.handle("funnel:enable", async () => {
  const ts = findTailscale();
  if (!ts) return { ok: false, message: "Tailscale is not installed." };
  const r = await run(ts, ["funnel", "--bg", String(PROXY_PORT)], { timeout: 15000 });
  const out = (r.stdout + r.stderr).trim();
  for (const l of out.split(/\r?\n/)) appendLog("funnel", l);
  return { ok: r.code === 0, message: r.code === 0 ? "Funnel enabled." : out || "Failed to enable Funnel." };
});

ipcMain.handle("funnel:disable", async () => {
  const ts = findTailscale();
  if (!ts) return { ok: false, message: "Tailscale is not installed." };
  const r = await run(ts, ["funnel", "--https=443", "off"], { timeout: 10000 });
  appendLog("funnel", "Funnel disabled.");
  return { ok: r.code === 0, message: r.code === 0 ? "Funnel disabled." : "Failed to disable Funnel." };
});

ipcMain.handle("setup:run", async () => runSetup());

ipcMain.handle("vscode:open", async () => {
  const r = await runShell("code --disable-workspace-trust");
  return { ok: r.code === 0 };
});

ipcMain.handle("folder:open", async () => {
  const { dialog } = require("electron");
  const res = await dialog.showOpenDialog(mainWindow, {
    title: "Choose the project folder to open in VS Code",
    properties: ["openDirectory"],
  });
  if (res.canceled || !res.filePaths.length) return { ok: false };
  const folder = res.filePaths[0];
  const safeFolder = folder.replace(/"/g, "");
  // --disable-workspace-trust ensures the MCP extension loads without the Trust prompt
  const child = spawn(`code --disable-workspace-trust "${safeFolder}"`, {
    cwd: ROOT,
    env: envWithTailscale(),
    shell: true,
    detached: true,
    stdio: "ignore",
    windowsHide: true,
  });
  child.unref();
  appendLog("app", `Opening folder in VS Code: ${folder}`);
  return { ok: true, folder };
});

ipcMain.handle("gemini:open", async () => {
  await shell.openExternal("https://gemini.google.com");
  return { ok: true };
});

ipcMain.handle("clipboard:write", async (_e, text) => {
  clipboard.writeText(String(text || ""));
  return { ok: true };
});

ipcMain.handle("logs:clear", async () => {
  logs.length = 0;
  return { ok: true };
});

// ---------- lifecycle ----------

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(() => {
    createWindow();
    app.on("activate", () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow();
    });

    // Auto-start the proxy (and public Funnel when Tailscale is available) unless
    // the user passed --no-autostart.
    if (!process.argv.includes("--no-autostart") && venvPython()) {
      setTimeout(async () => {
        try {
          if (!(await checkPort(PROXY_PORT))) {
            appendLog("app", "Auto-starting proxy...");
            await startProxy();
          }
          const ts = findTailscale();
          if (ts) {
            const st = await run(ts, ["status", "--json"], { timeout: 6000 });
            let loggedIn = false;
            try {
              loggedIn = st.code === 0 && JSON.parse(st.stdout).BackendState === "Running";
            } catch {}
            if (loggedIn) {
              const fsRun = await run(ts, ["funnel", "status"], { timeout: 6000 });
              const out = (fsRun.stdout || "") + (fsRun.stderr || "");
              if (!/Funnel on/i.test(out) || !out.includes(`:${PROXY_PORT}`)) {
                appendLog("app", "Auto-enabling Tailscale Funnel...");
                const fr = await run(ts, ["funnel", "--bg", String(PROXY_PORT)], { timeout: 15000 });
                for (const l of (fr.stdout + "\n" + fr.stderr).split(/\r?\n/)) {
                  if (l.trim()) appendLog("funnel", l);
                }
              }
            }
          }
        } catch (err) {
          appendLog("app", `Auto-start failed: ${err.message || err}`);
        }
      }, 800);
    }
  });

  let quitting = false;
  app.on("before-quit", async (event) => {
    if (quitting) return;
    if (proxyChild) {
      event.preventDefault();
      quitting = true;
      await stopProxy();
      app.quit();
    }
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });
}

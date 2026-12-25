import { useEffect, useRef, useState } from "react";
import {
  Play,
  Square,
  RotateCw,
  FolderOpen,
  Globe,
  Unplug,
  Eraser,
  Info,
  ListChecks,
  Sparkles,
  CheckCircle2,
  TriangleAlert,
  Circle,
  Settings,
  KeyRound,
  Save,
  Terminal,
  SlidersHorizontal,
  Compass,
  ArrowUpRight,
} from "lucide-react";
import { Button } from "./ui/button";
import { Card, CardContent, CardHeader, CardTitle, CardDescription, CardAction } from "./ui/card";
import { Badge } from "./ui/badge";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Separator } from "./ui/separator";
import { cn } from "@/lib/utils";
import { toast } from "sonner";

/* ------------------------------- Controls ------------------------------- */

export function ControlsCard({
  state,
  working,
  onStart,
  onStop,
  onRestart,
  onOpenFolder,
  onEnableFunnel,
  onDisableFunnel,
}) {
  const s = state;
  const canStart = !working && s.venvReady && !s.proxyRunning && !s.proxyLaunching;
  const canStop = !working && (s.proxyRunning || s.proxyLaunching);
  const canRestart = !working && s.venvReady;
  const funnelActive = s.tailscale.funnelOn && s.tailscale.funnelPointsHere;
  const canEnableFunnel = !working && s.tailscale.installed && !funnelActive;
  const canDisableFunnel = !working && s.tailscale.funnelOn;

  let hint = "All services running. Connect your MCP URL in Gemini Web and start coding.";
  if (!s.venvReady) {
    hint = "Python environment is missing. Click 'Run Auto-Setup' to prepare everything.";
  } else if (s.proxyLaunching) {
    hint =
      "Proxy is starting — if VS Code was closed, it can take up to a minute. Opening a project folder in VS Code speeds this up.";
  } else if (!s.proxyRunning) {
    hint = "Proxy is stopped. Click 'Start Proxy' to bring the bridge online.";
  } else if (!s.vscodeMcpRunning) {
    hint =
      "Proxy is up, but VS Code MCP is not running. Use 'Open Folder in VS Code' and wait a few seconds for the extension to start.";
  } else if (!s.tailscale.funnelOn && !s.env.PUBLIC_URL) {
    hint = "Everything is local. Enable the Funnel to make the URL reachable from Gemini Web.";
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <SlidersHorizontal className="size-4 text-muted-foreground" />
            Controls
          </CardTitle>
          <CardDescription>Run and manage the local bridge services.</CardDescription>
        </div>
        {s.operation ? (
          <CardAction>
            <Badge variant="warning">
              <RotateCw className="animate-spin" />
              {s.operation === "setup" ? "Running setup" : "Working"}
            </Badge>
          </CardAction>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap gap-2">
          {s.proxyRunning ? (
            <Button variant="outline" onClick={onStop} disabled={!canStop}>
              <Square className="fill-current" />
              Stop Proxy
            </Button>
          ) : (
            <Button onClick={onStart} disabled={!canStart}>
              <Play className="fill-current" />
              {s.proxyLaunching ? "Starting…" : "Start Proxy"}
            </Button>
          )}
          <Button variant="outline" onClick={onRestart} disabled={!canRestart}>
            <RotateCw />
            Restart
          </Button>
          <Button variant="secondary" onClick={onOpenFolder} disabled={working}>
            <FolderOpen />
            Open Folder in VS Code
          </Button>
        </div>
        <Separator />
        <div className="flex flex-wrap gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={onEnableFunnel}
            disabled={!canEnableFunnel}
          >
            <Globe />
            Enable Funnel
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={onDisableFunnel}
            disabled={!canDisableFunnel}
          >
            <Unplug />
            Disable Funnel
          </Button>
        </div>
        <div className="flex items-start gap-2 rounded-lg border border-border/70 bg-white/[0.02] px-3 py-2.5 text-xs text-muted-foreground">
          <Info className="mt-0.5 size-3.5 shrink-0 text-primary/80" />
          <span>{hint}</span>
        </div>
      </CardContent>
    </Card>
  );
}

/* ------------------------------ Activity log ----------------------------- */

const SOURCE_STYLES = {
  proxy: "text-sky-300",
  setup: "text-amber-300",
  funnel: "text-violet-300",
  app: "text-emerald-300",
};

export function LogPanel({ logs, onClear }) {
  const boxRef = useRef(null);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    if (nearBottom) el.scrollTop = el.scrollHeight;
  }, [logs]);

  function fmt(t) {
    const d = new Date(t);
    const p = (n) => String(n).padStart(2, "0");
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  return (
    <Card className="gap-0 overflow-hidden pb-0">
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <Terminal className="size-4 text-muted-foreground" />
            Activity Log
          </CardTitle>
          <CardDescription>Live output from the proxy, Tailscale Funnel and setup.</CardDescription>
        </div>
        <CardAction>
          <Button variant="ghost" size="sm" onClick={onClear} disabled={!logs.length}>
            <Eraser />
            Clear
          </Button>
        </CardAction>
      </CardHeader>
      <div
        ref={boxRef}
        className="mt-4 h-[250px] overflow-y-auto border-t border-border/60 bg-black/45 font-mono text-[11.5px] leading-relaxed"
      >
        {logs.length === 0 ? (
          <div className="flex h-full items-center justify-center text-muted-foreground/70">
            No activity yet.
          </div>
        ) : (
          <div className="py-2">
            {logs.map((entry, i) => {
              const isError = /\b(error|failed|traceback|warn)\b/i.test(entry.line);
              return (
                <div
                  key={`${entry.t}-${i}`}
                  className="flex gap-2.5 px-4 py-[2px] hover:bg-white/[0.025]"
                >
                  <span className="shrink-0 select-none text-zinc-600">{fmt(entry.t)}</span>
                  <span
                    className={cn(
                      "w-11 shrink-0 select-none font-semibold uppercase tracking-wide text-[10px] leading-[1.7]",
                      SOURCE_STYLES[entry.source] || "text-muted-foreground"
                    )}
                  >
                    {entry.source}
                  </span>
                  <span
                    className={cn(
                      "min-w-0 break-words",
                      isError ? "text-red-300/90" : "text-zinc-300"
                    )}
                  >
                    {entry.line}
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </Card>
  );
}

/* ------------------------------ Checklist ------------------------------- */

export function ChecklistCard({ state, working, onSetup }) {
  const s = state;
  const funnelOk = s.tailscale.funnelOn && s.tailscale.funnelPointsHere;
  const items = [
    {
      label: "Python environment",
      ok: s.venvReady,
      warn: false,
      meta: s.venvReady ? ".venv ready" : "Missing — run Auto-Setup",
    },
    {
      label: "Tailscale",
      ok: s.tailscale.installed && s.tailscale.loggedIn,
      warn: s.tailscale.installed && !s.tailscale.loggedIn,
      meta: s.tailscale.installed
        ? s.tailscale.loggedIn
          ? `Connected as ${s.tailscale.dnsName || "tailnet node"}`
          : "Installed, but not logged in (run: tailscale up)"
        : "Not installed",
    },
    {
      label: "Public Funnel",
      ok: funnelOk,
      warn: s.tailscale.funnelOn && !funnelOk,
      meta: funnelOk
        ? `Forwarding https://${s.tailscale.dnsName} → :${s.ports.proxy}`
        : s.tailscale.funnelOn
          ? `Expected funnel to forward to :${s.ports.proxy}`
          : "Not active",
    },
    {
      label: "VS Code MCP server",
      ok: s.vscodeMcpRunning,
      warn: false,
      meta: s.vscodeMcpRunning
        ? `Listening on 127.0.0.1:${s.ports.vscode}`
        : "Use 'Open Folder in VS Code' — the extension needs a trusted folder",
    },
    {
      label: "Passphrase",
      ok: !!s.env.PASSPHRASE,
      warn: false,
      meta: s.env.PASSPHRASE ? "Configured in .env" : "Set a passphrase below",
    },
  ];

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <ListChecks className="size-4 text-muted-foreground" />
            Setup Checklist
          </CardTitle>
          <CardDescription>Everything needed for the bridge to work end to end.</CardDescription>
        </div>
        <CardAction>
          <Button size="sm" variant="secondary" onClick={onSetup} disabled={working}>
            <Sparkles />
            Run Auto-Setup
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="pt-3">
        <ul className="-mx-2 space-y-0.5">
          {items.map((item, idx) => {
            const Icon = item.ok ? CheckCircle2 : item.warn ? TriangleAlert : Circle;
            const tone = item.ok
              ? "text-emerald-400"
              : item.warn
                ? "text-amber-400"
                : "text-zinc-600";
            return (
              <li key={item.label}>
                <div className="flex items-start gap-3 rounded-lg px-2 py-2 transition-colors hover:bg-white/[0.025]">
                  <Icon className={cn("mt-0.5 size-4 shrink-0", tone)} />
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium leading-tight text-foreground/95">
                      {item.label}
                    </div>
                    <div className="mt-0.5 text-[11.5px] leading-snug text-muted-foreground">
                      {item.meta}
                    </div>
                  </div>
                </div>
                {idx < items.length - 1 ? (
                  <Separator className="mx-2 opacity-60" />
                ) : null}
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}

/* ------------------------------- Settings ------------------------------- */

export function SettingsCard({ env, setEnv, onSave, working }) {
  const [savedPulse, setSavedPulse] = useState(false);

  function update(key, value) {
    setEnv((prev) => ({ ...prev, [key]: value }));
  }

  async function handleSave() {
    if (!env.PASSPHRASE.trim()) {
      toast.error("Passphrase is required for OAuth approval");
      return;
    }
    if (env.PUBLIC_URL.trim() && !/^https?:\/\//i.test(env.PUBLIC_URL.trim())) {
      toast.error("Public URL must start with https://");
      return;
    }
    await onSave({
      PASSPHRASE: env.PASSPHRASE.trim(),
      GEMINI_API_KEY: env.GEMINI_API_KEY.trim(),
      VSCODE_TOKEN: env.VSCODE_TOKEN.trim(),
      PUBLIC_URL: env.PUBLIC_URL.trim(),
    });
    setSavedPulse(true);
    setTimeout(() => setSavedPulse(false), 3500);
  }

  function generate() {
    // Simple client-side passphrase generator; main process writes it on Save.
    const bytes = new Uint8Array(18);
    crypto.getRandomValues(bytes);
    let str = "";
    for (const b of bytes) str += String.fromCharCode(b);
    const pass = btoa(str).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    update("PASSPHRASE", pass);
    toast.message("New passphrase generated — click Save Settings");
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <Settings className="size-4 text-muted-foreground" />
            Settings
          </CardTitle>
          <CardDescription>Stored locally in .env — never committed.</CardDescription>
        </div>
        <CardAction>
          <Badge variant="muted" className="font-mono normal-case tracking-normal">
            .env
          </Badge>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <Label htmlFor="passphrase">
              OAuth Passphrase <span className="font-normal text-destructive">*</span>
            </Label>
          </div>
          <div className="flex gap-2">
            <Input
              id="passphrase"
              value={env.PASSPHRASE}
              onChange={(e) => update("PASSPHRASE", e.target.value)}
              placeholder="Passphrase for the Authorize page"
              className="font-mono"
              spellCheck={false}
              autoComplete="off"
            />
            <Button variant="outline" onClick={generate} type="button" className="shrink-0">
              <KeyRound />
              Generate
            </Button>
          </div>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="geminiKey" className="justify-between">
            <span>Gemini API Key</span>
            <span className="text-[10.5px] font-normal text-muted-foreground">
              optional · enables inspect_media
            </span>
          </Label>
          <Input
            id="geminiKey"
            type="password"
            value={env.GEMINI_API_KEY}
            onChange={(e) => update("GEMINI_API_KEY", e.target.value)}
            placeholder="Google AI Studio API key"
            className="font-mono"
            spellCheck={false}
            autoComplete="off"
          />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="vscodeToken" className="justify-between">
            <span>VS Code Auth Token</span>
            <span className="text-[10.5px] font-normal text-muted-foreground">
              optional · local MCP auth
            </span>
          </Label>
          <Input
            id="vscodeToken"
            type="password"
            value={env.VSCODE_TOKEN}
            onChange={(e) => update("VSCODE_TOKEN", e.target.value)}
            placeholder="Leave blank for no local auth"
            className="font-mono"
            spellCheck={false}
            autoComplete="off"
          />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="publicUrl" className="justify-between">
            <span>Public URL</span>
            <span className="text-[10.5px] font-normal text-muted-foreground">
              optional · auto-detected from Tailscale
            </span>
          </Label>
          <Input
            id="publicUrl"
            value={env.PUBLIC_URL}
            onChange={(e) => update("PUBLIC_URL", e.target.value)}
            placeholder="https://your-machine.your-tailnet.ts.net"
            className="font-mono"
            spellCheck={false}
            autoComplete="off"
          />
        </div>

        <Separator />

        <div className="space-y-2">
          <Button onClick={handleSave} disabled={working} className="w-full">
            <Save />
            Save Settings
          </Button>
          <p
            className={cn(
              "text-center text-[11px] transition-colors",
              savedPulse ? "text-emerald-300" : "text-muted-foreground"
            )}
          >
            {savedPulse
              ? "Saved — restart the proxy to apply changes."
              : "Changes are written to .env and take effect after a proxy restart."}
          </p>
        </div>
      </CardContent>
    </Card>
  );
}

/* -------------------------------- Guide --------------------------------- */

const STEPS = [
  "Start the proxy and make sure VS Code is open on your project folder.",
  "Open gemini.google.com → Settings → Connected Apps → Custom apps → Add a custom app.",
  "Paste the MCP URL above (with /mcp).",
  "Use any placeholder Client ID / Secret, e.g. vscode-mcp / vscode-mcp-secret.",
  "Enter your OAuth passphrase from Settings on the Authorize page and approve.",
  "In a chat, enable your custom app in the tools picker, then ask it to call get_workspace_folders.",
];

export function GuideCard() {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <Compass className="size-4 text-muted-foreground" />
            Connect to Gemini Web
          </CardTitle>
          <CardDescription>One-time setup per browser — takes about a minute.</CardDescription>
        </div>
        <CardAction>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => window.bridge.openGemini()}
          >
            Open
            <ArrowUpRight />
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent>
        <ol className="space-y-2.5">
          {STEPS.map((step, i) => (
            <li key={i} className="flex items-start gap-3 text-[13px] leading-relaxed text-muted-foreground">
              <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border border-border bg-secondary/70 text-[10.5px] font-semibold text-foreground/80">
                {i + 1}
              </span>
              <span className="text-foreground/80">{step}</span>
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}

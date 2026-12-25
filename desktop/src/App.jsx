import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import {
  Server,
  Code2,
  Globe,
  RefreshCw,
  ExternalLink,
  Loader2,
  Activity,
} from "lucide-react";
import { Toaster } from "./components/ui/sonner";
import {
  Tooltip,
  TooltipTrigger,
  TooltipContent,
  TooltipProvider,
} from "./components/ui/tooltip";
import { Button } from "./components/ui/button";
import { Badge } from "./components/ui/badge";
import { StatusCard, UrlHero } from "./components/StatusCard";
import {
  ControlsCard,
  LogPanel,
  ChecklistCard,
  SettingsCard,
  GuideCard,
} from "./components/Panels";

const EMPTY_ENV = { PASSPHRASE: "", GEMINI_API_KEY: "", VSCODE_TOKEN: "", PUBLIC_URL: "" };

export default function App() {
  const [state, setState] = useState(null);
  const [logs, setLogs] = useState([]);
  const [env, setEnv] = useState(EMPTY_ENV);
  const [busy, setBusy] = useState(false);
  const envFilled = useRef(false);
  const aliveRef = useRef(false);
  const unsubRef = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const s = await window.bridge.getState();
      if (!aliveRef.current) return null;
      setState(s);
      if (!envFilled.current) {
        envFilled.current = true;
        setEnv({ ...EMPTY_ENV, ...s.env });
      }
      return s;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    let timer = null;

    (async () => {
      const s = await window.bridge.getState();
      if (!aliveRef.current) return;
      setState(s);
      if (!envFilled.current) {
        envFilled.current = true;
        setEnv({ ...EMPTY_ENV, ...s.env });
      }
      setLogs(Array.isArray(s.logs) ? s.logs : []);
      unsubRef.current = window.bridge.onLog((entry) => {
        setLogs((prev) => [...prev.slice(-599), entry]);
      });
      timer = setInterval(refresh, 2000);
    })();

    return () => {
      aliveRef.current = false;
      if (timer) clearInterval(timer);
      if (unsubRef.current) unsubRef.current();
    };
  }, [refresh]);

  async function runAction(fn) {
    setBusy(true);
    try {
      const res = await fn();
      if (res && res.message) {
        if (res.ok === false) toast.error(res.message);
        else toast.success(res.message);
      }
      await refresh();
      return res;
    } catch (err) {
      toast.error(err?.message || String(err));
    } finally {
      setBusy(false);
      await refresh();
    }
  }

  async function handleRefresh() {
    const s = await refresh();
    if (s) toast.success("Status refreshed");
  }

  async function handleOpenFolder() {
    try {
      const res = await window.bridge.openFolder();
      if (res?.ok) toast.success(`Opening ${res.folder} in VS Code`);
    } catch (err) {
      toast.error(err?.message || String(err));
    }
  }

  async function handleSaveEnv(values) {
    setBusy(true);
    try {
      await window.bridge.saveEnv(values);
      setEnv(values);
      toast.success("Settings saved to .env");
      await refresh();
    } catch (err) {
      toast.error(err?.message || String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleClearLogs() {
    await window.bridge.clearLogs();
    setLogs([]);
    toast.success("Activity log cleared");
  }

  if (!state) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-muted-foreground">
        <Loader2 className="size-6 animate-spin text-primary" />
        <span className="text-sm">Connecting to the bridge…</span>
      </div>
    );
  }

  const s = state;
  const working = busy || !!s.operation;
  const funnelOk = s.tailscale.funnelOn && s.tailscale.funnelPointsHere;
  const allOnline = s.proxyRunning && s.vscodeMcpRunning && funnelOk;
  const anyOnline = s.proxyRunning || s.vscodeMcpRunning;

  const proxyTone = s.proxyRunning ? "up" : s.proxyLaunching ? "warn" : "down";
  const proxyValue = s.proxyRunning
    ? s.proxyOwned
      ? "Running"
      : "Running (external)"
    : s.proxyLaunching
      ? "Starting…"
      : "Stopped";
  const proxyMeta = s.proxyLaunching
    ? `127.0.0.1:${s.ports.proxy} · waiting for VS Code MCP`
    : `127.0.0.1:${s.ports.proxy}`;

  const vscodeTone = s.vscodeMcpRunning ? "up" : "down";
  const vscodeValue = s.vscodeMcpRunning ? "Connected" : "Not running";
  const vscodeMeta = s.vscodeMcpRunning
    ? `127.0.0.1:${s.ports.vscode} · extension active`
    : `Open a project folder in VS Code (port ${s.ports.vscode})`;

  let funnelTone = "down";
  let funnelValue = "Off";
  let funnelMeta = "Not exposed publicly";
  if (funnelOk) {
    funnelTone = "up";
    funnelValue = "Public";
    funnelMeta = s.publicUrl || s.tailscale.dnsName;
  } else if (s.tailscale.funnelOn) {
    funnelTone = "warn";
    funnelValue = "On (wrong port)";
    funnelMeta = `Expected funnel to forward to :${s.ports.proxy}`;
  } else if (!s.tailscale.installed) {
    funnelValue = "Tailscale missing";
    funnelMeta = "Install Tailscale to expose the bridge";
  } else if (!s.tailscale.loggedIn) {
    funnelValue = "Not logged in";
    funnelMeta = "Run: tailscale up";
  }

  return (
    <TooltipProvider>
      <div className="flex min-h-full flex-col">
        {/* Header */}
        <header className="sticky top-0 z-30 border-b border-border/70 bg-background/80 backdrop-blur-md">
          <div className="mx-auto flex h-16 w-full max-w-[1240px] items-center justify-between gap-4 px-6">
            <div className="flex min-w-0 items-center gap-3">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-primary/25 bg-primary/12 text-primary">
                <Code2 className="size-5" />
              </div>
              <div className="min-w-0">
                <h1 className="truncate text-[15px] font-semibold leading-tight tracking-tight">
                  VS Code MCP Bridge
                </h1>
                <p className="truncate text-xs text-muted-foreground">
                  Gemini Web ↔ local VS Code workspace
                </p>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Badge variant={allOnline ? "success" : anyOnline ? "warning" : "muted"}>
                <Activity className="size-3" />
                {allOnline ? "Bridge online" : anyOnline ? "Partially online" : "Offline"}
              </Badge>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    onClick={handleRefresh}
                    aria-label="Refresh status"
                  >
                    <RefreshCw />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Refresh status</TooltipContent>
              </Tooltip>
              <Button size="sm" variant="outline" onClick={() => window.bridge.openGemini()}>
                <ExternalLink />
                Open Gemini
              </Button>
            </div>
          </div>
        </header>

        {/* Content */}
        <main className="mx-auto w-full max-w-[1240px] flex-1 space-y-5 px-6 py-6">
          <UrlHero state={s} />

          <section className="grid gap-4 md:grid-cols-3">
            <StatusCard
              icon={Server}
              label="Local Proxy"
              value={proxyValue}
              meta={proxyMeta}
              tone={proxyTone}
            />
            <StatusCard
              icon={Code2}
              label="VS Code MCP"
              value={vscodeValue}
              meta={vscodeMeta}
              tone={vscodeTone}
            />
            <StatusCard
              icon={Globe}
              label="Tailscale Funnel"
              value={funnelValue}
              meta={funnelMeta}
              tone={funnelTone}
            />
          </section>

          <div className="grid items-start gap-5 lg:grid-cols-12">
            <div className="space-y-5 lg:col-span-7">
              <ControlsCard
                state={s}
                working={working}
                onStart={() => runAction(() => window.bridge.startProxy())}
                onStop={() => runAction(() => window.bridge.stopProxy())}
                onRestart={() => runAction(() => window.bridge.restartProxy())}
                onOpenFolder={handleOpenFolder}
                onEnableFunnel={() => runAction(() => window.bridge.enableFunnel())}
                onDisableFunnel={() => runAction(() => window.bridge.disableFunnel())}
              />
              <LogPanel logs={logs} onClear={handleClearLogs} />
              <GuideCard />
            </div>

            <div className="space-y-5 lg:col-span-5">
              <ChecklistCard
                state={s}
                working={working}
                onSetup={() => runAction(() => window.bridge.runSetup())}
              />
              <SettingsCard
                env={env}
                setEnv={setEnv}
                onSave={handleSaveEnv}
                working={working}
              />
            </div>
          </div>

          <footer className="pt-1 text-center text-[11px] text-muted-foreground/70">
            Proxy runs locally on 127.0.0.1:{s.ports.proxy} · Closing this window stops the proxy and turns off the Funnel.
          </footer>
        </main>
      </div>
      <Toaster />
    </TooltipProvider>
  );
}

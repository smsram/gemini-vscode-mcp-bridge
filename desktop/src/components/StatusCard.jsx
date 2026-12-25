import { useState } from "react";
import { Copy, Check, ExternalLink, Globe, Layers } from "lucide-react";
import { Button } from "./ui/button";
import { Badge } from "./ui/badge";
import { Card } from "./ui/card";
import { cn } from "@/lib/utils";
import { toast } from "sonner";

export function StatusCard({ icon: Icon, label, value, meta, tone = "down" }) {
  const toneStyles = {
    up: {
      box: "bg-emerald-500/10 border-emerald-500/20 text-emerald-300",
      dot: "bg-emerald-400 text-emerald-400",
      value: "text-emerald-100",
      badge: "success",
    },
    warn: {
      box: "bg-amber-500/10 border-amber-500/20 text-amber-300",
      dot: "bg-amber-400 text-amber-400",
      value: "text-amber-100",
      badge: "warning",
    },
    down: {
      box: "bg-secondary/70 border-border text-muted-foreground",
      dot: "bg-zinc-500 text-zinc-500",
      value: "text-foreground",
      badge: "muted",
    },
  };
  const t = toneStyles[tone] || toneStyles.down;

  return (
    <Card className="gap-0 py-4">
      <div className="flex items-start gap-3.5 px-4">
        <div
          className={cn(
            "flex size-9 shrink-0 items-center justify-center rounded-lg border",
            t.box
          )}
        >
          <Icon className="size-4.5" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              {label}
            </span>
            <Badge variant={t.badge}>
              <span
                className={cn(
                  "size-1.5 rounded-full",
                  t.dot,
                  tone === "up" && "live-dot"
                )}
              />
              {tone === "up" ? "Online" : tone === "warn" ? "Pending" : "Offline"}
            </Badge>
          </div>
          <div className={cn("mt-1.5 text-lg font-semibold tracking-tight", t.value)}>
            {value}
          </div>
          <div className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground">
            {meta}
          </div>
        </div>
      </div>
    </Card>
  );
}

export function UrlHero({ state }) {
  const [copied, setCopied] = useState(false);
  const url = state?.mcpUrl || "";
  const ready =
    state &&
    state.proxyRunning &&
    state.vscodeMcpRunning &&
    state.tailscale.funnelOn &&
    state.tailscale.funnelPointsHere;

  async function copy() {
    if (!url) return;
    await window.bridge.copyText(url);
    setCopied(true);
    toast.success("MCP URL copied to clipboard");
    setTimeout(() => setCopied(false), 1800);
  }

  return (
    <Card className="gap-0 overflow-hidden border-primary/15 bg-gradient-to-br from-primary/[0.08] via-card to-card py-5">
      <div className="flex flex-col gap-4 px-5 lg:flex-row lg:items-center lg:justify-between">
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex items-center gap-2">
            <Layers className="size-3.5 text-primary" />
            <span className="text-[11px] font-semibold uppercase tracking-[0.14em] text-primary/90">
              Gemini Web MCP URL
            </span>
            <Badge variant={ready ? "success" : "muted"}>
              {ready ? "Live" : url ? "Waiting" : "Not available"}
            </Badge>
          </div>
          {url ? (
            <div className="select-all break-all font-mono text-[17px] font-medium tracking-tight text-foreground">
              {url}
            </div>
          ) : (
            <div className="text-sm text-muted-foreground">
              Start the proxy and enable the Tailscale Funnel to get your URL.
            </div>
          )}
          <p className="text-xs text-muted-foreground">
            Gemini Web → Settings → Connected Apps → Custom apps → Add a custom app.
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={copy} disabled={!url}>
            {copied ? (
              <Check className="text-emerald-300" />
            ) : (
              <Copy />
            )}
            {copied ? "Copied" : "Copy URL"}
          </Button>
          <Button size="sm" onClick={() => window.bridge.openGemini()}>
            <ExternalLink />
            Open Gemini
          </Button>
        </div>
      </div>
    </Card>
  );
}

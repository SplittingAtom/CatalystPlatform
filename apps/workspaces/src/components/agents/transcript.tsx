"use client";

import { AlertTriangle, CheckCircle2, Clock, ShieldAlert, Wrench, XCircle } from "lucide-react";
import type { Entry } from "@/lib/turn-reducer";

function short(value: unknown, max = 400): string {
  const text = typeof value === "string" ? value : JSON.stringify(value ?? null, null, 0) ?? "";
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

const APPROVAL_BADGE: Record<string, { text: string; icon: typeof Clock; cls: string }> = {
  pending: { text: "awaiting approval", icon: Clock, cls: "text-status-warning" },
  allowed: { text: "approved", icon: CheckCircle2, cls: "text-status-success" },
  denied: { text: "denied", icon: XCircle, cls: "text-status-error" },
  expired: { text: "expired · denied", icon: XCircle, cls: "text-status-error" },
};

/** Renders the transcript entries (live or from the record). Approval cards
 * are read-only here; the Thread ticket (0c3c9b67) adds allow/deny/remember. */
export function Transcript({ entries }: { entries: Entry[] }) {
  if (entries.length === 0) return null;
  return (
    <ol className="space-y-3" data-testid="transcript">
      {entries.map((e) => (
        <li key={`${e.kind}:${e.id}`}>{render(e)}</li>
      ))}
    </ol>
  );
}

function render(e: Entry) {
  switch (e.kind) {
    case "user":
      return (
        <div className="ml-auto max-w-[80%] rounded-lg bg-primary/10 px-3 py-2 text-sm whitespace-pre-wrap" data-role="user">{e.text}</div>
      );
    case "assistant":
      return (
        <div className="max-w-[90%] rounded-lg border bg-card px-3 py-2 text-sm whitespace-pre-wrap" data-role="assistant">
          {e.text}
          {e.truncated && <p className="mt-1 text-xs text-muted-foreground">Long output stored as a blob{e.blobRef ? ` (${e.blobRef})` : ""}.</p>}
        </div>
      );
    case "tool":
      return (
        <details className="rounded-md border bg-muted/40 px-3 py-1.5 text-xs" data-role="tool">
          <summary className="flex cursor-pointer items-center gap-2">
            <Wrench className="h-3.5 w-3.5 text-muted-foreground" />
            <code className="font-medium">{e.tool}</code>
            <span className="text-muted-foreground">{e.done ? (e.isError ? "failed" : "done") : "running…"}</span>
          </summary>
          <pre className="mt-1 overflow-x-auto whitespace-pre-wrap">{short(e.args)}</pre>
          {e.done && <pre className={`mt-1 overflow-x-auto whitespace-pre-wrap ${e.isError ? "text-status-error" : ""}`}>{short(e.result)}</pre>}
        </details>
      );
    case "approval": {
      const badge = APPROVAL_BADGE[e.status] ?? APPROVAL_BADGE.pending;
      const Icon = badge.icon;
      return (
        <div className="rounded-md border border-status-warning/40 bg-card px-3 py-2 text-xs" data-role="approval" data-status={e.status}>
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-3.5 w-3.5 text-status-warning" />
            <span>Approval for <code className="font-medium">{e.tool}</code></span>
            <span className={`ml-auto inline-flex items-center gap-1 ${badge.cls}`}><Icon className="h-3.5 w-3.5" />{badge.text}</span>
          </div>
          {e.reason && <p className="mt-1 text-muted-foreground">{e.reason}</p>}
          <pre className="mt-1 overflow-x-auto whitespace-pre-wrap">{short(e.args)}</pre>
          {e.status === "pending" && e.expiresAt && <p className="mt-1 text-muted-foreground">Expires {e.expiresAt}</p>}
        </div>
      );
    }
    case "system":
      return (
        <p className={`flex items-center gap-1.5 text-xs ${e.level === "error" ? "text-status-error" : "text-muted-foreground"}`} data-role="system">
          {e.level === "error" && <AlertTriangle className="h-3.5 w-3.5" />}
          {e.text}
        </p>
      );
    case "turn":
      return (
        <p className="text-[11px] text-muted-foreground" data-role="turn">
          turn {e.status}
          {e.usage && typeof e.usage.tokens_in === "number" ? ` · ${e.usage.tokens_in}→${e.usage.tokens_out ?? 0} tokens` : ""}
          {e.error ? ` · ${e.error}` : ""}
        </p>
      );
  }
}

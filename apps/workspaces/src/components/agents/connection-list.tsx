"use client";

import { KeyRound, Link2, RefreshCw, Trash2, Unplug } from "lucide-react";
import { connectionBadge, type McpRegistration } from "@/lib/agents";

export interface ConnectionListProps {
  registrations: McpRegistration[];
  enabledIds: string[];
  busy: boolean;
  canManage: (r: McpRegistration) => boolean;
  onConnect: (r: McpRegistration) => void;
  onToggle: (r: McpRegistration, on: boolean) => void;
  onRecheck: (r: McpRegistration) => void;
  onRevoke: (r: McpRegistration) => void;
  onDelete: (r: McpRegistration) => void;
  onReview: (r: McpRegistration) => void;
}

const TONE = { success: "text-status-success", warning: "text-status-warning", error: "text-status-error", neutral: "text-muted-foreground" } as const;

/** Registered MCP servers (workspace + personal) with the caller's own connection state (D7). */
export function ConnectionList({ registrations, enabledIds, busy, canManage, onConnect, onToggle, onRecheck, onRevoke, onDelete, onReview }: ConnectionListProps) {
  if (registrations.length === 0) return <p className="text-sm text-muted-foreground" data-testid="connection-list">No MCP servers registered yet.</p>;
  return (
    <ul className="space-y-2" data-testid="connection-list">
      {registrations.map((r) => {
        const c = r.connection;
        const badge = connectionBadge(c);
        const enabled = Boolean(c && enabledIds.includes(c.id));
        return (
          <li key={r.id} className="rounded-md border bg-card p-3" data-testid={`mcp-${r.scope}`} data-name={r.name} data-status={c?.status ?? "none"}>
            <div className="flex items-center gap-2">
              <label className="inline-flex items-center gap-2 text-sm font-medium">
                <input type="checkbox" checked={enabled} disabled={busy || !c || !c.consented_tools_hash} aria-label={`Enable ${r.name}`} onChange={(e) => onToggle(r, e.target.checked)} />
                {r.name}
              </label>
              <span className="ml-auto text-[10px] uppercase tracking-wider text-muted-foreground">{r.scope === "workspace" ? "shared" : "mine"} · {r.auth_kind === "api_key" ? "api key" : r.auth_kind}</span>
              {!c && <button type="button" disabled={busy} onClick={() => onConnect(r)} aria-label={`Connect ${r.name}`} className="inline-flex items-center gap-1 rounded-md bg-primary px-2 py-0.5 text-xs font-medium text-primary-foreground">{r.auth_kind === "api_key" ? <KeyRound className="h-3 w-3" /> : <Link2 className="h-3 w-3" />} Connect</button>}
              {c && (!c.consented_tools_hash || c.status === "needs_reconsent") && <button type="button" disabled={busy} onClick={() => onReview(r)} aria-label={`Review tools of ${r.name}`} className="rounded-md border px-2 py-0.5 text-xs">Review tools</button>}
              {c && <button type="button" disabled={busy} onClick={() => onRecheck(r)} aria-label={`Recheck ${r.name}`} title="Re-read the server's tool list" className="rounded p-0.5 hover:bg-secondary"><RefreshCw className="h-3.5 w-3.5" /></button>}
              {c && <button type="button" disabled={busy} onClick={() => onRevoke(r)} aria-label={`Disconnect ${r.name}`} className="rounded p-0.5 hover:bg-secondary"><Unplug className="h-3.5 w-3.5" /></button>}
              {canManage(r) && <button type="button" disabled={busy} onClick={() => onDelete(r)} aria-label={`Remove ${r.name}`} className="rounded p-0.5 hover:bg-secondary"><Trash2 className="h-3.5 w-3.5" /></button>}
            </div>
            <p className="mt-1 truncate text-xs text-muted-foreground" title={r.url}>{r.url}</p>
            <p className={`mt-1 text-[11px] ${TONE[badge.tone]}`} data-testid="connection-badge">{badge.label}{r.tool_count ? ` · ${r.tool_count} tools offered` : ""}</p>
          </li>
        );
      })}
    </ul>
  );
}

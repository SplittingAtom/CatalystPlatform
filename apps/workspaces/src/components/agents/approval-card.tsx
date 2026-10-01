"use client";

import { useState } from "react";
import { CheckCircle2, Clock, ShieldAlert, XCircle } from "lucide-react";
import type { ToolCallMessagePartProps } from "@assistant-ui/react";
import type { ApprovalArgs } from "@/lib/thread-model";

export type ApprovalDecision = { decision: "allow" | "deny"; remember?: { scope: "user" } };
export type ApprovalResponder = (approval: ApprovalArgs, decision: ApprovalDecision) => Promise<void>;

const BADGE: Record<string, { text: string; icon: typeof Clock; cls: string }> = {
  pending: { text: "awaiting your approval", icon: Clock, cls: "text-status-warning" },
  allowed: { text: "approved", icon: CheckCircle2, cls: "text-status-success" },
  denied: { text: "denied", icon: XCircle, cls: "text-status-error" },
  expired: { text: "expired · denied", icon: XCircle, cls: "text-status-error" },
};

function riskLabel(risk: Record<string, unknown> | undefined): string {
  if (!risk) return "";
  const flags = [
    risk.readOnly === true || risk.readOnlyHint === true ? "read-only" : null,
    risk.destructive === true || risk.destructiveHint === true ? "destructive" : null,
    risk.openWorld === true || risk.openWorldHint === true ? "open-world" : null,
    risk.missingAnnotations === true ? "no annotations" : null,
  ].filter(Boolean);
  return flags.join(" · ");
}

/** Inline approval card (D9): the pod is parked on this call until the user
 * answers (or the TTL expires). Answers go to POST /responses; the live
 * stream then continues and the card re-renders with the outcome. */
export function makeApprovalCard(respond: ApprovalResponder) {
  return function ApprovalCard({ args }: ToolCallMessagePartProps<ApprovalArgs>) {
    const a = args;
    const [busy, setBusy] = useState(false);
    const [remember, setRemember] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const badge = BADGE[a.status] ?? BADGE.pending;
    const Icon = badge.icon;
    const pending = a.status === "pending";
    const risk = riskLabel(a.risk);

    const answer = async (decision: "allow" | "deny") => {
      setBusy(true);
      setError(null);
      try {
        await respond(a, { decision, ...(decision === "allow" && remember ? { remember: { scope: "user" } } : {}) });
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    };

    return (
      <div className="my-1 rounded-md border border-status-warning/40 bg-card px-3 py-2 text-xs" data-role="approval" data-status={a.status}>
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-3.5 w-3.5 text-status-warning" />
          <span>Approval for <code className="font-medium">{a.tool}</code></span>
          {risk && <span className="rounded bg-muted px-1 text-[10px] uppercase tracking-wider text-muted-foreground">{risk}</span>}
          <span className={`ml-auto inline-flex items-center gap-1 ${badge.cls}`}><Icon className="h-3.5 w-3.5" />{badge.text}</span>
        </div>
        {a.reason && <p className="mt-1 text-muted-foreground">{a.reason}</p>}
        <pre className="mt-1 overflow-x-auto whitespace-pre-wrap">{JSON.stringify(a.args ?? null, null, 1)}</pre>
        {pending && (
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <button type="button" disabled={busy} onClick={() => answer("allow")}
              className="rounded-md bg-primary px-2.5 py-1 font-medium text-primary-foreground disabled:opacity-50">Allow</button>
            <button type="button" disabled={busy} onClick={() => answer("deny")}
              className="rounded-md border px-2.5 py-1 font-medium hover:bg-muted disabled:opacity-50">Deny</button>
            <label className="ml-1 inline-flex items-center gap-1 text-muted-foreground">
              <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
              approve and remember <span className="text-[10px] uppercase tracking-wider">(me · this workspace)</span>
            </label>
            {a.expires_at && <span className="ml-auto text-muted-foreground">expires {a.expires_at}</span>}
          </div>
        )}
        {a.status === "allowed" && a.decision && <p className="mt-1 text-muted-foreground">decision recorded: {a.decision}</p>}
        {a.message && <p className="mt-1 text-muted-foreground">{a.message}</p>}
        {error && <p className="mt-1 text-status-error">{error}</p>}
      </div>
    );
  };
}

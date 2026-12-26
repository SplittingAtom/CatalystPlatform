"use client";

import { useCallback, useEffect, useState } from "react";
import { X, Bot, Send, Coins, Activity } from "lucide-react";
import { DIALOG_OVERLAY, DIALOG_SURFACE, cn, StatusDot, useToast } from "@catalyst/ui";
import {
  getAgentRuns, invokeAgent,
  type AgentInvokeResult, type AgentRun,
} from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";

const RUN_DOT: Record<string, "success" | "warning" | "error" | "neutral"> = {
  completed: "success", running: "warning", queued: "warning",
  failed: "error", timeout: "error",
};

/** Agent console (v1.4 D12/D15/D16): invoke the agent through the platform choke
 * point, see the result, a runs history with token accounting, and the monthly
 * token budget. Tokens only — never dollars. */
export function AgentConsoleModal({ workload, onClose, onError }:
  { workload: Workload; onClose: () => void; onError: (m: string) => void }) {
  const [input, setInput] = useState("Who are the top 3 career home run leaders?");
  const [result, setResult] = useState<AgentInvokeResult | null>(null);
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [budget, setBudget] = useState<{ used: number; quota: number | null; always_on: boolean }>(
    { used: 0, quota: null, always_on: false });
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const load = useCallback(() => {
    getAgentRuns(workload.id)
      .then((d) => { setRuns(d.runs); setBudget({ used: d.month_tokens, quota: d.token_quota_monthly, always_on: d.always_on }); })
      .catch(() => {});
  }, [workload.id]);
  useEffect(() => { load(); const t = setInterval(load, 6000); return () => clearInterval(t); }, [load]);

  const run = async () => {
    if (!input.trim()) return;
    setBusy(true); setResult(null);
    try { const r = await invokeAgent(workload.id, { input: input.trim() }); setResult(r); load(); }
    catch (e) { onError((e as Error).message); toast.error((e as Error).message); }
    finally { setBusy(false); }
  };

  return (
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-2xl max-h-[85vh] overflow-auto")}>
        <div className="flex items-center gap-2 p-3 border-b">
          <Bot className="h-4 w-4 text-primary" />
          <span className="font-semibold">Agent — {workload.name}</span>
          <span className="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
            <Coins className="h-3.5 w-3.5" />
            {budget.used.toLocaleString()}{budget.quota ? ` / ${budget.quota.toLocaleString()}` : ""} tokens this month
            {budget.always_on && <span className="ml-1 text-[10px] rounded-full border px-1.5">always-on</span>}
          </span>
          <button onClick={onClose} className="p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <div className="p-4 space-y-4 text-sm">
          {/* Invoke */}
          <div>
            <span className="text-xs uppercase tracking-wide text-muted-foreground">Invoke</span>
            <div className="flex items-center gap-2 mt-1">
              <input value={input} onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && run()}
                placeholder="Ask the agent…"
                className="flex-1 rounded-md border bg-background px-3 py-1.5 text-sm" />
              <button onClick={run} disabled={busy || !input.trim()}
                className="inline-flex items-center gap-1 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium disabled:opacity-50">
                <Send className="h-4 w-4" /> {busy ? "Running…" : "Send"}
              </button>
            </div>
            {result && (
              <div className="mt-2 rounded-md border p-3 space-y-2">
                <p className="whitespace-pre-wrap">{result.output || result.message?.content}</p>
                {result.sql && <pre className="rounded border bg-background/60 p-2 text-[11px] overflow-auto">{result.sql}</pre>}
                <p className="text-xs text-muted-foreground">
                  {typeof result.row_count === "number" ? `${result.row_count} rows · ` : ""}
                  {(result.tokens_in ?? 0) + (result.tokens_out ?? 0)} tokens
                </p>
              </div>
            )}
          </div>

          {/* Runs */}
          <div>
            <span className="text-xs uppercase tracking-wide text-muted-foreground flex items-center gap-1">
              <Activity className="h-3.5 w-3.5" /> Recent runs
            </span>
            {runs.length === 0 ? (
              <p className="text-xs text-muted-foreground mt-1">No runs yet — send a request above.</p>
            ) : (
              <ul className="mt-1 space-y-1">
                {runs.slice(0, 10).map((r) => (
                  <li key={r.id} className="flex items-center gap-2 text-xs">
                    <StatusDot status={RUN_DOT[r.status] ?? "neutral"} />
                    <span>{r.kind}</span>
                    <span className="text-muted-foreground">{r.status}</span>
                    <span className="text-muted-foreground">{r.tokens_in + r.tokens_out} tok</span>
                    {typeof r.duration_ms === "number" && <span className="text-muted-foreground">{r.duration_ms} ms</span>}
                    {r.transcript_key && <span className="text-[10px] rounded border px-1 text-muted-foreground" title={r.transcript_key}>transcript</span>}
                    <span className="ml-auto text-muted-foreground">{r.started_at ? new Date(r.started_at).toLocaleTimeString() : ""}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

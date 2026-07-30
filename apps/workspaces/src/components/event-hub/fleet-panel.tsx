"use client";

/** Fleet & Budget: awake agent Runtimes at a glance, plus per-Reaction spend
 * and dead-man status so operators can spot a runaway reaction immediately. */

import { useCallback, useState } from "react";
import { AlertOctagon, Bot, Coins, Timer } from "lucide-react";
import { EmptyState, StatusDot, useToast } from "@catalyst/ui";
import type { StatusDotStatus } from "@catalyst/ui";
import { getAllWorkloads } from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";
import { usePolling } from "@/lib/use-polling";
import { ageFrom } from "@/lib/age";
import {
  listReactions, reactionUsage,
  type Reaction, type ReactionStatus, type ReactionUsage,
} from "@/lib/reactions";

const AWAKE = new Set(["ready", "starting", "provisioning", "pending"]);

function workloadDot(status: string): StatusDotStatus {
  if (status === "ready") return "success";
  if (status === "error") return "error";
  if (status === "stopped") return "neutral";
  return "warning";
}

function reactionDot(status: ReactionStatus): StatusDotStatus {
  if (status === "armed") return "success";
  if (status === "tripped") return "error";
  if (status === "disarmed") return "neutral";
  return "warning"; // draft
}

export function FleetPanel() {
  const toast = useToast();
  const [instances, setWorkloads] = useState<Workload[] | null>(null);
  const [reactions, setReactions] = useState<Reaction[] | null>(null);
  const [usage, setUsage] = useState<Record<string, ReactionUsage>>({});

  const loadWorkloads = useCallback(() => {
    getAllWorkloads().then((r) => setWorkloads(toWorkloads(r))).catch((e) => toast.error((e as Error).message));
  }, [toast]);
  usePolling(loadWorkloads, 8000);

  const loadReactions = useCallback(async () => {
    try {
      const rs = await listReactions();
      setReactions(rs);
      const targets = rs.filter((r) => r.status === "armed" || r.status === "tripped");
      const results = await Promise.all(targets.map((r) => reactionUsage(r.id).catch(() => null)));
      const nextUsage: Record<string, ReactionUsage> = {};
      results.forEach((u, i) => { if (u) nextUsage[targets[i].id] = u; });
      setUsage(nextUsage);
    } catch (e) {
      toast.error((e as Error).message);
    }
  }, [toast]);
  usePolling(loadReactions, 8000);

  const agents = (instances ?? []).filter((i) => i.type === "agent");
  const awakeAgents = agents.filter((i) => AWAKE.has(i.status));

  return (
    <div className="space-y-6">
      <section className="space-y-2">
        <h2 className="text-sm font-medium text-muted-foreground">Awake agent Runtimes</h2>
        <div className="rounded-lg border bg-card overflow-hidden">
          {instances === null ? (
            <p className="text-sm text-muted-foreground p-3">Loading…</p>
          ) : awakeAgents.length === 0 ? (
            <EmptyState icon={<Bot />} title="No agents awake right now"
              description="Agent Runtimes spawned by armed reactions will show up here while they run." />
          ) : (
            <ul className="divide-y">
              {awakeAgents.map((i) => (
                <li key={i.id} className="flex items-center gap-2 px-3 py-2 text-sm">
                  <StatusDot status={workloadDot(i.status)} pulse={i.status === "ready"} label={i.status} />
                  <span className="font-medium">{i.name}</span>
                  <span className="text-xs text-muted-foreground font-mono">{i.slug}</span>
                  <span className="text-xs rounded-full border px-1.5 py-0.5 text-muted-foreground">{i.status}</span>
                  {i.createdAt && (
                    <span className="ml-auto text-xs text-muted-foreground" title={i.createdAt}>
                      up {ageFrom(i.createdAt)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-medium text-muted-foreground">Per-Reaction budget</h2>
        <div className="rounded-lg border bg-card overflow-hidden">
          {reactions === null ? (
            <p className="text-sm text-muted-foreground p-3">Loading…</p>
          ) : reactions.length === 0 ? (
            <EmptyState icon={<Coins />} title="No reactions to budget yet"
              description="Create a reaction in the Reactions tab to start tracking its spend." />
          ) : (
            <ul className="divide-y">
              {reactions.map((r) => {
                const u = usage[r.id];
                const budget = r.guardrails.budget_tokens;
                const totalTokens = u?.total_tokens.total_tokens ?? 0;
                const pct = budget ? Math.min(100, (totalTokens / budget) * 100) : null;
                return (
                  <li key={r.id} className="px-3 py-2.5 text-sm space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusDot status={reactionDot(r.status)} label={r.status} />
                      <span className="font-medium">{r.name}</span>
                      <span className="text-xs text-muted-foreground">{r.spawn_count} spawns</span>
                      {u && (
                        <>
                          <span className="text-xs text-muted-foreground inline-flex items-center gap-1">
                            <Bot className="h-3 w-3" /> {u.runtime_count} runtime{u.runtime_count === 1 ? "" : "s"}
                          </span>
                          <span className="text-xs text-muted-foreground inline-flex items-center gap-1">
                            <Timer className="h-3 w-3" /> {u.total_runtime_minutes.toFixed(1)}m
                          </span>
                          <span className="text-xs text-muted-foreground inline-flex items-center gap-1">
                            <Coins className="h-3 w-3" /> {totalTokens.toLocaleString()} tokens
                          </span>
                        </>
                      )}
                    </div>
                    {pct !== null && (
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 flex-1 rounded-full bg-secondary overflow-hidden">
                          <div
                            className={`h-full ${pct >= 100 ? "bg-status-error" : pct >= 80 ? "bg-status-warning" : "bg-primary"}`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <span className="text-xs text-muted-foreground tabular-nums">
                          {totalTokens.toLocaleString()} / {budget?.toLocaleString()}
                        </span>
                      </div>
                    )}
                    {r.status === "tripped" && (
                      <p className="flex items-center gap-1.5 text-xs text-status-error font-medium">
                        <AlertOctagon className="h-3 w-3" /> DEAD-MAN TRIPPED: {r.disarmed_reason || "guardrail exceeded"}
                      </p>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}

"use client";

import { useEffect, useState } from "react";
import { Gauge, Cpu, MemoryStick } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@catalyst/ui";
import { getWorkspaceRollup, type WorkspaceRollup } from "@/lib/api";

function Bar({ used, total }: { used: number; total: number }) {
  const pct = total > 0 ? Math.min(100, (used / total) * 100) : 0;
  const danger = pct >= 90;
  return (
    <div className="h-2 rounded-full bg-secondary overflow-hidden">
      <div className={"h-full rounded-full " + (danger ? "bg-status-error" : "bg-primary")}
        style={{ width: `${pct}%` }} />
    </div>
  );
}

/** Workspace-level metrics: aggregate CPU/memory usage vs the Runtimes'
 * ResourceQuota, and the top Runtimes by CPU. Sourced from the workspace_rollup
 * named query (browser → /bff only). */
export function WorkspaceMetrics({ org }: { org: string }) {
  const [r, setR] = useState<WorkspaceRollup | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const load = () =>
      getWorkspaceRollup(org)
        .then((d) => { if (active) { setR(d); setErr(null); } })
        .catch((e) => { if (active) setErr((e as Error).message); });
    load();
    const id = setInterval(load, 10000);
    return () => { active = false; clearInterval(id); };
  }, [org]);

  // 403 = no Runtimes in this Workspace yet; render nothing rather than an error.
  if (err) return null;

  const memUsedGiB = r ? r.memory_bytes / 2 ** 30 : 0;
  const memQuotaGiB = r ? r.quota.memory_bytes / 2 ** 30 : 0;

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2 text-lg">
          <Gauge className="h-5 w-5 text-primary" /> Metrics
          {r && <span className="text-xs font-normal text-muted-foreground">· {r.runtime_count} Runtime{r.runtime_count === 1 ? "" : "s"}</span>}
        </CardTitle>
      </CardHeader>
      <CardContent>
        {!r ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <div className="flex items-center gap-2 text-sm mb-1">
                <Cpu className="h-4 w-4 text-muted-foreground" /> CPU
                <span className="ml-auto text-xs text-muted-foreground">
                  {r.cpu_cores.toFixed(2)} / {r.quota.cpu_cores || "∞"} cores
                </span>
              </div>
              <Bar used={r.cpu_cores} total={r.quota.cpu_cores} />
            </div>
            <div>
              <div className="flex items-center gap-2 text-sm mb-1">
                <MemoryStick className="h-4 w-4 text-muted-foreground" /> Memory
                <span className="ml-auto text-xs text-muted-foreground">
                  {memUsedGiB.toFixed(1)} / {memQuotaGiB ? memQuotaGiB.toFixed(0) : "∞"} GiB
                </span>
              </div>
              <Bar used={r.memory_bytes} total={r.quota.memory_bytes} />
            </div>
            {r.top_runtimes.length > 0 && (
              <div className="sm:col-span-2">
                <p className="text-xs uppercase tracking-wide text-muted-foreground mb-1">Top Runtimes by CPU</p>
                <ul className="space-y-1">
                  {r.top_runtimes.slice(0, 5).map((t) => (
                    <li key={t.namespace} className="flex items-center gap-2 text-sm">
                      <span className="font-mono text-xs truncate max-w-xs">
                        {t.namespace.replace(/^catalyst-ws-/, "")}
                      </span>
                      <span className="ml-auto text-xs text-muted-foreground">{t.cpu_cores.toFixed(2)} cores</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

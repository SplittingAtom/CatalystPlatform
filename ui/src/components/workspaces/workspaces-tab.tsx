"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Plus, RefreshCw, Cpu } from "lucide-react";
import { Button } from "@/components/ui/button";
import { listAvailableRuntimes, listWorkspaces } from "@/lib/api/compute";
import type { Runtime, Workspace } from "@/types/compute";
import { LaunchWorkspaceDialog } from "./launch-workspace-dialog";
import { WorkspacesDashboard } from "./workspaces-dashboard";
import { RunningWorkspaceCard } from "./running-workspace-card";
import { StoppedWorkspaceRow } from "./stopped-workspace-row";
import { useWorkspaceMetricsHistory } from "./use-metrics-history";

const POLL_INTERVAL_MS = 5000;

// States that belong in the RUNNING column: currently up or on their way up.
const RUNNING_STATES = new Set<Workspace["status"]>([
  "ready",
  "starting",
  "provisioning",
  "pending",
]);

export function WorkspacesTab() {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [runtimes, setRuntimes] = useState<Runtime[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [launchOpen, setLaunchOpen] = useState(false);

  const fetchWorkspaces = useCallback(async () => {
    const r = await listWorkspaces(false);
    if (r.error) {
      setError(r.error);
    } else if (r.data) {
      setWorkspaces(r.data.workspaces);
      setError(null);
    }
  }, []);

  const fetchRuntimes = useCallback(async () => {
    const r = await listAvailableRuntimes();
    if (r.data) setRuntimes(r.data);
  }, []);

  useEffect(() => {
    let mounted = true;

    async function load() {
      setIsLoading(true);
      await Promise.all([fetchWorkspaces(), fetchRuntimes()]);
      if (mounted) setIsLoading(false);
    }
    load();

    const interval = setInterval(() => {
      fetchWorkspaces();
    }, POLL_INTERVAL_MS);

    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, [fetchWorkspaces, fetchRuntimes]);

  const { running, stopped } = useMemo(() => {
    const running: Workspace[] = [];
    const stopped: Workspace[] = [];
    for (const ws of workspaces) {
      if (RUNNING_STATES.has(ws.status)) running.push(ws);
      else stopped.push(ws);
    }
    return { running, stopped };
  }, [workspaces]);

  // Feed only ready workspace ids to the poller — transitional ones don't
  // have metrics yet and the endpoint filters them server-side anyway.
  const readyIds = useMemo(
    () => running.filter((w) => w.status === "ready").map((w) => w.id),
    [running],
  );
  const metricsHistory = useWorkspaceMetricsHistory(readyIds);

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-full text-muted-foreground">
        Loading workspaces…
      </div>
    );
  }

  const total = workspaces.length;

  return (
    <div className="h-full flex flex-col overflow-hidden">
      <div className="flex items-center justify-between mb-4 flex-shrink-0">
        <div>
          <h2 className="text-xl font-semibold flex items-center gap-2">
            <Cpu className="h-5 w-5" /> Workspaces
          </h2>
          <p className="text-sm text-muted-foreground">
            Developer notebooks and dev environments running in dedicated Kubernetes namespaces.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => fetchWorkspaces()}
          >
            <RefreshCw className="h-3.5 w-3.5 mr-1" />
            Refresh
          </Button>
          <Button size="sm" onClick={() => setLaunchOpen(true)}>
            <Plus className="h-3.5 w-3.5 mr-1" />
            Launch workspace
          </Button>
        </div>
      </div>

      <WorkspacesDashboard />

      {error && (
        <div className="rounded-md bg-red-500/10 border border-red-500/40 p-3 text-sm text-red-700 dark:text-red-400 mb-4 flex-shrink-0">
          {error}
        </div>
      )}

      <div className="flex-1 overflow-y-auto pr-1">
        {workspaces.length === 0 ? (
          <div className="text-center py-16 border-2 border-dashed rounded-lg text-muted-foreground">
            <Cpu className="h-8 w-8 mx-auto mb-2 opacity-40" />
            <p className="text-sm">
              No workspaces yet. Launch one to get started.
            </p>
          </div>
        ) : (
          <>
            <SectionHeader label="ACTIVE HOSTS" count={total} variant="muted" />
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 mt-2">
              {/* Running column */}
              <div>
                <SectionHeader
                  label="RUNNING"
                  count={running.length}
                  variant="running"
                />
                <div className="space-y-2.5 mt-2">
                  {running.length === 0 ? (
                    <EmptyHint text="No running workspaces" />
                  ) : (
                    running.map((ws) => (
                      <RunningWorkspaceCard
                        key={ws.id}
                        workspace={ws}
                        series={metricsHistory[ws.id]}
                        onChange={fetchWorkspaces}
                      />
                    ))
                  )}
                </div>
              </div>

              {/* Stopped column */}
              <div>
                <SectionHeader
                  label="STOPPED"
                  count={stopped.length}
                  variant="stopped"
                />
                <div className="space-y-2 mt-2">
                  {stopped.length === 0 ? (
                    <EmptyHint text="No stopped workspaces" />
                  ) : (
                    stopped.map((ws) => (
                      <StoppedWorkspaceRow
                        key={ws.id}
                        workspace={ws}
                        onChange={fetchWorkspaces}
                      />
                    ))
                  )}
                </div>
              </div>
            </div>
          </>
        )}
      </div>

      <LaunchWorkspaceDialog
        open={launchOpen}
        onOpenChange={setLaunchOpen}
        runtimes={runtimes}
        onLaunched={() => fetchWorkspaces()}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Section header — matches the retro dashboard aesthetic
// ---------------------------------------------------------------------------

function SectionHeader({
  label,
  count,
  variant,
}: {
  label: string;
  count: number;
  variant: "muted" | "running" | "stopped";
}) {
  const dot =
    variant === "running"
      ? "bg-green-500 shadow-[0_0_6px_rgba(34,197,94,0.8)]"
      : variant === "stopped"
        ? "bg-neutral-400"
        : "bg-transparent border border-muted-foreground/60";
  return (
    <div className="flex items-center gap-2 text-[11px] font-mono tracking-widest text-muted-foreground uppercase">
      <span className={`inline-block h-2 w-2 rounded-full ${dot}`} />
      <span>{label}</span>
      <span className="text-muted-foreground/70">[{count}]</span>
    </div>
  );
}

function EmptyHint({ text }: { text: string }) {
  return (
    <div className="text-[11px] font-mono text-muted-foreground/60 italic py-4 px-4 border border-dashed rounded-md">
      {text}
    </div>
  );
}

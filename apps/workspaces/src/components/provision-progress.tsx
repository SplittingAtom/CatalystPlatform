"use client";

import { useCallback, useState } from "react";
import { Check, ChevronDown, Loader2, TriangleAlert } from "lucide-react";
import { usePolling } from "@/lib/use-polling";
import { getWorkloadLogs, getWorkloads } from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";

/**
 * The provisioning steps as the status enum expresses them. There is no
 * per-step API — the compute service reports one status plus a free-text
 * message — so the list is derived from the status the workload is currently
 * in, and `status_message` is shown as the live detail under the active step.
 */
const STEPS: { key: string; label: string; status: string }[] = [
  { key: "queued", label: "Queued", status: "pending" },
  { key: "image", label: "Pulling image · creating volume", status: "provisioning" },
  { key: "clone", label: "Cloning the repo · starting the container", status: "starting" },
  { key: "ready", label: "Ready", status: "ready" },
];

const stepIndexFor = (status: string): number => {
  const i = STEPS.findIndex((s) => s.status === status);
  return i === -1 ? 1 : i; // unknown transitional status → mid-flight
};

/**
 * Live provisioning progress for a just-created Workload (spec e9523fa8 D6).
 *
 * Failure keeps the view open with the failing step expanded and a log tail,
 * because a toast that disappears is useless for diagnosing a bad image.
 */
export function ProvisionProgress({ owner, repo, workloadId, onBackground, onDone }: {
  owner: string;
  repo: string;
  workloadId: string;
  /** Close the dialog and leave a Provisioning tile carrying the same state. */
  onBackground: () => void;
  /** Provisioning reached `ready`. */
  onDone: (workload: Workload) => void;
}) {
  const [workload, setWorkload] = useState<Workload | null>(null);
  const [logs, setLogs] = useState<string | null>(null);
  const [logsOpen, setLogsOpen] = useState(false);

  const poll = useCallback(() => {
    getWorkloads(owner, repo)
      .then((rows) => {
        const hit = toWorkloads(rows).find((w) => w.id === workloadId);
        if (!hit) return;
        setWorkload(hit);
        if (hit.state === "running") onDone(hit);
      })
      .catch(() => { /* transient — the next tick retries */ });
  }, [owner, repo, workloadId, onDone]);

  const failed = workload?.state === "error";
  usePolling(poll, 3000, !failed);

  const loadLogs = () => {
    setLogsOpen(true);
    getWorkloadLogs(owner, repo, workloadId, 100)
      .then((r) => setLogs(r.logs || "(no output yet)"))
      .catch((e) => setLogs(`Could not read logs: ${(e as Error).message}`));
  };

  const current = stepIndexFor(workload?.status ?? "pending");

  return (
    <div className="p-4 space-y-4">
      <ol className="space-y-2">
        {STEPS.map((step, i) => {
          const done = !failed && i < current;
          const active = !failed && i === current;
          const stalled = failed && i === current;
          return (
            <li key={step.key} className="flex items-start gap-2 text-sm">
              <span className="mt-0.5 shrink-0">
                {done ? <Check className="h-4 w-4 text-status-success" />
                  : stalled ? <TriangleAlert className="h-4 w-4 text-status-error" />
                  : active ? <Loader2 className="h-4 w-4 text-primary animate-spin" />
                  : <span className="block h-4 w-4 rounded-full border" />}
              </span>
              <span className="flex-1">
                <span className={done ? "text-muted-foreground"
                  : stalled ? "text-status-error"
                  : active ? "text-foreground" : "text-muted-foreground"}>
                  {step.label}
                </span>
                {(active || stalled) && workload?.statusMessage && (
                  <span className="block text-xs text-muted-foreground">{workload.statusMessage}</span>
                )}
              </span>
            </li>
          );
        })}
      </ol>

      {failed && (
        <div className="rounded-md border border-status-error/40 bg-status-error/5 p-3 space-y-2">
          <p className="text-sm text-status-error">
            {workload?.statusMessage || "Provisioning failed."}
          </p>
          {!logsOpen ? (
            <button onClick={loadLogs} className="text-xs text-primary hover:underline inline-flex items-center gap-1">
              <ChevronDown className="h-3 w-3" /> Show the last 100 log lines
            </button>
          ) : (
            <pre className="max-h-56 overflow-auto rounded border bg-background/60 p-2 text-xs whitespace-pre-wrap">
              {logs ?? "Loading…"}
            </pre>
          )}
        </div>
      )}

      <div className="flex items-center gap-2">
        <button onClick={onBackground}
          className="rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
          {failed ? "Close" : "Run in background"}
        </button>
        {!failed && (
          <span className="text-xs text-muted-foreground">
            Closing leaves a Provisioning tile — it keeps going either way.
          </span>
        )}
      </div>
    </div>
  );
}

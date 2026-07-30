"use client";

import { WORKLOAD_STATE_STYLE, WORKLOAD_TYPES, isRunning, type Workload, type WorkloadState, type WorkloadType }
  from "@/lib/workload";

/** Per-type counts driving one tab's badges and tooltip. */
export interface TabCounts {
  total: number;
  /** Occupying cluster resources: provisioning, starting, running, paused. */
  running: number;
  byState: Partial<Record<WorkloadState, number>>;
}

export function countByType(workloads: Workload[]): Record<WorkloadType, TabCounts> {
  const empty = (): TabCounts => ({ total: 0, running: 0, byState: {} });
  const out: Record<WorkloadType, TabCounts> = {
    development: empty(), application: empty(), agent: empty(),
  };
  for (const w of workloads) {
    const c = out[w.type] ?? out.development;
    c.total += 1;
    if (isRunning(w)) c.running += 1;
    c.byState[w.state] = (c.byState[w.state] ?? 0) + 1;
  }
  return out;
}

/** `4 workloads · 2 running · 1 paused · 1 hibernated` */
function breakdown(c: TabCounts): string {
  const head = `${c.total} workload${c.total === 1 ? "" : "s"}`;
  const parts = (Object.entries(c.byState) as [WorkloadState, number][])
    .filter(([, n]) => n > 0)
    .map(([state, n]) => `${n} ${WORKLOAD_STATE_STYLE[state].label.toLowerCase()}`);
  return [head, ...parts].join(" · ");
}

/**
 * Development / Application / Agent tabs (spec e9523fa8 D7–D8).
 *
 * All three always render. A type with zero Workloads keeps its tab and shows
 * its pitch instead — discovering that Application and Agent Workloads exist
 * is part of the product story, so hiding an empty tab would cost more than
 * the row it saves.
 *
 * Counts are grouped client-side from the list the section already fetched:
 * no extra endpoint, no per-tab request.
 */
export function WorkloadTabs({ counts, active, onChange }: {
  counts: Record<WorkloadType, TabCounts>;
  active: WorkloadType;
  onChange: (t: WorkloadType) => void;
}) {
  return (
    <div role="tablist" className="flex items-center gap-1 border-b">
      {WORKLOAD_TYPES.map((t) => {
        const c = counts[t.id];
        const selected = active === t.id;
        return (
          <button key={t.id} role="tab" aria-selected={selected} onClick={() => onChange(t.id)}
            title={breakdown(c)}
            className={"flex items-center gap-1.5 px-3 py-2 text-sm border-b-2 -mb-px transition " +
              (selected
                ? "border-primary text-foreground font-medium"
                : "border-transparent text-muted-foreground hover:text-foreground")}>
            {t.label}
            <span className="rounded-full border px-1.5 text-xs text-muted-foreground">{c.total}</span>
            {c.running > 0 && (
              <span className="flex items-center gap-1 text-xs text-muted-foreground"
                title={`${c.running} using cluster resources`}>
                <span className="inline-block h-2 w-2 rounded-full bg-status-success" />
                {c.running}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

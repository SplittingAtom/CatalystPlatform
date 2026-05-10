"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Database,
  HardDrive,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { adminListStorageContainers } from "@/lib/api/compute";
import type {
  StorageContainer,
  StorageContainersResponse,
} from "@/types/compute";

// ---------------------------------------------------------------------------
// Formatting helpers
// ---------------------------------------------------------------------------

function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !isFinite(n)) return "—";
  const abs = Math.abs(n);
  if (abs < 1024) return `${n} B`;
  if (abs < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (abs < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  if (abs < 1024 ** 4) return `${(n / 1024 ** 3).toFixed(2)} GB`;
  return `${(n / 1024 ** 4).toFixed(2)} TB`;
}

function formatRelative(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const diff = (Date.now() - d.getTime()) / 1000;
  if (!isFinite(diff)) return "—";
  if (diff < 60) return `${Math.round(diff)}s ago`;
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
  return `${Math.round(diff / 86400)}d ago`;
}

// Status → Tailwind class + label
function statusBadge(c: StorageContainer): { label: string; cls: string; icon: typeof Play } {
  if (c.orphan) {
    return {
      label: "Orphan",
      cls: "bg-red-500/10 text-red-700 border-red-500/40 dark:text-red-400",
      icon: AlertTriangle,
    };
  }
  const s = c.workspace_status || "unknown";
  if (s === "ready" || s === "starting" || s === "provisioning" || s === "pending") {
    return {
      label: "Running",
      cls: "bg-green-500/10 text-green-700 border-green-500/40 dark:text-green-400",
      icon: Play,
    };
  }
  if (s === "stopped" || s === "stopping") {
    return {
      label: "Stopped",
      cls: "bg-amber-500/10 text-amber-700 border-amber-500/40 dark:text-amber-400",
      icon: Pause,
    };
  }
  if (s === "error") {
    return {
      label: "Error",
      cls: "bg-red-500/10 text-red-700 border-red-500/40 dark:text-red-400",
      icon: AlertTriangle,
    };
  }
  return {
    label: s || "Unknown",
    cls: "bg-muted text-muted-foreground",
    icon: HardDrive,
  };
}

// ---------------------------------------------------------------------------
// Dashboard stat card
// ---------------------------------------------------------------------------

function StatCard({
  label,
  primary,
  secondary,
  hint,
  accent,
}: {
  label: string;
  primary: string;
  secondary?: string;
  hint?: string;
  accent?: "default" | "warning" | "danger";
}) {
  const accentClass =
    accent === "danger"
      ? "border-red-500/40"
      : accent === "warning"
        ? "border-amber-500/40"
        : "";
  return (
    <Card className={accentClass}>
      <CardHeader className="pb-2">
        <CardTitle className="text-xs text-muted-foreground font-normal uppercase tracking-wide">
          {label}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-semibold">{primary}</div>
        {secondary && (
          <div className="text-xs text-muted-foreground">{secondary}</div>
        )}
        {hint && (
          <div className="text-[10px] text-muted-foreground mt-1">{hint}</div>
        )}
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Per-container tile
// ---------------------------------------------------------------------------

function ContainerTile({ container: c }: { container: StorageContainer }) {
  const badge = statusBadge(c);
  const BadgeIcon = badge.icon;
  const util = c.utilization_percent;
  // Bar color: green <70%, amber 70-90%, red >90%
  const barColor =
    util === null || util === undefined
      ? "bg-muted-foreground/40"
      : util >= 90
        ? "bg-red-500"
        : util >= 70
          ? "bg-amber-500"
          : "bg-green-500";
  // Bar width respects 100% ceiling for visuals when util > 100 (overcommit alert).
  const barWidth = util === null || util === undefined ? 0 : Math.min(util, 100);

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <CardTitle className="text-sm truncate flex items-center gap-2">
              <Database className="h-4 w-4 text-muted-foreground flex-shrink-0" />
              <span className="truncate">
                {c.workspace_name || c.pvc_name}
              </span>
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5 truncate">
              {c.runtime_slug ? `${c.runtime_slug} · ` : ""}
              {c.namespace}
            </p>
          </div>
          <Badge variant="outline" className={badge.cls}>
            <BadgeIcon className="h-3 w-3 mr-1" />
            {badge.label}
          </Badge>
        </div>
      </CardHeader>

      <CardContent className="space-y-3 pt-2 text-xs">
        {/* Usage bar (only meaningful when we measured) */}
        <div className="space-y-1">
          <div className="flex items-center justify-between">
            <span className="text-muted-foreground">
              {c.used_bytes !== null && c.used_bytes !== undefined
                ? `${formatBytes(c.used_bytes)} used`
                : "Usage unavailable"}
            </span>
            <span className="text-muted-foreground">
              of {formatBytes(c.requested_bytes)}
            </span>
          </div>
          <div className="h-1.5 w-full rounded bg-muted overflow-hidden">
            <div
              className={`h-full ${barColor} transition-all`}
              style={{ width: `${barWidth}%` }}
            />
          </div>
          <div className="flex items-center justify-between text-[10px] text-muted-foreground">
            <span>
              {util !== null && util !== undefined
                ? `${util.toFixed(1)}% used`
                : "—"}
            </span>
            {c.available_bytes !== null && c.available_bytes !== undefined && (
              <span>{formatBytes(c.available_bytes)} free</span>
            )}
          </div>
        </div>

        {/* Details */}
        <div className="grid grid-cols-2 gap-1 text-muted-foreground">
          <div>
            <div className="uppercase text-[9px] tracking-wide">PVC</div>
            <div className="font-mono text-foreground truncate">
              {c.pvc_name}
            </div>
          </div>
          <div>
            <div className="uppercase text-[9px] tracking-wide">Phase</div>
            <div className="text-foreground">{c.pvc_phase}</div>
          </div>
          {c.pv_name && (
            <div className="col-span-2">
              <div className="uppercase text-[9px] tracking-wide">Backing PV</div>
              <div className="font-mono text-foreground truncate">
                {c.pv_name}
                {c.pv_phase && (
                  <span className="ml-2 text-muted-foreground">
                    · {c.pv_phase}
                  </span>
                )}
              </div>
            </div>
          )}
          <div>
            <div className="uppercase text-[9px] tracking-wide">Storage class</div>
            <div className="text-foreground">
              {c.storage_class || "—"}
            </div>
          </div>
          <div>
            <div className="uppercase text-[9px] tracking-wide">Age</div>
            <div className="text-foreground">
              {formatRelative(c.created_at)}
            </div>
          </div>
        </div>

        {c.orphan && (
          <div className="flex items-start gap-1 text-[11px] text-red-700 dark:text-red-400 bg-red-500/5 border border-red-500/20 rounded p-2">
            <Trash2 className="h-3.5 w-3.5 mt-0.5 flex-shrink-0" />
            <span>
              No workspace row — safe to delete this namespace (
              <code className="font-mono">kubectl delete ns {c.namespace}</code>)
              once confirmed unused.
            </span>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Panel
// ---------------------------------------------------------------------------

export function StorageContainersPanel() {
  const [data, setData] = useState<StorageContainersResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (force = false) => {
    if (force) setRefreshing(true);
    else setLoading(true);
    const r = await adminListStorageContainers();
    if (force) setRefreshing(false);
    else setLoading(false);
    if (r.error) {
      setError(r.error);
    } else if (r.data) {
      setData(r.data);
      setError(null);
    }
  }, []);

  useEffect(() => {
    load(false);
    const t = setInterval(() => load(false), 30_000);
    return () => clearInterval(t);
  }, [load]);

  if (loading && !data) {
    return (
      <div className="flex items-center justify-center py-8 text-muted-foreground">
        <Loader2 className="h-5 w-5 animate-spin mr-2" /> Loading storage…
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="rounded-md bg-red-500/10 border border-red-500/40 p-3 text-sm text-red-700 dark:text-red-400">
        {error}
      </div>
    );
  }

  if (!data) return null;

  const s = data.summary;

  return (
    <div className="space-y-4">
      {/* Header with refresh */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-lg font-semibold flex items-center gap-2">
            <HardDrive className="h-4 w-4" /> Storage containers
          </h3>
          <p className="text-xs text-muted-foreground">
            Every Kubernetes PVC backing a workspace volume.{" "}
            <span className="opacity-60">
              Usage is measured live for running workspaces only.
            </span>
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => load(true)}
          disabled={refreshing}
        >
          {refreshing ? (
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          ) : (
            <RefreshCw className="mr-2 h-4 w-4" />
          )}
          Refresh
        </Button>
      </div>

      {/* Dashboard */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <StatCard
          label="Total PVs"
          primary={String(s.total_pvs)}
          secondary={`${formatBytes(s.total_requested_bytes)} provisioned`}
        />
        <StatCard
          label="Live usage"
          primary={formatBytes(s.total_used_bytes)}
          secondary={`${s.measured_usage_containers} of ${s.total_pvs} measured`}
          hint="Live df only runs on ready workspaces"
        />
        <StatCard
          label="Stopped workspaces"
          primary={String(s.stopped_count)}
          secondary={`${formatBytes(s.stopped_requested_bytes)} provisioned`}
          accent={s.stopped_count > 0 ? "warning" : "default"}
          hint="Volume retained while stopped"
        />
        <StatCard
          label="Orphans"
          primary={String(s.orphan_count)}
          secondary={`${formatBytes(s.orphan_requested_bytes)} provisioned`}
          accent={s.orphan_count > 0 ? "danger" : "default"}
          hint="PVCs with no workspace row — cleanup candidates"
        />
      </div>

      {/* Secondary row: running + errored (smaller) */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <StatCard
          label="Running"
          primary={String(s.running_count)}
          secondary={formatBytes(s.running_requested_bytes)}
        />
        <StatCard
          label="Errored"
          primary={String(s.errored_count)}
          secondary={formatBytes(s.errored_requested_bytes)}
          accent={s.errored_count > 0 ? "danger" : "default"}
        />
        <StatCard
          label="Avg per PV"
          primary={
            s.total_pvs > 0
              ? formatBytes(s.total_requested_bytes / s.total_pvs)
              : "—"
          }
        />
        <StatCard
          label="Avg utilization"
          primary={
            s.measured_usage_containers > 0 && s.total_requested_bytes > 0
              ? `${((s.total_used_bytes / s.total_requested_bytes) * 100).toFixed(1)}%`
              : "—"
          }
          hint="Across measured containers only"
        />
      </div>

      {/* Container tiles */}
      {data.containers.length === 0 ? (
        <div className="text-center py-12 border-2 border-dashed rounded-lg text-muted-foreground text-sm">
          No workspace PVCs found in the cluster.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {data.containers.map((c) => (
            <ContainerTile key={`${c.namespace}/${c.pvc_name}`} container={c} />
          ))}
        </div>
      )}
    </div>
  );
}

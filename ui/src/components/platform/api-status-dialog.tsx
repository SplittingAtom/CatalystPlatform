"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertCircle,
  Boxes,
  Clock,
  GitCommitHorizontal,
  Loader2,
  MonitorSmartphone,
  RefreshCw,
  Server,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  getApiBuildInfo,
  getHealth,
  getUiBuildInfo,
  type ApiBuildInfo,
  type HealthResponse,
  type UiBuildInfo,
} from "@/lib/api";

function formatRelative(iso?: string | null): string {
  if (!iso) return "unknown";
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (!isFinite(diff)) return "unknown";
  if (diff < 60) return `${Math.round(diff)}s ago`;
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
  return `${Math.round(diff / 86400)}d ago`;
}

function formatAbsolute(iso?: string | null): string {
  if (!iso) return "unknown";
  const d = new Date(iso);
  return isFinite(d.getTime()) ? d.toLocaleString() : "unknown";
}

function shortSha(sha?: string): string {
  if (!sha || sha === "unknown") return "unknown";
  return sha.slice(0, 12);
}

function StatusDot({ ok }: { ok: boolean | undefined }) {
  return (
    <span
      className={`inline-block h-2 w-2 rounded-full ${
        ok === undefined
          ? "bg-yellow-500"
          : ok
          ? "bg-green-500"
          : "bg-red-500"
      }`}
    />
  );
}

function InfoRow({
  label,
  value,
  title,
  mono = false,
}: {
  label: string;
  value: string;
  title?: string;
  mono?: boolean;
}) {
  return (
    <div className="flex items-center justify-between gap-4 py-1">
      <span className="text-sm text-muted-foreground shrink-0">{label}</span>
      <span
        className={`text-sm text-right truncate ${mono ? "font-mono" : ""}`}
        title={title || value}
      >
        {value}
      </span>
    </div>
  );
}

interface ApiStatusDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function ApiStatusDialog({ open, onOpenChange }: ApiStatusDialogProps) {
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [apiBuild, setApiBuild] = useState<ApiBuildInfo | null>(null);
  const [apiBuildError, setApiBuildError] = useState<string | null>(null);
  const [uiBuild, setUiBuild] = useState<UiBuildInfo | null>(null);
  const [uiBuildError, setUiBuildError] = useState<string | null>(null);
  const [loadedAt, setLoadedAt] = useState<string | null>(null);

  const loadAll = useCallback(async (isRefresh: boolean) => {
    if (isRefresh) setRefreshing(true);
    else setLoading(true);

    const [healthResult, apiResult, uiResult] = await Promise.all([
      getHealth(),
      getApiBuildInfo(),
      getUiBuildInfo(),
    ]);

    setHealth(healthResult.data ?? null);
    setHealthError(healthResult.error ?? null);
    setApiBuild(apiResult.data ?? null);
    setApiBuildError(apiResult.error ?? null);
    setUiBuild(uiResult.data ?? null);
    setUiBuildError(uiResult.error ?? null);
    setLoadedAt(new Date().toISOString());

    if (isRefresh) setRefreshing(false);
    else setLoading(false);
  }, []);

  useEffect(() => {
    if (open) loadAll(false);
  }, [open, loadAll]);

  const apiOnline = !healthError && !!health;
  const statusLabel = !apiOnline
    ? "Unreachable"
    : health?.status === "healthy"
    ? "Healthy"
    : health?.status === "degraded"
    ? "Degraded"
    : health?.status ?? "Unknown";

  const openCircuits = health
    ? Object.entries(health.circuits ?? {}).filter(
        ([, c]) => c?.state === "open"
      )
    : [];

  const services: {
    name: string;
    ok: boolean | undefined;
    detail: string;
    error?: string | null;
  }[] = health
    ? [
        {
          name: "App Database",
          ok: health.checks.app_db?.healthy,
          detail: "Supabase PostgreSQL — config, auth, app data",
          error: health.checks.app_db?.error,
        },
        {
          name: "Catalog Database",
          ok: health.checks.catalog_db?.healthy,
          detail: "PostgreSQL — Iceberg table metadata",
          error: health.checks.catalog_db?.error,
        },
        {
          name: "Valkey Cache",
          ok: health.checks.valkey?.enabled
            ? health.checks.valkey?.healthy
            : true,
          detail: health.checks.valkey?.enabled
            ? `v${health.checks.valkey?.version ?? "?"} · ${
                health.checks.valkey?.memory_used ?? "?"
              } used`
            : "Disabled (graceful degradation)",
          error: health.checks.valkey?.error,
        },
      ]
    : [];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[95vw] sm:max-w-[820px] max-h-[80vh] overflow-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Activity className="h-5 w-5" />
            Platform Status
          </DialogTitle>
          <DialogDescription>
            API health, build provenance, and deployment recency for this
            Catalyst installation
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {loading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
          ) : (
            <>
              {/* Summary tiles */}
              <div className="grid grid-cols-3 gap-4">
                <div className="border rounded-lg p-4">
                  <div className="text-sm text-muted-foreground mb-1">
                    API Status
                  </div>
                  <div className="text-2xl font-bold flex items-center gap-2">
                    <StatusDot ok={apiOnline && health?.status === "healthy"} />
                    {statusLabel}
                  </div>
                </div>
                <div className="border rounded-lg p-4">
                  <div className="text-sm text-muted-foreground mb-1">
                    Last API Deployment
                  </div>
                  <div
                    className="text-2xl font-bold"
                    title={formatAbsolute(apiBuild?.started_at)}
                  >
                    {apiBuild ? formatRelative(apiBuild.started_at) : "—"}
                  </div>
                </div>
                <div className="border rounded-lg p-4">
                  <div className="text-sm text-muted-foreground mb-1">Build</div>
                  <div
                    className="text-2xl font-bold font-mono"
                    title={apiBuild?.git_sha}
                  >
                    {apiBuild
                      ? `v${apiBuild.version} @ ${shortSha(apiBuild.git_sha).slice(0, 7)}`
                      : "—"}
                  </div>
                </div>
              </div>

              {healthError && (
                <Alert variant="destructive">
                  <AlertCircle className="h-4 w-4" />
                  <AlertDescription>
                    API unreachable: {healthError}
                  </AlertDescription>
                </Alert>
              )}

              {/* Refresh row */}
              <div className="flex items-center justify-between">
                <h3 className="text-lg font-medium">Servers</h3>
                <div className="flex items-center gap-3">
                  {loadedAt && (
                    <div className="flex items-center gap-1 text-xs text-muted-foreground">
                      <Clock className="h-3 w-3" />
                      Updated {formatRelative(loadedAt)}
                    </div>
                  )}
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => loadAll(true)}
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
              </div>

              {/* Server build cards */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="border rounded-lg p-4">
                  <div className="flex items-center gap-2 mb-2">
                    <Server className="h-4 w-4 text-muted-foreground" />
                    <span className="text-sm font-medium">API Server</span>
                  </div>
                  {apiBuild ? (
                    <div className="divide-y">
                      <InfoRow label="Version" value={apiBuild.version} />
                      <InfoRow
                        label="Git commit"
                        value={shortSha(apiBuild.git_sha)}
                        title={apiBuild.git_sha}
                        mono
                      />
                      <InfoRow
                        label="Image built"
                        value={formatRelative(apiBuild.image_built_at)}
                        title={formatAbsolute(apiBuild.image_built_at)}
                      />
                      <InfoRow
                        label="Deployed / started"
                        value={formatRelative(apiBuild.started_at)}
                        title={formatAbsolute(apiBuild.started_at)}
                      />
                      <InfoRow label="Pod" value={apiBuild.hostname} mono />
                      <InfoRow
                        label="Environment"
                        value={apiBuild.in_cluster ? "Kubernetes" : "Standalone"}
                      />
                      <InfoRow
                        label="Python"
                        value={apiBuild.python_version}
                        mono
                      />
                      <InfoRow
                        label="Catalog backend"
                        value={apiBuild.catalog_backend}
                      />
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      {apiBuildError || "Unavailable"}
                    </p>
                  )}
                </div>

                <div className="border rounded-lg p-4">
                  <div className="flex items-center gap-2 mb-2">
                    <MonitorSmartphone className="h-4 w-4 text-muted-foreground" />
                    <span className="text-sm font-medium">UI Server</span>
                  </div>
                  {uiBuild ? (
                    <div className="divide-y">
                      <InfoRow
                        label="Git commit"
                        value={shortSha(uiBuild.git_sha)}
                        title={uiBuild.git_sha}
                        mono
                      />
                      <InfoRow
                        label="Image built"
                        value={formatRelative(uiBuild.image_built_at)}
                        title={formatAbsolute(uiBuild.image_built_at)}
                      />
                      <InfoRow
                        label="Deployed / started"
                        value={formatRelative(uiBuild.started_at)}
                        title={formatAbsolute(uiBuild.started_at)}
                      />
                      <InfoRow label="Node" value={uiBuild.node_version} mono />
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      {uiBuildError || "Unavailable"}
                    </p>
                  )}
                </div>
              </div>

              {/* Dependency versions */}
              {apiBuild && Object.keys(apiBuild.dependencies).length > 0 && (
                <div className="border rounded-lg p-4">
                  <div className="flex items-center gap-2 mb-2">
                    <Boxes className="h-4 w-4 text-muted-foreground" />
                    <span className="text-sm font-medium">
                      Data Plane Dependencies
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(apiBuild.dependencies).map(
                      ([pkg, ver]) => (
                        <Badge
                          key={pkg}
                          variant="secondary"
                          className="font-mono text-xs"
                        >
                          {pkg} {ver}
                        </Badge>
                      )
                    )}
                  </div>
                </div>
              )}

              {/* Core services */}
              {health && (
                <div className="border rounded-lg p-4">
                  <div className="flex items-center gap-2 mb-2">
                    <GitCommitHorizontal className="h-4 w-4 text-muted-foreground" />
                    <span className="text-sm font-medium">Core Services</span>
                  </div>
                  <div className="divide-y">
                    {services.map((svc) => (
                      <div
                        key={svc.name}
                        className="flex items-center justify-between gap-4 py-2"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <StatusDot ok={svc.ok} />
                          <span className="text-sm font-medium shrink-0">
                            {svc.name}
                          </span>
                          <span className="text-xs text-muted-foreground truncate">
                            {svc.detail}
                          </span>
                        </div>
                        {svc.error ? (
                          <span
                            className="text-xs text-destructive max-w-[220px] truncate"
                            title={svc.error}
                          >
                            {svc.error}
                          </span>
                        ) : (
                          <span className="text-xs text-muted-foreground">
                            {svc.ok ? "healthy" : "down"}
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                  {openCircuits.length > 0 && (
                    <Alert className="mt-3">
                      <AlertCircle className="h-4 w-4" />
                      <AlertDescription>
                        {openCircuits.length} circuit breaker
                        {openCircuits.length === 1 ? "" : "s"} open:{" "}
                        {openCircuits.map(([name]) => name).join(", ")}
                      </AlertDescription>
                    </Alert>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

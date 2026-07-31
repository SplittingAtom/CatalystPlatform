"use client";

/**
 * Training Datasets panel (CAT-142) — list + detail with snapshot-pin
 * health (CAT-141 ac-3): per-pin liveness, Regenerate disabled when any
 * pin is dead, honest status + error surfacing, cancel for running builds.
 * Polls while a build is pending/building/cancelling.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  Clock,
  Database,
  Loader2,
  Plus,
  RefreshCw,
  XCircle,
} from "lucide-react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import {
  cancelTrainingDataset,
  getTrainingDataset,
  listTrainingDatasets,
  parseFeatureApiError,
  regenerateTrainingDataset,
} from "@/lib/api/features";
import type {
  DatasetStatus,
  TrainingDataset,
  TrainingDatasetDetail,
} from "@/types/features";
import { DatasetWizardDialog, WarningList } from "./dataset-wizard-dialog";

const ACTIVE_STATUSES: DatasetStatus[] = ["pending", "building", "cancelling"];
const POLL_INTERVAL_MS = 4000;

export function TrainingDatasetsPanel() {
  const [datasets, setDatasets] = useState<TrainingDataset[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<TrainingDatasetDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [wizardOpen, setWizardOpen] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchList = useCallback(async () => {
    const result = await listTrainingDatasets();
    if (result.error) {
      setListError(parseFeatureApiError(result.error).join("; "));
    } else if (result.data) {
      setListError(null);
      setDatasets(result.data.datasets);
    }
    setListLoading(false);
  }, []);

  const fetchDetail = useCallback(async (id: string) => {
    const result = await getTrainingDataset(id);
    if (result.error) {
      setDetailError(parseFeatureApiError(result.error).join("; "));
    } else if (result.data) {
      setDetailError(null);
      setDetail(result.data);
    }
    setDetailLoading(false);
  }, []);

  useEffect(() => {
    fetchList();
  }, [fetchList]);

  // Poll while anything is building (or the selected detail is active).
  useEffect(() => {
    const anyActive =
      datasets.some((dataset) => ACTIVE_STATUSES.includes(dataset.status)) ||
      (detail !== null && ACTIVE_STATUSES.includes(detail.status));
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    if (anyActive) {
      pollRef.current = setInterval(() => {
        fetchList();
        if (selectedId) {
          fetchDetail(selectedId);
        }
      }, POLL_INTERVAL_MS);
    }
    return () => {
      if (pollRef.current) {
        clearInterval(pollRef.current);
      }
    };
  }, [datasets, detail, selectedId, fetchList, fetchDetail]);

  function selectDataset(id: string) {
    setSelectedId(id);
    setDetail(null);
    setDetailLoading(true);
    fetchDetail(id);
  }

  async function handleRegenerate() {
    if (!detail) return;
    setActionBusy(true);
    const result = await regenerateTrainingDataset(detail.id);
    setActionBusy(false);
    if (result.error) {
      toast.error(parseFeatureApiError(result.error).join("; "));
      return;
    }
    toast.success("Regeneration started — identical SQL against identical pins");
    fetchList();
    fetchDetail(detail.id);
  }

  async function handleCancel() {
    if (!detail) return;
    setActionBusy(true);
    const result = await cancelTrainingDataset(detail.id);
    setActionBusy(false);
    if (result.error) {
      toast.error(parseFeatureApiError(result.error).join("; "));
      return;
    }
    toast.success("Cancellation requested");
    fetchList();
    fetchDetail(detail.id);
  }

  return (
    <div className="flex gap-6 h-full">
      <Card className="w-80 lg:w-96 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <div className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <Database className="h-5 w-5" />
              Training Datasets
            </CardTitle>
            <Button size="sm" onClick={() => setWizardOpen(true)}>
              <Plus className="h-4 w-4 mr-1" />
              New
            </Button>
          </div>
          <CardDescription>
            Point-in-time joins, snapshot-pinned for reproducibility
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden">
          <ScrollArea className="h-full">
            {listLoading ? (
              <ListSkeleton />
            ) : listError ? (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription className="text-xs">{listError}</AlertDescription>
              </Alert>
            ) : datasets.length === 0 ? (
              <EmptyState onCreate={() => setWizardOpen(true)} />
            ) : (
              <div className="space-y-1">
                {datasets.map((dataset) => (
                  <button
                    key={dataset.id}
                    onClick={() => selectDataset(dataset.id)}
                    className={`w-full px-3 py-2 rounded text-left ${
                      selectedId === dataset.id
                        ? "bg-primary text-primary-foreground"
                        : "hover:bg-accent"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-sm truncate">{dataset.name}</span>
                      <StatusBadge status={dataset.status} />
                    </div>
                    <div
                      className={`text-xs mt-1 font-mono truncate ${
                        selectedId === dataset.id
                          ? "text-primary-foreground/70"
                          : "text-muted-foreground"
                      }`}
                    >
                      → {dataset.output.namespace}.{dataset.output.table}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </ScrollArea>
        </CardContent>
      </Card>

      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <div className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <Database className="h-5 w-5" />
              {detail?.name ?? "Select a dataset"}
            </CardTitle>
            {detail && (
              <div className="flex gap-2">
                {ACTIVE_STATUSES.includes(detail.status) ? (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleCancel}
                    disabled={actionBusy || detail.status === "cancelling"}
                  >
                    <Ban className="h-4 w-4 mr-1" />
                    {detail.status === "cancelling" ? "Cancelling…" : "Cancel Build"}
                  </Button>
                ) : (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleRegenerate}
                    disabled={actionBusy || !detail.regenerable}
                    title={
                      detail.regenerable
                        ? "Re-run the stored SQL against the stored snapshot pins"
                        : "Regenerate unavailable — pins expired or no successful build"
                    }
                  >
                    <RefreshCw className="h-4 w-4 mr-1" />
                    Regenerate
                  </Button>
                )}
              </div>
            )}
          </div>
          <CardDescription>
            {detail
              ? "Build status, snapshot pins, and reproducibility health"
              : "Select a training dataset to inspect pins and build state"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-auto">
          {!selectedId ? (
            <div className="text-center py-12 text-muted-foreground text-sm max-w-md mx-auto">
              Every dataset is a generated ASOF join executed against pinned
              Iceberg snapshots — regenerate reproduces it byte-identically.
            </div>
          ) : detailLoading ? (
            <div className="space-y-3">
              <Skeleton className="h-6 w-64" />
              <Skeleton className="h-4 w-96" />
              <Skeleton className="h-40 w-full" />
            </div>
          ) : detailError ? (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription className="text-xs">{detailError}</AlertDescription>
            </Alert>
          ) : detail ? (
            <DatasetDetailPanel detail={detail} />
          ) : null}
        </CardContent>
      </Card>

      <DatasetWizardDialog
        open={wizardOpen}
        onOpenChange={setWizardOpen}
        onSuccess={() => {
          fetchList();
        }}
      />
    </div>
  );
}

function DatasetDetailPanel({ detail }: { detail: TrainingDatasetDetail }) {
  const warnings = [
    ...(detail.build_report.generator_warnings ?? []),
    ...(detail.build_report.spine_warnings ?? []),
  ];
  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3 flex-wrap">
        <StatusBadge status={detail.status} large />
        {detail.row_count !== null && detail.row_count !== undefined && (
          <span className="text-sm text-muted-foreground">
            {detail.row_count.toLocaleString()} rows
          </span>
        )}
        {detail.pins_total !== null &&
          detail.pins_total !== undefined &&
          detail.pins_total > 0 && (
            <Badge
              variant={detail.pins_live === detail.pins_total ? "secondary" : "destructive"}
              className="text-xs"
            >
              {detail.pins_live} of {detail.pins_total} pins live
            </Badge>
          )}
      </div>

      {detail.error_message && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription className="text-xs whitespace-pre-wrap">
            {detail.error_message}
          </AlertDescription>
        </Alert>
      )}

      <WarningList warnings={warnings} />

      <div className="space-y-2 text-sm">
        <div className="flex gap-2">
          <span className="text-muted-foreground w-28">Output table:</span>
          <span className="font-mono">
            {detail.output.namespace}.{detail.output.table}
          </span>
        </div>
        <div className="flex gap-2">
          <span className="text-muted-foreground w-28">Spine:</span>
          <span className="font-mono text-xs">
            {detail.spine.type === "table"
              ? detail.spine.identifier
              : "SQL query"}{" "}
            (ts: {detail.spine.timestamp_column})
          </span>
        </div>
        <div className="flex gap-2">
          <span className="text-muted-foreground w-28">Feature views:</span>
          <span className="flex flex-wrap gap-1">
            {detail.feature_view_refs.map((ref) => (
              <Badge key={ref.view_id} variant="outline" className="text-[10px] font-mono">
                {ref.view_name} ({ref.columns.length} col{ref.columns.length === 1 ? "" : "s"})
              </Badge>
            ))}
          </span>
        </div>
        <div className="flex gap-2">
          <span className="text-muted-foreground w-28">Created:</span>
          <span>
            {new Date(detail.created_at).toLocaleString()} by {detail.created_by}
          </span>
        </div>
        {detail.completed_at && (
          <div className="flex gap-2">
            <span className="text-muted-foreground w-28">Completed:</span>
            <span>{new Date(detail.completed_at).toLocaleString()}</span>
          </div>
        )}
      </div>

      <div>
        <h4 className="font-medium mb-2">Snapshot Pins</h4>
        {detail.pin_health.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Pins are captured when the build runs.
          </p>
        ) : (
          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">Source Table</th>
                  <th className="px-4 py-2 text-left font-medium">Snapshot</th>
                  <th className="px-4 py-2 text-left font-medium">Pin Health</th>
                </tr>
              </thead>
              <tbody>
                {detail.pin_health.map((pin) => (
                  <tr key={pin.table} className="border-t">
                    <td className="px-4 py-2 font-mono text-xs">{pin.table}</td>
                    <td className="px-4 py-2 font-mono text-xs">
                      {pin.snapshot_id ?? "(empty table)"}
                    </td>
                    <td className="px-4 py-2">
                      {pin.live ? (
                        <span className="flex items-center gap-1.5 text-xs text-green-600 dark:text-green-500">
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          live
                        </span>
                      ) : (
                        <span className="flex items-center gap-1.5 text-xs text-destructive">
                          <XCircle className="h-3.5 w-3.5" />
                          expired
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {detail.pins_live !== detail.pins_total && (
          <p className="text-xs text-muted-foreground mt-2">
            One or more pinned snapshots were expired by table maintenance —
            this dataset can no longer be regenerated byte-identically.
          </p>
        )}
      </div>

      {detail.build_report.sql && (
        <div>
          <h4 className="font-medium mb-2">Generated SQL</h4>
          <pre className="text-[11px] font-mono bg-muted rounded-md p-3 overflow-auto max-h-64 whitespace-pre-wrap">
            {detail.build_report.sql}
          </pre>
        </div>
      )}
    </div>
  );
}

function StatusBadge({ status, large }: { status: DatasetStatus; large?: boolean }) {
  const config: Record<DatasetStatus, { icon: typeof Clock; className: string }> = {
    pending: { icon: Clock, className: "bg-muted text-muted-foreground" },
    building: { icon: Loader2, className: "bg-blue-500/15 text-blue-600 dark:text-blue-400" },
    ready: { icon: CheckCircle2, className: "bg-green-500/15 text-green-600 dark:text-green-500" },
    failed: { icon: XCircle, className: "bg-destructive/15 text-destructive" },
    cancelling: { icon: Loader2, className: "bg-amber-500/15 text-amber-600 dark:text-amber-400" },
    cancelled: { icon: Ban, className: "bg-muted text-muted-foreground" },
  };
  const { icon: Icon, className } = config[status];
  const spin = status === "building" || status === "cancelling";
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full font-medium ${className} ${
        large ? "px-2.5 py-1 text-xs" : "px-2 py-0.5 text-[10px]"
      }`}
    >
      <Icon className={`${large ? "h-3.5 w-3.5" : "h-3 w-3"} ${spin ? "animate-spin" : ""}`} />
      {status}
    </span>
  );
}

function EmptyState({ onCreate }: { onCreate: () => void }) {
  return (
    <div className="text-center py-8 px-2 space-y-3">
      <Database className="h-8 w-8 text-muted-foreground mx-auto" />
      <p className="text-sm font-medium">No training datasets yet</p>
      <p className="text-xs text-muted-foreground">
        Build a point-in-time-correct training set without writing the join —
        spine in, pinned Iceberg table out.
      </p>
      <Button size="sm" variant="outline" onClick={onCreate}>
        <Plus className="h-4 w-4 mr-1" />
        Build your first dataset
      </Button>
    </div>
  );
}

function ListSkeleton() {
  return (
    <div className="space-y-2">
      {Array.from({ length: 3 }, (_, index) => (
        <div key={index} className="px-3 py-2 space-y-2">
          <Skeleton className="h-4 w-40" />
          <Skeleton className="h-3 w-52" />
        </div>
      ))}
    </div>
  );
}

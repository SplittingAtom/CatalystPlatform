"use client";

/**
 * Table Features Tab
 * "Features" tab content for the catalog TablePanel. Shows the feature views
 * registered on this table (or an empty state with a register button).
 * Lazy-fetches when the tab becomes active, like DataPreviewTab.
 */

import { useState, useEffect, useCallback, useRef } from "react";
import { AlertCircle, Boxes, Clock, KeyRound, Plus, RefreshCw, Trash2 } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import {
  deleteFeatureView,
  getFeatureView,
  listFeatureViews,
  listTrainingDatasets,
  parseFeatureApiError,
} from "@/lib/api/features";
import type { FeatureViewDetail, TrainingDataset } from "@/types/features";
import { RegisterFeatureViewDialog, formatAge, formatTtl } from "@/components/features";

interface TableFeaturesTabProps {
  /** Full "catalog.namespace.table" identifier. */
  tablePath: string;
  columns: Array<{ name: string; type: string }>;
  isActive: boolean;
  /** Called after a register/unregister so the parent can refresh badges. */
  onFeaturesChanged?: () => void;
}

export function TableFeaturesTab({
  tablePath,
  columns,
  isActive,
  onFeaturesChanged,
}: TableFeaturesTabProps) {
  const [details, setDetails] = useState<FeatureViewDetail[]>([]);
  const [lineage, setLineage] = useState<TrainingDataset[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [unregisterTarget, setUnregisterTarget] = useState<string | null>(null);
  const [unregistering, setUnregistering] = useState(false);
  const hasFetched = useRef(false);

  const fetchViews = useCallback(async () => {
    setLoading(true);
    setError(null);

    // Lineage: is this table the OUTPUT of one or more training datasets?
    listTrainingDatasets({ outputTable: tablePath }).then((result) => {
      setLineage(result.data?.datasets ?? []);
    });

    const listResult = await listFeatureViews({ table: tablePath });
    if (listResult.error) {
      setError(parseFeatureApiError(listResult.error).join("; "));
      setDetails([]);
      setLoading(false);
      return;
    }

    const summaries = listResult.data?.views ?? [];
    const detailResults = await Promise.all(
      summaries.map((view) => getFeatureView(view.name, true))
    );
    const loaded = detailResults
      .map((r) => r.data)
      .filter((d): d is FeatureViewDetail => Boolean(d));
    const firstError = detailResults.find((r) => r.error)?.error;
    if (firstError && loaded.length === 0) {
      setError(parseFeatureApiError(firstError).join("; "));
    }

    setDetails(loaded);
    setLoading(false);
  }, [tablePath]);

  // Lazy load: fetch only when tab becomes active for the first time
  useEffect(() => {
    if (isActive && !hasFetched.current) {
      hasFetched.current = true;
      fetchViews();
    }
  }, [isActive, fetchViews]);

  // Reset when table path changes
  useEffect(() => {
    hasFetched.current = false;
    setDetails([]);
    setLineage([]);
    setError(null);
  }, [tablePath]);

  function handleRegistered() {
    fetchViews();
    onFeaturesChanged?.();
  }

  async function handleUnregister() {
    if (!unregisterTarget) return;
    setUnregistering(true);

    const result = await deleteFeatureView(unregisterTarget);
    setUnregistering(false);
    setUnregisterTarget(null);

    if (result.error) {
      toast.error(
        `Failed to unregister feature view: ${parseFeatureApiError(result.error).join("; ")}`
      );
      return;
    }

    toast.success(`Feature view "${unregisterTarget}" unregistered`);
    fetchViews();
    onFeaturesChanged?.();
  }

  return (
    <div className="space-y-4">
      {lineage.length > 0 && <LineagePanel datasets={lineage} />}
      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription className="text-xs flex items-center justify-between gap-2">
            <span>{error}</span>
            <Button variant="outline" size="sm" onClick={fetchViews}>
              <RefreshCw className="h-3.5 w-3.5 mr-1" />
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {loading ? (
        <div className="space-y-3">
          <Skeleton className="h-6 w-56" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : details.length === 0 && !error ? (
        <div className="text-center py-12 border rounded-md space-y-3">
          <Boxes className="h-8 w-8 text-muted-foreground mx-auto" />
          <p className="text-sm font-medium">Not registered as a feature view</p>
          <p className="text-xs text-muted-foreground max-w-md mx-auto">
            Feature views annotate tables you already own with an entity join
            key, an event-time column, and feature columns — the datalake stays
            the single copy of the data.
          </p>
          <Button size="sm" onClick={() => setRegisterOpen(true)}>
            <Plus className="h-4 w-4 mr-1" />
            Register as feature view
          </Button>
        </div>
      ) : (
        <>
          <div className="flex justify-end">
            <Button variant="outline" size="sm" onClick={() => setRegisterOpen(true)}>
              <Plus className="h-4 w-4 mr-1" />
              Register another view
            </Button>
          </div>
          {details.map((detail) => (
            <FeatureViewCard
              key={detail.id}
              detail={detail}
              onUnregister={() => setUnregisterTarget(detail.name)}
            />
          ))}
        </>
      )}

      <RegisterFeatureViewDialog
        open={registerOpen}
        onOpenChange={setRegisterOpen}
        tablePath={tablePath}
        columns={columns}
        onSuccess={handleRegistered}
      />

      <AlertDialog
        open={unregisterTarget !== null}
        onOpenChange={(open) => {
          if (!open) setUnregisterTarget(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Unregister feature view &quot;{unregisterTarget}&quot;?
            </AlertDialogTitle>
            <AlertDialogDescription>
              This removes the feature-view annotation from the registry. The
              underlying table and its data are not affected.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={unregistering}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleUnregister}
              disabled={unregistering}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {unregistering ? "Unregistering..." : "Unregister"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function LineagePanel({ datasets }: { datasets: TrainingDataset[] }) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-sm flex items-center gap-2">
          <KeyRound className="h-4 w-4" />
          Training Dataset Lineage
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-xs text-muted-foreground">
          This table was built by the Feature Store — spine, feature views, and
          the exact Iceberg snapshots it was generated from (model-to-data
          lineage).
        </p>
        {datasets.map((dataset) => (
          <div key={dataset.id} className="border rounded-md p-3 space-y-2">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-mono text-sm font-medium">{dataset.name}</span>
              <Badge variant="secondary" className="text-[10px]">
                {dataset.status}
              </Badge>
              {dataset.row_count !== null && dataset.row_count !== undefined && (
                <span className="text-xs text-muted-foreground">
                  {dataset.row_count.toLocaleString()} rows
                </span>
              )}
            </div>
            <div className="text-xs space-y-1">
              <div className="flex gap-2">
                <span className="text-muted-foreground w-24 shrink-0">Spine:</span>
                <span className="font-mono">
                  {dataset.spine.type === "table" ? dataset.spine.identifier : "SQL query"}
                  {" "}(ts: {dataset.spine.timestamp_column})
                </span>
              </div>
              <div className="flex gap-2">
                <span className="text-muted-foreground w-24 shrink-0">Views:</span>
                <span className="flex flex-wrap gap-1">
                  {dataset.feature_view_refs.map((ref) => (
                    <Badge key={ref.view_id} variant="outline" className="text-[10px] font-mono">
                      {ref.view_name}
                    </Badge>
                  ))}
                </span>
              </div>
              <div className="flex gap-2">
                <span className="text-muted-foreground w-24 shrink-0">Pins:</span>
                <span className="font-mono space-y-0.5">
                  {Object.entries(dataset.snapshot_pins).map(([table, pin]) => (
                    <span key={table} className="block">
                      {table} @ {pin ?? "(empty)"}
                    </span>
                  ))}
                </span>
              </div>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function FreshnessBadge({ detail }: { detail: FeatureViewDetail }) {
  const freshness = detail.freshness;
  if (!freshness) {
    return <Badge variant="outline">Freshness unknown</Badge>;
  }
  if (freshness.within_ttl === true) {
    return (
      <Badge variant="outline" className="border-green-500/40 bg-green-500/10 text-green-600 dark:text-green-400">
        Fresh
      </Badge>
    );
  }
  if (freshness.within_ttl === false) {
    return (
      <Badge variant="outline" className="border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400">
        Stale (TTL {formatTtl(detail.ttl_seconds)})
      </Badge>
    );
  }
  return <Badge variant="outline">Freshness unknown</Badge>;
}

function FeatureViewCard({
  detail,
  onUnregister,
}: {
  detail: FeatureViewDetail;
  onUnregister: () => void;
}) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-base flex items-center gap-2 min-w-0">
            <Boxes className="h-4 w-4 shrink-0" />
            <span className="font-mono truncate">{detail.name}</span>
            <Badge variant="secondary" className="gap-1 font-normal shrink-0">
              <KeyRound className="h-3 w-3" />
              {detail.entity}
            </Badge>
          </CardTitle>
          <Button
            variant="outline"
            size="sm"
            className="text-destructive hover:text-destructive shrink-0"
            onClick={onUnregister}
          >
            <Trash2 className="h-4 w-4 mr-1" />
            Unregister
          </Button>
        </div>
        {detail.description && (
          <p className="text-xs text-muted-foreground">{detail.description}</p>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <FreshnessBadge detail={detail} />
          {detail.freshness?.age_seconds != null && (
            <span className="text-xs text-muted-foreground flex items-center gap-1">
              <Clock className="h-3 w-3" />
              max event time {formatAge(detail.freshness.age_seconds)}
            </span>
          )}
          {detail.freshness && (
            <span className="text-xs text-muted-foreground italic">
              from Iceberg column stats — no scan
            </span>
          )}
        </div>

        <div className="grid grid-cols-2 lg:grid-cols-4 gap-x-6 gap-y-2 text-sm">
          <div>
            <div className="text-xs text-muted-foreground">Key Columns</div>
            <div className="flex flex-wrap gap-1 mt-0.5">
              {detail.key_columns.map((key, index) => (
                <Badge key={key} variant="outline" className="text-[10px] font-mono">
                  {index + 1}. {key}
                </Badge>
              ))}
            </div>
          </div>
          <div>
            <div className="text-xs text-muted-foreground">Event-Time Column</div>
            <div className="font-mono text-xs mt-1">{detail.event_time_column}</div>
          </div>
          <div>
            <div className="text-xs text-muted-foreground">TTL</div>
            <div className="text-xs mt-1">{formatTtl(detail.ttl_seconds)}</div>
          </div>
          <div>
            <div className="text-xs text-muted-foreground">Used By</div>
            <div className="text-xs mt-1">
              {detail.used_by_training_datasets} training dataset
              {detail.used_by_training_datasets === 1 ? "" : "s"}
            </div>
          </div>
        </div>

        <div>
          <div className="text-xs text-muted-foreground mb-2">
            Feature Columns ({detail.feature_columns.length})
          </div>
          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">Name</th>
                  <th className="px-4 py-2 text-left font-medium">Description</th>
                </tr>
              </thead>
              <tbody>
                {detail.feature_columns.map((col) => (
                  <tr key={col.name} className="border-t">
                    <td className="px-4 py-2 font-mono text-xs">{col.name}</td>
                    <td className="px-4 py-2 text-xs text-muted-foreground">
                      {col.description || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {(detail.owner || detail.tags.length > 0) && (
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            {detail.owner && <span>Owner: {detail.owner}</span>}
            {detail.tags.length > 0 && (
              <span className="flex items-center gap-1">
                Tags:
                {detail.tags.map((tag) => (
                  <Badge key={tag} variant="outline" className="text-[10px]">
                    {tag}
                  </Badge>
                ))}
              </span>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

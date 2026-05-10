"use client";

import { useEffect, useState, useMemo } from "react";
import {
  AlertCircle,
  Clock,
  Database,
  FileBox,
  FolderOpen,
  HardDrive,
  Loader2,
  RefreshCw,
  ScrollText,
  Server,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { TierBadge } from "./tier-badge";
import { S3BrowserDialog } from "./s3-file-browser";
import { getStorageBreakdown } from "@/lib/api";
import type { StorageTier, BucketStatus, StorageBucket, StorageCategory } from "@/types/storage";

interface BucketBreakdown {
  bucket_id?: string;
  bucket: string;
  name?: string;
  tiers?: StorageTier[];
  is_default?: boolean;
  status?: BucketStatus;
  category?: StorageCategory;
  total_bytes: number;
  object_count: number;
  size: {
    value: number;
    unit: string;
    formatted: string;
  };
  error?: string | null;
  truncated?: boolean;
  reachable?: boolean | null;
  stale?: boolean;
  last_good_at?: string | null;
}

interface StorageBreakdownResponse {
  multi_bucket_enabled: boolean;
  total_bytes: number;
  total_objects: number;
  total_size: {
    value: number;
    unit: string;
    formatted: string;
  };
  buckets: BucketBreakdown[];
  error?: string;
  fallback_error?: string;
  last_updated_at?: string | null;
  refresh_interval_seconds?: number | null;
  truncated?: boolean;
  stale?: boolean;
  compute_error?: string;
}

function formatRelative(iso?: string | null): string {
  if (!iso) return "never";
  const d = new Date(iso);
  const diff = (Date.now() - d.getTime()) / 1000;
  if (!isFinite(diff)) return "unknown";
  if (diff < 60) return `${Math.round(diff)}s ago`;
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
  return `${Math.round(diff / 86400)}d ago`;
}

interface StorageBreakdownDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /**
   * Called after a successful refresh (both initial load and manual Refresh
   * button). Lets the parent re-read whatever storage info it caches — e.g.
   * the total displayed in the main header bar.
   */
  onRefreshed?: () => void;
}

const CATEGORY_META: Record<
  string,
  { label: string; icon: typeof Database; description: string }
> = {
  iceberg: {
    label: "Iceberg Storage",
    icon: Database,
    description: "Apache Iceberg table data with tier-based routing",
  },
  logs: {
    label: "Workload Logs",
    icon: ScrollText,
    description: "Execution logs from jobs, reactors, and functions",
  },
  unstructured: {
    label: "Unstructured Data",
    icon: FileBox,
    description: "Files, documents, exports, and large objects",
  },
};

export function StorageBreakdownDialog({
  open,
  onOpenChange,
  onRefreshed,
}: StorageBreakdownDialogProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [breakdown, setBreakdown] = useState<StorageBreakdownResponse | null>(
    null
  );
  const [browseBucket, setBrowseBucket] = useState<StorageBucket | null>(null);

  const [refreshing, setRefreshing] = useState(false);

  const loadBreakdown = async (force = false) => {
    if (force) setRefreshing(true);
    else setLoading(true);
    setError(null);
    const result = await getStorageBreakdown(
      force ? { refresh: true } : undefined,
    );
    let ok = false;
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      const sortedData: StorageBreakdownResponse = {
        ...result.data,
        buckets: ([...result.data.buckets] as BucketBreakdown[]).sort(
          (a, b) => b.total_bytes - a.total_bytes
        ),
      };
      setBreakdown(sortedData);
      ok = true;
    }
    if (force) setRefreshing(false);
    else setLoading(false);
    // Tell the parent so the main header's cached total is updated too.
    if (ok && onRefreshed) onRefreshed();
  };

  useEffect(() => {
    if (open) {
      loadBreakdown(false);
    }
  }, [open]);

  // Group buckets by category
  const groupedBuckets = useMemo(() => {
    if (!breakdown) return {};
    const groups: Record<string, BucketBreakdown[]> = {};
    for (const bucket of breakdown.buckets) {
      const cat = bucket.category || "iceberg";
      if (!groups[cat]) groups[cat] = [];
      groups[cat].push(bucket);
    }
    return groups;
  }, [breakdown]);

  const categoryOrder: string[] = ["iceberg", "logs", "unstructured"];

  const openBrowseDialog = (bucket: BucketBreakdown) => {
    if (!bucket.bucket_id) return;
    setBrowseBucket({
      id: bucket.bucket_id,
      name: bucket.name || bucket.bucket,
      bucket_name: bucket.bucket,
      endpoint: "",
      region: "us-east-1",
      tiers: bucket.tiers || [],
      priority: 100,
      warehouse_prefix: "warehouse",
      description: null,
      metadata: {},
      status: bucket.status || "active",
      is_default: bucket.is_default || false,
      category: bucket.category || "iceberg",
      has_custom_credentials: false,
      created_at: "",
      updated_at: "",
    });
  };

  const renderBucketRow = (bucket: BucketBreakdown, index: number, showTiers: boolean) => (
    <TableRow key={bucket.bucket_id || index}>
      <TableCell className="font-medium">
        <div className="flex items-center gap-2">
          {bucket.is_default ? (
            <Database className="h-4 w-4 text-yellow-500" />
          ) : (
            <Server className="h-4 w-4 text-muted-foreground" />
          )}
          {bucket.name || bucket.bucket}
        </div>
      </TableCell>
      {showTiers && (
        <TableCell>
          <div className="flex flex-wrap gap-1">
            {bucket.tiers?.length ? (
              bucket.tiers.map((tier) => (
                <TierBadge key={tier} tier={tier} />
              ))
            ) : (
              <span className="text-xs text-muted-foreground">&mdash;</span>
            )}
          </div>
        </TableCell>
      )}
      <TableCell className="font-mono text-sm">{bucket.bucket}</TableCell>
      <TableCell className="text-right">
        <div className="flex items-center justify-end gap-1">
          <span className={bucket.stale ? "text-muted-foreground" : ""}>
            {bucket.object_count.toLocaleString()}
            {bucket.truncated ? "+" : ""}
          </span>
        </div>
      </TableCell>
      <TableCell className="text-right font-medium">
        <div className="flex flex-col items-end">
          <span className={bucket.stale ? "text-muted-foreground" : ""}>
            {bucket.size.formatted}
            {bucket.truncated ? "+" : ""}
          </span>
          {bucket.stale && bucket.last_good_at && (
            <span
              className="text-[10px] text-muted-foreground"
              title={bucket.error ?? "Last successful count preserved"}
            >
              stale · {formatRelative(bucket.last_good_at)}
            </span>
          )}
          {bucket.error && !bucket.stale && (
            <span
              className="text-[10px] text-destructive max-w-[180px] truncate"
              title={bucket.error}
            >
              {bucket.error}
            </span>
          )}
        </div>
      </TableCell>
      <TableCell>
        <Button
          variant="ghost"
          size="sm"
          className="h-8 w-8 p-0"
          onClick={() => openBrowseDialog(bucket)}
          disabled={!bucket.bucket_id || !!bucket.error}
          title="Browse bucket contents"
        >
          <FolderOpen className="h-4 w-4" />
        </Button>
      </TableCell>
    </TableRow>
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[95vw] sm:max-w-[900px] max-h-[80vh] overflow-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <HardDrive className="h-5 w-5" />
            Storage Breakdown
          </DialogTitle>
          <DialogDescription>
            View storage usage across all configured S3 buckets
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {loading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
          ) : breakdown ? (
            <>
              {/* Summary Section */}
              <div className="grid grid-cols-3 gap-4">
                <div className="border rounded-lg p-4">
                  <div className="text-sm text-muted-foreground mb-1">
                    Total Storage
                  </div>
                  <div className="text-2xl font-bold">
                    {breakdown.total_size.formatted}
                  </div>
                </div>
                <div className="border rounded-lg p-4">
                  <div className="text-sm text-muted-foreground mb-1">
                    Total Objects
                  </div>
                  <div className="text-2xl font-bold">
                    {breakdown.total_objects.toLocaleString()}
                  </div>
                </div>
                <div className="border rounded-lg p-4">
                  <div className="text-sm text-muted-foreground mb-1">
                    Categories
                  </div>
                  <div className="text-2xl font-bold">
                    {Object.keys(groupedBuckets).length}
                  </div>
                </div>
              </div>

              {/* Fallback Error Warning */}
              {breakdown.fallback_error && (
                <Alert>
                  <AlertCircle className="h-4 w-4" />
                  <AlertDescription>
                    Multi-bucket mode encountered an error, showing single
                    bucket fallback: {breakdown.fallback_error}
                  </AlertDescription>
                </Alert>
              )}

              {/* Buckets grouped by category */}
              <div className="flex items-center justify-between">
                <h3 className="text-lg font-medium">
                  Buckets ({breakdown.buckets.length})
                </h3>
                <div className="flex items-center gap-3">
                  {breakdown.last_updated_at && (
                    <div
                      className="flex items-center gap-1 text-xs text-muted-foreground"
                      title={
                        breakdown.refresh_interval_seconds
                          ? `Auto-refresh every ${Math.round(
                              breakdown.refresh_interval_seconds / 60,
                            )} min`
                          : "Last successful calculation"
                      }
                    >
                      <Clock className="h-3 w-3" />
                      Updated {formatRelative(breakdown.last_updated_at)}
                    </div>
                  )}
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => loadBreakdown(true)}
                    disabled={refreshing}
                  >
                    {refreshing ? (
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    ) : (
                      <RefreshCw className="mr-2 h-4 w-4" />
                    )}
                    {refreshing ? "Recalculating…" : "Refresh"}
                  </Button>
                </div>
              </div>

              {/* Banner when any bucket's value is stale from a past compute */}
              {breakdown.stale && (
                <Alert>
                  <AlertCircle className="h-4 w-4" />
                  <AlertDescription>
                    Some buckets couldn&apos;t be recalculated — showing the
                    last successful values for those. Hover the &quot;stale&quot;
                    label in the table for details.
                  </AlertDescription>
                </Alert>
              )}

              {breakdown.buckets.length === 0 ? (
                <div className="text-center py-8 text-muted-foreground">
                  No storage buckets found
                </div>
              ) : (
                <div className="space-y-4">
                  {categoryOrder
                    .filter((cat) => groupedBuckets[cat]?.length)
                    .map((cat) => {
                      const meta = CATEGORY_META[cat];
                      const Icon = meta?.icon || Database;
                      const buckets = groupedBuckets[cat];
                      const showTiers = cat === "iceberg";

                      return (
                        <div key={cat}>
                          <div className="flex items-center gap-2 mb-2">
                            <Icon className="h-4 w-4 text-muted-foreground" />
                            <span className="text-sm font-medium">
                              {meta?.label || cat} ({buckets.length}{" "}
                              {buckets.length === 1 ? "bucket" : "buckets"})
                            </span>
                          </div>
                          <div className="overflow-x-auto border rounded-lg">
                            <Table className="min-w-[600px]">
                              <TableHeader>
                                <TableRow>
                                  <TableHead>Name</TableHead>
                                  {showTiers && <TableHead>Tiers</TableHead>}
                                  <TableHead>S3 Bucket</TableHead>
                                  <TableHead className="text-right">
                                    Objects
                                  </TableHead>
                                  <TableHead className="text-right">
                                    Size
                                  </TableHead>
                                  <TableHead className="w-[80px]"></TableHead>
                                </TableRow>
                              </TableHeader>
                              <TableBody>
                                {buckets.map((bucket, index) =>
                                  renderBucketRow(bucket, index, showTiers)
                                )}
                              </TableBody>
                            </Table>
                          </div>
                        </div>
                      );
                    })}
                </div>
              )}
            </>
          ) : null}
        </div>
      </DialogContent>

      {/* S3 File Browser Dialog */}
      {browseBucket && (
        <S3BrowserDialog
          open={!!browseBucket}
          onOpenChange={(open) => {
            if (!open) setBrowseBucket(null);
          }}
          bucket={browseBucket}
        />
      )}
    </Dialog>
  );
}

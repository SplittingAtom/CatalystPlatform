"use client";

import { useEffect, useState } from "react";
import {
  AlertCircle,
  Database,
  FolderOpen,
  HardDrive,
  Loader2,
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
import type { StorageTier, BucketStatus, StorageBucket } from "@/types/storage";

interface BucketBreakdown {
  bucket_id?: string;
  bucket: string;
  name?: string;
  tiers?: StorageTier[];
  is_default?: boolean;
  status?: BucketStatus;
  total_bytes: number;
  object_count: number;
  size: {
    value: number;
    unit: string;
    formatted: string;
  };
  error?: string | null;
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
}

interface StorageBreakdownDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function StorageBreakdownDialog({
  open,
  onOpenChange,
}: StorageBreakdownDialogProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [breakdown, setBreakdown] = useState<StorageBreakdownResponse | null>(
    null
  );
  const [browseBucket, setBrowseBucket] = useState<StorageBucket | null>(null);

  const loadBreakdown = async () => {
    setLoading(true);
    setError(null);
    const result = await getStorageBreakdown();
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      // Sort buckets by size (largest first)
      // Cast API response to expected types
      const sortedData: StorageBreakdownResponse = {
        ...result.data,
        buckets: ([...result.data.buckets] as BucketBreakdown[])
          .sort((a, b) => b.total_bytes - a.total_bytes),
      };
      setBreakdown(sortedData);
    }
    setLoading(false);
  };

  useEffect(() => {
    if (open) {
      loadBreakdown();
    }
  }, [open]);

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
                    Storage Mode
                  </div>
                  <div className="text-2xl font-bold">
                    {breakdown.multi_bucket_enabled ? "Multi" : "Single"}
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

              {/* Buckets Table */}
              <div>
                <div className="flex items-center justify-between mb-4">
                  <h3 className="text-lg font-medium">
                    Buckets ({breakdown.buckets.length})
                  </h3>
                  <Button variant="outline" size="sm" onClick={loadBreakdown}>
                    <RefreshCw className="mr-2 h-4 w-4" />
                    Refresh
                  </Button>
                </div>

                {breakdown.buckets.length === 0 ? (
                  <div className="text-center py-8 text-muted-foreground">
                    No storage buckets found
                  </div>
                ) : (
                  <div className="overflow-x-auto border rounded-lg">
                    <Table className="min-w-[600px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead>Name</TableHead>
                          {breakdown.multi_bucket_enabled && (
                            <TableHead>Tiers</TableHead>
                          )}
                          <TableHead>S3 Bucket</TableHead>
                          <TableHead className="text-right">Objects</TableHead>
                          <TableHead className="text-right">Size</TableHead>
                          <TableHead className="w-[80px]"></TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {breakdown.buckets.map((bucket, index) => (
                          <TableRow key={bucket.bucket_id || index}>
                            <TableCell className="font-medium">
                              <div className="flex items-center gap-2">
                                {breakdown.multi_bucket_enabled ? (
                                  <>
                                    {bucket.is_default ? (
                                      <Database className="h-4 w-4 text-yellow-500" />
                                    ) : (
                                      <Server className="h-4 w-4 text-muted-foreground" />
                                    )}
                                    {bucket.name || bucket.bucket}
                                  </>
                                ) : (
                                  <>
                                    <Database className="h-4 w-4 text-primary" />
                                    {bucket.bucket}
                                  </>
                                )}
                              </div>
                            </TableCell>
                            {breakdown.multi_bucket_enabled && (
                              <TableCell>
                                <div className="flex flex-wrap gap-1">
                                  {bucket.tiers?.map((tier) => (
                                    <TierBadge key={tier} tier={tier} />
                                  )) || (
                                    <Badge variant="outline">None</Badge>
                                  )}
                                </div>
                              </TableCell>
                            )}
                            <TableCell className="font-mono text-sm">
                              {bucket.bucket}
                            </TableCell>
                            <TableCell className="text-right">
                              {bucket.error ? (
                                <span className="text-destructive text-xs">
                                  Error
                                </span>
                              ) : (
                                bucket.object_count.toLocaleString()
                              )}
                            </TableCell>
                            <TableCell className="text-right font-medium">
                              {bucket.error ? (
                                <span className="text-destructive text-xs">
                                  {bucket.error}
                                </span>
                              ) : (
                                bucket.size.formatted
                              )}
                            </TableCell>
                            <TableCell>
                              <Button
                                variant="ghost"
                                size="sm"
                                className="h-8 w-8 p-0"
                                onClick={() => {
                                  // Convert BucketBreakdown to StorageBucket for the dialog
                                  if (bucket.bucket_id) {
                                    setBrowseBucket({
                                      id: bucket.bucket_id,
                                      name: bucket.name || bucket.bucket,
                                      bucket_name: bucket.bucket,
                                      endpoint: "", // Not needed for browse
                                      region: "us-east-1",
                                      tiers: bucket.tiers || [],
                                      priority: 100,
                                      warehouse_prefix: "warehouse",
                                      description: null,
                                      metadata: {},
                                      status: bucket.status || "active",
                                      is_default: bucket.is_default || false,
                                      has_custom_credentials: false,
                                      created_at: "",
                                      updated_at: "",
                                    });
                                  }
                                }}
                                disabled={!bucket.bucket_id || !!bucket.error}
                                title="Browse bucket contents"
                              >
                                <FolderOpen className="h-4 w-4" />
                              </Button>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                )}
              </div>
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

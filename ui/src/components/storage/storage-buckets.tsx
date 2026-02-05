"use client";

import { useEffect, useState, useCallback } from "react";
import {
  AlertCircle,
  Edit,
  History,
  Loader2,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Star,
  Trash2,
  Zap,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { TierBadge, StatusBadge } from "./tier-badge";
import { BucketFormDialog } from "./bucket-form-dialog";
import { BucketHistoryDialog } from "./bucket-history-dialog";
import {
  listStorageBuckets,
  createStorageBucket,
  updateStorageBucket,
  deleteStorageBucket,
  testBucketConnectivity,
} from "@/lib/api";
import type {
  StorageBucket,
  StorageBucketCreate,
  StorageBucketUpdate,
} from "@/types/storage";

export function StorageBuckets() {
  const [buckets, setBuckets] = useState<StorageBucket[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Dialog states
  const [formDialogOpen, setFormDialogOpen] = useState(false);
  const [historyDialogOpen, setHistoryDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [selectedBucket, setSelectedBucket] = useState<StorageBucket | null>(
    null
  );

  // Test result states
  const [testingBucket, setTestingBucket] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<{
    bucketId: string;
    success: boolean;
    message: string;
  } | null>(null);

  const [submitting, setSubmitting] = useState(false);

  const loadBuckets = useCallback(async () => {
    setLoading(true);
    setError(null);
    const result = await listStorageBuckets(true, "iceberg");
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      // Sort by priority descending (higher numbers first)
      const sorted = [...result.data.buckets].sort((a, b) => b.priority - a.priority);
      setBuckets(sorted);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadBuckets();
  }, [loadBuckets]);

  const handleCreate = async (data: StorageBucketCreate | StorageBucketUpdate) => {
    const result = await createStorageBucket(data as StorageBucketCreate);
    if (result.error) {
      setError(result.error);
      throw new Error(result.error);
    }
    loadBuckets();
  };

  const handleUpdate = async (data: StorageBucketCreate | StorageBucketUpdate) => {
    if (!selectedBucket) return;
    const result = await updateStorageBucket(
      selectedBucket.id,
      data as StorageBucketUpdate
    );
    if (result.error) {
      setError(result.error);
      throw new Error(result.error);
    }
    loadBuckets();
  };

  const handleDelete = async () => {
    if (!selectedBucket) return;
    setSubmitting(true);
    const result = await deleteStorageBucket(selectedBucket.id);
    if (result.error) {
      setError(result.error);
    } else {
      setDeleteDialogOpen(false);
      setSelectedBucket(null);
      loadBuckets();
    }
    setSubmitting(false);
  };

  const handleTest = async (bucket: StorageBucket) => {
    setTestingBucket(bucket.id);
    setTestResult(null);
    const result = await testBucketConnectivity(bucket.id);
    if (result.data) {
      setTestResult({
        bucketId: bucket.id,
        success: result.data.success,
        message: result.data.message,
      });
    } else if (result.error) {
      setTestResult({
        bucketId: bucket.id,
        success: false,
        message: result.error,
      });
    }
    setTestingBucket(null);
  };

  const openEditDialog = (bucket: StorageBucket) => {
    setSelectedBucket(bucket);
    setFormDialogOpen(true);
  };

  const openHistoryDialog = (bucket: StorageBucket) => {
    setSelectedBucket(bucket);
    setHistoryDialogOpen(true);
  };

  const openDeleteDialog = (bucket: StorageBucket) => {
    setSelectedBucket(bucket);
    setDeleteDialogOpen(true);
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-medium">Iceberg Storage ({buckets.length})</h3>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={loadBuckets}>
            <RefreshCw className="mr-2 h-4 w-4" />
            Refresh
          </Button>
          <Button
            size="sm"
            onClick={() => {
              setSelectedBucket(null);
              setFormDialogOpen(true);
            }}
          >
            <Plus className="mr-2 h-4 w-4" />
            Add Bucket
          </Button>
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {testResult && (
        <Alert
          variant={testResult.success ? "default" : "destructive"}
          className={testResult.success ? "border-green-500" : ""}
        >
          <AlertDescription
            className={testResult.success ? "text-green-600" : ""}
          >
            {testResult.message}
          </AlertDescription>
        </Alert>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-8">
          <Loader2 className="h-6 w-6 animate-spin" />
        </div>
      ) : buckets.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          No storage buckets configured. Add a bucket to get started.
        </div>
      ) : (
        <div className="overflow-x-auto border rounded-lg">
          <Table className="min-w-[600px]">
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>S3 Bucket</TableHead>
                <TableHead>Endpoint</TableHead>
                <TableHead>Tiers</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Priority</TableHead>
                <TableHead className="w-12"></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {buckets.map((bucket) => (
                <TableRow key={bucket.id}>
                  <TableCell className="font-medium">
                    <div className="flex items-center gap-2">
                      {bucket.name}
                      {bucket.is_default && (
                        <Star className="h-4 w-4 text-yellow-500 fill-yellow-500" />
                      )}
                    </div>
                    {bucket.description && (
                      <div className="text-xs text-muted-foreground mt-1">
                        {bucket.description}
                      </div>
                    )}
                  </TableCell>
                  <TableCell className="font-mono text-sm">
                    {bucket.bucket_name}
                  </TableCell>
                  <TableCell className="text-sm max-w-xs truncate">
                    {bucket.endpoint}
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      {bucket.tiers.map((tier) => (
                        <TierBadge key={tier} tier={tier} />
                      ))}
                    </div>
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={bucket.status} />
                  </TableCell>
                  <TableCell className="text-sm">{bucket.priority}</TableCell>
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="sm" aria-label="Bucket actions">
                          <MoreHorizontal className="h-4 w-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem onClick={() => openEditDialog(bucket)}>
                          <Edit className="mr-2 h-4 w-4" />
                          Edit
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          onClick={() => handleTest(bucket)}
                          disabled={testingBucket === bucket.id}
                        >
                          {testingBucket === bucket.id ? (
                            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                          ) : (
                            <Zap className="mr-2 h-4 w-4" />
                          )}
                          Test Connection
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          onClick={() => openHistoryDialog(bucket)}
                        >
                          <History className="mr-2 h-4 w-4" />
                          View History
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          className="text-destructive"
                          onClick={() => openDeleteDialog(bucket)}
                        >
                          <Trash2 className="mr-2 h-4 w-4" />
                          Delete
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {/* Create/Edit Dialog */}
      <BucketFormDialog
        open={formDialogOpen}
        onOpenChange={setFormDialogOpen}
        bucket={selectedBucket}
        onSubmit={selectedBucket ? handleUpdate : handleCreate}
      />

      {/* History Dialog */}
      <BucketHistoryDialog
        open={historyDialogOpen}
        onOpenChange={setHistoryDialogOpen}
        bucket={selectedBucket}
      />

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete Storage Bucket</DialogTitle>
            <DialogDescription>
              Are you sure you want to delete{" "}
              <span className="font-medium">{selectedBucket?.name}</span>? This
              will mark the bucket as disabled. Existing data will not be
              affected.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setDeleteDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={handleDelete}
              disabled={submitting}
            >
              {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

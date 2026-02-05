"use client";

import { useEffect, useState, useCallback } from "react";
import {
  AlertCircle,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  listNamespaceOverrides,
  createNamespaceOverride,
  deleteNamespaceOverride,
  listStorageBuckets,
} from "@/lib/api";
import type {
  NamespaceBucketOverride,
  NamespaceBucketOverrideCreate,
  StorageBucket,
} from "@/types/storage";

export function NamespaceOverrides() {
  const [overrides, setOverrides] = useState<NamespaceBucketOverride[]>([]);
  const [buckets, setBuckets] = useState<StorageBucket[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Dialog states
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [selectedOverride, setSelectedOverride] =
    useState<NamespaceBucketOverride | null>(null);

  // Form state
  const [namespacePattern, setNamespacePattern] = useState("");
  const [selectedBucketId, setSelectedBucketId] = useState("");
  const [priority, setPriority] = useState("50");
  const [description, setDescription] = useState("");

  const [submitting, setSubmitting] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);

    const [overridesResult, bucketsResult] = await Promise.all([
      listNamespaceOverrides(),
      listStorageBuckets(),
    ]);

    if (overridesResult.error) {
      setError(overridesResult.error);
    } else if (overridesResult.data) {
      setOverrides(overridesResult.data.overrides);
    }

    if (bucketsResult.data) {
      setBuckets(bucketsResult.data.buckets);
    }

    setLoading(false);
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const resetForm = () => {
    setNamespacePattern("");
    setSelectedBucketId("");
    setPriority("50");
    setDescription("");
  };

  const handleCreate = async () => {
    setSubmitting(true);
    setError(null);

    const data: NamespaceBucketOverrideCreate = {
      namespace_pattern: namespacePattern,
      bucket_id: selectedBucketId,
      priority: Number(priority),
      description: description || undefined,
    };

    const result = await createNamespaceOverride(data);
    if (result.error) {
      setError(result.error);
    } else {
      setCreateDialogOpen(false);
      resetForm();
      loadData();
    }
    setSubmitting(false);
  };

  const handleDelete = async () => {
    if (!selectedOverride) return;
    setSubmitting(true);

    const result = await deleteNamespaceOverride(selectedOverride.id);
    if (result.error) {
      setError(result.error);
    } else {
      setDeleteDialogOpen(false);
      setSelectedOverride(null);
      loadData();
    }
    setSubmitting(false);
  };

  const openDeleteDialog = (override: NamespaceBucketOverride) => {
    setSelectedOverride(override);
    setDeleteDialogOpen(true);
  };

  const priorityNum = Number(priority);
  const isFormValid =
    namespacePattern.trim() !== "" &&
    selectedBucketId !== "" &&
    !isNaN(priorityNum) &&
    priorityNum >= 1 &&
    priorityNum <= 100;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-medium">
          Namespace Overrides ({overrides.length})
        </h3>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={loadData}>
            <RefreshCw className="mr-2 h-4 w-4" />
            Refresh
          </Button>
          <Button
            size="sm"
            onClick={() => {
              resetForm();
              setCreateDialogOpen(true);
            }}
            disabled={buckets.length === 0}
          >
            <Plus className="mr-2 h-4 w-4" />
            Add Override
          </Button>
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {buckets.length === 0 && !loading && (
        <Alert>
          <AlertDescription>
            You need to create at least one storage bucket before adding
            namespace overrides.
          </AlertDescription>
        </Alert>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-8">
          <Loader2 className="h-6 w-6 animate-spin" />
        </div>
      ) : overrides.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          No namespace overrides configured. Overrides let you route specific
          namespaces to particular buckets.
        </div>
      ) : (
        <div className="overflow-x-auto border rounded-lg">
          <Table className="min-w-[600px]">
            <TableHeader>
              <TableRow>
                <TableHead>Pattern</TableHead>
                <TableHead>Target Bucket</TableHead>
                <TableHead>Priority</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Created</TableHead>
                <TableHead className="w-12"></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {overrides.map((override) => (
                <TableRow key={override.id}>
                  <TableCell className="font-mono text-sm">
                    {override.namespace_pattern}
                  </TableCell>
                  <TableCell>{override.bucket_name || override.bucket_id}</TableCell>
                  <TableCell>{override.priority}</TableCell>
                  <TableCell className="text-muted-foreground max-w-xs truncate">
                    {override.description || "-"}
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {new Date(override.created_at).toLocaleDateString()}
                  </TableCell>
                  <TableCell>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-destructive hover:text-destructive"
                      onClick={() => openDeleteDialog(override)}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {/* Create Dialog */}
      <Dialog open={createDialogOpen} onOpenChange={setCreateDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add Namespace Override</DialogTitle>
            <DialogDescription>
              Route namespaces matching a pattern to a specific storage bucket.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-4">
            <div className="space-y-2">
              <Label htmlFor="pattern">Namespace Pattern *</Label>
              <Input
                id="pattern"
                placeholder="e.g., sales.* or analytics.gold.*"
                value={namespacePattern}
                onChange={(e) => setNamespacePattern(e.target.value)}
                className="font-mono"
              />
              <p className="text-xs text-muted-foreground">
                Use * as wildcard (e.g., &quot;sales.*&quot; matches
                &quot;sales.bronze&quot;, &quot;sales.gold&quot;)
              </p>
            </div>

            <div className="space-y-2">
              <Label htmlFor="bucket">Target Bucket *</Label>
              <Select
                value={selectedBucketId}
                onValueChange={setSelectedBucketId}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select a bucket" />
                </SelectTrigger>
                <SelectContent>
                  {buckets.map((bucket) => (
                    <SelectItem key={bucket.id} value={bucket.id}>
                      {bucket.name} ({bucket.bucket_name})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-2">
              <Label htmlFor="priority">Priority (1-100)</Label>
              <Input
                id="priority"
                type="number"
                min="1"
                max="100"
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                Higher priority overrides are checked first
              </p>
            </div>

            <div className="space-y-2">
              <Label htmlFor="description">Description</Label>
              <Input
                id="description"
                placeholder="Optional description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>
          </div>

          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setCreateDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              onClick={handleCreate}
              disabled={submitting || !isFormValid}
            >
              {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Create Override
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete Namespace Override</DialogTitle>
            <DialogDescription>
              Are you sure you want to delete the override for pattern{" "}
              <span className="font-mono font-medium">
                {selectedOverride?.namespace_pattern}
              </span>
              ? This action cannot be undone.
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

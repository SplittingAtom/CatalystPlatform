"use client";

import { useState, useEffect } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Loader2, AlertTriangle, RotateCcw, Clock } from "lucide-react";
import { rollbackTable } from "@/lib/api";
import type { SnapshotInfo } from "@/types/tables";

interface RollbackDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
  // String to preserve 64-bit precision (exceeds JS Number.MAX_SAFE_INTEGER)
  currentSnapshotId: string | null;
  snapshots: SnapshotInfo[];
  onSuccess: () => void;
}

function formatTimestamp(ms: number): string {
  return new Date(ms).toLocaleString();
}

export function RollbackDialog({
  open,
  onOpenChange,
  namespace,
  tableName,
  currentSnapshotId,
  snapshots,
  onSuccess,
}: RollbackDialogProps) {
  const [selectedSnapshotId, setSelectedSnapshotId] = useState<string>("");
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setSelectedSnapshotId("");
      setConfirmed(false);
      setError(null);
    }
  }, [open]);

  // Filter out current snapshot from available targets
  const availableSnapshots = snapshots.filter(
    (s) => s.snapshot_id !== currentSnapshotId
  );

  const selectedSnapshot = availableSnapshots.find(
    (s) => s.snapshot_id === selectedSnapshotId
  );

  const isValid = selectedSnapshotId && confirmed;

  async function handleRollback() {
    if (!isValid) return;

    setLoading(true);
    setError(null);

    const result = await rollbackTable(namespace, tableName, {
      snapshot_id: selectedSnapshotId,
    });

    setLoading(false);

    if (result.error) {
      setError(result.error);
      return;
    }

    if (result.data?.success) {
      onSuccess();
      onOpenChange(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <RotateCcw className="h-5 w-5" />
            Rollback Table
          </DialogTitle>
          <DialogDescription>
            Rollback{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {namespace}.{tableName}
            </code>{" "}
            to a previous snapshot
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <Alert className="bg-amber-50 dark:bg-amber-950/20 border-amber-200 dark:border-amber-800">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            <AlertDescription className="text-amber-800 dark:text-amber-200">
              Rolling back makes all data written after the target snapshot
              invisible. The data is not deleted and can be recovered by
              rolling forward.
            </AlertDescription>
          </Alert>

          {/* Current Snapshot Info */}
          {currentSnapshotId && (
            <div className="p-3 bg-muted rounded-md">
              <div className="flex items-center gap-2 text-sm">
                <Clock className="h-4 w-4 text-muted-foreground" />
                <span className="text-muted-foreground">Current snapshot:</span>
                <code className="font-mono">{currentSnapshotId}</code>
              </div>
            </div>
          )}

          {/* Snapshot Selection */}
          <div className="grid gap-2">
            <Label htmlFor="snapshot">Target Snapshot</Label>
            {availableSnapshots.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No previous snapshots available for rollback.
              </p>
            ) : (
              <>
                <Select
                  value={selectedSnapshotId}
                  onValueChange={setSelectedSnapshotId}
                >
                  <SelectTrigger>
                    <SelectValue placeholder="Select a snapshot" />
                  </SelectTrigger>
                  <SelectContent>
                    {availableSnapshots.map((snapshot) => (
                      <SelectItem
                        key={snapshot.snapshot_id}
                        value={snapshot.snapshot_id.toString()}
                      >
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs">
                            #{snapshot.snapshot_id}
                          </span>
                          <span className="text-muted-foreground text-xs">
                            {formatTimestamp(snapshot.timestamp_ms)}
                          </span>
                          {snapshot.operation && (
                            <Badge variant="outline" className="text-xs">
                              {snapshot.operation}
                            </Badge>
                          )}
                        </div>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>

                {/* Selected Snapshot Details */}
                {selectedSnapshot && (
                  <div className="p-3 bg-muted/50 rounded-md text-sm space-y-1">
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Timestamp:</span>
                      <span>{formatTimestamp(selectedSnapshot.timestamp_ms)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Operation:</span>
                      <Badge variant="outline">{selectedSnapshot.operation || "unknown"}</Badge>
                    </div>
                    {selectedSnapshot.summary["total-records"] && (
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">Records:</span>
                        <span className="font-mono">
                          {selectedSnapshot.summary["total-records"]}
                        </span>
                      </div>
                    )}
                  </div>
                )}
              </>
            )}
          </div>

          {/* Confirmation Checkbox */}
          {availableSnapshots.length > 0 && (
            <div className="flex items-start space-x-2">
              <Checkbox
                id="confirm"
                checked={confirmed}
                onCheckedChange={(checked) => setConfirmed(checked === true)}
              />
              <div className="grid gap-1.5 leading-none">
                <label
                  htmlFor="confirm"
                  className="text-sm font-medium leading-none peer-disabled:cursor-not-allowed peer-disabled:opacity-70"
                >
                  I understand this will change the visible data
                </label>
                <p className="text-xs text-muted-foreground">
                  All writes after the target snapshot will become invisible.
                </p>
              </div>
            </div>
          )}

          {error && (
            <Alert variant="destructive">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            onClick={handleRollback}
            disabled={!isValid || loading || availableSnapshots.length === 0}
          >
            {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Rollback
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

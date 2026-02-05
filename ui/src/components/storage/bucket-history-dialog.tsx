"use client";

import { useState, useEffect, useCallback, Fragment } from "react";
import { ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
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
import { getBucketHistory } from "@/lib/api";
import type { StorageBucket, StorageBucketHistoryItem } from "@/types/storage";

const CHANGE_TYPE_COLORS: Record<string, string> = {
  create: "bg-green-500",
  update: "bg-blue-500",
  delete: "bg-red-500",
};

interface BucketHistoryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  bucket: StorageBucket | null;
}

export function BucketHistoryDialog({
  open,
  onOpenChange,
  bucket,
}: BucketHistoryDialogProps) {
  const [history, setHistory] = useState<StorageBucketHistoryItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedRows, setExpandedRows] = useState<Set<number>>(new Set());

  const loadHistory = useCallback(async () => {
    if (!bucket) return;

    setLoading(true);
    setError(null);
    const result = await getBucketHistory(bucket.id);
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setHistory(result.data);
    }
    setLoading(false);
  }, [bucket]);

  useEffect(() => {
    if (open && bucket) {
      loadHistory();
    }
  }, [open, bucket, loadHistory]);

  const toggleRow = (id: number) => {
    setExpandedRows((prev) => {
      const newSet = new Set(prev);
      if (newSet.has(id)) {
        newSet.delete(id);
      } else {
        newSet.add(id);
      }
      return newSet;
    });
  };

  const formatConfig = (config: Record<string, unknown> | null): string => {
    if (!config) return "-";
    return JSON.stringify(config, null, 2);
  };

  const renderConfigDiff = (
    prev: Record<string, unknown> | null,
    next: Record<string, unknown> | null
  ) => {
    if (!prev && !next) return <span className="text-muted-foreground">-</span>;

    return (
      <div className="grid grid-cols-2 gap-4 text-xs font-mono">
        <div>
          <div className="font-medium text-muted-foreground mb-1">Previous</div>
          <pre className="bg-red-500/10 p-2 rounded overflow-x-auto max-h-48">
            {prev ? formatConfig(prev) : "(none)"}
          </pre>
        </div>
        <div>
          <div className="font-medium text-muted-foreground mb-1">New</div>
          <pre className="bg-green-500/10 p-2 rounded overflow-x-auto max-h-48">
            {next ? formatConfig(next) : "(deleted)"}
          </pre>
        </div>
      </div>
    );
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Bucket History</DialogTitle>
          <DialogDescription>
            Change history for{" "}
            <span className="font-medium">{bucket?.name || "bucket"}</span>
          </DialogDescription>
        </DialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {loading ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
        ) : history.length === 0 ? (
          <div className="text-center py-8 text-muted-foreground">
            No history available for this bucket.
          </div>
        ) : (
          <div className="overflow-x-auto border rounded-lg">
            <Table className="min-w-[600px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10"></TableHead>
                  <TableHead>Version</TableHead>
                  <TableHead>Change Type</TableHead>
                  <TableHead>Changed By</TableHead>
                  <TableHead>Timestamp</TableHead>
                  <TableHead>Reason</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {history.map((item) => (
                  <Fragment key={item.id}>
                    <TableRow
                      className="cursor-pointer hover:bg-muted/50"
                      onClick={() => toggleRow(item.id)}
                    >
                      <TableCell>
                        <Button variant="ghost" size="sm" className="h-6 w-6 p-0">
                          {expandedRows.has(item.id) ? (
                            <ChevronDown className="h-4 w-4" />
                          ) : (
                            <ChevronRight className="h-4 w-4" />
                          )}
                        </Button>
                      </TableCell>
                      <TableCell>v{item.version}</TableCell>
                      <TableCell>
                        <Badge className={CHANGE_TYPE_COLORS[item.change_type]}>
                          {item.change_type}
                        </Badge>
                      </TableCell>
                      <TableCell>{item.changed_by}</TableCell>
                      <TableCell className="text-sm text-muted-foreground">
                        {new Date(item.changed_at).toLocaleString()}
                      </TableCell>
                      <TableCell className="max-w-xs truncate">
                        {item.change_reason || "-"}
                      </TableCell>
                    </TableRow>
                    {expandedRows.has(item.id) && (
                      <TableRow>
                        <TableCell colSpan={6} className="p-4 bg-muted/30">
                          {renderConfigDiff(
                            item.previous_config,
                            item.new_config
                          )}
                        </TableCell>
                      </TableRow>
                    )}
                  </Fragment>
                ))}
              </TableBody>
            </Table>
          </div>
        )}

        <div className="flex justify-end pt-2">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

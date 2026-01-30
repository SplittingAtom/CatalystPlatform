"use client";

import { useState, useEffect } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Loader2, Clock, History, Table2, AlertTriangle } from "lucide-react";
import { getTableDataWithTimeTravel } from "@/lib/api";
import type { SnapshotInfo } from "@/types/tables";

interface TimeTravelViewerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  catalog: string;
  namespace: string;
  tableName: string;
  // String to preserve 64-bit precision (exceeds JS Number.MAX_SAFE_INTEGER)
  currentSnapshotId: string | null;
  snapshots: SnapshotInfo[];
  currentRowCount?: number;
}

function formatTimestamp(ms: number): string {
  return new Date(ms).toLocaleString();
}

function formatISOTimestamp(date: Date): string {
  return date.toISOString().slice(0, 19);
}

export function TimeTravelViewer({
  open,
  onOpenChange,
  catalog,
  namespace,
  tableName,
  currentSnapshotId,
  snapshots,
  currentRowCount,
}: TimeTravelViewerProps) {
  const [mode, setMode] = useState<"snapshot" | "timestamp">("snapshot");
  const [selectedSnapshotId, setSelectedSnapshotId] = useState<string>("");
  const [asOfTimestamp, setAsOfTimestamp] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewData, setPreviewData] = useState<{
    schema: Array<{ name: string; type: string }>;
    data: Record<string, unknown[]>;
    row_count: number;
    total_count: number;
  } | null>(null);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setSelectedSnapshotId("");
      setAsOfTimestamp("");
      setError(null);
      setPreviewData(null);
    }
  }, [open]);

  const selectedSnapshot = snapshots.find(
    (s) => s.snapshot_id === selectedSnapshotId
  );

  async function handleQuery() {
    setLoading(true);
    setError(null);
    setPreviewData(null);

    try {
      // Use string for snapshot_id to preserve precision (64-bit integers exceed JS safe integer range)
      const params: { limit?: number; snapshot_id?: string; as_of?: string } = {
        limit: 100,
      };

      if (mode === "snapshot" && selectedSnapshotId) {
        params.snapshot_id = selectedSnapshotId;
      } else if (mode === "timestamp" && asOfTimestamp) {
        params.as_of = asOfTimestamp;
      }

      const result = await getTableDataWithTimeTravel(
        catalog,
        namespace,
        tableName,
        params
      );

      if (result.error) {
        setError(result.error);
        return;
      }

      if (result.data) {
        setPreviewData(result.data);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "An unexpected error occurred");
    } finally {
      setLoading(false);
    }
  }

  const canQuery =
    (mode === "snapshot" && selectedSnapshotId) ||
    (mode === "timestamp" && asOfTimestamp);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl max-h-[90vh] flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <History className="h-5 w-5" />
            Time Travel Viewer
          </DialogTitle>
          <DialogDescription>
            Query{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {catalog}.{namespace}.{tableName}
            </code>{" "}
            at a historical point in time
          </DialogDescription>
        </DialogHeader>

        <div className="flex-1 overflow-hidden flex flex-col gap-4">
          <Tabs value={mode} onValueChange={(v) => setMode(v as "snapshot" | "timestamp")}>
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="snapshot" className="flex items-center gap-2">
                <Table2 className="h-4 w-4" />
                By Snapshot
              </TabsTrigger>
              <TabsTrigger value="timestamp" className="flex items-center gap-2">
                <Clock className="h-4 w-4" />
                By Timestamp
              </TabsTrigger>
            </TabsList>

            <TabsContent value="snapshot" className="space-y-4">
              <div className="grid gap-2">
                <Label htmlFor="snapshot">Select Snapshot</Label>
                <Select
                  value={selectedSnapshotId}
                  onValueChange={setSelectedSnapshotId}
                >
                  <SelectTrigger>
                    <SelectValue placeholder="Select a snapshot" />
                  </SelectTrigger>
                  <SelectContent>
                    {snapshots.map((snapshot) => (
                      <SelectItem
                        key={snapshot.snapshot_id}
                        value={snapshot.snapshot_id}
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
                          {snapshot.snapshot_id === currentSnapshotId && (
                            <Badge variant="default" className="text-xs">
                              Current
                            </Badge>
                          )}
                        </div>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>

                {selectedSnapshot && (
                  <div className="p-3 bg-muted/50 rounded-md text-sm space-y-1">
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Timestamp:</span>
                      <span>{formatTimestamp(selectedSnapshot.timestamp_ms)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Operation:</span>
                      <Badge variant="outline">
                        {selectedSnapshot.operation || "unknown"}
                      </Badge>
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
              </div>
            </TabsContent>

            <TabsContent value="timestamp" className="space-y-4">
              <div className="grid gap-2">
                <Label htmlFor="timestamp">As Of Timestamp (ISO 8601)</Label>
                <div className="flex gap-2">
                  <Input
                    id="timestamp"
                    type="datetime-local"
                    value={asOfTimestamp}
                    onChange={(e) => setAsOfTimestamp(e.target.value)}
                    className="flex-1"
                  />
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      const now = new Date();
                      now.setHours(now.getHours() - 1);
                      setAsOfTimestamp(formatISOTimestamp(now));
                    }}
                  >
                    1h ago
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      const now = new Date();
                      now.setDate(now.getDate() - 1);
                      setAsOfTimestamp(formatISOTimestamp(now));
                    }}
                  >
                    1d ago
                  </Button>
                </div>
                <p className="text-xs text-muted-foreground">
                  Query data as it existed at the specified time
                </p>
              </div>
            </TabsContent>
          </Tabs>

          <div className="flex items-center gap-2">
            <Button onClick={handleQuery} disabled={!canQuery || loading}>
              {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Query Historical Data
            </Button>
            {currentRowCount !== undefined && previewData && (
              <div className="text-sm text-muted-foreground">
                Current: {currentRowCount.toLocaleString()} rows | Historical:{" "}
                {previewData.total_count.toLocaleString()} rows
                {previewData.total_count !== currentRowCount && (
                  <Badge
                    variant={
                      previewData.total_count < currentRowCount
                        ? "secondary"
                        : "default"
                    }
                    className="ml-2"
                  >
                    {previewData.total_count < currentRowCount ? "-" : "+"}
                    {Math.abs(previewData.total_count - currentRowCount).toLocaleString()}
                  </Badge>
                )}
              </div>
            )}
          </div>

          {error && (
            <Alert variant="destructive">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {previewData && (
            <div className="flex-1 overflow-hidden border rounded-md">
              <ScrollArea className="h-[400px]">
                <table className="w-full text-sm">
                  <thead className="bg-muted sticky top-0">
                    <tr>
                      {previewData.schema.map((col) => (
                        <th
                          key={col.name}
                          className="px-4 py-2 text-left font-medium whitespace-nowrap"
                        >
                          <div className="flex flex-col">
                            <span>{col.name}</span>
                            <span className="text-xs text-muted-foreground font-normal">
                              {col.type}
                            </span>
                          </div>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {previewData.row_count > 0 ? (
                      Array.from({ length: previewData.row_count }).map((_, rowIdx) => (
                        <tr key={rowIdx} className="border-t hover:bg-muted/50">
                          {previewData.schema.map((col) => {
                            const value = previewData.data[col.name]?.[rowIdx];
                            const displayValue =
                              value === null || value === undefined
                                ? ""
                                : typeof value === "object"
                                ? JSON.stringify(value)
                                : String(value);
                            return (
                              <td
                                key={col.name}
                                className="px-4 py-2 font-mono text-xs whitespace-nowrap"
                              >
                                {displayValue || (
                                  <span className="text-muted-foreground italic">
                                    null
                                  </span>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td
                          colSpan={previewData.schema.length}
                          className="px-4 py-8 text-center text-muted-foreground"
                        >
                          No data at this point in time
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </ScrollArea>
              {previewData.row_count < previewData.total_count && (
                <div className="px-4 py-2 text-xs text-muted-foreground bg-muted border-t">
                  Showing {previewData.row_count} of {previewData.total_count.toLocaleString()} rows
                </div>
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

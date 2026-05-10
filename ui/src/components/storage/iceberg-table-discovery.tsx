"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  RefreshCw,
  Search,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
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
import {
  adoptBucketIcebergTables,
  listStorageBuckets,
  openBucketIcebergScanStream,
} from "@/lib/api";
import type {
  AdoptIcebergTableResult,
  DiscoveredIcebergTable,
  StorageBucket,
} from "@/types/storage";

interface AdoptionSummary {
  adopted: number;
  failed: number;
  failures: AdoptIcebergTableResult[];
}

interface ScanStreamState {
  bucketId: string;
  bucketName: string;
  warehousePrefix: string;
  tables: DiscoveredIcebergTable[];
  scanned: number;
  tablesFound: number;
  alreadyRegisteredCount: number;
  newCount: number;
  done: boolean;
}

type ScanEvent =
  | {
      type: "start";
      bucket_id: string;
      bucket_name: string;
      warehouse_prefix: string;
    }
  | { type: "progress"; scanned: number; tables_found: number }
  | { type: "table"; data: DiscoveredIcebergTable }
  | {
      type: "done";
      total_discovered: number;
      already_registered_count: number;
      new_count: number;
      scanned: number;
    }
  | { type: "error"; message: string; status?: number };

function tableKey(t: { namespace: string; table_name: string }): string {
  return `${t.namespace}.${t.table_name}`;
}

function formatSize(bytes: number): string {
  if (!bytes) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let size = bytes;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(size >= 10 ? 0 : 1)} ${units[unit]}`;
}

export function IcebergTableDiscovery() {
  const [buckets, setBuckets] = useState<StorageBucket[]>([]);
  const [loadingBuckets, setLoadingBuckets] = useState(true);
  const [bucketsError, setBucketsError] = useState<string | null>(null);

  const [scanningBucketId, setScanningBucketId] = useState<string | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  const [scanState, setScanState] = useState<ScanStreamState | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [adopting, setAdopting] = useState(false);
  const [adoptSummary, setAdoptSummary] = useState<AdoptionSummary | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadBuckets = useCallback(async () => {
    setLoadingBuckets(true);
    setBucketsError(null);
    const result = await listStorageBuckets(false, "iceberg");
    if (result.error) {
      setBucketsError(result.error);
    } else if (result.data) {
      setBuckets(
        [...result.data.buckets].sort((a, b) => a.name.localeCompare(b.name)),
      );
    }
    setLoadingBuckets(false);
  }, []);

  useEffect(() => {
    loadBuckets();
  }, [loadBuckets]);

  const runStreamingScan = useCallback(async (bucketId: string) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setScanError(null);
    setAdoptSummary(null);
    setSelectedKeys(new Set());
    setScanState({
      bucketId,
      bucketName: "",
      warehousePrefix: "",
      tables: [],
      scanned: 0,
      tablesFound: 0,
      alreadyRegisteredCount: 0,
      newCount: 0,
      done: false,
    });

    try {
      const response = await openBucketIcebergScanStream(bucketId, controller.signal);
      if (!response.ok || !response.body) {
        const text = await response.text().catch(() => "");
        throw new Error(text || `HTTP ${response.status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      const handleEvent = (event: ScanEvent) => {
        setScanState((prev) => {
          if (!prev) return prev;
          if (event.type === "start") {
            return {
              ...prev,
              bucketName: event.bucket_name,
              warehousePrefix: event.warehouse_prefix,
            };
          }
          if (event.type === "progress") {
            return {
              ...prev,
              scanned: event.scanned,
              tablesFound: event.tables_found,
            };
          }
          if (event.type === "table") {
            const key = tableKey(event.data);
            // Skip if already in list (shouldn't happen, but defensive)
            if (prev.tables.some((t) => tableKey(t) === key)) return prev;
            const newTables = [...prev.tables, event.data];
            const alreadyRegisteredCount =
              prev.alreadyRegisteredCount + (event.data.already_registered ? 1 : 0);
            const newCount = prev.newCount + (event.data.already_registered ? 0 : 1);
            return {
              ...prev,
              tables: newTables,
              tablesFound: prev.tablesFound + 1,
              alreadyRegisteredCount,
              newCount,
            };
          }
          if (event.type === "done") {
            return {
              ...prev,
              done: true,
              scanned: event.scanned,
            };
          }
          return prev;
        });

        if (event.type === "table" && !event.data.already_registered) {
          setSelectedKeys((prev) => {
            const next = new Set(prev);
            next.add(tableKey(event.data));
            return next;
          });
        }
        if (event.type === "error") {
          setScanError(event.message);
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx: number;
        while ((idx = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, idx).trim();
          buffer = buffer.slice(idx + 1);
          if (!line) continue;
          try {
            handleEvent(JSON.parse(line) as ScanEvent);
          } catch (err) {
            console.error("Failed to parse scan event", err, line);
          }
        }
      }
      // Flush any trailing line
      if (buffer.trim()) {
        try {
          handleEvent(JSON.parse(buffer.trim()) as ScanEvent);
        } catch (err) {
          console.error("Failed to parse trailing scan event", err, buffer);
        }
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") return;
      setScanError((err as Error).message);
    } finally {
      setScanState((prev) => (prev ? { ...prev, done: true } : prev));
      setScanningBucketId(null);
      if (abortRef.current === controller) abortRef.current = null;
    }
  }, []);

  const handleScan = (bucket: StorageBucket) => {
    setScanningBucketId(bucket.id);
    setDialogOpen(true);
    runStreamingScan(bucket.id);
  };

  const selectableTables = useMemo(
    () => scanState?.tables.filter((t) => !t.already_registered) ?? [],
    [scanState],
  );

  const allSelectableSelected = useMemo(
    () =>
      selectableTables.length > 0 &&
      selectableTables.every((t) => selectedKeys.has(tableKey(t))),
    [selectableTables, selectedKeys],
  );

  const toggleOne = (t: DiscoveredIcebergTable) => {
    if (t.already_registered) return;
    const key = tableKey(t);
    const next = new Set(selectedKeys);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    setSelectedKeys(next);
  };

  const toggleAll = () => {
    if (allSelectableSelected) {
      setSelectedKeys(new Set());
    } else {
      setSelectedKeys(new Set(selectableTables.map(tableKey)));
    }
  };

  const handleAdopt = async () => {
    if (!scanState || selectedKeys.size === 0) return;
    const toAdopt = scanState.tables
      .filter((t) => selectedKeys.has(tableKey(t)))
      .map((t) => ({
        namespace: t.namespace,
        table_name: t.table_name,
        metadata_location: t.metadata_location,
      }));

    setAdopting(true);
    setAdoptSummary(null);
    const result = await adoptBucketIcebergTables(scanState.bucketId, toAdopt);
    setAdopting(false);
    if (result.error) {
      setScanError(result.error);
      return;
    }
    if (result.data) {
      const data = result.data;
      setAdoptSummary({
        adopted: data.adopted_count,
        failed: data.failed_count,
        failures: data.results.filter((r) => !r.success),
      });
      const adoptedIds = new Set(
        data.results.filter((r) => r.success).map((r) => r.identifier),
      );
      setScanState((prev) =>
        prev
          ? {
              ...prev,
              tables: prev.tables.map((t) =>
                adoptedIds.has(tableKey(t))
                  ? { ...t, already_registered: true }
                  : t,
              ),
              alreadyRegisteredCount:
                prev.alreadyRegisteredCount + data.adopted_count,
              newCount: prev.newCount - data.adopted_count,
            }
          : prev,
      );
      setSelectedKeys(new Set());
    }
  };

  const cancelScan = () => {
    abortRef.current?.abort();
    setScanningBucketId(null);
    setScanState((prev) => (prev ? { ...prev, done: true } : prev));
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Search className="h-5 w-5" />
              Discover Iceberg Tables
            </CardTitle>
            <CardDescription>
              Scan iceberg-category buckets for existing Iceberg tables that are
              not yet registered in the catalog. Select discovered tables to
              adopt them without rewriting any data.
            </CardDescription>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={loadBuckets}
            disabled={loadingBuckets}
          >
            <RefreshCw className={`h-4 w-4 ${loadingBuckets ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {bucketsError && (
          <Alert variant="destructive" className="mb-4">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>{bucketsError}</AlertDescription>
          </Alert>
        )}
        {loadingBuckets ? (
          <div className="text-sm text-muted-foreground">Loading buckets…</div>
        ) : buckets.length === 0 ? (
          <div className="text-sm text-muted-foreground">
            No iceberg-category buckets configured. Add one in the Storage tab.
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Bucket</TableHead>
                <TableHead>S3 Bucket</TableHead>
                <TableHead>Warehouse Prefix</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {buckets.map((b) => (
                <TableRow key={b.id}>
                  <TableCell className="font-medium">{b.name}</TableCell>
                  <TableCell className="font-mono text-xs">{b.bucket_name}</TableCell>
                  <TableCell className="font-mono text-xs">
                    {b.warehouse_prefix || "(root)"}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => handleScan(b)}
                      disabled={scanningBucketId === b.id}
                    >
                      {scanningBucketId === b.id ? (
                        <>
                          <Loader2 className="h-3 w-3 mr-1 animate-spin" />
                          Scanning…
                        </>
                      ) : (
                        <>
                          <Search className="h-3 w-3 mr-1" />
                          Scan
                        </>
                      )}
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="sm:max-w-none w-[95vw] max-h-[90vh] overflow-hidden flex flex-col">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              {scanState?.bucketName
                ? `Iceberg tables in ${scanState.bucketName}`
                : "Scan results"}
              {scanState && !scanState.done && (
                <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
              )}
            </DialogTitle>
            <DialogDescription>
              {scanState ? (
                scanState.done ? (
                  <>
                    Scanned <strong>{scanState.scanned.toLocaleString()}</strong>{" "}
                    objects. Found <strong>{scanState.tablesFound}</strong>{" "}
                    table{scanState.tablesFound === 1 ? "" : "s"}:{" "}
                    <strong>{scanState.newCount}</strong> new,{" "}
                    <strong>{scanState.alreadyRegisteredCount}</strong> already
                    registered.
                  </>
                ) : (
                  <>
                    Scanning… <strong>{scanState.scanned.toLocaleString()}</strong>{" "}
                    objects examined,{" "}
                    <strong>{scanState.tablesFound}</strong> table
                    {scanState.tablesFound === 1 ? "" : "s"} found so far.
                  </>
                )
              ) : (
                "Starting scan…"
              )}
            </DialogDescription>
          </DialogHeader>

          {scanError && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{scanError}</AlertDescription>
            </Alert>
          )}

          {adoptSummary && (
            <Alert
              variant={adoptSummary.failed > 0 ? "destructive" : "default"}
            >
              {adoptSummary.failed > 0 ? (
                <XCircle className="h-4 w-4" />
              ) : (
                <CheckCircle2 className="h-4 w-4" />
              )}
              <AlertDescription>
                Adopted {adoptSummary.adopted} table
                {adoptSummary.adopted === 1 ? "" : "s"}
                {adoptSummary.failed > 0 && (
                  <>
                    {"; "}
                    {adoptSummary.failed} failed:
                    <ul className="list-disc ml-5 mt-1 text-xs">
                      {adoptSummary.failures.map((f) => (
                        <li key={f.identifier}>
                          <span className="font-mono">{f.identifier}</span>:{" "}
                          {f.error ?? "unknown error"}
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </AlertDescription>
            </Alert>
          )}

          {scanState && scanState.tables.length > 0 && (
            <div className="flex-1 min-h-0 flex flex-col border rounded-md">
              <div className="flex items-center gap-3 px-3 py-2 border-b bg-muted/40 text-xs font-medium text-muted-foreground">
                <Checkbox
                  checked={allSelectableSelected}
                  onCheckedChange={toggleAll}
                  disabled={selectableTables.length === 0}
                  aria-label="Select all"
                />
                <span className="flex-1">
                  {selectedKeys.size} of {selectableTables.length} selectable
                  tables selected
                </span>
              </div>
              <div className="flex-1 min-h-0 overflow-y-auto divide-y">
                {scanState.tables.map((t) => {
                  const key = tableKey(t);
                  return (
                    <div
                      key={key}
                      className={`flex gap-3 px-3 py-2 ${
                        t.already_registered ? "opacity-60" : ""
                      }`}
                    >
                      <div className="pt-1">
                        <Checkbox
                          checked={selectedKeys.has(key)}
                          onCheckedChange={() => toggleOne(t)}
                          disabled={t.already_registered}
                        />
                      </div>
                      <div className="flex-1 min-w-0 space-y-1">
                        <div className="flex items-center gap-3 flex-wrap">
                          <span className="font-mono text-sm">
                            <span className="text-muted-foreground">
                              {t.namespace}.
                            </span>
                            <span className="font-medium">{t.table_name}</span>
                          </span>
                          {t.already_registered ? (
                            <Badge variant="secondary">Registered</Badge>
                          ) : (
                            <Badge variant="default">New</Badge>
                          )}
                          {t.metadata_scan_partial && (
                            <Badge
                              variant="outline"
                              className="border-amber-500 text-amber-600"
                              title="Metadata directory too large to fully scan — the adopted version may not be the latest snapshot."
                            >
                              Partial scan
                            </Badge>
                          )}
                          <span className="text-xs text-muted-foreground ml-auto">
                            {formatSize(t.size_bytes)}
                          </span>
                        </div>
                        <div
                          className="font-mono text-xs text-muted-foreground break-all"
                          title={t.metadata_location}
                        >
                          {t.metadata_location}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {scanState && scanState.done && scanState.tables.length === 0 && !scanError && (
            <div className="text-sm text-muted-foreground py-6 text-center">
              No Iceberg tables found in this bucket.
            </div>
          )}

          <DialogFooter>
            {scanState && !scanState.done ? (
              <Button variant="outline" onClick={cancelScan}>
                Cancel Scan
              </Button>
            ) : (
              <Button variant="outline" onClick={() => setDialogOpen(false)}>
                Close
              </Button>
            )}
            <Button
              onClick={handleAdopt}
              disabled={adopting || selectedKeys.size === 0}
            >
              {adopting ? (
                <>
                  <Loader2 className="h-4 w-4 mr-1 animate-spin" />
                  Importing…
                </>
              ) : (
                <>Import Selected ({selectedKeys.size})</>
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

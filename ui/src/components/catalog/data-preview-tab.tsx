"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { RefreshCw, ExternalLink, AlertCircle, Database, FileText, HardDrive } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { executeSql, type QueryResult } from "@/lib/api";
import { ColumnStatsPopover } from "@/components/query/column-stats-popover";

interface SnapshotStats {
  totalRecords: string | null;
  totalFilesSize: string | null;
  totalDataFiles: string | null;
}

interface DataPreviewTabProps {
  tablePath: string;
  schema: Array<{ field_id: number; name: string; type: string; nullable: boolean }>;
  snapshotStats: SnapshotStats;
  isActive: boolean;
  onQueryTable?: (tablePath: string) => void;
}

const ROW_LIMITS = [10, 25, 50, 100] as const;

function formatBytes(bytes: string | null): string {
  if (!bytes) return "N/A";
  const num = parseInt(bytes, 10);
  if (isNaN(num)) return bytes;
  const units = ["B", "KB", "MB", "GB", "TB"];
  let unitIndex = 0;
  let size = num;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex++;
  }
  return `${size.toFixed(1)} ${units[unitIndex]}`;
}

function formatNumber(value: string | null): string {
  if (!value) return "N/A";
  const num = parseInt(value, 10);
  if (isNaN(num)) return value;
  return num.toLocaleString();
}

function truncateValue(value: unknown, maxLen: number = 120): string {
  if (value === null || value === undefined) return "";
  const str = String(value);
  if (str.length <= maxLen) return str;
  return str.slice(0, maxLen) + "\u2026";
}

export function DataPreviewTab({
  tablePath,
  schema,
  snapshotStats,
  isActive,
  onQueryTable,
}: DataPreviewTabProps) {
  const [rowLimit, setRowLimit] = useState<number>(10);
  const [data, setData] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const hasFetched = useRef(false);
  const requestIdRef = useRef(0);

  const fetchPreview = useCallback(async (limit: number) => {
    const requestId = ++requestIdRef.current;
    setLoading(true);
    setError(null);

    try {
      // tablePath is server-derived from catalog tree, limit from ROW_LIMITS constant
      const sql = `SELECT * FROM ${tablePath} LIMIT ${limit}`;
      const result = await executeSql(sql);

      // Discard result if a newer request has been issued
      if (requestIdRef.current !== requestId) return;

      if (result.error) {
        setError(result.error);
        setData(null);
      } else if (result.data) {
        setData(result.data);
      }
    } catch (err) {
      if (requestIdRef.current !== requestId) return;
      setError(err instanceof Error ? err.message : "Failed to load preview");
      setData(null);
    } finally {
      if (requestIdRef.current === requestId) {
        setLoading(false);
      }
    }
  }, [tablePath]);

  // Lazy load: fetch only when tab becomes active for the first time
  useEffect(() => {
    if (isActive && !hasFetched.current) {
      hasFetched.current = true;
      fetchPreview(rowLimit);
    }
  }, [isActive, fetchPreview, rowLimit]);

  // Reset when table path changes
  useEffect(() => {
    hasFetched.current = false;
    setData(null);
    setError(null);
  }, [tablePath]);

  function handleLimitChange(value: string) {
    const newLimit = parseInt(value, 10);
    setRowLimit(newLimit);
    fetchPreview(newLimit);
  }

  function handleRefresh() {
    fetchPreview(rowLimit);
  }

  const previewSql = `SELECT * FROM ${tablePath} LIMIT ${rowLimit}`;
  const columns = data?.schema ?? schema.map((s) => ({ name: s.name, type: s.type }));

  return (
    <div className="space-y-4">
      {/* Stats bar */}
      <div className="grid grid-cols-3 gap-4">
        <Card>
          <CardContent className="pt-4 pb-3 flex items-center gap-3">
            <Database className="h-5 w-5 text-muted-foreground shrink-0" />
            <div>
              <div className="text-lg font-bold leading-none">
                {formatNumber(snapshotStats.totalRecords)}
              </div>
              <div className="text-xs text-muted-foreground mt-1">Total Records</div>
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-4 pb-3 flex items-center gap-3">
            <HardDrive className="h-5 w-5 text-muted-foreground shrink-0" />
            <div>
              <div className="text-lg font-bold leading-none">
                {formatBytes(snapshotStats.totalFilesSize)}
              </div>
              <div className="text-xs text-muted-foreground mt-1">Data Size</div>
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-4 pb-3 flex items-center gap-3">
            <FileText className="h-5 w-5 text-muted-foreground shrink-0" />
            <div>
              <div className="text-lg font-bold leading-none">
                {formatNumber(snapshotStats.totalDataFiles)}
              </div>
              <div className="text-xs text-muted-foreground mt-1">Data Files</div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Controls */}
      <div className="flex items-center gap-2">
        <div className="flex items-center gap-2">
          <span className="text-sm text-muted-foreground">Rows:</span>
          <Select value={String(rowLimit)} onValueChange={handleLimitChange}>
            <SelectTrigger className="w-20 h-8">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ROW_LIMITS.map((limit) => (
                <SelectItem key={limit} value={String(limit)}>
                  {limit}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="outline"
                size="sm"
                onClick={handleRefresh}
                disabled={loading}
              >
                <RefreshCw className={`h-4 w-4 mr-1 ${loading ? "animate-spin" : ""}`} />
                Refresh
              </Button>
            </TooltipTrigger>
            <TooltipContent>Reload preview data</TooltipContent>
          </Tooltip>
        </TooltipProvider>

        <div className="flex-1" />

        {onQueryTable && (
          <TooltipProvider>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => onQueryTable(tablePath)}
                >
                  <ExternalLink className="h-4 w-4 mr-1" />
                  Query this table
                </Button>
              </TooltipTrigger>
              <TooltipContent>Open in Query tab with SELECT * query</TooltipContent>
            </Tooltip>
          </TooltipProvider>
        )}
      </div>

      {/* Data table */}
      {loading && !data ? (
        <LoadingSkeleton columnCount={Math.min(columns.length, 6)} />
      ) : error ? (
        <ErrorState error={error} onRetry={handleRefresh} />
      ) : data && data.row_count > 0 ? (
        <>
          <div className="border rounded-md overflow-auto max-h-[500px]">
            <table className="w-full text-sm">
              <thead className="bg-muted sticky top-0 z-10">
                <tr>
                  {data.schema.map((col) => (
                    <th
                      key={col.name}
                      className="px-3 py-2 text-left font-medium whitespace-nowrap"
                    >
                      <div className="flex items-center gap-1.5">
                        <span>{col.name}</span>
                        <Badge variant="outline" className="text-[10px] px-1 py-0 font-normal">
                          {col.type}
                        </Badge>
                        <ColumnStatsPopover
                          columnName={col.name}
                          columnType={col.type}
                          sql={previewSql}
                        />
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {Array.from({ length: data.row_count }, (_, rowIdx) => (
                  <tr key={rowIdx} className="border-t hover:bg-accent/30">
                    {data.schema.map((col) => {
                      const value = data.data[col.name]?.[rowIdx];
                      const isNull = value === null || value === undefined;
                      return (
                        <td
                          key={col.name}
                          className={`px-3 py-1.5 font-mono text-xs whitespace-nowrap ${
                            isNull ? "text-muted-foreground/50 italic" : ""
                          }`}
                        >
                          {isNull ? "NULL" : truncateValue(value)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="text-xs text-muted-foreground">
            Showing {data.row_count} of {formatNumber(snapshotStats.totalRecords)} rows
            {data.execution_time_ms != null && (
              <span> &middot; {data.execution_time_ms}ms</span>
            )}
          </div>
        </>
      ) : data && data.row_count === 0 ? (
        <div className="text-center py-12 text-muted-foreground border rounded-md">
          This table has no data yet.
        </div>
      ) : null}
    </div>
  );
}

function LoadingSkeleton({ columnCount }: { columnCount: number }) {
  return (
    <div className="border rounded-md overflow-hidden">
      <table className="w-full text-sm">
        <thead className="bg-muted">
          <tr>
            {Array.from({ length: columnCount }, (_, i) => (
              <th key={i} className="px-3 py-2">
                <Skeleton className="h-4 w-20" />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Array.from({ length: 5 }, (_, rowIdx) => (
            <tr key={rowIdx} className="border-t">
              {Array.from({ length: columnCount }, (_, colIdx) => (
                <td key={colIdx} className="px-3 py-2">
                  <Skeleton className="h-3 w-full" />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ErrorState({ error, onRetry }: { error: string; onRetry: () => void }) {
  return (
    <div className="border border-destructive/30 rounded-md p-6 text-center space-y-3">
      <AlertCircle className="h-8 w-8 text-destructive mx-auto" />
      <div>
        <p className="text-sm font-medium text-destructive">Failed to load preview</p>
        <p className="text-xs text-muted-foreground mt-1 max-w-md mx-auto truncate">
          {error}
        </p>
      </div>
      <Button variant="outline" size="sm" onClick={onRetry}>
        <RefreshCw className="h-4 w-4 mr-1" />
        Retry
      </Button>
    </div>
  );
}

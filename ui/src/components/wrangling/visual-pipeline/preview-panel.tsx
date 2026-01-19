"use client";

/**
 * Preview Panel
 * Shows data preview with schema and table view
 */

import { useMemo } from "react";
import { Loader2, Table2 } from "lucide-react";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { usePipeline } from "./context/pipeline-context";
import { ColumnInfo } from "./types";

interface PreviewPanelProps {
  maxRows?: number;
}

export function PreviewPanel({ maxRows = 100 }: PreviewPanelProps) {
  const { state, currentSchema } = usePipeline();

  const { previewData, previewRowCount, loading, sourceTable } = state;

  // Get column names from current schema
  const columns = useMemo(() => {
    if (currentSchema.length > 0) {
      return currentSchema;
    }
    // Fallback to data keys if schema not available
    if (previewData) {
      return Object.keys(previewData).map((name) => ({
        name,
        dtype: "unknown",
      }));
    }
    return [];
  }, [currentSchema, previewData]);

  // Get row count (limited by maxRows)
  const displayedRowCount = useMemo(() => {
    if (!previewData || columns.length === 0) return 0;
    const firstCol = columns[0].name;
    const dataArr = previewData[firstCol];
    return dataArr ? Math.min(dataArr.length, maxRows) : 0;
  }, [previewData, columns, maxRows]);

  if (!sourceTable) {
    return (
      <Card className="h-full flex flex-col">
        <CardHeader className="py-3 flex-shrink-0">
          <CardTitle className="text-sm flex items-center gap-2">
            <Table2 className="h-4 w-4" />
            Data Preview
          </CardTitle>
        </CardHeader>
        <CardContent className="flex-1 flex items-center justify-center">
          <p className="text-sm text-muted-foreground text-center">
            Select a source table to preview data
          </p>
        </CardContent>
      </Card>
    );
  }

  if (loading) {
    return (
      <Card className="h-full flex flex-col">
        <CardHeader className="py-3 flex-shrink-0">
          <CardTitle className="text-sm flex items-center gap-2">
            <Table2 className="h-4 w-4" />
            Data Preview
          </CardTitle>
        </CardHeader>
        <CardContent className="flex-1 flex items-center justify-center">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </CardContent>
      </Card>
    );
  }

  return (
    <Card className="h-full flex flex-col">
      <CardHeader className="py-3 flex-shrink-0">
        <div className="flex items-center justify-between">
          <CardTitle className="text-sm flex items-center gap-2">
            <Table2 className="h-4 w-4" />
            Data Preview
          </CardTitle>
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <span>{previewRowCount.toLocaleString()} rows</span>
            <span className="text-muted-foreground/50">|</span>
            <span>{columns.length} columns</span>
            {displayedRowCount < previewRowCount && (
              <>
                <span className="text-muted-foreground/50">|</span>
                <Badge variant="outline" className="text-[10px] h-5">
                  showing {displayedRowCount}
                </Badge>
              </>
            )}
          </div>
        </div>
      </CardHeader>
      <CardContent className="flex-1 p-0 overflow-hidden">
        {previewData && columns.length > 0 ? (
          <ScrollArea className="h-full">
            <div className="overflow-x-auto">
              <table className="w-full text-sm border-collapse">
                <thead className="sticky top-0 bg-card z-10">
                  <tr className="border-b">
                    {columns.map((col) => (
                      <th
                        key={col.name}
                        className="px-3 py-2 text-left font-medium whitespace-nowrap border-r last:border-r-0"
                      >
                        <div className="flex items-center gap-2">
                          <span className="truncate max-w-[150px]">{col.name}</span>
                          <Badge variant="outline" className="text-[10px] h-4 px-1">
                            {col.dtype}
                          </Badge>
                        </div>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {Array.from({ length: displayedRowCount }).map((_, rowIdx) => (
                    <tr key={rowIdx} className="border-b hover:bg-muted/50">
                      {columns.map((col) => (
                        <td
                          key={col.name}
                          className="px-3 py-1.5 font-mono text-xs whitespace-nowrap border-r last:border-r-0 max-w-[200px] truncate"
                          title={String(previewData[col.name]?.[rowIdx] ?? "")}
                        >
                          {formatCellValue(previewData[col.name]?.[rowIdx])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </ScrollArea>
        ) : (
          <div className="h-full flex items-center justify-center">
            <p className="text-sm text-muted-foreground">
              No data available
            </p>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Format cell value for display
 */
function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "null";
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}

/**
 * Schema Panel
 * Shows column schema with types
 */
export function SchemaPanel() {
  const { currentSchema, state } = usePipeline();

  const columns = currentSchema.length > 0 ? currentSchema : state.sourceSchema;

  return (
    <Card className="h-full flex flex-col">
      <CardHeader className="py-3 flex-shrink-0">
        <CardTitle className="text-sm flex items-center gap-2">
          Schema
          <Badge variant="secondary" className="text-[10px]">
            {columns.length} columns
          </Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex-1 p-0 overflow-hidden">
        <ScrollArea className="h-full">
          <div className="p-3 space-y-1">
            {columns.map((col) => (
              <div
                key={col.name}
                className="flex items-center justify-between py-1 px-2 rounded hover:bg-muted"
              >
                <span className="text-sm truncate">{col.name}</span>
                <Badge variant="outline" className="text-[10px] h-5">
                  {col.dtype}
                </Badge>
              </div>
            ))}
            {columns.length === 0 && (
              <p className="text-sm text-muted-foreground text-center py-4">
                No schema available
              </p>
            )}
          </div>
        </ScrollArea>
      </CardContent>
    </Card>
  );
}

"use client";

/**
 * Preview Panel
 * Shows data preview with schema and table view
 */

import { useMemo, useCallback, useRef } from "react";
import { Loader2, Table2, ExternalLink } from "lucide-react";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { usePipeline } from "./context/pipeline-context";
import { ColumnInfo } from "./types";

interface PreviewPanelProps {
  maxRows?: number;
  enablePopout?: boolean;
}

export function PreviewPanel({ maxRows = 100, enablePopout = false }: PreviewPanelProps) {
  const { state, currentSchema } = usePipeline();
  const popoutWindowRef = useRef<Window | null>(null);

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

  // Handle popout window
  const handlePopout = useCallback(() => {
    if (!previewData || columns.length === 0) return;

    // Close existing popout if open
    if (popoutWindowRef.current && !popoutWindowRef.current.closed) {
      popoutWindowRef.current.focus();
      return;
    }

    // Generate HTML content for the popout window
    const tableRows = Array.from({ length: displayedRowCount })
      .map((_, rowIdx) => {
        const cells = columns
          .map((col) => `<td>${escapeHtml(formatCellValue(previewData[col.name]?.[rowIdx]))}</td>`)
          .join("");
        return `<tr>${cells}</tr>`;
      })
      .join("");

    const tableHeaders = columns
      .map((col) => `<th>${escapeHtml(col.name)} <span class="dtype">${escapeHtml(col.dtype)}</span></th>`)
      .join("");

    const htmlContent = `
<!DOCTYPE html>
<html>
<head>
  <title>Data Preview - ${sourceTable || "Wrangling"}</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      background: #0a0a0a;
      color: #e5e5e5;
      padding: 16px;
    }
    .header {
      margin-bottom: 16px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .header h1 { font-size: 16px; font-weight: 600; }
    .stats { font-size: 12px; color: #a3a3a3; }
    .table-container {
      overflow: auto;
      border: 1px solid #262626;
      border-radius: 8px;
      max-height: calc(100vh - 80px);
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    th {
      position: sticky;
      top: 0;
      background: #171717;
      padding: 10px 12px;
      text-align: left;
      font-weight: 500;
      border-bottom: 1px solid #262626;
      white-space: nowrap;
    }
    th .dtype {
      font-size: 10px;
      color: #737373;
      margin-left: 6px;
      padding: 2px 6px;
      background: #262626;
      border-radius: 4px;
    }
    td {
      padding: 8px 12px;
      border-bottom: 1px solid #1f1f1f;
      font-family: 'SF Mono', Monaco, monospace;
      font-size: 12px;
      max-width: 300px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    tr:hover td { background: #1a1a1a; }
  </style>
</head>
<body>
  <div class="header">
    <h1>Data Preview: ${escapeHtml(sourceTable || "")}</h1>
    <div class="stats">${previewRowCount.toLocaleString()} rows | ${columns.length} columns | showing ${displayedRowCount}</div>
  </div>
  <div class="table-container">
    <table>
      <thead><tr>${tableHeaders}</tr></thead>
      <tbody>${tableRows}</tbody>
    </table>
  </div>
</body>
</html>`;

    // Open popout window
    const popout = window.open("", "preview-popout", "width=1200,height=700,menubar=no,toolbar=no,location=no,status=no");
    if (popout) {
      popout.document.write(htmlContent);
      popout.document.close();
      popoutWindowRef.current = popout;
    }
  }, [previewData, columns, displayedRowCount, previewRowCount, sourceTable]);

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
            {enablePopout && previewData && columns.length > 0 && (
              <TooltipProvider>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6 ml-1"
                      onClick={handlePopout}
                      aria-label="Open in new window"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>Open in new window</TooltipContent>
                </Tooltip>
              </TooltipProvider>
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
 * Escape HTML entities for safe rendering
 */
function escapeHtml(text: string): string {
  const div = typeof document !== "undefined" ? document.createElement("div") : null;
  if (div) {
    div.textContent = text;
    return div.innerHTML;
  }
  // Fallback for SSR
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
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

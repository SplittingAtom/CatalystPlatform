"use client";

import { useState, useMemo, useCallback } from "react";
import {
  Download,
  ChevronUp,
  ChevronDown,
  ChevronsUpDown,
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  Copy,
  Check,
  FileJson,
  FileSpreadsheet,
  Minimize2,
  Maximize2,
  Loader2,
  Table as TableIcon,
  Eye,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { QueryResult } from "@/lib/api";

interface ResultsPanelProps {
  result: QueryResult | null;
  loading?: boolean;
  queryTime?: number | null;
  emptyMessage?: string;
  onCreateTable?: () => void;
  onCreateView?: () => void;
}

interface SortState {
  column: string | null;
  direction: "asc" | "desc";
}

const PAGE_SIZE_OPTIONS = [25, 50, 100, 250, 500];

export function ResultsPanel({
  result,
  loading = false,
  queryTime,
  emptyMessage = "Execute a query to see results",
  onCreateTable,
  onCreateView,
}: ResultsPanelProps) {
  const [sort, setSort] = useState<SortState>({ column: null, direction: "asc" });
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(100);
  const [copied, setCopied] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  // Sort and paginate data
  const { sortedData, totalRows } = useMemo(() => {
    if (!result || !result.schema || result.schema.length === 0) {
      return { sortedData: null, totalRows: 0 };
    }

    const firstCol = result.schema[0].name;
    const totalRows = result.data[firstCol]?.length || 0;

    if (!sort.column) {
      return { sortedData: result.data, totalRows };
    }

    // Create indices array and sort it
    const indices = Array.from({ length: totalRows }, (_, i) => i);
    const columnData = result.data[sort.column];

    if (!columnData) {
      return { sortedData: result.data, totalRows };
    }

    indices.sort((a, b) => {
      const valA = columnData[a];
      const valB = columnData[b];

      // Handle nulls - always sort to end
      if (valA === null || valA === undefined) return 1;
      if (valB === null || valB === undefined) return -1;

      // Compare values
      let comparison = 0;
      if (typeof valA === "number" && typeof valB === "number") {
        comparison = valA - valB;
      } else {
        comparison = String(valA).localeCompare(String(valB));
      }

      return sort.direction === "asc" ? comparison : -comparison;
    });

    // Reorder all columns based on sorted indices
    const sortedData: Record<string, unknown[]> = {};
    for (const col of result.schema) {
      const colData = result.data[col.name];
      if (colData) {
        sortedData[col.name] = indices.map((i) => colData[i]);
      }
    }

    return { sortedData, totalRows };
  }, [result, sort]);

  // Paginated view
  const paginatedData = useMemo(() => {
    if (!sortedData || !result) return null;

    const start = page * pageSize;
    const end = Math.min(start + pageSize, totalRows);

    const paginated: Record<string, unknown[]> = {};
    for (const col of result.schema) {
      const colData = sortedData[col.name];
      if (colData) {
        paginated[col.name] = colData.slice(start, end);
      }
    }

    return paginated;
  }, [sortedData, result, page, pageSize, totalRows]);

  // Pagination calculations
  const totalPages = Math.ceil(totalRows / pageSize);
  const startRow = page * pageSize + 1;
  const endRow = Math.min((page + 1) * pageSize, totalRows);

  // Handle column header click for sorting
  function handleSort(column: string) {
    setSort((prev) => {
      if (prev.column === column) {
        return {
          column,
          direction: prev.direction === "asc" ? "desc" : "asc",
        };
      }
      return { column, direction: "asc" };
    });
    setPage(0); // Reset to first page on sort change
  }

  // Export to CSV
  function handleExportCSV() {
    if (!result || !sortedData) return;

    const headers = result.schema.map((col) => col.name);
    const rows: string[] = [];

    const numRows = sortedData[headers[0]]?.length || 0;
    for (let i = 0; i < numRows; i++) {
      const row = headers.map((col) => {
        const val = sortedData[col]?.[i];
        if (val === null || val === undefined) return "";
        const str = String(val);
        if (str.includes(",") || str.includes('"') || str.includes("\n")) {
          return `"${str.replace(/"/g, '""')}"`;
        }
        return str;
      });
      rows.push(row.join(","));
    }

    const csv = [headers.join(","), ...rows].join("\n");
    downloadFile(csv, "query_result.csv", "text/csv");
  }

  // Export to JSON
  function handleExportJSON() {
    if (!result || !sortedData) return;

    const headers = result.schema.map((col) => col.name);
    const numRows = sortedData[headers[0]]?.length || 0;

    const rows: Record<string, unknown>[] = [];
    for (let i = 0; i < numRows; i++) {
      const row: Record<string, unknown> = {};
      for (const col of headers) {
        row[col] = sortedData[col]?.[i] ?? null;
      }
      rows.push(row);
    }

    const json = JSON.stringify(rows, null, 2);
    downloadFile(json, "query_result.json", "application/json");
  }

  function downloadFile(content: string, filename: string, type: string) {
    const blob = new Blob([content], { type });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  // Copy all to clipboard
  async function handleCopyAll() {
    if (!result || !sortedData) return;

    const headers = result.schema.map((col) => col.name);
    const rows: string[] = [headers.join("\t")];

    const numRows = sortedData[headers[0]]?.length || 0;
    for (let i = 0; i < numRows; i++) {
      const row = headers.map((col) => {
        const val = sortedData[col]?.[i];
        if (val === null || val === undefined) return "";
        return String(val);
      });
      rows.push(row.join("\t"));
    }

    const text = rows.join("\n");
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = text;
        textarea.style.position = "fixed";
        textarea.style.left = "-9999px";
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        document.body.removeChild(textarea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (err) {
      console.error("Failed to copy:", err);
    }
  }

  // Handle page size change
  function handlePageSizeChange(value: string) {
    setPageSize(parseInt(value, 10));
    setPage(0); // Reset to first page
  }

  return (
    <Card className={`flex flex-col overflow-hidden min-h-0 ${collapsed ? "flex-none" : "flex-1"}`}>
      <CardHeader className="pb-3 flex-shrink-0">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base flex items-center gap-2">
            Results
            {result && (
              <Badge variant="secondary" className="text-xs">
                {totalRows.toLocaleString()} rows
              </Badge>
            )}
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6 ml-1"
              onClick={() => setCollapsed(!collapsed)}
              title={collapsed ? "Expand" : "Minimize"}
              aria-label={collapsed ? "Expand results" : "Minimize results"}
            >
              {collapsed ? (
                <Maximize2 className="h-4 w-4" />
              ) : (
                <Minimize2 className="h-4 w-4" />
              )}
            </Button>
          </CardTitle>
          {result && !collapsed && (
            <div className="flex items-center gap-3">
              {/* Server execution time (from API response) */}
              {result.execution_time_ms !== undefined && (
                <span className="text-sm text-muted-foreground">
                  Server: {result.execution_time_ms < 1000
                    ? `${Math.round(result.execution_time_ms)}ms`
                    : `${(result.execution_time_ms / 1000).toFixed(2)}s`}
                </span>
              )}
              {/* Total time including network */}
              {queryTime !== null && queryTime !== undefined && (
                <span className="text-sm text-muted-foreground">
                  Total: {queryTime < 1000 ? `${queryTime}ms` : `${(queryTime / 1000).toFixed(2)}s`}
                </span>
              )}

              {/* Export dropdown */}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="outline" size="sm">
                    <Download className="h-4 w-4 mr-1" />
                    Export
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent>
                  <DropdownMenuItem onClick={handleExportCSV}>
                    <FileSpreadsheet className="h-4 w-4 mr-2" />
                    Export CSV
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={handleExportJSON}>
                    <FileJson className="h-4 w-4 mr-2" />
                    Export JSON
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>

              {/* Create Table button */}
              {onCreateTable && (
                <Button variant="outline" size="sm" onClick={onCreateTable}>
                  <TableIcon className="h-4 w-4 mr-1" />
                  Create Table
                </Button>
              )}

              {/* Create View button */}
              {onCreateView && (
                <Button variant="outline" size="sm" onClick={onCreateView}>
                  <Eye className="h-4 w-4 mr-1 text-purple-500" />
                  Create View
                </Button>
              )}

              {/* Copy all button */}
              <Button variant="outline" size="sm" onClick={handleCopyAll}>
                {copied ? (
                  <Check className="h-4 w-4 mr-1" />
                ) : (
                  <Copy className="h-4 w-4 mr-1" />
                )}
                {copied ? "Copied" : "Copy All"}
              </Button>
            </div>
          )}
        </div>
      </CardHeader>
      {!collapsed && (
      <CardContent className="flex-1 overflow-hidden flex flex-col">
        {loading ? (
          <div className="flex flex-col items-center justify-center py-8 gap-3">
            <Loader2 className="h-8 w-8 animate-spin text-primary" />
            <span className="text-muted-foreground">Executing query...</span>
          </div>
        ) : result && paginatedData ? (
          <>
            {/* Table */}
            <div className="flex-1 overflow-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b">
                    {result.schema.map((col) => (
                      <th
                        key={col.name}
                        className="px-3 py-2 text-left font-medium whitespace-nowrap sticky top-0 bg-card cursor-pointer hover:bg-muted/50 select-none"
                        onClick={() => handleSort(col.name)}
                      >
                        <div className="flex items-center gap-1">
                          {col.name}
                          <Badge variant="outline" className="text-xs ml-1">
                            {col.type}
                          </Badge>
                          {sort.column === col.name ? (
                            sort.direction === "asc" ? (
                              <ChevronUp className="h-3 w-3 text-primary" />
                            ) : (
                              <ChevronDown className="h-3 w-3 text-primary" />
                            )
                          ) : (
                            <ChevronsUpDown className="h-3 w-3 text-muted-foreground/50" />
                          )}
                        </div>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.schema[0] &&
                    paginatedData[result.schema[0].name]?.map((_, rowIdx) => (
                      <tr key={rowIdx} className="border-b hover:bg-muted/50">
                        {result.schema.map((col) => {
                          const value = paginatedData[col.name]?.[rowIdx];
                          const isNull = value === null || value === undefined;
                          return (
                            <td
                              key={col.name}
                              className={`px-3 py-2 font-mono text-xs whitespace-nowrap ${
                                isNull ? "text-muted-foreground italic" : ""
                              }`}
                            >
                              {isNull ? "NULL" : String(value)}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>

            {/* Pagination controls */}
            {totalRows > 25 && (
              <div className="flex items-center justify-between pt-3 border-t mt-2">
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <span>Rows per page:</span>
                  <Select value={String(pageSize)} onValueChange={handlePageSizeChange}>
                    <SelectTrigger className="h-7 w-20 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {PAGE_SIZE_OPTIONS.map((size) => (
                        <SelectItem key={size} value={String(size)}>
                          {size}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex items-center gap-2">
                  <span className="text-sm text-muted-foreground">
                    {startRow}-{endRow} of {totalRows.toLocaleString()}
                  </span>
                  <div className="flex items-center gap-1">
                    <Button
                      variant="outline"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => setPage(0)}
                      disabled={page === 0}
                      aria-label="First page"
                    >
                      <ChevronsLeft className="h-4 w-4" />
                    </Button>
                    <Button
                      variant="outline"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => setPage((p) => Math.max(0, p - 1))}
                      disabled={page === 0}
                      aria-label="Previous page"
                    >
                      <ChevronLeft className="h-4 w-4" />
                    </Button>
                    <span className="text-sm text-muted-foreground px-2">
                      Page {page + 1} of {totalPages}
                    </span>
                    <Button
                      variant="outline"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                      disabled={page >= totalPages - 1}
                      aria-label="Next page"
                    >
                      <ChevronRight className="h-4 w-4" />
                    </Button>
                    <Button
                      variant="outline"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => setPage(totalPages - 1)}
                      disabled={page >= totalPages - 1}
                      aria-label="Last page"
                    >
                      <ChevronsRight className="h-4 w-4" />
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </>
        ) : (
          <div className="text-center py-8 text-muted-foreground">
            {emptyMessage}
          </div>
        )}
      </CardContent>
      )}
    </Card>
  );
}

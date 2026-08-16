"use client";

import { useState, useMemo, useCallback, useEffect, useRef } from "react";
import { toast } from "sonner";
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
  BarChart3,
  Table2,
  X,
  Group,
  Filter,
  ArrowDownUp,
  Layers,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { Input } from "@/components/ui/input";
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
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { type PaginatedQueryResult, type QueryResult, executeSqlPaginated } from "@/lib/api";
import { ColumnStatsPopover } from "./column-stats-popover";
import { ChartView } from "./chart-view";
import type { ResultViewMode, InlineChartConfig } from "./query-tab-types";
import type { ColumnAction } from "@/lib/sql-modifier";

interface ResultsPanelProps {
  result: PaginatedQueryResult | QueryResult | null;
  loading?: boolean;
  queryTime?: number | null;
  emptyMessage?: string;
  currentSql?: string;
  queryBackend?: string;
  onCreateTable?: () => void;
  onCreateView?: () => void;
  /** Feature Store hand-off: open the training-dataset wizard with this
   * query as the SQL spine. */
  onCreateDataset?: () => void;
  viewMode?: ResultViewMode;
  chartConfig?: InlineChartConfig;
  onViewModeChange?: (mode: ResultViewMode) => void;
  onChartConfigChange?: (config: InlineChartConfig) => void;
  onColumnAction?: (action: ColumnAction, columnName: string, columnType: string) => void;
  onFilterValue?: (columnName: string, value: string, columnType: string) => void;
}

interface SortState {
  column: string | null;
  direction: "asc" | "desc";
}

const PAGE_SIZE_OPTIONS = [25, 50, 100, 250, 500];

function isPaginated(result: PaginatedQueryResult | QueryResult): result is PaginatedQueryResult {
  return "total_count" in result && "page" in result;
}

export function ResultsPanel({
  result,
  loading = false,
  queryTime,
  emptyMessage = "Execute a query to see results",
  currentSql,
  queryBackend,
  onCreateTable,
  onCreateView,
  onCreateDataset,
  viewMode = "table",
  chartConfig,
  onViewModeChange,
  onChartConfigChange,
  onColumnAction,
  onFilterValue,
}: ResultsPanelProps) {
  const [sort, setSort] = useState<SortState>({ column: null, direction: "asc" });
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(100);
  const [copied, setCopied] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [paginationLoading, setPaginationLoading] = useState(false);
  const [serverResult, setServerResult] = useState<PaginatedQueryResult | null>(null);
  const [jumpPageInput, setJumpPageInput] = useState("");
  const requestIdRef = useRef(0);

  // Use server result if we've done server-side pagination/sorting, else use prop
  const activeResult = serverResult ?? result;

  // Determine if server-side pagination is available
  const isServerPaginated = currentSql && queryBackend !== "rust";

  // For server-paginated results, data is already one page
  // For client-side results, we sort/paginate in memory
  const { displayData, totalRows } = useMemo(() => {
    if (!activeResult || !activeResult.schema || activeResult.schema.length === 0) {
      return { displayData: null, totalRows: 0 };
    }

    // Server-paginated: data is already the correct page
    if (isServerPaginated && isPaginated(activeResult)) {
      return { displayData: activeResult.data, totalRows: activeResult.total_count };
    }

    // Client-side: sort + paginate
    const firstCol = activeResult.schema[0].name;
    const rowCount = activeResult.data[firstCol]?.length || 0;

    let data = activeResult.data;

    // Client-side sorting
    if (sort.column) {
      const indices = Array.from({ length: rowCount }, (_, i) => i);
      const columnData = data[sort.column];

      if (columnData) {
        indices.sort((a, b) => {
          const valA = columnData[a];
          const valB = columnData[b];
          if (valA === null || valA === undefined) return 1;
          if (valB === null || valB === undefined) return -1;
          let comparison = 0;
          if (typeof valA === "number" && typeof valB === "number") {
            comparison = valA - valB;
          } else {
            comparison = String(valA).localeCompare(String(valB));
          }
          return sort.direction === "asc" ? comparison : -comparison;
        });

        const sortedData: Record<string, unknown[]> = {};
        for (const col of activeResult.schema) {
          const colData = data[col.name];
          if (colData) {
            sortedData[col.name] = indices.map((i) => colData[i]);
          }
        }
        data = sortedData;
      }
    }

    // Client-side pagination
    const start = page * pageSize;
    const end = Math.min(start + pageSize, rowCount);
    const paginated: Record<string, unknown[]> = {};
    for (const col of activeResult.schema) {
      const colData = data[col.name];
      if (colData) {
        paginated[col.name] = colData.slice(start, end);
      }
    }

    return { displayData: paginated, totalRows: rowCount };
  }, [activeResult, sort, page, pageSize, isServerPaginated]);

  // Pagination calculations
  const totalPages = Math.max(1, Math.ceil(totalRows / pageSize));
  const currentPage = isServerPaginated && activeResult && isPaginated(activeResult) ? activeResult.page : page;
  const startRow = currentPage * pageSize + 1;
  const endRow = Math.min((currentPage + 1) * pageSize, totalRows);

  // Reset state when result prop changes (new query)
  useEffect(() => {
    setServerResult(null);
    setSort({ column: null, direction: "asc" });
    setPage(0);
    setJumpPageInput("");
  }, [result]);

  // Server-side fetch helper with request counter to prevent race conditions
  const fetchPage = useCallback(async (
    newPage: number,
    newPageSize: number,
    sortCol: string | null,
    sortDir: "asc" | "desc",
  ) => {
    if (!currentSql) return;
    const currentRequestId = ++requestIdRef.current;
    setPaginationLoading(true);

    const response = await executeSqlPaginated(
      currentSql,
      newPageSize,
      newPage * newPageSize,
      sortCol ?? undefined,
      sortDir,
    );

    // Only apply if this is still the most recent request
    if (currentRequestId !== requestIdRef.current) return;

    if (response.data) {
      setServerResult(response.data);
    } else if (response.error) {
      toast.error("Failed to fetch page: " + response.error);
    }
    setPaginationLoading(false);
  }, [currentSql]);

  // Handle column header click for sorting
  function handleSort(column: string) {
    const newDirection =
      sort.column === column && sort.direction === "asc" ? "desc" : "asc";
    const newSort = { column, direction: newDirection as "asc" | "desc" };
    setSort(newSort);

    if (isServerPaginated) {
      // Server-side sort: reset to page 0
      setPage(0);
      fetchPage(0, pageSize, column, newDirection as "asc" | "desc");
    } else {
      setPage(0);
    }
  }

  // Handle page change
  function handlePageChange(newPage: number) {
    setPage(newPage);
    if (isServerPaginated) {
      fetchPage(newPage, pageSize, sort.column, sort.direction);
    }
  }

  // Handle page size change
  function handlePageSizeChange(value: string) {
    const newPageSize = parseInt(value, 10);
    setPageSize(newPageSize);
    setPage(0);
    if (isServerPaginated) {
      fetchPage(0, newPageSize, sort.column, sort.direction);
    }
  }

  // Handle jump to page
  function handleJumpToPage() {
    const target = parseInt(jumpPageInput, 10);
    if (isNaN(target) || target < 1 || target > totalPages) return;
    const newPage = target - 1;
    handlePageChange(newPage);
    setJumpPageInput("");
  }

  // Use the currently visible data for exports (current page)
  const exportData = displayData;

  // Export to CSV
  function handleExportCSV() {
    if (!activeResult || !exportData) return;

    const headers = activeResult.schema.map((col) => col.name);
    const rows: string[] = [];

    const numRows = exportData[headers[0]]?.length || 0;
    for (let i = 0; i < numRows; i++) {
      const row = headers.map((col) => {
        const val = exportData[col]?.[i];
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
    if (!activeResult || !exportData) return;

    const headers = activeResult.schema.map((col) => col.name);
    const numRows = exportData[headers[0]]?.length || 0;

    const rows: Record<string, unknown>[] = [];
    for (let i = 0; i < numRows; i++) {
      const row: Record<string, unknown> = {};
      for (const col of headers) {
        row[col] = exportData[col]?.[i] ?? null;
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

  // Copy all to clipboard (current page)
  async function handleCopyAll() {
    if (!activeResult || !exportData) return;

    const headers = activeResult.schema.map((col) => col.name);
    const rows: string[] = [headers.join("\t")];

    const numRows = exportData[headers[0]]?.length || 0;
    for (let i = 0; i < numRows; i++) {
      const row = headers.map((col) => {
        const val = exportData[col]?.[i];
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
    } catch {
      toast.error("Failed to copy to clipboard");
    }
  }

  const showLoading = loading || paginationLoading;

  return (
    <Card className={`flex flex-col overflow-hidden min-h-0 py-2 gap-1 ${collapsed ? "flex-none" : "flex-1"}`}>
      <CardHeader className="pb-1 flex-shrink-0">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base flex items-center gap-2">
            Results
            {activeResult && (
              <Badge variant="secondary" className="text-xs">
                {totalRows.toLocaleString()} rows
              </Badge>
            )}
            {activeResult && onViewModeChange && (
              <div className="flex ml-1">
                <Button
                  variant="ghost"
                  size="icon"
                  className={`h-6 w-6 rounded-r-none ${viewMode === "table" ? "bg-muted" : ""}`}
                  onClick={() => onViewModeChange("table")}
                  title="Table view"
                  aria-label="Table view"
                >
                  <Table2 className="h-3.5 w-3.5" />
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  className={`h-6 w-6 rounded-l-none ${viewMode === "chart" ? "bg-muted" : ""}`}
                  onClick={() => onViewModeChange("chart")}
                  title="Chart view"
                  aria-label="Chart view"
                >
                  <BarChart3 className="h-3.5 w-3.5" />
                </Button>
              </div>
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
          {activeResult && !collapsed && (
            <div className="flex items-center gap-3">
              {/* Server execution time (from API response) */}
              {activeResult.execution_time_ms !== undefined && (
                <span className="text-sm text-muted-foreground">
                  Server: {activeResult.execution_time_ms < 1000
                    ? `${Math.round(activeResult.execution_time_ms)}ms`
                    : `${(activeResult.execution_time_ms / 1000).toFixed(2)}s`}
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

              {/* Training-dataset button (query becomes the SQL spine) */}
              {onCreateDataset && (
                <Button variant="outline" size="sm" onClick={onCreateDataset}>
                  <Layers className="h-4 w-4 mr-1 text-emerald-500" />
                  Training Dataset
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
      <CardContent className="flex-1 overflow-hidden flex flex-col relative">
        {loading && !paginationLoading ? (
          <div className="flex flex-col items-center justify-center py-8 gap-3">
            <Loader2 className="h-8 w-8 animate-spin text-primary" />
            <span className="text-muted-foreground">Executing query...</span>
          </div>
        ) : activeResult && displayData ? (
          viewMode === "chart" ? (
            <ChartView
              data={activeResult.data}
              schema={activeResult.schema}
              initialConfig={chartConfig}
              onConfigChange={onChartConfigChange}
            />
          ) : (
          <>
            {/* Table */}
            <div className={`flex-1 overflow-auto ${paginationLoading ? "opacity-60 pointer-events-none" : ""}`}>
              <table className="min-w-full text-sm">
                <TooltipProvider>
                <thead>
                  <tr className="border-b">
                    {activeResult.schema.map((col) => {
                      const headerContent = (
                        <th
                          key={col.name}
                          className="px-3 py-1.5 text-left font-medium whitespace-nowrap sticky top-0 bg-card cursor-pointer hover:bg-muted/50 select-none"
                          onClick={() => handleSort(col.name)}
                        >
                          <div className="flex items-center gap-1">
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <span>{col.name}</span>
                              </TooltipTrigger>
                              <TooltipContent side="bottom">
                                <span className="font-mono text-xs">{col.type}</span>
                              </TooltipContent>
                            </Tooltip>
                            {currentSql && (
                              <ColumnStatsPopover
                                columnName={col.name}
                                columnType={col.type}
                                sql={currentSql}
                                onFilterValue={onFilterValue}
                              />
                            )}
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
                      );

                      if (!onColumnAction || !currentSql) {
                        return headerContent;
                      }

                      return (
                        <ContextMenu key={col.name}>
                          <ContextMenuTrigger asChild>
                            {headerContent}
                          </ContextMenuTrigger>
                          <ContextMenuContent>
                            <ContextMenuItem onClick={() => onColumnAction("remove", col.name, col.type)}>
                              <X className="h-3.5 w-3.5 mr-2" />
                              Remove column
                            </ContextMenuItem>
                            <ContextMenuItem onClick={() => onColumnAction("groupBy", col.name, col.type)}>
                              <Group className="h-3.5 w-3.5 mr-2" />
                              Add to GROUP BY
                            </ContextMenuItem>
                            <ContextMenuItem onClick={() => onColumnAction("where", col.name, col.type)}>
                              <Filter className="h-3.5 w-3.5 mr-2" />
                              Add to WHERE
                            </ContextMenuItem>
                            <ContextMenuItem onClick={() => onColumnAction("orderBy", col.name, col.type)}>
                              <ArrowDownUp className="h-3.5 w-3.5 mr-2" />
                              Add to ORDER BY
                            </ContextMenuItem>
                          </ContextMenuContent>
                        </ContextMenu>
                      );
                    })}
                  </tr>
                </thead>
                </TooltipProvider>
                <tbody>
                  {activeResult.schema[0] &&
                    displayData[activeResult.schema[0].name]?.map((_, rowIdx) => (
                      <tr key={rowIdx} className="border-b hover:bg-muted/50">
                        {activeResult.schema.map((col) => {
                          const value = displayData[col.name]?.[rowIdx];
                          const isNull = value === null || value === undefined;
                          return (
                            <td
                              key={col.name}
                              className={`px-3 py-1 font-mono text-xs whitespace-nowrap ${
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

            {/* Pagination loading indicator */}
            {paginationLoading && (
              <div className="absolute inset-0 flex items-center justify-center bg-background/30 z-10">
                <Loader2 className="h-6 w-6 animate-spin text-primary" />
              </div>
            )}

            {/* Pagination controls */}
            {totalRows > 25 && (
              <div className="flex items-center justify-between pt-2 border-t mt-1">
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
                      onClick={() => handlePageChange(0)}
                      disabled={currentPage === 0 || showLoading}
                      aria-label="First page"
                    >
                      <ChevronsLeft className="h-4 w-4" />
                    </Button>
                    <Button
                      variant="outline"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => handlePageChange(Math.max(0, currentPage - 1))}
                      disabled={currentPage === 0 || showLoading}
                      aria-label="Previous page"
                    >
                      <ChevronLeft className="h-4 w-4" />
                    </Button>
                    {/* Jump to page input */}
                    <div className="flex items-center gap-1">
                      <Input
                        type="number"
                        className="h-7 w-16 text-xs text-center"
                        placeholder={String(currentPage + 1)}
                        value={jumpPageInput}
                        onChange={(e) => setJumpPageInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") handleJumpToPage();
                        }}
                        min={1}
                        max={totalPages}
                      />
                      <span className="text-xs text-muted-foreground">
                        of {totalPages}
                      </span>
                    </div>
                    <Button
                      variant="outline"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => handlePageChange(Math.min(totalPages - 1, currentPage + 1))}
                      disabled={currentPage >= totalPages - 1 || showLoading}
                      aria-label="Next page"
                    >
                      <ChevronRight className="h-4 w-4" />
                    </Button>
                    <Button
                      variant="outline"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => handlePageChange(totalPages - 1)}
                      disabled={currentPage >= totalPages - 1 || showLoading}
                      aria-label="Last page"
                    >
                      <ChevronsRight className="h-4 w-4" />
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </>
          )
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

"use client";

import { useState, useEffect, useMemo, useRef, useCallback } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  History,
  Search,
  Trash2,
  Play,
  Clock,
  CheckCircle2,
  XCircle,
  Filter,
  Download,
  ChevronRight,
  GitCompareArrows,
  Loader2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  listQueryHistory,
  deleteHistoryItem,
  clearAllHistory,
  exportHistory,
} from "@/lib/query-history-api";
import { QueryAnalyticsDialog } from "./query-analytics";
import { QueryDiffDialog } from "./query-diff";
import { HistoryMigrationDialog, hasLocalHistory } from "./history-migration";
import type {
  QueryHistoryItem,
  QueryHistoryListFilters,
  QueryStatus,
} from "@/types/query-history";

interface QueryHistoryProps {
  onLoadQuery: (sql: string) => void;
}

type FlatItem =
  | { type: "header"; label: string; count: number }
  | { type: "item"; item: QueryHistoryItem };

export function QueryHistory({ onLoadQuery }: QueryHistoryProps) {
  const [items, setItems] = useState<QueryHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(true);
  const [total, setTotal] = useState(0);
  const [searchQuery, setSearchQuery] = useState("");
  const [showFilters, setShowFilters] = useState(false);
  const [statusFilter, setStatusFilter] = useState<QueryStatus | undefined>(undefined);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [minDuration, setMinDuration] = useState("");
  const [tableFilter, setTableFilter] = useState("");
  const [expandedErrors, setExpandedErrors] = useState<Set<string>>(new Set());
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [showDiff, setShowDiff] = useState(false);
  const [showMigration, setShowMigration] = useState(false);
  const searchTimeoutRef = useRef<ReturnType<typeof setTimeout>>(null);

  // Check for localStorage migration on mount
  useEffect(() => {
    if (hasLocalHistory()) {
      setShowMigration(true);
    }
  }, []);

  // Build filters object
  const filters: QueryHistoryListFilters = useMemo(
    () => ({
      search: searchQuery || undefined,
      status: statusFilter,
      dateFrom: dateFrom || undefined,
      dateTo: dateTo || undefined,
      minDurationMs: minDuration ? parseInt(minDuration, 10) : undefined,
      tableFilter: tableFilter || undefined,
      page: 1,
      limit: 50,
    }),
    [searchQuery, statusFilter, dateFrom, dateTo, minDuration, tableFilter]
  );

  // Fetch history from API
  const fetchHistory = useCallback(
    async (pageNum: number, append: boolean = false) => {
      setLoading(true);
      try {
        const result = await listQueryHistory({ ...filters, page: pageNum });
        if (append) {
          setItems((prev) => [...prev, ...result.items]);
        } else {
          setItems(result.items);
        }
        setTotal(result.total);
        setHasMore(result.has_more);
        setPage(pageNum);
      } catch {
        // If API fails, items remain as-is
      } finally {
        setLoading(false);
      }
    },
    [filters]
  );

  // Reload on filter changes
  useEffect(() => {
    fetchHistory(1);
  }, [fetchHistory]);

  // Debounced search
  function handleSearchChange(value: string) {
    if (searchTimeoutRef.current) clearTimeout(searchTimeoutRef.current);
    searchTimeoutRef.current = setTimeout(() => {
      setSearchQuery(value);
    }, 300);
  }

  // Load more
  function loadMore() {
    if (hasMore && !loading) {
      fetchHistory(page + 1, true);
    }
  }

  // Group items by date
  const groupedItems = useMemo(() => {
    const groups: Record<string, QueryHistoryItem[]> = {};
    const today = new Date().toDateString();
    const yesterday = new Date(Date.now() - 86400000).toDateString();

    for (const item of items) {
      const date = new Date(item.executed_at).toDateString();
      let groupKey: string;

      if (date === today) {
        groupKey = "Today";
      } else if (date === yesterday) {
        groupKey = "Yesterday";
      } else {
        groupKey = new Date(item.executed_at).toLocaleDateString(undefined, {
          weekday: "short",
          month: "short",
          day: "numeric",
        });
      }

      if (!groups[groupKey]) {
        groups[groupKey] = [];
      }
      groups[groupKey].push(item);
    }

    return groups;
  }, [items]);

  // Flatten for virtual scrolling
  const flatItems = useMemo((): FlatItem[] => {
    const result: FlatItem[] = [];
    for (const [dateGroup, groupItems] of Object.entries(groupedItems)) {
      result.push({ type: "header", label: dateGroup, count: groupItems.length });
      for (const item of groupItems) {
        result.push({ type: "item", item });
      }
    }
    return result;
  }, [groupedItems]);

  const scrollContainerRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: flatItems.length + (hasMore ? 1 : 0),
    getScrollElement: () => scrollContainerRef.current,
    estimateSize: (index) => {
      if (index >= flatItems.length) return 36; // "Load more" button
      const flatItem = flatItems[index];
      if (flatItem.type === "header") return 28;
      // Taller for expanded error items
      if (expandedErrors.has(flatItem.item.id)) return 120;
      return 56;
    },
    overscan: 5,
  });

  async function handleDeleteItem(id: string) {
    const success = await deleteHistoryItem(id);
    if (success) {
      setItems((prev) => prev.filter((item) => item.id !== id));
      setTotal((prev) => prev - 1);
      setSelectedIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }
  }

  async function handleClearHistory() {
    await clearAllHistory();
    setItems([]);
    setTotal(0);
    setHasMore(false);
    setSelectedIds(new Set());
  }

  function toggleErrorExpansion(id: string) {
    setExpandedErrors((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }

  function toggleSelection(id: string) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else if (next.size < 2) {
        next.add(id);
      }
      return next;
    });
  }

  async function handleExport(format: "csv" | "json") {
    try {
      const blob = await exportHistory(filters, format);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `query-history.${format}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      // Silent fail
    }
  }

  // Get selected items for diff
  const selectedItems = useMemo(() => {
    const selected = items.filter((item) => selectedIds.has(item.id));
    return selected.length === 2 ? selected : null;
  }, [items, selectedIds]);

  function formatTime(dateString: string) {
    return new Date(dateString).toLocaleTimeString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function truncateSql(sql: string, maxLength: number = 80) {
    const singleLine = sql.replace(/\s+/g, " ").trim();
    if (singleLine.length <= maxLength) return singleLine;
    return singleLine.substring(0, maxLength) + "...";
  }

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center justify-between px-2 py-2 border-b">
        <div className="flex items-center gap-2">
          <History className="h-4 w-4" />
          <span className="font-medium text-sm">History</span>
          <Badge variant="secondary" className="text-xs">
            {total}
          </Badge>
        </div>
        <div className="flex items-center gap-0.5">
          {/* Compare button (when 2 selected) */}
          {selectedItems && (
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6"
              onClick={() => setShowDiff(true)}
              title="Compare selected queries"
              aria-label="Compare selected queries"
            >
              <GitCompareArrows className="h-3 w-3" />
            </Button>
          )}

          {/* Analytics */}
          <QueryAnalyticsDialog />

          {/* Export */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" className="h-6 w-6" title="Export" aria-label="Export history">
                <Download className="h-3 w-3" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem onClick={() => handleExport("csv")}>
                Export CSV
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => handleExport("json")}>
                Export JSON
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>

          {/* Filter toggle */}
          <Button
            variant={showFilters ? "secondary" : "ghost"}
            size="icon"
            className="h-6 w-6"
            onClick={() => setShowFilters((prev) => !prev)}
            title="Toggle filters"
            aria-label="Toggle filters"
          >
            <Filter className="h-3 w-3" />
          </Button>

          {/* Clear all */}
          {total > 0 && (
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button variant="ghost" size="icon" className="h-6 w-6" aria-label="Clear query history">
                  <Trash2 className="h-3 w-3" />
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Clear Query History</AlertDialogTitle>
                  <AlertDialogDescription>
                    This will permanently delete all {total} queries from your
                    history. This action cannot be undone.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction onClick={handleClearHistory}>
                    Clear All
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          )}
        </div>
      </div>

      {/* Search */}
      <div className="p-2 border-b">
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground" />
          <Input
            placeholder="Search history..."
            defaultValue={searchQuery}
            onChange={(e) => handleSearchChange(e.target.value)}
            className="h-7 pl-7 text-xs"
          />
        </div>
      </div>

      {/* Advanced Filters */}
      {showFilters && (
        <div className="p-2 border-b space-y-2">
          {/* Status filter */}
          <div className="flex gap-1">
            {(["all", "success", "error"] as const).map((s) => (
              <Button
                key={s}
                variant={
                  (s === "all" && !statusFilter) ||
                  s === statusFilter
                    ? "secondary"
                    : "ghost"
                }
                size="sm"
                className="h-6 text-[10px] px-2"
                onClick={() =>
                  setStatusFilter(s === "all" ? undefined : s as QueryStatus)
                }
              >
                {s === "all" ? "All" : s === "success" ? "Success" : "Error"}
              </Button>
            ))}
          </div>

          {/* Date range */}
          <div className="flex gap-1">
            <Input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="h-6 text-[10px] flex-1"
              placeholder="From"
            />
            <Input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="h-6 text-[10px] flex-1"
              placeholder="To"
            />
          </div>

          {/* Duration + Table filter */}
          <div className="flex gap-1">
            <div className="relative flex-1">
              <Input
                type="number"
                value={minDuration}
                onChange={(e) => setMinDuration(e.target.value)}
                className="h-6 text-[10px] pr-7"
                placeholder="> duration"
              />
              <span className="absolute right-2 top-1/2 -translate-y-1/2 text-[9px] text-muted-foreground">
                ms
              </span>
            </div>
            <Input
              value={tableFilter}
              onChange={(e) => setTableFilter(e.target.value)}
              className="h-6 text-[10px] flex-1"
              placeholder="Table filter"
            />
          </div>
        </div>
      )}

      {/* History List */}
      <div ref={scrollContainerRef} className="flex-1 overflow-auto">
        {loading && items.length === 0 ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          </div>
        ) : flatItems.length === 0 ? (
          <div className="p-4 text-center text-sm text-muted-foreground">
            {total === 0 ? "No query history yet" : "No matching queries"}
          </div>
        ) : (
          <div
            className="relative w-full"
            style={{ height: `${virtualizer.getTotalSize()}px` }}
          >
            {virtualizer.getVirtualItems().map((virtualRow) => {
              // "Load more" button at the end
              if (virtualRow.index >= flatItems.length) {
                return (
                  <div
                    key="load-more"
                    className="absolute top-0 left-0 w-full flex justify-center py-2"
                    style={{
                      transform: `translateY(${virtualRow.start}px)`,
                    }}
                  >
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={loadMore}
                      disabled={loading}
                      className="text-xs"
                    >
                      {loading ? (
                        <Loader2 className="h-3 w-3 animate-spin mr-1" />
                      ) : null}
                      Load more...
                    </Button>
                  </div>
                );
              }

              const flatItem = flatItems[virtualRow.index];
              return (
                <div
                  key={virtualRow.key}
                  className="absolute top-0 left-0 w-full"
                  style={{
                    height: `${virtualRow.size}px`,
                    transform: `translateY(${virtualRow.start}px)`,
                  }}
                >
                  {flatItem.type === "header" ? (
                    <div className="flex items-center gap-1 px-3 py-1 text-xs font-medium text-muted-foreground">
                      {flatItem.label}
                      <Badge variant="outline" className="ml-auto text-[10px]">
                        {flatItem.count}
                      </Badge>
                    </div>
                  ) : (
                    <div
                      className={`group flex items-start gap-2 px-3 py-2 mx-2 rounded-md hover:bg-muted/50 cursor-pointer ${
                        selectedIds.has(flatItem.item.id)
                          ? "bg-primary/10 border border-primary/30"
                          : ""
                      }`}
                      onClick={() => onLoadQuery(flatItem.item.sql)}
                    >
                      {/* Selection checkbox area */}
                      <div
                        className="flex-shrink-0 mt-0.5"
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleSelection(flatItem.item.id);
                        }}
                      >
                        {flatItem.item.status === "success" ? (
                          <CheckCircle2
                            className={`h-3 w-3 ${
                              selectedIds.has(flatItem.item.id)
                                ? "text-primary"
                                : "text-green-500"
                            }`}
                          />
                        ) : (
                          <XCircle
                            className={`h-3 w-3 ${
                              selectedIds.has(flatItem.item.id)
                                ? "text-primary"
                                : "text-red-500"
                            }`}
                          />
                        )}
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="text-xs font-mono truncate">
                          {truncateSql(flatItem.item.sql)}
                        </p>
                        <div className="flex items-center gap-2 mt-1 text-[10px] text-muted-foreground">
                          <span className="flex items-center gap-0.5">
                            <Clock className="h-2.5 w-2.5" />
                            {formatTime(flatItem.item.executed_at)}
                          </span>
                          {flatItem.item.row_count !== null && (
                            <span>
                              {flatItem.item.row_count.toLocaleString()} rows
                            </span>
                          )}
                          {flatItem.item.duration_ms !== null && (
                            <span>{flatItem.item.duration_ms}ms</span>
                          )}
                          {flatItem.item.backend && flatItem.item.backend !== "duckdb" && (
                            <Badge variant="outline" className="text-[8px] px-1 py-0">
                              {flatItem.item.backend}
                            </Badge>
                          )}
                        </div>

                        {/* Collapsible error details */}
                        {flatItem.item.status === "error" &&
                          flatItem.item.error_message && (
                            <Collapsible
                              open={expandedErrors.has(flatItem.item.id)}
                              onOpenChange={() =>
                                toggleErrorExpansion(flatItem.item.id)
                              }
                            >
                              <CollapsibleTrigger
                                className="text-[10px] text-red-400 flex items-center gap-1 mt-1"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <ChevronRight
                                  className={`h-2.5 w-2.5 transition-transform ${
                                    expandedErrors.has(flatItem.item.id)
                                      ? "rotate-90"
                                      : ""
                                  }`}
                                />
                                Error details
                              </CollapsibleTrigger>
                              <CollapsibleContent>
                                <pre className="text-[10px] text-red-400 bg-red-950/20 p-1.5 rounded mt-1 max-h-24 overflow-auto whitespace-pre-wrap">
                                  {flatItem.item.error_message}
                                </pre>
                              </CollapsibleContent>
                            </Collapsible>
                          )}
                      </div>
                      <div className="flex-shrink-0 opacity-0 group-hover:opacity-100 flex gap-1">
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-5 w-5"
                          onClick={(e) => {
                            e.stopPropagation();
                            onLoadQuery(flatItem.item.sql);
                          }}
                          title="Load query"
                          aria-label="Load query"
                        >
                          <Play className="h-3 w-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-5 w-5 text-muted-foreground hover:text-destructive"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDeleteItem(flatItem.item.id);
                          }}
                          title="Delete"
                          aria-label="Delete query"
                        >
                          <Trash2 className="h-3 w-3" />
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Diff dialog */}
      <QueryDiffDialog
        open={showDiff}
        onOpenChange={(open) => {
          setShowDiff(open);
          if (!open) setSelectedIds(new Set());
        }}
        queryA={
          selectedItems
            ? { sql: selectedItems[0].sql, executedAt: selectedItems[0].executed_at }
            : null
        }
        queryB={
          selectedItems
            ? { sql: selectedItems[1].sql, executedAt: selectedItems[1].executed_at }
            : null
        }
      />

      {/* Migration dialog */}
      <HistoryMigrationDialog
        open={showMigration}
        onOpenChange={setShowMigration}
        onMigrationComplete={() => fetchHistory(1)}
      />
    </div>
  );
}

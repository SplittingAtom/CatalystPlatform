"use client";

import { useState, useEffect, useMemo } from "react";
import {
  History,
  Search,
  Trash2,
  Play,
  Clock,
  CheckCircle2,
  XCircle,
  ChevronDown,
  ChevronRight,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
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

const HISTORY_STORAGE_KEY = "catalyst-query-history";
const MAX_HISTORY_ITEMS = 100;

export interface QueryHistoryItem {
  id: string;
  sql: string;
  executedAt: string;
  rowCount: number | null;
  durationMs: number | null;
  status: "success" | "error";
  errorMessage?: string;
}

interface QueryHistoryProps {
  onLoadQuery: (sql: string) => void;
}

export function QueryHistory({ onLoadQuery }: QueryHistoryProps) {
  const [history, setHistory] = useState<QueryHistoryItem[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [isOpen, setIsOpen] = useState(true);

  // Load history from localStorage
  useEffect(() => {
    const stored = localStorage.getItem(HISTORY_STORAGE_KEY);
    if (stored) {
      try {
        const parsed = JSON.parse(stored);
        if (Array.isArray(parsed)) {
          setHistory(parsed);
        }
      } catch {
        // Invalid JSON, ignore
      }
    }
  }, []);

  // Filter history by search query
  const filteredHistory = useMemo(() => {
    if (!searchQuery.trim()) return history;
    const lowerQuery = searchQuery.toLowerCase();
    return history.filter((item) =>
      item.sql.toLowerCase().includes(lowerQuery)
    );
  }, [history, searchQuery]);

  // Group by date
  const groupedHistory = useMemo(() => {
    const groups: Record<string, QueryHistoryItem[]> = {};
    const today = new Date().toDateString();
    const yesterday = new Date(Date.now() - 86400000).toDateString();

    for (const item of filteredHistory) {
      const date = new Date(item.executedAt).toDateString();
      let groupKey: string;

      if (date === today) {
        groupKey = "Today";
      } else if (date === yesterday) {
        groupKey = "Yesterday";
      } else {
        groupKey = new Date(item.executedAt).toLocaleDateString(undefined, {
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
  }, [filteredHistory]);

  function handleDeleteItem(id: string) {
    const newHistory = history.filter((item) => item.id !== id);
    setHistory(newHistory);
    localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(newHistory));
  }

  function handleClearHistory() {
    setHistory([]);
    localStorage.removeItem(HISTORY_STORAGE_KEY);
  }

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
            {history.length}
          </Badge>
        </div>
        {history.length > 0 && (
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
                  This will permanently delete all {history.length} queries from your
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

      {/* Search */}
      <div className="p-2 border-b">
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground" />
          <Input
            placeholder="Search history..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="h-7 pl-7 text-xs"
          />
        </div>
      </div>

      {/* History List */}
      <ScrollArea className="flex-1">
        {filteredHistory.length === 0 ? (
          <div className="p-4 text-center text-sm text-muted-foreground">
            {history.length === 0
              ? "No query history yet"
              : "No matching queries"}
          </div>
        ) : (
          <div className="p-2 space-y-2">
            {Object.entries(groupedHistory).map(([dateGroup, items]) => (
              <Collapsible key={dateGroup} defaultOpen={dateGroup === "Today"}>
                <CollapsibleTrigger className="flex items-center gap-1 w-full text-xs font-medium text-muted-foreground hover:text-foreground py-1">
                  <ChevronRight className="h-3 w-3 transition-transform data-[state=open]:rotate-90" />
                  {dateGroup}
                  <Badge variant="outline" className="ml-auto text-[10px]">
                    {items.length}
                  </Badge>
                </CollapsibleTrigger>
                <CollapsibleContent>
                  <div className="space-y-1 mt-1 ml-4">
                    {items.map((item) => (
                      <div
                        key={item.id}
                        className="group flex items-start gap-2 p-2 rounded-md hover:bg-muted/50 cursor-pointer"
                        onClick={() => onLoadQuery(item.sql)}
                      >
                        <div className="flex-shrink-0 mt-0.5">
                          {item.status === "success" ? (
                            <CheckCircle2 className="h-3 w-3 text-green-500" />
                          ) : (
                            <XCircle className="h-3 w-3 text-red-500" />
                          )}
                        </div>
                        <div className="flex-1 min-w-0">
                          <p className="text-xs font-mono truncate">
                            {truncateSql(item.sql)}
                          </p>
                          <div className="flex items-center gap-2 mt-1 text-[10px] text-muted-foreground">
                            <span className="flex items-center gap-0.5">
                              <Clock className="h-2.5 w-2.5" />
                              {formatTime(item.executedAt)}
                            </span>
                            {item.rowCount !== null && (
                              <span>{item.rowCount.toLocaleString()} rows</span>
                            )}
                            {item.durationMs !== null && (
                              <span>{item.durationMs}ms</span>
                            )}
                          </div>
                        </div>
                        <div className="flex-shrink-0 opacity-0 group-hover:opacity-100 flex gap-1">
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-5 w-5"
                            onClick={(e) => {
                              e.stopPropagation();
                              onLoadQuery(item.sql);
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
                              handleDeleteItem(item.id);
                            }}
                            title="Delete"
                            aria-label="Delete query"
                          >
                            <Trash2 className="h-3 w-3" />
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                </CollapsibleContent>
              </Collapsible>
            ))}
          </div>
        )}
      </ScrollArea>
    </div>
  );
}

// Utility function to add a query to history
export function addToQueryHistory(item: Omit<QueryHistoryItem, "id">) {
  const stored = localStorage.getItem(HISTORY_STORAGE_KEY);
  let history: QueryHistoryItem[] = [];

  if (stored) {
    try {
      history = JSON.parse(stored);
    } catch {
      // Invalid JSON, start fresh
    }
  }

  const newItem: QueryHistoryItem = {
    ...item,
    id: `history-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
  };

  // Add to beginning
  history.unshift(newItem);

  // Trim to max items
  if (history.length > MAX_HISTORY_ITEMS) {
    history = history.slice(0, MAX_HISTORY_ITEMS);
  }

  localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(history));
}

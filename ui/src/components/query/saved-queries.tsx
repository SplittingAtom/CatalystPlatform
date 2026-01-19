"use client";

import { useState, useEffect, useMemo } from "react";
import {
  Bookmark,
  Search,
  Trash2,
  Play,
  Edit2,
  FolderOpen,
  Plus,
  ChevronDown,
  ChevronRight,
  File,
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
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { SaveQueryDialog } from "./save-query-dialog";

const SAVED_QUERIES_KEY = "catalyst-saved-queries";

export interface SavedQuery {
  id: string;
  name: string;
  description?: string;
  sql: string;
  folder?: string;
  createdAt: string;
  updatedAt: string;
}

interface SavedQueriesProps {
  onLoadQuery: (sql: string) => void;
  currentSql?: string;
}

export function SavedQueries({ onLoadQuery, currentSql }: SavedQueriesProps) {
  const [queries, setQueries] = useState<SavedQuery[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [saveDialogOpen, setSaveDialogOpen] = useState(false);
  const [editingQuery, setEditingQuery] = useState<SavedQuery | null>(null);

  // Load from localStorage
  useEffect(() => {
    const stored = localStorage.getItem(SAVED_QUERIES_KEY);
    if (stored) {
      try {
        const parsed = JSON.parse(stored);
        if (Array.isArray(parsed)) {
          setQueries(parsed);
        }
      } catch {
        // Invalid JSON, ignore
      }
    }
  }, []);

  // Save to localStorage
  function saveToStorage(newQueries: SavedQuery[]) {
    localStorage.setItem(SAVED_QUERIES_KEY, JSON.stringify(newQueries));
    setQueries(newQueries);
  }

  // Filter queries by search
  const filteredQueries = useMemo(() => {
    if (!searchQuery.trim()) return queries;
    const lowerQuery = searchQuery.toLowerCase();
    return queries.filter(
      (q) =>
        q.name.toLowerCase().includes(lowerQuery) ||
        q.description?.toLowerCase().includes(lowerQuery) ||
        q.sql.toLowerCase().includes(lowerQuery)
    );
  }, [queries, searchQuery]);

  // Group by folder
  const groupedQueries = useMemo(() => {
    const groups: Record<string, SavedQuery[]> = {};

    for (const query of filteredQueries) {
      const folder = query.folder || "Uncategorized";
      if (!groups[folder]) {
        groups[folder] = [];
      }
      groups[folder].push(query);
    }

    // Sort folders alphabetically, but keep "Uncategorized" at the end
    const sortedKeys = Object.keys(groups).sort((a, b) => {
      if (a === "Uncategorized") return 1;
      if (b === "Uncategorized") return -1;
      return a.localeCompare(b);
    });

    const sorted: Record<string, SavedQuery[]> = {};
    for (const key of sortedKeys) {
      // Sort queries within folder by name
      sorted[key] = groups[key].sort((a, b) => a.name.localeCompare(b.name));
    }

    return sorted;
  }, [filteredQueries]);

  // Get unique folders
  const folders = useMemo(() => {
    const folderSet = new Set<string>();
    for (const q of queries) {
      if (q.folder) folderSet.add(q.folder);
    }
    return Array.from(folderSet).sort();
  }, [queries]);

  function handleSaveQuery(query: Omit<SavedQuery, "id" | "createdAt" | "updatedAt">) {
    const now = new Date().toISOString();

    if (editingQuery) {
      // Update existing
      const updated = queries.map((q) =>
        q.id === editingQuery.id
          ? { ...q, ...query, updatedAt: now }
          : q
      );
      saveToStorage(updated);
    } else {
      // Create new
      const newQuery: SavedQuery = {
        ...query,
        id: `saved-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
        createdAt: now,
        updatedAt: now,
      };
      saveToStorage([...queries, newQuery]);
    }

    setEditingQuery(null);
    setSaveDialogOpen(false);
  }

  function handleDeleteQuery(id: string) {
    saveToStorage(queries.filter((q) => q.id !== id));
  }

  function handleEditQuery(query: SavedQuery) {
    setEditingQuery(query);
    setSaveDialogOpen(true);
  }

  function truncateSql(sql: string, maxLength: number = 60) {
    const singleLine = sql.replace(/\s+/g, " ").trim();
    if (singleLine.length <= maxLength) return singleLine;
    return singleLine.substring(0, maxLength) + "...";
  }

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center justify-between px-2 py-2 border-b">
        <div className="flex items-center gap-2">
          <Bookmark className="h-4 w-4" />
          <span className="font-medium text-sm">Saved</span>
          <Badge variant="secondary" className="text-xs">
            {queries.length}
          </Badge>
        </div>
        <Button
          variant="ghost"
          size="icon"
          className="h-6 w-6"
          onClick={() => {
            setEditingQuery(null);
            setSaveDialogOpen(true);
          }}
          disabled={!currentSql?.trim()}
          title="Save current query"
        >
          <Plus className="h-3 w-3" />
        </Button>
      </div>

      {/* Search */}
      <div className="p-2 border-b">
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground" />
          <Input
            placeholder="Search saved queries..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="h-7 pl-7 text-xs"
          />
        </div>
      </div>

      {/* Saved Queries List */}
      <ScrollArea className="flex-1">
        {filteredQueries.length === 0 ? (
          <div className="p-4 text-center text-sm text-muted-foreground">
            {queries.length === 0
              ? "No saved queries yet"
              : "No matching queries"}
          </div>
        ) : (
          <div className="p-2 space-y-2">
            {Object.entries(groupedQueries).map(([folder, folderQueries]) => (
              <Collapsible key={folder} defaultOpen>
                <CollapsibleTrigger className="flex items-center gap-1 w-full text-xs font-medium text-muted-foreground hover:text-foreground py-1">
                  <ChevronRight className="h-3 w-3 transition-transform data-[state=open]:rotate-90" />
                  <FolderOpen className="h-3 w-3" />
                  {folder}
                  <Badge variant="outline" className="ml-auto text-[10px]">
                    {folderQueries.length}
                  </Badge>
                </CollapsibleTrigger>
                <CollapsibleContent>
                  <div className="space-y-1 mt-1 ml-4">
                    {folderQueries.map((query) => (
                      <ContextMenu key={query.id}>
                        <ContextMenuTrigger>
                          <div
                            className="group flex items-start gap-2 p-2 rounded-md hover:bg-muted/50 cursor-pointer"
                            onClick={() => onLoadQuery(query.sql)}
                          >
                            <File className="h-3 w-3 flex-shrink-0 mt-0.5 text-muted-foreground" />
                            <div className="flex-1 min-w-0">
                              <p className="text-xs font-medium truncate">
                                {query.name}
                              </p>
                              {query.description && (
                                <p className="text-[10px] text-muted-foreground truncate">
                                  {query.description}
                                </p>
                              )}
                              <p className="text-[10px] font-mono text-muted-foreground truncate mt-0.5">
                                {truncateSql(query.sql)}
                              </p>
                            </div>
                            <div className="flex-shrink-0 opacity-0 group-hover:opacity-100 flex gap-1">
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-5 w-5"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onLoadQuery(query.sql);
                                }}
                                title="Load query"
                              >
                                <Play className="h-3 w-3" />
                              </Button>
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-5 w-5"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleEditQuery(query);
                                }}
                                title="Edit"
                              >
                                <Edit2 className="h-3 w-3" />
                              </Button>
                              <AlertDialog>
                                <AlertDialogTrigger asChild>
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    className="h-5 w-5 text-muted-foreground hover:text-destructive"
                                    onClick={(e) => e.stopPropagation()}
                                    title="Delete"
                                  >
                                    <Trash2 className="h-3 w-3" />
                                  </Button>
                                </AlertDialogTrigger>
                                <AlertDialogContent>
                                  <AlertDialogHeader>
                                    <AlertDialogTitle>Delete Saved Query</AlertDialogTitle>
                                    <AlertDialogDescription>
                                      Are you sure you want to delete "{query.name}"? This action
                                      cannot be undone.
                                    </AlertDialogDescription>
                                  </AlertDialogHeader>
                                  <AlertDialogFooter>
                                    <AlertDialogCancel>Cancel</AlertDialogCancel>
                                    <AlertDialogAction
                                      onClick={() => handleDeleteQuery(query.id)}
                                    >
                                      Delete
                                    </AlertDialogAction>
                                  </AlertDialogFooter>
                                </AlertDialogContent>
                              </AlertDialog>
                            </div>
                          </div>
                        </ContextMenuTrigger>
                        <ContextMenuContent>
                          <ContextMenuItem onClick={() => onLoadQuery(query.sql)}>
                            <Play className="h-3 w-3 mr-2" />
                            Load Query
                          </ContextMenuItem>
                          <ContextMenuItem onClick={() => handleEditQuery(query)}>
                            <Edit2 className="h-3 w-3 mr-2" />
                            Edit
                          </ContextMenuItem>
                          <ContextMenuSeparator />
                          <ContextMenuItem
                            className="text-destructive"
                            onClick={() => handleDeleteQuery(query.id)}
                          >
                            <Trash2 className="h-3 w-3 mr-2" />
                            Delete
                          </ContextMenuItem>
                        </ContextMenuContent>
                      </ContextMenu>
                    ))}
                  </div>
                </CollapsibleContent>
              </Collapsible>
            ))}
          </div>
        )}
      </ScrollArea>

      {/* Save Query Dialog */}
      <SaveQueryDialog
        open={saveDialogOpen}
        onOpenChange={setSaveDialogOpen}
        onSave={handleSaveQuery}
        currentSql={editingQuery?.sql || currentSql || ""}
        existingFolders={folders}
        editingQuery={editingQuery}
      />
    </div>
  );
}

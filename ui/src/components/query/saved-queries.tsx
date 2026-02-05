"use client";

import { useState, useEffect, useMemo, useCallback } from "react";
import {
  Bookmark,
  Search,
  Trash2,
  Play,
  Edit2,
  FolderOpen,
  Plus,
  ChevronRight,
  File,
  Lock,
  Users,
  Globe,
  Star,
  Loader2,
  AlertCircle,
  RefreshCw,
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
import { SaveQueryDialog } from "./save-query-dialog";
import {
  listSqlGists,
  createGist,
  updateGist,
  deleteGist,
  getGist,
  starGist,
  unstarGist,
} from "@/lib/gists-api";
import type {
  Gist,
  GistSummary,
  GistCreate,
  GistUpdate,
  GistScope,
  GistTag,
} from "@/types/gists";
import { FOLDER_TAG_PREFIX } from "@/types/gists";
import { MigrationDialog } from "./migration-dialog";
import { hasLegacyQueries, getLegacyQueries } from "./migration-utils";

interface SavedQueriesProps {
  onLoadQuery: (sql: string) => void;
  currentSql?: string;
}

export function SavedQueries({ onLoadQuery, currentSql }: SavedQueriesProps) {
  const [queries, setQueries] = useState<GistSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [saveDialogOpen, setSaveDialogOpen] = useState(false);
  const [editingGist, setEditingGist] = useState<Gist | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [scope, setScope] = useState<GistScope>("my");
  const [loadingGistId, setLoadingGistId] = useState<string | null>(null);
  const [showMigrationDialog, setShowMigrationDialog] = useState(false);
  const [legacyQueries, setLegacyQueries] = useState<ReturnType<typeof getLegacyQueries>>([]);

  // Check for legacy queries on mount
  useEffect(() => {
    if (hasLegacyQueries()) {
      setLegacyQueries(getLegacyQueries());
      setShowMigrationDialog(true);
    }
  }, []);

  // Fetch queries from API
  const fetchQueries = useCallback(async () => {
    setLoading(true);
    setError(null);
    const result = await listSqlGists({ scope, limit: 100, sort_by: "updated", sort_order: "desc" });
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setQueries(result.data.gists);
    }
    setLoading(false);
  }, [scope]);

  useEffect(() => {
    fetchQueries();
  }, [fetchQueries]);

  // Filter queries by search
  const filteredQueries = useMemo(() => {
    if (!searchQuery.trim()) return queries;
    const lowerQuery = searchQuery.toLowerCase();
    return queries.filter(
      (q) =>
        q.title.toLowerCase().includes(lowerQuery) ||
        q.description?.toLowerCase().includes(lowerQuery) ||
        q.tags.some((t) => t.name.toLowerCase().includes(lowerQuery))
    );
  }, [queries, searchQuery]);

  // Extract folder from tags
  function getFolderFromTags(tags: GistTag[]): string {
    const folderTag = tags.find((t) => t.name.startsWith(FOLDER_TAG_PREFIX));
    if (folderTag) {
      // Remove prefix and convert back to readable name
      const folderName = folderTag.name
        .slice(FOLDER_TAG_PREFIX.length)
        .replace(/-/g, " ");
      // Capitalize first letter of each word
      return folderName
        .split(" ")
        .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
        .join(" ");
    }
    return "Uncategorized";
  }

  // Group by folder
  const groupedQueries = useMemo(() => {
    const groups: Record<string, GistSummary[]> = {};

    for (const query of filteredQueries) {
      const folder = getFolderFromTags(query.tags);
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

    const sorted: Record<string, GistSummary[]> = {};
    for (const key of sortedKeys) {
      // Sort queries within folder by title
      sorted[key] = groups[key].sort((a, b) => a.title.localeCompare(b.title));
    }

    return sorted;
  }, [filteredQueries]);

  // Get unique folders
  const folders = useMemo(() => {
    const folderSet = new Set<string>();
    for (const q of queries) {
      const folder = getFolderFromTags(q.tags);
      // Exclude "Uncategorized" and empty strings
      if (folder && folder !== "Uncategorized" && folder.trim()) {
        folderSet.add(folder);
      }
    }
    return Array.from(folderSet).sort();
  }, [queries]);

  async function handleSaveQuery(data: GistCreate | GistUpdate, gistId?: string) {
    setIsSaving(true);
    try {
      if (gistId) {
        const result = await updateGist(gistId, data as GistUpdate);
        if (result.error) throw new Error(result.error);
      } else {
        const result = await createGist(data as GistCreate);
        if (result.error) throw new Error(result.error);
      }
      await fetchQueries();
      setEditingGist(null);
      setSaveDialogOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save query");
    } finally {
      setIsSaving(false);
    }
  }

  async function handleDeleteQuery(id: string) {
    const result = await deleteGist(id);
    if (result.error) {
      setError(result.error);
    } else {
      await fetchQueries();
    }
  }

  async function handleEditQuery(query: GistSummary) {
    // Fetch full gist to get content
    setLoadingGistId(query.id);
    const result = await getGist(query.id);
    setLoadingGistId(null);
    if (result.error) {
      setError(result.error);
      return;
    }
    if (result.data) {
      setEditingGist(result.data);
      setSaveDialogOpen(true);
    }
  }

  async function handleLoadQuery(query: GistSummary) {
    // Fetch full gist to get content
    setLoadingGistId(query.id);
    const result = await getGist(query.id);
    setLoadingGistId(null);
    if (result.error) {
      setError(result.error);
      return;
    }
    if (result.data) {
      onLoadQuery(result.data.content);
    }
  }

  async function handleToggleStar(query: GistSummary, e: React.MouseEvent) {
    e.stopPropagation();
    if (query.is_starred) {
      await unstarGist(query.id);
    } else {
      await starGist(query.id);
    }
    await fetchQueries();
  }

  function getVisibilityIcon(visibility: string) {
    switch (visibility) {
      case "private":
        return <Lock className="h-3 w-3 text-muted-foreground" />;
      case "group":
        return <Users className="h-3 w-3 text-blue-500" />;
      case "public":
        return <Globe className="h-3 w-3 text-green-500" />;
      default:
        return null;
    }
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
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={fetchQueries}
            disabled={loading}
            title="Refresh"
            aria-label="Refresh saved queries"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={() => {
              setEditingGist(null);
              setSaveDialogOpen(true);
            }}
            disabled={!currentSql?.trim()}
            title="Save current query"
            aria-label="Save current query"
          >
            <Plus className="h-3 w-3" />
          </Button>
        </div>
      </div>

      {/* Scope Filter */}
      <div className="px-2 py-1.5 border-b">
        <Select value={scope} onValueChange={(v) => setScope(v as GistScope)}>
          <SelectTrigger className="h-7 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="my">My Queries</SelectItem>
            <SelectItem value="starred">Starred</SelectItem>
            <SelectItem value="group">Shared with Groups</SelectItem>
            <SelectItem value="public">Public</SelectItem>
          </SelectContent>
        </Select>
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

      {/* Error Display */}
      {error && (
        <div className="p-2 mx-2 mt-2 bg-destructive/10 border border-destructive/20 rounded-md text-xs text-destructive flex items-center gap-2">
          <AlertCircle className="h-3 w-3 flex-shrink-0" />
          <span className="truncate">{error}</span>
          <Button
            variant="ghost"
            size="icon"
            className="h-4 w-4 ml-auto"
            onClick={() => setError(null)}
            aria-label="Dismiss error"
          >
            ×
          </Button>
        </div>
      )}

      {/* Saved Queries List */}
      <ScrollArea className="flex-1">
        {loading && queries.length === 0 ? (
          <div className="p-4 flex items-center justify-center">
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
          </div>
        ) : filteredQueries.length === 0 ? (
          <div className="p-4 text-center text-sm text-muted-foreground">
            {queries.length === 0
              ? scope === "my"
                ? "No saved queries yet"
                : `No ${scope} queries found`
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
                            onClick={() => handleLoadQuery(query)}
                          >
                            {loadingGistId === query.id ? (
                              <Loader2 className="h-3 w-3 flex-shrink-0 mt-0.5 animate-spin" />
                            ) : (
                              <File className="h-3 w-3 flex-shrink-0 mt-0.5 text-muted-foreground" />
                            )}
                            <div className="flex-1 min-w-0">
                              <div className="flex items-center gap-1">
                                <p className="text-xs font-medium truncate flex-1">
                                  {query.title}
                                </p>
                                <TooltipProvider delayDuration={200}>
                                  <Tooltip>
                                    <TooltipTrigger asChild>
                                      <span>{getVisibilityIcon(query.visibility)}</span>
                                    </TooltipTrigger>
                                    <TooltipContent side="left" className="text-xs">
                                      {query.visibility === "private" && "Private"}
                                      {query.visibility === "group" && "Shared with groups"}
                                      {query.visibility === "public" && "Public"}
                                    </TooltipContent>
                                  </Tooltip>
                                </TooltipProvider>
                              </div>
                              {query.description && (
                                <p className="text-[10px] text-muted-foreground truncate">
                                  {query.description}
                                </p>
                              )}
                              {/* Show non-folder tags */}
                              {query.tags.filter((t) => !t.name.startsWith(FOLDER_TAG_PREFIX)).length > 0 && (
                                <div className="flex flex-wrap gap-1 mt-1">
                                  {query.tags
                                    .filter((t) => !t.name.startsWith(FOLDER_TAG_PREFIX))
                                    .slice(0, 3)
                                    .map((tag) => (
                                      <Badge
                                        key={tag.id}
                                        variant="outline"
                                        className="text-[9px] px-1 py-0"
                                      >
                                        {tag.name}
                                      </Badge>
                                    ))}
                                </div>
                              )}
                            </div>
                            <div className="flex-shrink-0 opacity-0 group-hover:opacity-100 flex gap-1">
                              <Button
                                variant="ghost"
                                size="icon"
                                className={`h-5 w-5 ${query.is_starred ? "opacity-100 text-yellow-500" : ""}`}
                                onClick={(e) => handleToggleStar(query, e)}
                                title={query.is_starred ? "Unstar" : "Star"}
                                aria-label={query.is_starred ? "Unstar query" : "Star query"}
                              >
                                <Star className={`h-3 w-3 ${query.is_starred ? "fill-current" : ""}`} />
                              </Button>
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-5 w-5"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleLoadQuery(query);
                                }}
                                title="Load query"
                                aria-label="Load query"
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
                                aria-label="Edit query"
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
                                    aria-label="Delete query"
                                  >
                                    <Trash2 className="h-3 w-3" />
                                  </Button>
                                </AlertDialogTrigger>
                                <AlertDialogContent>
                                  <AlertDialogHeader>
                                    <AlertDialogTitle>Delete Saved Query</AlertDialogTitle>
                                    <AlertDialogDescription>
                                      Are you sure you want to delete "{query.title}"? This action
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
                          <ContextMenuItem onClick={() => handleLoadQuery(query)}>
                            <Play className="h-3 w-3 mr-2" />
                            Load Query
                          </ContextMenuItem>
                          <ContextMenuItem onClick={() => handleToggleStar(query, {} as React.MouseEvent)}>
                            <Star className={`h-3 w-3 mr-2 ${query.is_starred ? "fill-current text-yellow-500" : ""}`} />
                            {query.is_starred ? "Unstar" : "Star"}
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
        currentSql={editingGist?.content || currentSql || ""}
        existingFolders={folders}
        editingGist={editingGist}
        isSaving={isSaving}
      />

      {/* Migration Dialog */}
      <MigrationDialog
        open={showMigrationDialog}
        onOpenChange={setShowMigrationDialog}
        legacyQueries={legacyQueries}
        onMigrationComplete={fetchQueries}
      />
    </div>
  );
}

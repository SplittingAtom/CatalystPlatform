"use client";

import { useState, useMemo } from "react";
import { ChevronRight, File, Folder, FolderOpen, ArrowLeft, Search, X } from "lucide-react";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import type { FileListResponse, FileItem, NotebookFileInfo, FolderInfo } from "@/types/notebook";

interface NotebookSidebarProps {
  files: FileListResponse | null;
  currentFolder: string;
  isLoading: boolean;
  onNavigate: (path: string) => void;
  onOpenNotebook: (path: string) => void;
  onRefresh: () => void;
}

function isFolder(item: FileItem): item is FolderInfo {
  return "is_folder" in item && item.is_folder === true;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(dateStr: string): string {
  const date = new Date(dateStr);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return "Just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;
  return date.toLocaleDateString();
}

function getSourceModuleBadge(module?: string): { label: string; className: string } | null {
  if (!module) return null;
  switch (module) {
    case "wrangling":
      return { label: "W", className: "bg-purple-500/20 text-purple-400" };
    case "query":
      return { label: "Q", className: "bg-blue-500/20 text-blue-400" };
    case "bi":
      return { label: "B", className: "bg-green-500/20 text-green-400" };
    default:
      return null;
  }
}

export function NotebookSidebar({
  files,
  currentFolder,
  isLoading,
  onNavigate,
  onOpenNotebook,
  onRefresh,
}: NotebookSidebarProps) {
  const [searchQuery, setSearchQuery] = useState("");

  // Filter items based on search query
  const filteredItems = useMemo(() => {
    if (!files) return [];

    let items = files.items;

    if (searchQuery.trim()) {
      const query = searchQuery.toLowerCase();
      items = items.filter((item) => item.name.toLowerCase().includes(query));
    }

    // Sort items: folders first, then files
    return [...items].sort((a, b) => {
      const aIsFolder = isFolder(a);
      const bIsFolder = isFolder(b);
      if (aIsFolder && !bIsFolder) return -1;
      if (!aIsFolder && bIsFolder) return 1;
      return a.name.localeCompare(b.name);
    });
  }, [files, searchQuery]);

  if (isLoading) {
    return (
      <div className="flex-1 flex items-center justify-center">
        <div className="animate-spin rounded-full h-6 w-6 border-b-2 border-primary" />
      </div>
    );
  }

  if (!files) {
    return (
      <div className="flex-1 flex items-center justify-center text-muted-foreground text-sm">
        Failed to load files
      </div>
    );
  }

  // Get parent folder path
  const parentFolder = currentFolder
    ? currentFolder.split("/").slice(0, -1).join("/")
    : null;

  return (
    <div className="flex-1 flex flex-col min-h-0">
      {/* Search input */}
      <div className="p-2 border-b">
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
          <Input
            placeholder="Search notebooks..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="pl-8 pr-8 h-8"
          />
          {searchQuery && (
            <Button
              variant="ghost"
              size="icon"
              className="absolute right-1 top-1/2 -translate-y-1/2 h-6 w-6"
              onClick={() => setSearchQuery("")}
            >
              <X className="h-3 w-3" />
            </Button>
          )}
        </div>
      </div>

      <ScrollArea className="flex-1">
        <div className="p-2">
          {/* Breadcrumb / Back button */}
          {currentFolder && !searchQuery && (
            <Button
              variant="ghost"
              size="sm"
              className="w-full justify-start mb-2 text-muted-foreground"
              onClick={() => onNavigate(parentFolder || "")}
            >
              <ArrowLeft className="h-4 w-4 mr-2" />
              Back
            </Button>
          )}

          {/* Current folder indicator */}
          {currentFolder && !searchQuery && (
            <div className="text-xs text-muted-foreground mb-2 px-2 truncate">
              /{currentFolder}
            </div>
          )}

          {/* Search results indicator */}
          {searchQuery && (
            <div className="text-xs text-muted-foreground mb-2 px-2">
              {filteredItems.length} result{filteredItems.length !== 1 ? "s" : ""} for "{searchQuery}"
            </div>
          )}

          {/* File list */}
          {filteredItems.length === 0 ? (
            <div className="text-sm text-muted-foreground text-center py-8">
              {searchQuery ? "No matching notebooks" : "No notebooks yet"}
            </div>
          ) : (
            <div className="space-y-1">
              {filteredItems.map((item) => {
                if (isFolder(item)) {
                  return (
                    <button
                      key={item.path}
                      onClick={() => {
                        setSearchQuery("");
                        onNavigate(item.path);
                      }}
                      className={cn(
                        "w-full flex items-center gap-2 px-2 py-1.5 rounded text-left",
                        "hover:bg-accent transition-colors"
                      )}
                    >
                      <Folder className="h-4 w-4 text-amber-500 shrink-0" />
                      <span className="truncate">{item.name}</span>
                      <ChevronRight className="h-4 w-4 ml-auto text-muted-foreground" />
                    </button>
                  );
                }

                const file = item as NotebookFileInfo;
                const badge = getSourceModuleBadge(file.source_module);

                return (
                  <button
                    key={file.path}
                    onClick={() => onOpenNotebook(file.path)}
                    className={cn(
                      "w-full flex items-start gap-2 px-2 py-1.5 rounded text-left",
                      "hover:bg-accent transition-colors group"
                    )}
                  >
                    <File className="h-4 w-4 text-blue-400 shrink-0 mt-0.5" />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-1">
                        <span className="truncate font-medium">{file.name}</span>
                        {badge && (
                          <span
                            className={cn(
                              "text-[10px] px-1 rounded font-mono",
                              badge.className
                            )}
                          >
                            {badge.label}
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-muted-foreground flex gap-2">
                        <span>{formatDate(file.modified_at)}</span>
                        <span>{file.cell_count} cells</span>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </ScrollArea>
    </div>
  );
}

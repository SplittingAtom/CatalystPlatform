"use client";

import { useState, useEffect, useMemo } from "react";
import { useDraggable } from "@dnd-kit/core";
import {
  Database,
  Search,
  Globe,
  Lock,
  Loader2,
  FileCode2,
  ChevronRight,
  ChevronDown,
  Folder,
  User,
  Users,
} from "lucide-react";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import { listSqlGists } from "@/lib/gists-api";
import type { GistSummary, GistScope } from "@/types/gists";
import { FOLDER_TAG_PREFIX } from "@/types/gists";
import type { DraggedGist } from "@/types/bi";

// ============================================================================
// Draggable Gist Card
// ============================================================================

interface GistCardProps {
  gist: GistSummary;
}

function GistCard({ gist }: GistCardProps) {
  const dragData: DraggedGist = {
    type: "gist",
    gistId: gist.id,
    gistTitle: gist.title,
  };

  const { attributes, listeners, setNodeRef, isDragging, transform } = useDraggable({
    id: `gist-${gist.id}`,
    data: dragData,
  });

  const style = transform
    ? {
        transform: `translate3d(${transform.x}px, ${transform.y}px, 0)`,
      }
    : undefined;

  // Visibility icon
  const VisibilityIcon =
    gist.visibility === "public" ? Globe : gist.visibility === "group" ? Users : Lock;

  // Filter out folder tags for display
  const displayTags = gist.tags.filter((t) => !t.name.startsWith(FOLDER_TAG_PREFIX));

  return (
    <div
      ref={setNodeRef}
      {...listeners}
      {...attributes}
      style={style}
      className={cn(
        "p-2.5 rounded-lg border bg-card cursor-grab",
        "hover:bg-accent hover:border-accent-foreground/20 transition-colors",
        "active:cursor-grabbing",
        isDragging && "opacity-50 ring-2 ring-primary"
      )}
    >
      <div className="flex items-start gap-2">
        <Database className="h-4 w-4 text-primary mt-0.5 flex-shrink-0" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="font-medium text-sm truncate">{gist.title}</span>
            <VisibilityIcon className="h-3 w-3 text-muted-foreground flex-shrink-0" />
          </div>
          {gist.description && (
            <p className="text-xs text-muted-foreground line-clamp-1 mt-0.5">
              {gist.description}
            </p>
          )}
          {displayTags.length > 0 && (
            <div className="flex flex-wrap gap-1 mt-1">
              {displayTags.slice(0, 2).map((tag) => (
                <Badge key={tag.id} variant="secondary" className="text-[10px] px-1.5 py-0">
                  {tag.name}
                </Badge>
              ))}
              {displayTags.length > 2 && (
                <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
                  +{displayTags.length - 2}
                </Badge>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// Folder Group
// ============================================================================

interface FolderGroupProps {
  name: string;
  gists: GistSummary[];
  defaultExpanded?: boolean;
}

function FolderGroup({ name, gists, defaultExpanded = false }: FolderGroupProps) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  return (
    <div className="space-y-1">
      <button
        onClick={() => setExpanded(!expanded)}
        className="flex items-center gap-2 w-full px-2 py-1.5 rounded text-left hover:bg-accent text-sm"
      >
        {expanded ? (
          <ChevronDown className="h-4 w-4 text-muted-foreground" />
        ) : (
          <ChevronRight className="h-4 w-4 text-muted-foreground" />
        )}
        <Folder className="h-4 w-4 text-amber-500" />
        <span className="font-medium truncate">{name}</span>
        <Badge variant="secondary" className="ml-auto text-[10px] px-1.5 py-0">
          {gists.length}
        </Badge>
      </button>
      {expanded && (
        <div className="ml-4 space-y-1.5">
          {gists.map((gist) => (
            <GistCard key={gist.id} gist={gist} />
          ))}
        </div>
      )}
    </div>
  );
}

// ============================================================================
// SQL Palette
// ============================================================================

export function SqlPalette() {
  const [gists, setGists] = useState<GistSummary[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [scope, setScope] = useState<"my" | "public">("my");

  // Load SQL gists based on scope
  useEffect(() => {
    async function loadGists() {
      setIsLoading(true);
      setError(null);

      const result = await listSqlGists({
        scope: scope as GistScope,
        limit: 100
      });

      if (result.error) {
        setError(result.error);
      } else if (result.data) {
        setGists(result.data.gists);
      }

      setIsLoading(false);
    }

    loadGists();
  }, [scope]);

  // Filter gists by search
  const filteredGists = useMemo(() => {
    if (!searchQuery.trim()) return gists;
    const query = searchQuery.toLowerCase();
    return gists.filter(
      (g) =>
        g.title.toLowerCase().includes(query) ||
        g.description?.toLowerCase().includes(query) ||
        g.tags.some((t) => t.name.toLowerCase().includes(query))
    );
  }, [gists, searchQuery]);

  // Group gists by folder
  const groupedGists = useMemo(() => {
    const folders: Record<string, GistSummary[]> = {};
    const ungrouped: GistSummary[] = [];

    for (const gist of filteredGists) {
      // Find folder tag
      const folderTag = gist.tags.find((t) => t.name.startsWith(FOLDER_TAG_PREFIX));

      if (folderTag) {
        const folderName = folderTag.name.slice(FOLDER_TAG_PREFIX.length);
        // Convert kebab-case to Title Case
        const displayName = folderName
          .split("-")
          .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
          .join(" ");

        if (!folders[displayName]) {
          folders[displayName] = [];
        }
        folders[displayName].push(gist);
      } else {
        ungrouped.push(gist);
      }
    }

    // Sort folders alphabetically
    const sortedFolders = Object.entries(folders).sort(([a], [b]) => a.localeCompare(b));

    return { folders: sortedFolders, ungrouped };
  }, [filteredGists]);

  return (
    <div className="h-full flex flex-col space-y-3">
      {/* Scope Tabs */}
      <Tabs value={scope} onValueChange={(v) => setScope(v as "my" | "public")} className="flex-shrink-0">
        <TabsList className="w-full h-8">
          <TabsTrigger value="my" className="flex-1 text-xs gap-1.5">
            <User className="h-3 w-3" />
            My Queries
          </TabsTrigger>
          <TabsTrigger value="public" className="flex-1 text-xs gap-1.5">
            <Globe className="h-3 w-3" />
            Public
          </TabsTrigger>
        </TabsList>
      </Tabs>

      {/* Search */}
      <div className="relative flex-shrink-0">
        <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
        <Input
          placeholder="Search queries..."
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          className="pl-8 h-9"
        />
      </div>

      {/* Content */}
      {isLoading ? (
        <div className="flex items-center justify-center py-8 flex-1">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
        </div>
      ) : error ? (
        <div className="text-center py-8 flex-1">
          <p className="text-sm text-destructive">{error}</p>
        </div>
      ) : gists.length === 0 ? (
        <div className="text-center py-8 flex-1">
          <FileCode2 className="h-8 w-8 text-muted-foreground mx-auto mb-2" />
          <p className="text-sm text-muted-foreground">
            {scope === "my" ? "No saved SQL queries" : "No public SQL queries"}
          </p>
          {scope === "my" && (
            <p className="text-xs text-muted-foreground mt-1">
              Save queries from the Query tab to use here
            </p>
          )}
        </div>
      ) : filteredGists.length === 0 ? (
        <div className="text-center py-8 flex-1">
          <p className="text-sm text-muted-foreground">
            No queries match &quot;{searchQuery}&quot;
          </p>
        </div>
      ) : (
        <ScrollArea className="flex-1 min-h-0">
          <div className="space-y-2 pr-3">
            {/* Folders */}
            {groupedGists.folders.map(([folderName, folderGists]) => (
              <FolderGroup
                key={folderName}
                name={folderName}
                gists={folderGists}
                defaultExpanded={groupedGists.folders.length === 1}
              />
            ))}

            {/* Ungrouped gists */}
            {groupedGists.ungrouped.length > 0 && (
              <>
                {groupedGists.folders.length > 0 && (
                  <div className="flex items-center gap-2 px-2 py-1.5 text-sm text-muted-foreground">
                    <span className="font-medium">Ungrouped</span>
                    <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
                      {groupedGists.ungrouped.length}
                    </Badge>
                  </div>
                )}
                <div className="space-y-1.5">
                  {groupedGists.ungrouped.map((gist) => (
                    <GistCard key={gist.id} gist={gist} />
                  ))}
                </div>
              </>
            )}
          </div>
        </ScrollArea>
      )}
    </div>
  );
}

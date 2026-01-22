"use client";

import { useState, useEffect } from "react";
import { useDraggable } from "@dnd-kit/core";
import { Database, Search, Star, Users, Globe, Lock, Loader2, FileCode2 } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { cn } from "@/lib/utils";
import { listSqlGists } from "@/lib/gists-api";
import type { GistSummary } from "@/types/gists";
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

  return (
    <div
      ref={setNodeRef}
      {...listeners}
      {...attributes}
      style={style}
      className={cn(
        "p-3 rounded-lg border bg-card cursor-grab",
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
            <p className="text-xs text-muted-foreground line-clamp-2 mt-0.5">
              {gist.description}
            </p>
          )}
          {gist.tags.length > 0 && (
            <div className="flex flex-wrap gap-1 mt-1.5">
              {gist.tags.slice(0, 3).map((tag) => (
                <Badge key={tag.id} variant="secondary" className="text-[10px] px-1.5 py-0">
                  {tag.name}
                </Badge>
              ))}
              {gist.tags.length > 3 && (
                <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
                  +{gist.tags.length - 3}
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
// SQL Palette
// ============================================================================

export function SqlPalette() {
  const [gists, setGists] = useState<GistSummary[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");

  // Load SQL gists
  useEffect(() => {
    async function loadGists() {
      setIsLoading(true);
      setError(null);

      const result = await listSqlGists({ limit: 100 });

      if (result.error) {
        setError(result.error);
      } else if (result.data) {
        setGists(result.data.gists);
      }

      setIsLoading(false);
    }

    loadGists();
  }, []);

  // Filter gists by search
  const filteredGists = searchQuery.trim()
    ? gists.filter(
        (g) =>
          g.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
          g.description?.toLowerCase().includes(searchQuery.toLowerCase()) ||
          g.tags.some((t) => t.name.toLowerCase().includes(searchQuery.toLowerCase()))
      )
    : gists;

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-8">
        <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="text-center py-8">
        <p className="text-sm text-destructive">{error}</p>
      </div>
    );
  }

  if (gists.length === 0) {
    return (
      <div className="text-center py-8">
        <FileCode2 className="h-8 w-8 text-muted-foreground mx-auto mb-2" />
        <p className="text-sm text-muted-foreground">No saved SQL queries</p>
        <p className="text-xs text-muted-foreground mt-1">
          Save queries from the Query tab to use here
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {/* Search */}
      <div className="relative">
        <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
        <Input
          placeholder="Search queries..."
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          className="pl-8 h-9"
        />
      </div>

      {/* Gist List */}
      <ScrollArea className="h-[300px]">
        <div className="space-y-2 pr-3">
          {filteredGists.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              No queries match &quot;{searchQuery}&quot;
            </p>
          ) : (
            filteredGists.map((gist) => <GistCard key={gist.id} gist={gist} />)
          )}
        </div>
      </ScrollArea>
    </div>
  );
}

"use client";

import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { Search, ChevronLeft, ChevronRight, Plus } from "lucide-react";
import { GistCard } from "./gist-card";
import type { GistSummary } from "@/types/gists";

interface GistListProps {
  gists: GistSummary[];
  isLoading: boolean;
  error: string | null;
  search: string;
  onSearchChange: (value: string) => void;
  onSelect: (gist: GistSummary) => void;
  onStar: (gist: GistSummary) => void;
  onCreateNew: () => void;
  totalCount: number;
  page: number;
  hasMore: boolean;
  onPageChange: (page: number) => void;
}

export function GistList({
  gists,
  isLoading,
  error,
  search,
  onSearchChange,
  onSelect,
  onStar,
  onCreateNew,
  totalCount,
  page,
  hasMore,
  onPageChange,
}: GistListProps) {
  return (
    <div className="flex flex-col h-full">
      <div className="px-3 py-2 border-b flex items-center justify-between gap-2">
        <div className="relative w-64">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
          <Input
            type="text"
            placeholder="Search gists..."
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            className="pl-8 h-8"
          />
        </div>
        <Button size="sm" onClick={onCreateNew}>
          <Plus className="h-4 w-4 mr-1" />
          New Gist
        </Button>
      </div>

      <ScrollArea className="flex-1">
        <div className="p-4 space-y-3">
          {isLoading && (
            <>
              {[...Array(3)].map((_, i) => (
                <div key={i} className="p-4 border rounded-lg space-y-2">
                  <Skeleton className="h-5 w-3/4" />
                  <Skeleton className="h-4 w-1/2" />
                  <Skeleton className="h-16 w-full" />
                </div>
              ))}
            </>
          )}

          {error && (
            <div className="p-4 text-center text-destructive">
              {error}
            </div>
          )}

          {!isLoading && !error && gists.length === 0 && (
            <div className="p-8 text-center text-muted-foreground">
              <p>No gists found</p>
              <p className="text-sm mt-1">
                Create your first gist to get started
              </p>
            </div>
          )}

          {!isLoading &&
            !error &&
            gists.map((gist) => (
              <GistCard
                key={gist.id}
                gist={gist}
                onClick={() => onSelect(gist)}
                onStar={() => onStar(gist)}
              />
            ))}
        </div>
      </ScrollArea>

      {totalCount > 0 && (
        <div className="p-3 border-t flex items-center justify-between">
          <span className="text-sm text-muted-foreground">
            {totalCount} gist{totalCount !== 1 ? "s" : ""}
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={page === 1}
              onClick={() => onPageChange(page - 1)}
            >
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <span className="text-sm">Page {page}</span>
            <Button
              variant="outline"
              size="sm"
              disabled={!hasMore}
              onClick={() => onPageChange(page + 1)}
            >
              <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

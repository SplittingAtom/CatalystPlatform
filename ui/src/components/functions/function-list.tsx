"use client";

import { useState, useEffect } from "react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Search,
  ChevronLeft,
  ChevronRight,
  Plus,
  MoreVertical,
  Trash2,
  Play,
  Code,
  AlertCircle,
} from "lucide-react";
import type { Function, FunctionSummary, FunctionStatus } from "@/types/functions";
import { cn } from "@/lib/utils";
import { InlineCreateFunctionForm } from "./inline-create-function-form";

// Simple relative time formatter
function formatRelativeTime(date: Date): string {
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;
  return date.toLocaleDateString();
}

interface FunctionListProps {
  functions: FunctionSummary[];
  isLoading: boolean;
  error: string | null;
  search: string;
  onSearchChange: (value: string) => void;
  selectedId?: string;
  onSelect: (func: FunctionSummary) => void;
  onToggleStatus: (func: FunctionSummary, status: FunctionStatus) => void;
  onDelete: (func: FunctionSummary) => void;
  onCreated: (func: Function) => void;
  startCreating?: boolean;
  onCancelCreate?: () => void;
  totalCount: number;
  page: number;
  hasMore: boolean;
  onPageChange: (page: number) => void;
}

function StatusIcon({ status }: { status: FunctionStatus }) {
  switch (status) {
    case "enabled":
      return <div className="h-2 w-2 rounded-full bg-green-500" />;
    case "disabled":
      return <div className="h-2 w-2 rounded-full bg-gray-400" />;
    case "error":
      return <AlertCircle className="h-3 w-3 text-red-500" />;
    default:
      return null;
  }
}

export function FunctionList({
  functions,
  isLoading,
  error,
  search,
  onSearchChange,
  selectedId,
  onSelect,
  onToggleStatus,
  onDelete,
  onCreated,
  startCreating: startCreatingProp,
  onCancelCreate,
  totalCount,
  page,
  hasMore,
  onPageChange,
}: FunctionListProps) {
  const [isCreating, setIsCreating] = useState(false);

  // Allow parent to trigger inline creation
  useEffect(() => {
    if (startCreatingProp) {
      setIsCreating(true);
    }
  }, [startCreatingProp]);

  return (
    <div className="flex flex-col h-full border-r">
      {/* Header */}
      <div className="px-3 py-2 border-b flex items-center justify-between gap-2">
        <div className="relative flex-1">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
          <Input
            type="text"
            placeholder="Search functions..."
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            className="pl-8 h-8"
          />
        </div>
        <Button size="sm" onClick={() => setIsCreating(true)} disabled={isCreating} aria-label="Create new function">
          <Plus className="h-4 w-4" />
        </Button>
      </div>

      {/* List */}
      <ScrollArea className="flex-1">
        <div className="p-2 space-y-1">
          {/* Inline create form */}
          {isCreating && (
            <InlineCreateFunctionForm
              onCreated={(func) => {
                setIsCreating(false);
                onCreated(func);
              }}
              onCancel={() => {
                setIsCreating(false);
                onCancelCreate?.();
              }}
            />
          )}

          {isLoading && (
            <>
              {[...Array(5)].map((_, i) => (
                <div key={i} className="p-3 border rounded-lg space-y-2">
                  <Skeleton className="h-4 w-3/4" />
                  <Skeleton className="h-3 w-1/2" />
                </div>
              ))}
            </>
          )}

          {error && (
            <div className="p-4 text-center text-destructive text-sm">
              {error}
            </div>
          )}

          {!isLoading && !error && functions.length === 0 && (
            <div className="p-8 text-center text-muted-foreground">
              <Code className="h-8 w-8 mx-auto mb-2 opacity-50" />
              <p className="text-sm">No functions found</p>
              <p className="text-xs mt-1">
                Create your first function to get started
              </p>
            </div>
          )}

          {!isLoading &&
            !error &&
            functions.map((func) => (
              <div
                key={func.id}
                className={cn(
                  "p-3 rounded-lg border cursor-pointer transition-colors hover:bg-muted/50",
                  selectedId === func.id && "bg-muted border-primary"
                )}
                onClick={() => onSelect(func)}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0 flex-1">
                    <StatusIcon status={func.status} />
                    <span className="font-mono text-sm truncate">
                      {func.name}
                    </span>
                  </div>
                  <div className="flex items-center gap-1 flex-shrink-0">
                    <Switch
                      checked={func.status === "enabled"}
                      onCheckedChange={(checked) => {
                        onToggleStatus(
                          func,
                          checked ? "enabled" : "disabled"
                        );
                      }}
                      onClick={(e) => e.stopPropagation()}
                      className="scale-75"
                    />
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 w-6 p-0"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <MoreVertical className="h-4 w-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem
                          onClick={(e) => {
                            e.stopPropagation();
                            onDelete(func);
                          }}
                          className="text-destructive"
                        >
                          <Trash2 className="h-4 w-4 mr-2" />
                          Delete
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </div>
                </div>

                {func.description && (
                  <p className="text-xs text-muted-foreground mt-1 line-clamp-1">
                    {func.description}
                  </p>
                )}

                <div className="flex items-center gap-2 mt-2 text-xs text-muted-foreground">
                  <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                    {func.parameter_count} param
                    {func.parameter_count !== 1 ? "s" : ""}
                  </Badge>
                  {func.execution_count > 0 && (
                    <span className="flex items-center gap-1">
                      <Play className="h-3 w-3" />
                      {func.execution_count}
                    </span>
                  )}
                  <span className="ml-auto">
                    {formatRelativeTime(new Date(func.updated_at))}
                  </span>
                </div>
              </div>
            ))}
        </div>
      </ScrollArea>

      {/* Pagination */}
      {totalCount > 0 && (
        <div className="p-2 border-t flex items-center justify-between">
          <span className="text-xs text-muted-foreground">
            {totalCount} function{totalCount !== 1 ? "s" : ""}
          </span>
          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="sm"
              className="h-6 w-6 p-0"
              disabled={page === 1}
              onClick={() => onPageChange(page - 1)}
            >
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <span className="text-xs w-8 text-center">{page}</span>
            <Button
              variant="ghost"
              size="sm"
              className="h-6 w-6 p-0"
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

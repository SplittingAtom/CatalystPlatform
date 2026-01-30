"use client";

import { useState, useEffect } from "react";
import { Folder, FolderOpen, ChevronRight, ChevronDown, Loader2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { cn } from "@/lib/utils";
import {
  getCollectionTree,
  moveDashboard,
} from "@/lib/collections-api";
import type { CollectionTreeNode } from "@/types/collections";

interface MoveToCollectionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dashboardId: string;
  dashboardName: string;
  onMoved: () => void;
}

interface CollectionNodeProps {
  node: CollectionTreeNode;
  level: number;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}

function CollectionNode({
  node,
  level,
  selectedId,
  onSelect,
}: CollectionNodeProps) {
  const [isExpanded, setIsExpanded] = useState(true);
  const hasChildren = node.children.length > 0;
  const isSelected = selectedId === node.id;

  return (
    <div>
      <div
        className={cn(
          "flex items-center gap-2 py-1.5 px-2 rounded-md cursor-pointer",
          "hover:bg-accent/50 transition-colors duration-150",
          isSelected && "bg-accent ring-1 ring-primary"
        )}
        style={{ paddingLeft: `${level * 16 + 8}px` }}
        onClick={() => onSelect(node.id)}
      >
        {/* Expand/collapse */}
        {hasChildren && (
          <button
            type="button"
            className="p-0.5 hover:bg-muted rounded"
            onClick={(e) => {
              e.stopPropagation();
              setIsExpanded(!isExpanded);
            }}
          >
            {isExpanded ? (
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
            )}
          </button>
        )}
        {!hasChildren && <span className="w-4" />}

        {/* Folder icon */}
        {isExpanded && hasChildren ? (
          <FolderOpen className="h-4 w-4 text-amber-500 shrink-0" />
        ) : (
          <Folder className="h-4 w-4 text-amber-500 shrink-0" />
        )}

        {/* Name */}
        <span className="text-sm truncate">{node.name}</span>
      </div>

      {/* Children */}
      {isExpanded && hasChildren && (
        <div>
          {node.children.map((child) => (
            <CollectionNode
              key={child.id}
              node={child}
              level={level + 1}
              selectedId={selectedId}
              onSelect={onSelect}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export function MoveToCollectionDialog({
  open,
  onOpenChange,
  dashboardId,
  dashboardName,
  onMoved,
}: MoveToCollectionDialogProps) {
  const [collections, setCollections] = useState<CollectionTreeNode[]>([]);
  const [selectedCollectionId, setSelectedCollectionId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Load collections
  useEffect(() => {
    if (open) {
      setIsLoading(true);
      setError(null);
      setSelectedCollectionId(null);

      getCollectionTree(false).then((result) => {
        if (result.error) {
          setError(result.error);
        } else if (result.data) {
          setCollections(result.data.collections);
        }
        setIsLoading(false);
      });
    }
  }, [open]);

  const handleMove = async () => {
    setIsSubmitting(true);
    setError(null);

    const result = await moveDashboard({
      dashboard_id: dashboardId,
      target_collection_id: selectedCollectionId || undefined,
    });

    if (result.error) {
      setError(result.error);
      setIsSubmitting(false);
      return;
    }

    setIsSubmitting(false);
    onMoved();
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[400px]">
        <DialogHeader>
          <DialogTitle>Move to Collection</DialogTitle>
          <DialogDescription>
            Choose a collection for &ldquo;{dashboardName}&rdquo;
          </DialogDescription>
        </DialogHeader>

        <div className="py-4">
          {isLoading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : error ? (
            <div className="text-sm text-destructive text-center py-4">
              {error}
            </div>
          ) : (
            <ScrollArea className="h-[300px] border rounded-md">
              <div className="p-2">
                {/* Uncategorized option */}
                <div
                  className={cn(
                    "flex items-center gap-2 py-1.5 px-2 rounded-md cursor-pointer",
                    "hover:bg-accent/50 transition-colors duration-150",
                    selectedCollectionId === null && "bg-accent ring-1 ring-primary"
                  )}
                  onClick={() => setSelectedCollectionId(null)}
                >
                  <span className="w-4" />
                  <Folder className="h-4 w-4 text-muted-foreground shrink-0" />
                  <span className="text-sm text-muted-foreground">
                    No collection (uncategorized)
                  </span>
                </div>

                {/* Collections */}
                {collections.map((collection) => (
                  <CollectionNode
                    key={collection.id}
                    node={collection}
                    level={0}
                    selectedId={selectedCollectionId}
                    onSelect={setSelectedCollectionId}
                  />
                ))}

                {collections.length === 0 && (
                  <div className="text-sm text-muted-foreground text-center py-4">
                    No collections available
                  </div>
                )}
              </div>
            </ScrollArea>
          )}
        </div>

        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={isSubmitting}
          >
            Cancel
          </Button>
          <Button
            onClick={handleMove}
            disabled={isLoading || isSubmitting}
          >
            {isSubmitting && (
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            )}
            Move
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

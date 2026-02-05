"use client";

import { useState, useEffect, useCallback } from "react";
import {
  ChevronRight,
  ChevronDown,
  Folder,
  FolderOpen,
  LayoutDashboard,
  Plus,
  MoreHorizontal,
  Pencil,
  Trash2,
  FolderPlus,
  Eye,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { getCollectionTree, deleteCollection } from "@/lib/collections-api";
import type {
  CollectionTreeNode,
  CollectionTreeResponse,
  DashboardSummaryInCollection,
} from "@/types/collections";
import { CollectionDialog } from "./collection-dialog";
import { MoveToCollectionDialog } from "./move-to-collection-dialog";

interface CollectionTreeProps {
  onSelectDashboard: (dashboardId: string) => void;
  onCreateDashboard?: () => void;
  selectedDashboardId?: string | null;
}

interface TreeNodeProps {
  node: CollectionTreeNode;
  level: number;
  onSelectDashboard: (dashboardId: string) => void;
  selectedDashboardId?: string | null;
  onEdit: (collection: CollectionTreeNode) => void;
  onDelete: (collectionId: string) => void;
  onCreateChild: (parentId: string) => void;
  onMoveDashboard: (dashboard: DashboardSummaryInCollection) => void;
}

function TreeNode({
  node,
  level,
  onSelectDashboard,
  selectedDashboardId,
  onEdit,
  onDelete,
  onCreateChild,
  onMoveDashboard,
}: TreeNodeProps) {
  const [isExpanded, setIsExpanded] = useState(level === 0);
  const hasChildren = node.children.length > 0 || node.dashboards.length > 0;

  return (
    <div>
      {/* Collection row */}
      <div
        className={cn(
          "flex items-center gap-1 py-1 px-2 rounded-md hover:bg-accent/50 group cursor-pointer",
          "transition-colors duration-150"
        )}
        style={{ paddingLeft: `${level * 16 + 8}px` }}
        onClick={() => hasChildren && setIsExpanded(!isExpanded)}
      >
        {/* Expand/collapse icon */}
        <span className="w-4 h-4 flex items-center justify-center">
          {hasChildren ? (
            isExpanded ? (
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
            )
          ) : (
            <span className="w-3.5" />
          )}
        </span>

        {/* Folder icon */}
        {isExpanded && hasChildren ? (
          <FolderOpen className="h-4 w-4 text-amber-500 shrink-0" />
        ) : (
          <Folder className="h-4 w-4 text-amber-500 shrink-0" />
        )}

        {/* Name */}
        <span className="flex-1 text-sm truncate">{node.name}</span>

        {/* Public indicator */}
        {node.is_public && (
          <TooltipProvider>
            <Tooltip>
              <TooltipTrigger asChild>
                <Eye className="h-3.5 w-3.5 text-muted-foreground" />
              </TooltipTrigger>
              <TooltipContent>Public collection</TooltipContent>
            </Tooltip>
          </TooltipProvider>
        )}

        {/* Count badge */}
        {node.dashboard_count > 0 && (
          <span className="text-xs text-muted-foreground bg-muted px-1.5 rounded">
            {node.dashboard_count}
          </span>
        )}

        {/* Actions menu */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6 opacity-0 group-hover:opacity-100"
              onClick={(e) => e.stopPropagation()}
              aria-label="Collection actions"
            >
              <MoreHorizontal className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onClick={() => onCreateChild(node.id)}>
              <FolderPlus className="h-4 w-4 mr-2" />
              New Subfolder
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => onEdit(node)}>
              <Pencil className="h-4 w-4 mr-2" />
              Edit
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onClick={() => onDelete(node.id)}
              className="text-destructive"
            >
              <Trash2 className="h-4 w-4 mr-2" />
              Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {/* Children and dashboards */}
      {isExpanded && hasChildren && (
        <div>
          {/* Child collections */}
          {node.children.map((child) => (
            <TreeNode
              key={child.id}
              node={child}
              level={level + 1}
              onSelectDashboard={onSelectDashboard}
              selectedDashboardId={selectedDashboardId}
              onEdit={onEdit}
              onDelete={onDelete}
              onCreateChild={onCreateChild}
              onMoveDashboard={onMoveDashboard}
            />
          ))}

          {/* Dashboards in this collection */}
          {node.dashboards.map((dashboard) => (
            <DashboardRow
              key={dashboard.id}
              dashboard={dashboard}
              level={level + 1}
              onSelect={onSelectDashboard}
              isSelected={selectedDashboardId === dashboard.id}
              onMove={() => onMoveDashboard(dashboard)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

interface DashboardRowProps {
  dashboard: DashboardSummaryInCollection;
  level: number;
  onSelect: (dashboardId: string) => void;
  isSelected: boolean;
  onMove: () => void;
}

function DashboardRow({
  dashboard,
  level,
  onSelect,
  isSelected,
  onMove,
}: DashboardRowProps) {
  return (
    <div
      className={cn(
        "flex items-center gap-1 py-1 px-2 rounded-md hover:bg-accent/50 group cursor-pointer",
        "transition-colors duration-150",
        isSelected && "bg-accent"
      )}
      style={{ paddingLeft: `${level * 16 + 28}px` }}
      onClick={() => onSelect(dashboard.id)}
    >
      <LayoutDashboard className="h-4 w-4 text-blue-500 shrink-0" />
      <span className="flex-1 text-sm truncate">{dashboard.name}</span>

      {dashboard.is_public && (
        <Eye className="h-3.5 w-3.5 text-muted-foreground" />
      )}

      {dashboard.chart_count > 0 && (
        <span className="text-xs text-muted-foreground">
          {dashboard.chart_count} charts
        </span>
      )}

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6 opacity-0 group-hover:opacity-100"
            onClick={(e) => e.stopPropagation()}
            aria-label="Dashboard actions"
          >
            <MoreHorizontal className="h-4 w-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onClick={onMove}>
            <Folder className="h-4 w-4 mr-2" />
            Move to...
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

export function CollectionTree({
  onSelectDashboard,
  onCreateDashboard,
  selectedDashboardId,
}: CollectionTreeProps) {
  const [treeData, setTreeData] = useState<CollectionTreeResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isUncategorizedExpanded, setIsUncategorizedExpanded] = useState(true);

  // Dialog states
  const [collectionDialogOpen, setCollectionDialogOpen] = useState(false);
  const [editingCollection, setEditingCollection] =
    useState<CollectionTreeNode | null>(null);
  const [parentIdForNew, setParentIdForNew] = useState<string | undefined>();
  const [moveDialogOpen, setMoveDialogOpen] = useState(false);
  const [movingDashboard, setMovingDashboard] =
    useState<DashboardSummaryInCollection | null>(null);

  // Load tree data
  const loadTree = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    const result = await getCollectionTree(true);
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setTreeData(result.data);
    }

    setIsLoading(false);
  }, []);

  useEffect(() => {
    loadTree();
  }, [loadTree]);

  // Handle create collection
  const handleCreateCollection = (parentId?: string) => {
    setEditingCollection(null);
    setParentIdForNew(parentId);
    setCollectionDialogOpen(true);
  };

  // Handle edit collection
  const handleEditCollection = (collection: CollectionTreeNode) => {
    setEditingCollection(collection);
    setParentIdForNew(undefined);
    setCollectionDialogOpen(true);
  };

  // Handle delete collection
  const handleDeleteCollection = async (collectionId: string) => {
    if (!confirm("Delete this collection? Dashboards will be uncategorized.")) {
      return;
    }

    const result = await deleteCollection(collectionId);
    if (!result.error) {
      loadTree();
    }
  };

  // Handle move dashboard
  const handleMoveDashboard = (dashboard: DashboardSummaryInCollection) => {
    setMovingDashboard(dashboard);
    setMoveDialogOpen(true);
  };

  // Handle dialog close
  const handleDialogClose = (saved: boolean) => {
    setCollectionDialogOpen(false);
    setEditingCollection(null);
    setParentIdForNew(undefined);
    if (saved) {
      loadTree();
    }
  };

  // Handle move complete
  const handleMoveComplete = () => {
    setMoveDialogOpen(false);
    setMovingDashboard(null);
    loadTree();
  };

  if (isLoading) {
    return (
      <div className="p-4 text-center text-muted-foreground">
        Loading collections...
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-4 text-center text-destructive">
        Error: {error}
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center justify-between px-2 py-1 border-b">
        <span className="text-sm font-medium">Collections</span>
        <Button
          variant="ghost"
          size="icon"
          className="h-6 w-6"
          onClick={() => handleCreateCollection()}
          aria-label="Create collection"
        >
          <Plus className="h-4 w-4" />
        </Button>
      </div>

      {/* Tree content */}
      <div className="flex-1 overflow-auto py-1">
        {/* Collections */}
        {treeData?.collections.map((collection) => (
          <TreeNode
            key={collection.id}
            node={collection}
            level={0}
            onSelectDashboard={onSelectDashboard}
            selectedDashboardId={selectedDashboardId}
            onEdit={handleEditCollection}
            onDelete={handleDeleteCollection}
            onCreateChild={handleCreateCollection}
            onMoveDashboard={handleMoveDashboard}
          />
        ))}

        {/* Uncategorized dashboards */}
        {treeData && treeData.uncategorized_dashboards.length > 0 && (
          <div className="mt-2">
            <div
              className="flex items-center gap-1 py-1 px-2 rounded-md hover:bg-accent/50 cursor-pointer"
              onClick={() => setIsUncategorizedExpanded(!isUncategorizedExpanded)}
            >
              <span className="w-4 h-4 flex items-center justify-center">
                {isUncategorizedExpanded ? (
                  <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                )}
              </span>
              <Folder className="h-4 w-4 text-muted-foreground shrink-0" />
              <span className="flex-1 text-sm text-muted-foreground">
                Uncategorized
              </span>
              <span className="text-xs text-muted-foreground bg-muted px-1.5 rounded">
                {treeData.uncategorized_dashboards.length}
              </span>
            </div>

            {isUncategorizedExpanded && (
              <div>
                {treeData.uncategorized_dashboards.map((dashboard) => (
                  <DashboardRow
                    key={dashboard.id}
                    dashboard={dashboard}
                    level={1}
                    onSelect={onSelectDashboard}
                    isSelected={selectedDashboardId === dashboard.id}
                    onMove={() => handleMoveDashboard(dashboard)}
                  />
                ))}
              </div>
            )}
          </div>
        )}

        {/* Empty state */}
        {(!treeData ||
          (treeData.collections.length === 0 &&
            treeData.uncategorized_dashboards.length === 0)) && (
          <div className="p-4 text-center text-muted-foreground text-sm">
            <Folder className="h-8 w-8 mx-auto mb-2 opacity-50" />
            <p>No collections yet</p>
            <Button
              variant="link"
              size="sm"
              onClick={() => handleCreateCollection()}
            >
              Create your first collection
            </Button>
          </div>
        )}
      </div>

      {/* Create/Edit Dialog */}
      <CollectionDialog
        open={collectionDialogOpen}
        onOpenChange={(open) => {
          if (!open) handleDialogClose(false);
        }}
        collection={editingCollection}
        parentId={parentIdForNew}
        onSaved={() => handleDialogClose(true)}
      />

      {/* Move Dashboard Dialog */}
      {movingDashboard && (
        <MoveToCollectionDialog
          open={moveDialogOpen}
          onOpenChange={(open) => {
            if (!open) {
              setMoveDialogOpen(false);
              setMovingDashboard(null);
            }
          }}
          dashboardId={movingDashboard.id}
          dashboardName={movingDashboard.name}
          onMoved={handleMoveComplete}
        />
      )}
    </div>
  );
}

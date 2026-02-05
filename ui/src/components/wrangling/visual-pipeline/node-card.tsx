"use client";

/**
 * Node Card
 * Individual operation node in the pipeline canvas
 */

import { useMemo } from "react";
import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  Filter,
  Columns,
  ArrowUpToLine,
  ArrowDownToLine,
  Scissors,
  Shuffle,
  Fingerprint,
  Tag,
  Trash2,
  ArrowRightLeft,
  Plus,
  GripVertical,
  ArrowUpDown,
  Medal,
  Group,
  RotateCw,
  RotateCcw,
  Merge,
  Layers,
  CaseLower,
  CaseUpper,
  Eraser,
  Replace,
  FileOutput,
  SplitSquareHorizontal,
  Search,
  Link,
  CalendarDays,
  CalendarRange,
  CalendarPlus,
  Pipette,
  Ban,
  GitBranch,
  LayoutGrid,
  Activity,
  Calculator,
  Expand,
  X,
  AlertCircle,
  Eye,
  EyeOff,
  LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { PipelineNode } from "./types";
import { getOperationMeta } from "./utils/operation-registry";

// ============================================================================
// Icon Mapping
// ============================================================================

const ICON_MAP: Record<string, LucideIcon> = {
  Filter,
  Columns,
  ArrowUpToLine,
  ArrowDownToLine,
  Scissors,
  Shuffle,
  Fingerprint,
  Tag,
  Trash2,
  ArrowRightLeft,
  Plus,
  GripVertical,
  ArrowUpDown,
  Medal,
  Group,
  RotateCw,
  RotateCcw,
  Merge,
  Layers,
  CaseLower,
  CaseUpper,
  Eraser,
  Replace,
  FileOutput,
  SplitSquareHorizontal,
  Search,
  Link,
  CalendarDays,
  CalendarRange,
  CalendarArrowUp: CalendarPlus,
  Pipette,
  Ban,
  GitBranch,
  LayoutGrid,
  Activity,
  Calculator,
  Expand,
};

function getIcon(iconName: string): LucideIcon {
  return ICON_MAP[iconName] || Filter;
}

// ============================================================================
// Config Summary
// ============================================================================

function getConfigSummary(node: PipelineNode): string {
  const { type, config } = node;

  switch (type) {
    case "filter":
      return `${config.column} ${config.operator} ${config.value}`;
    case "select":
      return Array.isArray(config.columns)
        ? config.columns.length > 3
          ? `${config.columns.slice(0, 3).join(", ")}...`
          : config.columns.join(", ")
        : "";
    case "head":
    case "tail":
      return `n=${config.n}`;
    case "slice":
      return `offset=${config.offset}, len=${config.length}`;
    case "sample":
      return config.n ? `n=${config.n}` : `frac=${config.fraction}`;
    case "unique":
      return config.columns
        ? `${(config.columns as string[]).join(", ")} (${config.keep})`
        : `all (${config.keep})`;
    case "rename":
      const mapping = config.mapping as Record<string, string>;
      const entries = Object.entries(mapping);
      return entries.length > 0
        ? entries.slice(0, 2).map(([k, v]) => `${k}→${v}`).join(", ")
        : "";
    case "drop":
      return Array.isArray(config.columns)
        ? config.columns.length > 3
          ? `${config.columns.slice(0, 3).join(", ")}...`
          : config.columns.join(", ")
        : "";
    case "cast":
      return `${config.column}→${config.dtype}`;
    case "sort":
      return Array.isArray(config.columns)
        ? config.columns.join(", ") + (config.descending ? " DESC" : " ASC")
        : "";
    case "group_by":
      return Array.isArray(config.group_columns)
        ? `by ${config.group_columns.join(", ")}`
        : "";
    case "fill_null":
      return `${config.column} (${config.strategy})`;
    default:
      return "";
  }
}

// ============================================================================
// Node Card Component
// ============================================================================

interface NodeCardProps {
  node: PipelineNode;
  index: number;
  isSelected: boolean;
  onSelect: () => void;
  onRemove: () => void;
  onToggle: () => void;
}

export function NodeCard({
  node,
  index,
  isSelected,
  onSelect,
  onRemove,
  onToggle,
}: NodeCardProps) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({
    id: node.id,
  });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  const meta = useMemo(() => getOperationMeta(node.type), [node.type]);
  const Icon = getIcon(meta.icon);
  const configSummary = useMemo(() => getConfigSummary(node), [node]);

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={`
        relative flex items-center gap-2 p-3 rounded-lg border bg-card
        transition-all cursor-pointer
        ${isSelected ? "ring-2 ring-primary border-primary" : "hover:border-primary/50"}
        ${!node.enabled ? "opacity-50" : ""}
        ${isDragging ? "shadow-lg z-50" : ""}
        ${node.error ? "border-destructive" : ""}
      `}
      onClick={onSelect}
    >
      {/* Drag handle */}
      <div
        {...attributes}
        {...listeners}
        className="cursor-grab active:cursor-grabbing p-1 -m-1 hover:bg-muted rounded"
      >
        <GripVertical className="h-4 w-4 text-muted-foreground" />
      </div>

      {/* Index badge */}
      <Badge variant="outline" className="w-6 h-6 p-0 justify-center flex-shrink-0">
        {index + 1}
      </Badge>

      {/* Operation icon */}
      <div className={`p-1.5 rounded ${isSelected ? "bg-primary/10" : "bg-muted"}`}>
        <Icon className={`h-4 w-4 ${isSelected ? "text-primary" : ""}`} />
      </div>

      {/* Operation info */}
      <div className="flex-1 min-w-0">
        <div className="font-medium text-sm">{meta.label}</div>
        {configSummary && (
          <div className="text-xs text-muted-foreground truncate">
            {configSummary}
          </div>
        )}
      </div>

      {/* Error indicator */}
      {node.error && (
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <AlertCircle className="h-4 w-4 text-destructive flex-shrink-0" />
            </TooltipTrigger>
            <TooltipContent>
              <p className="max-w-xs">{node.error}</p>
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      )}

      {/* Actions */}
      <div className="flex items-center gap-1 flex-shrink-0">
        {/* Toggle enabled */}
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6"
                onClick={(e) => {
                  e.stopPropagation();
                  onToggle();
                }}
                aria-label={node.enabled ? "Disable operation" : "Enable operation"}
              >
                {node.enabled ? (
                  <Eye className="h-3.5 w-3.5" />
                ) : (
                  <EyeOff className="h-3.5 w-3.5 text-muted-foreground" />
                )}
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              {node.enabled ? "Disable operation" : "Enable operation"}
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>

        {/* Remove */}
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6 text-muted-foreground hover:text-destructive"
                onClick={(e) => {
                  e.stopPropagation();
                  onRemove();
                }}
                aria-label="Remove operation"
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Remove operation</TooltipContent>
          </Tooltip>
        </TooltipProvider>
      </div>
    </div>
  );
}

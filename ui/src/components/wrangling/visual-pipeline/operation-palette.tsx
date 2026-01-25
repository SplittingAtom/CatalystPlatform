"use client";

/**
 * Operation Palette
 * Sidebar with draggable operations grouped by category
 */

import { useState, useMemo } from "react";
import { useDraggable } from "@dnd-kit/core";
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
  ChevronDown,
  ChevronRight,
  GripHorizontal,
  LucideIcon,
  Database,
  DatabaseZap,
} from "lucide-react";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  OperationType,
  OperationCategory,
  OperationMeta,
  PIPELINE_DRAG_TYPES,
} from "./types";
import {
  getOperationsGroupedByCategory,
  CATEGORY_LABELS,
  getPhase1Operations,
} from "./utils/operation-registry";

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
  Database,
  DatabaseZap,
};

function getIcon(iconName: string): LucideIcon {
  return ICON_MAP[iconName] || Filter;
}

// ============================================================================
// Draggable Operation Item
// ============================================================================

interface DraggableOperationProps {
  operation: OperationMeta;
  disabled?: boolean;
}

function DraggableOperation({ operation, disabled }: DraggableOperationProps) {
  const { attributes, listeners, setNodeRef, transform, isDragging } = useDraggable({
    id: `palette-${operation.type}`,
    data: {
      type: PIPELINE_DRAG_TYPES.OPERATION,
      operationType: operation.type,
    },
    disabled,
  });

  const style = {
    transform: CSS.Translate.toString(transform),
    opacity: isDragging ? 0.5 : 1,
  };

  const Icon = getIcon(operation.icon);

  return (
    <div
      ref={setNodeRef}
      style={style}
      {...listeners}
      {...attributes}
      className={`
        flex items-center gap-2 px-2 py-1.5 rounded-md text-sm
        cursor-grab active:cursor-grabbing
        transition-colors
        ${disabled
          ? "opacity-50 cursor-not-allowed"
          : "hover:bg-accent hover:text-accent-foreground"
        }
        ${isDragging ? "ring-2 ring-primary shadow-md" : ""}
      `}
    >
      <GripHorizontal className="h-3 w-3 text-muted-foreground flex-shrink-0" />
      <Icon className="h-4 w-4 flex-shrink-0" />
      <span className="truncate flex-1">{operation.label}</span>
      {operation.phase === 2 && (
        <Badge variant="outline" className="text-[10px] h-4 px-1">
          P2
        </Badge>
      )}
    </div>
  );
}

// ============================================================================
// Category Group
// ============================================================================

interface CategoryGroupProps {
  category: OperationCategory;
  operations: OperationMeta[];
  searchTerm: string;
  phase1Only: boolean;
}

function CategoryGroup({ category, operations, searchTerm, phase1Only }: CategoryGroupProps) {
  const [isOpen, setIsOpen] = useState(true);

  const filteredOps = useMemo(() => {
    let ops = operations;

    // Filter by phase if enabled
    if (phase1Only) {
      ops = ops.filter((op) => op.phase === 1);
    }

    // Filter by search term
    if (searchTerm) {
      const term = searchTerm.toLowerCase();
      ops = ops.filter(
        (op) =>
          op.label.toLowerCase().includes(term) ||
          op.description.toLowerCase().includes(term) ||
          op.type.toLowerCase().includes(term)
      );
    }

    return ops;
  }, [operations, searchTerm, phase1Only]);

  if (filteredOps.length === 0) {
    return null;
  }

  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen}>
      <CollapsibleTrigger className="flex items-center gap-2 w-full px-2 py-1 text-xs font-medium text-muted-foreground hover:text-foreground">
        {isOpen ? (
          <ChevronDown className="h-3 w-3" />
        ) : (
          <ChevronRight className="h-3 w-3" />
        )}
        <span>{CATEGORY_LABELS[category]}</span>
        <Badge variant="secondary" className="ml-auto text-[10px] h-4">
          {filteredOps.length}
        </Badge>
      </CollapsibleTrigger>
      <CollapsibleContent className="pl-2">
        {filteredOps.map((op) => (
          <DraggableOperation
            key={op.type}
            operation={op}
            disabled={phase1Only && op.phase === 2}
          />
        ))}
      </CollapsibleContent>
    </Collapsible>
  );
}

// ============================================================================
// Operation Palette Component
// ============================================================================

interface OperationPaletteProps {
  phase1Only?: boolean;
  disabled?: boolean;
}

export function OperationPalette({ phase1Only = false, disabled }: OperationPaletteProps) {
  const [searchTerm, setSearchTerm] = useState("");

  const groupedOperations = useMemo(() => getOperationsGroupedByCategory(), []);

  // Order categories for display
  const categoryOrder: OperationCategory[] = [
    "selection",
    "column",
    "sorting",
    "aggregation",
    "null",
    "string",
    "datetime",
    "expression",
    "joins",
    "nested",
    "datalake",
  ];

  // Count total operations shown
  const totalCount = useMemo(() => {
    if (phase1Only) {
      return getPhase1Operations().length;
    }
    return Object.values(groupedOperations).flat().length;
  }, [groupedOperations, phase1Only]);

  return (
    <div className={`flex flex-col h-full ${disabled ? "opacity-50 pointer-events-none" : ""}`}>
      {/* Search */}
      <div className="px-2 pb-2 flex-shrink-0">
        <Input
          placeholder="Search operations..."
          value={searchTerm}
          onChange={(e) => setSearchTerm(e.target.value)}
          className="h-8 text-sm"
        />
      </div>

      {/* Operations list */}
      <ScrollArea className="flex-1">
        <div className="px-1 space-y-1 pb-2">
          {categoryOrder.map((category) => (
            <CategoryGroup
              key={category}
              category={category}
              operations={groupedOperations[category] || []}
              searchTerm={searchTerm}
              phase1Only={phase1Only}
            />
          ))}
        </div>
      </ScrollArea>

      {/* Footer */}
      <div className="px-2 py-1 border-t text-xs text-muted-foreground flex-shrink-0">
        {totalCount} operations available
        {phase1Only && " (Phase 1)"}
      </div>
    </div>
  );
}

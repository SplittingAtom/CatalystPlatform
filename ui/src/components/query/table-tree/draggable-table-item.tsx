"use client";

import { useMemo } from "react";
import { Table2, GripVertical } from "lucide-react";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { useDraggable } from "@dnd-kit/core";
import { DRAG_TYPES } from "../types";
import type { DragTableData } from "../types";
import type { TableMetaCache } from "./types";
import { FieldTypeIcon } from "./field-type-icon";

interface DraggableTableItemProps {
  domain: string;
  database: string;
  table: string;
  onTableClick?: (domain: string, database: string, table: string) => void;
  onTableDoubleClick?: (domain: string, database: string, table: string) => void;
  onGenerateQuery?: (query: string) => void;
  onSelectFields?: (identifier: string, columns: Array<{ name: string; type: string }>) => void;
  draggable?: boolean;
  tableMeta?: TableMetaCache[string];
}

export function DraggableTableItem({
  domain,
  database,
  table,
  onTableClick,
  onTableDoubleClick,
  onGenerateQuery,
  onSelectFields,
  draggable,
  tableMeta,
}: DraggableTableItemProps) {
  const fullName = `${domain}.${database}.${table}`;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `tree-table-${fullName}`,
    data: {
      type: DRAG_TYPES.TABLE,
      domain,
      database,
      table,
      fullName,
    } as DragTableData,
    disabled: !draggable,
  });

  const tooltipContent = useMemo(() => {
    if (!tableMeta) {
      return (
        <div className="space-y-1">
          <p className="font-semibold">{fullName}</p>
          <p className="text-muted-foreground text-[10px]">Hover to load info</p>
        </div>
      );
    }
    if (tableMeta.loading) {
      return (
        <div className="space-y-1">
          <p className="font-semibold">{fullName}</p>
          <p className="text-muted-foreground text-[10px]">Loading...</p>
        </div>
      );
    }
    return (
      <div className="space-y-1 min-w-[200px]">
        <p className="font-semibold">{table}</p>
        <p className="text-[10px] text-muted-foreground">{fullName}</p>
        <div className="flex gap-4 mt-1">
          {tableMeta.rowCount !== undefined && (
            <div>
              <span className="text-muted-foreground">Rows:</span>{" "}
              <span className="font-medium">{tableMeta.rowCount.toLocaleString()}</span>
            </div>
          )}
          {tableMeta.columnCount !== undefined && (
            <div>
              <span className="text-muted-foreground">Columns:</span>{" "}
              <span className="font-medium">{tableMeta.columnCount}</span>
            </div>
          )}
        </div>
        {tableMeta.columns && tableMeta.columns.length > 0 && (
          <div className="mt-2 space-y-0.5 max-h-40 overflow-y-auto">
            {tableMeta.columns.slice(0, 8).map((col) => (
              <div key={col.name} className="flex items-center gap-1.5 text-[10px]">
                <FieldTypeIcon type={col.type} />
                <span className="font-mono truncate">{col.name}</span>
                <span className="text-muted-foreground">({col.type})</span>
              </div>
            ))}
            {tableMeta.columns.length > 8 && (
              <p className="text-[10px] text-muted-foreground">
                +{tableMeta.columns.length - 8} more columns
              </p>
            )}
          </div>
        )}
      </div>
    );
  }, [tableMeta, table, fullName]);

  // Standard SQL format: catalog.namespace.table
  const tableIdentifier = `${domain}.${database}.${table}`;

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <div>
          <Tooltip delayDuration={300}>
            <TooltipTrigger asChild>
              <button
                ref={setNodeRef}
                onClick={() => onTableClick?.(domain, database, table)}
                onDoubleClick={() => onTableDoubleClick?.(domain, database, table)}
                className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm hover:bg-accent ${
                  isDragging ? "opacity-50" : ""
                }`}
                {...(draggable ? { ...attributes, ...listeners } : {})}
              >
                {draggable && (
                  <GripVertical className="h-3 w-3 text-muted-foreground cursor-grab" />
                )}
                <Table2 className="h-3.5 w-3.5 flex-shrink-0" />
                <span className="truncate">{table}</span>
              </button>
            </TooltipTrigger>
            <TooltipContent side="right" className="bg-popover text-popover-foreground border">
              {tooltipContent}
            </TooltipContent>
          </Tooltip>
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent className="w-56">
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT *\nFROM ${tableIdentifier}\nLIMIT 1000`)}
        >
          SELECT * FROM {table}
        </ContextMenuItem>
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT COUNT(*)\nFROM ${tableIdentifier}`)}
        >
          SELECT COUNT(*) FROM {table}
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT\n  *\nFROM ${tableIdentifier}\nWHERE 1=1\nLIMIT 1000`)}
        >
          SELECT with WHERE template
        </ContextMenuItem>
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT\n  column1,\n  column2\nFROM ${tableIdentifier}\nGROUP BY column1\nORDER BY column1`)}
        >
          SELECT with GROUP BY template
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          onClick={() => {
            if (tableMeta?.columns && tableMeta.columns.length > 0) {
              onSelectFields?.(tableIdentifier, tableMeta.columns);
            }
          }}
          disabled={!tableMeta?.columns || tableMeta.columns.length === 0}
        >
          Select Fields...
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}

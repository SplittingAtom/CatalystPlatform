"use client";

import { Eye, GripVertical } from "lucide-react";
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

interface DraggableViewItemProps {
  domain: string;
  database: string;
  view: string;
  onTableClick?: (domain: string, database: string, table: string) => void;
  onTableDoubleClick?: (domain: string, database: string, table: string) => void;
  onGenerateQuery?: (query: string) => void;
  draggable?: boolean;
}

export function DraggableViewItem({
  domain,
  database,
  view,
  onTableClick,
  onTableDoubleClick,
  onGenerateQuery,
  draggable,
}: DraggableViewItemProps) {
  const fullName = `${domain}.${database}.${view}`;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `tree-view-${fullName}`,
    data: {
      type: DRAG_TYPES.VIEW,
      domain,
      database,
      view,
      fullName,
    },
    disabled: !draggable,
  });

  // Standard SQL format: catalog.namespace.view
  const viewIdentifier = `${domain}.${database}.${view}`;

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <div>
          <Tooltip delayDuration={300}>
            <TooltipTrigger asChild>
              <button
                ref={setNodeRef}
                onClick={() => onTableClick?.(domain, database, view)}
                onDoubleClick={() => onTableDoubleClick?.(domain, database, view)}
                className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm hover:bg-accent ${
                  isDragging ? "opacity-50" : ""
                }`}
                {...(draggable ? { ...attributes, ...listeners } : {})}
              >
                {draggable && (
                  <GripVertical className="h-3 w-3 text-muted-foreground cursor-grab" />
                )}
                <Eye className="h-3.5 w-3.5 flex-shrink-0 text-purple-500" />
                <span className="truncate">{view}</span>
              </button>
            </TooltipTrigger>
            <TooltipContent side="right" className="bg-popover text-popover-foreground border">
              <div className="space-y-1">
                <p className="font-semibold">{view}</p>
                <p className="text-[10px] text-muted-foreground">{fullName}</p>
                <p className="text-[10px] text-purple-500">Saved View</p>
              </div>
            </TooltipContent>
          </Tooltip>
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent className="w-56">
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT *\nFROM ${viewIdentifier}\nLIMIT 1000`)}
        >
          SELECT * FROM {view}
        </ContextMenuItem>
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT COUNT(*)\nFROM ${viewIdentifier}`)}
        >
          SELECT COUNT(*) FROM {view}
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT\n  *\nFROM ${viewIdentifier}\nWHERE 1=1\nLIMIT 1000`)}
        >
          SELECT with WHERE template
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}

"use client";

import { useState } from "react";
import { Table2, Eye, Check, Search, ChevronDown, ChevronRight } from "lucide-react";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useDraggable } from "@dnd-kit/core";
import { ERD_DRAG_TYPES, type ErdDragSidebarData } from "./erd-types";

interface DraggableSidebarItemProps {
  name: string;
  type: "table" | "view";
  isOnCanvas: boolean;
  onDoubleClick: () => void;
}

function DraggableSidebarItem({ name, type, isOnCanvas, onDoubleClick }: DraggableSidebarItemProps) {
  const dragType =
    type === "table" ? ERD_DRAG_TYPES.SIDEBAR_TABLE : ERD_DRAG_TYPES.SIDEBAR_VIEW;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `erd-sidebar-${type}-${name}`,
    data: { type: dragType, name } as ErdDragSidebarData,
  });

  return (
    <div
      ref={setNodeRef}
      {...attributes}
      {...listeners}
      onDoubleClick={onDoubleClick}
      className={`flex items-center gap-2 px-2 py-1.5 rounded text-sm cursor-grab select-none ${
        isDragging ? "opacity-50" : ""
      } ${isOnCanvas ? "text-muted-foreground" : "hover:bg-accent"}`}
    >
      {type === "view" ? (
        <Eye className="h-3.5 w-3.5 text-purple-500 flex-shrink-0" />
      ) : (
        <Table2 className="h-3.5 w-3.5 text-muted-foreground flex-shrink-0" />
      )}
      <span className="font-mono text-xs truncate flex-1">{name}</span>
      {isOnCanvas && <Check className="h-3.5 w-3.5 text-green-500 flex-shrink-0" />}
    </div>
  );
}

interface ErdSidebarProps {
  tables: string[];
  views: string[];
  canvasNodeIds: Set<string>;
  onAddNode: (name: string, type: "table" | "view") => void;
}

export function ErdSidebar({ tables, views, canvasNodeIds, onAddNode }: ErdSidebarProps) {
  const [search, setSearch] = useState("");
  const [tablesExpanded, setTablesExpanded] = useState(true);
  const [viewsExpanded, setViewsExpanded] = useState(true);

  const query = search.toLowerCase();
  const filteredTables = tables.filter((t) => t.toLowerCase().includes(query));
  const filteredViews = views.filter((v) => v.toLowerCase().includes(query));

  return (
    <div className="w-52 border-r flex flex-col h-full">
      <div className="p-2 border-b">
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
          <Input
            placeholder="Filter..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="h-7 pl-7 text-xs"
          />
        </div>
      </div>
      <ScrollArea className="flex-1">
        <div className="p-1">
          {/* Tables section */}
          <button
            onClick={() => setTablesExpanded(!tablesExpanded)}
            className="flex items-center gap-1 w-full px-2 py-1.5 text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            {tablesExpanded ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
            Tables ({filteredTables.length})
          </button>
          {tablesExpanded &&
            filteredTables.map((name) => (
              <DraggableSidebarItem
                key={`table-${name}`}
                name={name}
                type="table"
                isOnCanvas={canvasNodeIds.has(name)}
                onDoubleClick={() => onAddNode(name, "table")}
              />
            ))}

          {/* Views section */}
          {views.length > 0 && (
            <>
              <button
                onClick={() => setViewsExpanded(!viewsExpanded)}
                className="flex items-center gap-1 w-full px-2 py-1.5 mt-1 text-xs font-medium text-muted-foreground hover:text-foreground"
              >
                {viewsExpanded ? (
                  <ChevronDown className="h-3.5 w-3.5" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5" />
                )}
                Views ({filteredViews.length})
              </button>
              {viewsExpanded &&
                filteredViews.map((name) => (
                  <DraggableSidebarItem
                    key={`view-${name}`}
                    name={name}
                    type="view"
                    isOnCanvas={canvasNodeIds.has(name)}
                    onDoubleClick={() => onAddNode(name, "view")}
                  />
                ))}
            </>
          )}
        </div>
      </ScrollArea>
    </div>
  );
}

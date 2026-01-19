"use client";

import { useState } from "react";
import { X, GripVertical, ChevronDown, ChevronUp, Link2 } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useDraggable, useDroppable } from "@dnd-kit/core";
import { CanvasTable, SelectedColumn, DRAG_TYPES, DragColumnData } from "../types";

interface TableCardProps {
  table: CanvasTable;
  selectedColumns: SelectedColumn[];
  onRemove: (tableId: string) => void;
  onColumnSelect: (tableId: string, column: string, selected: boolean) => void;
  onCreateJoin?: (tableId: string) => void;
  showLinkButton?: boolean;
}

function DroppableColumn({
  tableId,
  column,
  type,
  isSelected,
  onSelect,
}: {
  tableId: string;
  column: string;
  type: string;
  isSelected: boolean;
  onSelect: (selected: boolean) => void;
}) {
  const columnId = `column-${tableId}-${column}`;

  const { attributes, listeners, setNodeRef: setDragRef, isDragging } = useDraggable({
    id: columnId,
    data: {
      type: DRAG_TYPES.COLUMN,
      tableId,
      column,
    } as DragColumnData,
  });

  const { setNodeRef: setDropRef, isOver } = useDroppable({
    id: columnId,
    data: {
      type: DRAG_TYPES.COLUMN,
      tableId,
      column,
    } as DragColumnData,
  });

  return (
    <div
      ref={(node) => {
        setDragRef(node);
        setDropRef(node);
      }}
      className={`flex items-center gap-2 px-2 py-1 rounded hover:bg-accent/50 group ${
        isDragging ? "opacity-50" : ""
      } ${isOver ? "bg-primary/20 ring-2 ring-primary" : ""}`}
    >
      <Checkbox
        id={`col-${tableId}-${column}`}
        checked={isSelected}
        onCheckedChange={onSelect}
        className="h-3.5 w-3.5"
      />
      <div
        {...attributes}
        {...listeners}
        className="cursor-grab opacity-0 group-hover:opacity-100 transition-opacity"
      >
        <GripVertical className="h-3 w-3 text-muted-foreground" />
      </div>
      <span className="text-xs font-mono flex-1 truncate">{column}</span>
      <Badge variant="outline" className="text-[10px] px-1 py-0">
        {type}
      </Badge>
    </div>
  );
}

export function TableCard({
  table,
  selectedColumns,
  onRemove,
  onColumnSelect,
  onCreateJoin,
  showLinkButton = false,
}: TableCardProps) {
  const [collapsed, setCollapsed] = useState(false);

  const selectedForTable = selectedColumns.filter((c) => c.tableId === table.id);
  const selectedColumnNames = new Set(selectedForTable.map((c) => c.column));
  const allSelected = table.schema.columns.every((c) =>
    selectedColumnNames.has(c.name)
  );

  function handleSelectAll() {
    const selectAll = !allSelected;
    for (const col of table.schema.columns) {
      if (selectAll !== selectedColumnNames.has(col.name)) {
        onColumnSelect(table.id, col.name, selectAll);
      }
    }
  }

  return (
    <Card
      className="w-56 shadow-md border-2 border-border/50 hover:border-primary/30 transition-colors"
      style={{
        position: "absolute",
        left: table.position.x,
        top: table.position.y,
      }}
    >
      <CardHeader className="p-2 pb-1">
        <div className="flex items-center justify-between">
          <CardTitle className="text-xs font-semibold truncate flex-1">
            {table.schema.table}
          </CardTitle>
          <div className="flex items-center gap-1">
            {showLinkButton && onCreateJoin && (
              <Button
                variant="ghost"
                size="icon"
                className="h-5 w-5 text-primary"
                onClick={() => onCreateJoin(table.id)}
                title="Create join with another table"
              >
                <Link2 className="h-3 w-3" />
              </Button>
            )}
            <Button
              variant="ghost"
              size="icon"
              className="h-5 w-5"
              onClick={() => setCollapsed(!collapsed)}
            >
              {collapsed ? (
                <ChevronDown className="h-3 w-3" />
              ) : (
                <ChevronUp className="h-3 w-3" />
              )}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-5 w-5 text-muted-foreground hover:text-destructive"
              onClick={() => onRemove(table.id)}
            >
              <X className="h-3 w-3" />
            </Button>
          </div>
        </div>
        <div className="text-[10px] text-muted-foreground truncate">
          {table.schema.domain}.{table.schema.database}
        </div>
      </CardHeader>
      {!collapsed && (
        <CardContent className="p-2 pt-0">
          <div className="flex items-center justify-between mb-1">
            <span className="text-[10px] text-muted-foreground">
              {selectedForTable.length}/{table.schema.columns.length} columns
            </span>
            <Button
              variant="ghost"
              size="sm"
              className="h-5 text-[10px] px-1"
              onClick={handleSelectAll}
            >
              {allSelected ? "Deselect all" : "Select all"}
            </Button>
          </div>
          <ScrollArea className="h-36">
            <div className="space-y-0.5">
              {table.schema.columns.map((col) => (
                <DroppableColumn
                  key={col.name}
                  tableId={table.id}
                  column={col.name}
                  type={col.type}
                  isSelected={selectedColumnNames.has(col.name)}
                  onSelect={(selected) =>
                    onColumnSelect(table.id, col.name, selected)
                  }
                />
              ))}
            </div>
          </ScrollArea>
        </CardContent>
      )}
    </Card>
  );
}

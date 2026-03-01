"use client";

import { useState, useCallback, useRef, useEffect } from "react";
import { X, GripVertical, ChevronDown, ChevronUp, Link2, Hash } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useDraggable, useDroppable } from "@dnd-kit/core";
import { Z_INDEX, TABLE_CARD } from "@/lib/constants";
import { CanvasTable, SelectedColumn, DRAG_TYPES, DragColumnData } from "../types";

interface TableCardProps {
  table: CanvasTable;
  selectedColumns: SelectedColumn[];
  onRemove: (tableId: string) => void;
  onColumnSelect: (tableId: string, column: string, selected: boolean) => void;
  onCreateJoin?: (tableId: string) => void;
  showLinkButton?: boolean;
  rowCount?: number;
  onPositionChange?: (tableId: string, position: { x: number; y: number }) => void;
  onHeightChange?: (tableId: string, height: number) => void;
  zoom?: number;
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
        className="cursor-grab text-muted-foreground/50 hover:text-muted-foreground transition-colors"
        title="Drag to another column to create a join"
      >
        <GripVertical className="h-3 w-3" />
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
  rowCount,
  onPositionChange,
  onHeightChange,
  zoom = 100,
}: TableCardProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [isResizing, setIsResizing] = useState(false);
  const dragRef = useRef<{ startX: number; startY: number; origX: number; origY: number; scale: number } | null>(null);
  const resizeRef = useRef<{ startY: number; origHeight: number; scale: number } | null>(null);
  const dragCleanupRef = useRef<(() => void) | null>(null);
  const resizeCleanupRef = useRef<(() => void) | null>(null);
  const rafRef = useRef<number | null>(null);

  const selectedForTable = selectedColumns.filter((c) => c.tableId === table.id);
  const selectedColumnNames = new Set(selectedForTable.map((c) => c.column));
  const allSelected = table.schema.columns.every((c) =>
    selectedColumnNames.has(c.name)
  );

  const scrollHeight = table.height ?? TABLE_CARD.DEFAULT_SCROLL_HEIGHT;

  function handleSelectAll() {
    const selectAll = !allSelected;
    for (const col of table.schema.columns) {
      if (selectAll !== selectedColumnNames.has(col.name)) {
        onColumnSelect(table.id, col.name, selectAll);
      }
    }
  }

  // Double-click to collapse/expand
  function handleHeaderDoubleClick() {
    setCollapsed(!collapsed);
  }

  // Header drag for repositioning (rAF-throttled)
  const handleHeaderMouseDown = useCallback(
    (e: React.MouseEvent) => {
      // Don't drag if clicking a button or checkbox
      const target = e.target as HTMLElement;
      if (target.closest("button, [role=\"checkbox\"]")) return;

      e.preventDefault();
      dragRef.current = {
        startX: e.clientX,
        startY: e.clientY,
        origX: table.position.x,
        origY: table.position.y,
        scale: zoom / 100,
      };
      setIsDragging(true);

      function onMouseMove(ev: MouseEvent) {
        if (!dragRef.current) return;
        if (rafRef.current !== null) return;
        rafRef.current = requestAnimationFrame(() => {
          rafRef.current = null;
          if (!dragRef.current) return;
          const dx = (ev.clientX - dragRef.current.startX) / dragRef.current.scale;
          const dy = (ev.clientY - dragRef.current.startY) / dragRef.current.scale;
          const newX = Math.max(0, dragRef.current.origX + dx);
          const newY = Math.max(0, dragRef.current.origY + dy);
          onPositionChange?.(table.id, { x: newX, y: newY });
        });
      }

      function onMouseUp() {
        if (rafRef.current !== null) {
          cancelAnimationFrame(rafRef.current);
          rafRef.current = null;
        }
        dragRef.current = null;
        setIsDragging(false);
        document.removeEventListener("mousemove", onMouseMove);
        document.removeEventListener("mouseup", onMouseUp);
        dragCleanupRef.current = null;
      }

      document.addEventListener("mousemove", onMouseMove);
      document.addEventListener("mouseup", onMouseUp);
      dragCleanupRef.current = () => {
        document.removeEventListener("mousemove", onMouseMove);
        document.removeEventListener("mouseup", onMouseUp);
      };
    },
    [table.id, table.position.x, table.position.y, zoom, onPositionChange]
  );

  // Resize handle for vertical resize (rAF-throttled)
  const handleResizeMouseDown = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      e.stopPropagation();
      resizeRef.current = {
        startY: e.clientY,
        origHeight: scrollHeight,
        scale: zoom / 100,
      };
      setIsResizing(true);

      function onMouseMove(ev: MouseEvent) {
        if (!resizeRef.current) return;
        if (rafRef.current !== null) return;
        rafRef.current = requestAnimationFrame(() => {
          rafRef.current = null;
          if (!resizeRef.current) return;
          const dy = (ev.clientY - resizeRef.current.startY) / resizeRef.current.scale;
          const newHeight = Math.max(
            TABLE_CARD.MIN_SCROLL_HEIGHT,
            Math.min(TABLE_CARD.MAX_SCROLL_HEIGHT, resizeRef.current.origHeight + dy)
          );
          onHeightChange?.(table.id, newHeight);
        });
      }

      function onMouseUp() {
        if (rafRef.current !== null) {
          cancelAnimationFrame(rafRef.current);
          rafRef.current = null;
        }
        resizeRef.current = null;
        setIsResizing(false);
        document.removeEventListener("mousemove", onMouseMove);
        document.removeEventListener("mouseup", onMouseUp);
        resizeCleanupRef.current = null;
      }

      document.addEventListener("mousemove", onMouseMove);
      document.addEventListener("mouseup", onMouseUp);
      resizeCleanupRef.current = () => {
        document.removeEventListener("mousemove", onMouseMove);
        document.removeEventListener("mouseup", onMouseUp);
      };
    },
    [table.id, scrollHeight, zoom, onHeightChange]
  );

  // Cleanup listeners on unmount (handles mid-drag unmount)
  useEffect(() => {
    return () => {
      dragCleanupRef.current?.();
      resizeCleanupRef.current?.();
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
      }
    };
  }, []);

  return (
    <Card
      className="w-60 shadow-md border-2 border-border/50 hover:border-primary/30 transition-colors"
      style={{
        position: "absolute",
        left: table.position.x,
        top: table.position.y,
        zIndex: Z_INDEX.TABLE_CARDS,
      }}
    >
      <CardHeader
        className={`p-2 pb-1 select-none ${
          isDragging ? "cursor-grabbing" : "cursor-grab"
        }`}
        onDoubleClick={handleHeaderDoubleClick}
        onMouseDown={handleHeaderMouseDown}
      >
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
                onClick={(e) => {
                  e.stopPropagation();
                  onCreateJoin(table.id);
                }}
                title="Create join with another table"
                aria-label="Create join"
              >
                <Link2 className="h-3 w-3" />
              </Button>
            )}
            <Button
              variant="ghost"
              size="icon"
              className="h-5 w-5"
              onClick={(e) => {
                e.stopPropagation();
                setCollapsed(!collapsed);
              }}
              aria-label={collapsed ? "Expand columns" : "Collapse columns"}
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
              onClick={(e) => {
                e.stopPropagation();
                onRemove(table.id);
              }}
              aria-label="Remove table"
            >
              <X className="h-3 w-3" />
            </Button>
          </div>
        </div>
        <div className="text-[10px] text-muted-foreground truncate">
          {table.schema.catalog}.{table.schema.namespace}
        </div>
      </CardHeader>
      {!collapsed && (
        <CardContent className="p-2 pt-0">
          {/* Select all checkbox in header */}
          <div className="flex items-center justify-between mb-1 pb-1 border-b">
            <div className="flex items-center gap-2">
              <Checkbox
                id={`select-all-${table.id}`}
                checked={allSelected}
                onCheckedChange={handleSelectAll}
                className="h-3.5 w-3.5"
              />
              <label
                htmlFor={`select-all-${table.id}`}
                className="text-[10px] text-muted-foreground cursor-pointer"
              >
                Select all
              </label>
            </div>
            <span className="text-[10px] text-muted-foreground">
              {selectedForTable.length}/{table.schema.columns.length}
            </span>
          </div>
          <ScrollArea style={{ height: scrollHeight }}>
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
          {/* Footer with row count */}
          <div className="flex items-center justify-between mt-2 pt-1 border-t text-[10px] text-muted-foreground">
            <div className="flex items-center gap-1">
              <Hash className="h-3 w-3" />
              {rowCount !== undefined ? (
                <span>{rowCount.toLocaleString()} rows</span>
              ) : (
                <span>{table.schema.columns.length} columns</span>
              )}
            </div>
            {selectedForTable.length > 0 && (
              <Badge variant="secondary" className="text-[10px] px-1 py-0">
                {selectedForTable.length} selected
              </Badge>
            )}
          </div>
          {/* Resize handle */}
          <div
            className={`mt-1 h-1.5 rounded-full mx-auto w-10 cursor-row-resize transition-colors ${
              isResizing
                ? "bg-primary/60"
                : "bg-border hover:bg-primary/40"
            }`}
            onMouseDown={handleResizeMouseDown}
            title="Drag to resize"
          />
        </CardContent>
      )}
    </Card>
  );
}

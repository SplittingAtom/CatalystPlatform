"use client";

import { useState } from "react";
import { Table2, Eye, ChevronDown, ChevronUp, X, AlertTriangle, GripVertical } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useDraggable, useDroppable } from "@dnd-kit/core";
import { Z_INDEX } from "@/lib/constants";
import type { ErdNode, ErdRelationship, ErdDragColumnData } from "./erd-types";
import { ERD_DRAG_TYPES, ERD_CARD_WIDTH } from "./erd-types";

interface ErdColumnRowProps {
  nodeId: string;
  column: string;
  type: string;
  isPk: boolean;
  isFk: boolean;
}

function ErdColumnRow({ nodeId, column, type, isPk, isFk }: ErdColumnRowProps) {
  const columnId = `erd-col-${nodeId}-${column}`;

  const { attributes, listeners, setNodeRef: setDragRef, isDragging } = useDraggable({
    id: `drag-${columnId}`,
    data: {
      type: ERD_DRAG_TYPES.ERD_COLUMN,
      nodeId,
      column,
    } as ErdDragColumnData,
  });

  const { setNodeRef: setDropRef, isOver } = useDroppable({
    id: `drop-${columnId}`,
    data: {
      type: ERD_DRAG_TYPES.ERD_COLUMN,
      nodeId,
      column,
    } as ErdDragColumnData,
  });

  return (
    <div
      ref={(node) => {
        setDragRef(node);
        setDropRef(node);
      }}
      className={`flex items-center gap-1.5 px-2 py-0.5 rounded text-xs group ${
        isDragging ? "opacity-50" : ""
      } ${isOver ? "bg-primary/20 ring-1 ring-primary" : "hover:bg-accent/50"}`}
    >
      <div
        {...attributes}
        {...listeners}
        className="cursor-grab text-muted-foreground/40 hover:text-muted-foreground transition-colors"
        title="Drag to another column to create a relationship"
      >
        <GripVertical className="h-3 w-3" />
      </div>
      <span className="font-mono flex-1 truncate">
        {isPk && <span className="text-amber-400 mr-0.5">*</span>}
        {column}
      </span>
      {isFk && (
        <span className="w-1.5 h-1.5 rounded-full bg-blue-400 flex-shrink-0" title="Foreign key" />
      )}
      <Badge variant="outline" className="text-[9px] px-1 py-0 flex-shrink-0">
        {type}
      </Badge>
    </div>
  );
}

interface ErdTableNodeProps {
  node: ErdNode;
  relationships: ErdRelationship[];
  onRemove: (nodeId: string) => void;
}

export function ErdTableNode({ node, relationships, onRemove }: ErdTableNodeProps) {
  const [collapsed, setCollapsed] = useState(node.collapsed);

  // Determine PK/FK columns from relationships
  const fkColumns = new Set<string>();
  const pkColumns = new Set<string>();

  for (const rel of relationships) {
    if (rel.source === node.id) {
      fkColumns.add(rel.sourceField);
    }
    if (rel.target === node.id) {
      pkColumns.add(rel.targetField);
    }
  }

  const isView = node.type === "view";
  const hasWarning = !!node.warning;

  return (
    <Card
      className={`shadow-md transition-colors ${
        hasWarning
          ? "border-2 border-dashed border-amber-500/50"
          : "border-2 border-border/50 hover:border-primary/30"
      }`}
      style={{
        position: "absolute",
        left: node.position.x,
        top: node.position.y,
        width: ERD_CARD_WIDTH,
        zIndex: Z_INDEX.ERD_NODES,
      }}
    >
      <CardHeader
        className="p-2 pb-1 cursor-pointer select-none"
        onDoubleClick={() => setCollapsed(!collapsed)}
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 flex-1 min-w-0">
            {hasWarning && <AlertTriangle className="h-3.5 w-3.5 text-amber-500 flex-shrink-0" />}
            {isView ? (
              <Eye className="h-3.5 w-3.5 text-purple-500 flex-shrink-0" />
            ) : (
              <Table2 className="h-3.5 w-3.5 text-muted-foreground flex-shrink-0" />
            )}
            <CardTitle className="text-xs font-semibold truncate">{node.id}</CardTitle>
          </div>
          <div className="flex items-center gap-0.5">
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
                onRemove(node.id);
              }}
              aria-label="Remove from diagram"
            >
              <X className="h-3 w-3" />
            </Button>
          </div>
        </div>
        {hasWarning && (
          <div className="text-[9px] text-amber-500 truncate">{node.warning}</div>
        )}
      </CardHeader>
      {!collapsed && (
        <CardContent className="p-2 pt-0">
          <ScrollArea className={node.schema.length > 8 ? "h-36" : undefined}>
            <div className="space-y-0">
              {node.schema.map((col) => (
                <ErdColumnRow
                  key={col.name}
                  nodeId={node.id}
                  column={col.name}
                  type={col.type}
                  isPk={pkColumns.has(col.name)}
                  isFk={fkColumns.has(col.name)}
                />
              ))}
              {node.schema.length === 0 && (
                <div className="text-[10px] text-muted-foreground italic px-2 py-1">
                  Schema unavailable
                </div>
              )}
            </div>
          </ScrollArea>
          <div className="mt-1 pt-1 border-t text-[10px] text-muted-foreground">
            {node.schema.length} column{node.schema.length !== 1 ? "s" : ""}
          </div>
        </CardContent>
      )}
    </Card>
  );
}

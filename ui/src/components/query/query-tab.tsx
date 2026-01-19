"use client";

import { useState, useRef } from "react";
import { Search, Wand2 } from "lucide-react";
import { DndContext, DragEndEvent, DragOverlay, DragStartEvent, useSensor, useSensors, PointerSensor } from "@dnd-kit/core";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { TableTree } from "./table-tree";
import { SqlEditor, createSqlWithTable } from "./sql-editor";
import { VisualBuilder, VisualBuilderRef } from "./visual-builder";
import { QueryMode, DRAG_TYPES, DragTableData, DragColumnData } from "./types";

export function QueryTab() {
  const [mode, setMode] = useState<QueryMode>("sql");
  const [sql, setSql] = useState("");
  const [activeDragItem, setActiveDragItem] = useState<DragTableData | null>(null);

  // Ref to access VisualBuilder's addTable method
  const visualBuilderRef = useRef<VisualBuilderRef>(null);

  // Configure drag sensors
  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 8,
      },
    })
  );

  // Handle table click for SQL mode
  function handleTableClick(domain: string, database: string, table: string) {
    if (mode === "sql") {
      const tableName = `${domain}.${database}.${table}`;
      setSql((prev) => createSqlWithTable(prev, tableName));
    }
  }

  // Drag handlers
  function handleDragStart(event: DragStartEvent) {
    const data = event.active.data.current;
    if (data && data.type === DRAG_TYPES.TABLE) {
      setActiveDragItem(data as DragTableData);
    }
  }

  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    setActiveDragItem(null);

    // Only handle drops in visual mode
    if (mode !== "visual") return;

    // Check if dropped on canvas (table drop)
    if (over?.id === "visual-canvas") {
      const data = active.data.current as DragTableData;
      if (data && data.type === DRAG_TYPES.TABLE) {
        // Call the VisualBuilder's addTable method
        visualBuilderRef.current?.addTable(data.domain, data.database, data.table);
      }
    }

    // Check if column dropped on another column (join creation)
    if (
      over?.id?.toString().startsWith("column-") &&
      active.data.current?.type === DRAG_TYPES.COLUMN
    ) {
      const sourceData = active.data.current as DragColumnData;
      const targetData = over.data.current as DragColumnData;
      if (sourceData && targetData && sourceData.tableId !== targetData.tableId) {
        visualBuilderRef.current?.handleColumnDrop(
          sourceData.tableId,
          sourceData.column,
          targetData.tableId,
          targetData.column
        );
      }
    }
  }

  return (
    <DndContext
      sensors={sensors}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
    >
      <div className="flex gap-6 h-full">
        {/* Tables Tree */}
        <TableTree
          onTableClick={handleTableClick}
          draggable={mode === "visual"}
        />

        {/* Query Interface */}
        <div className="flex-1 flex flex-col">
          <Tabs
            value={mode}
            onValueChange={(v) => setMode(v as QueryMode)}
            className="flex-1 flex flex-col"
          >
            <TabsList className="w-fit mb-4">
              <TabsTrigger value="sql" className="flex items-center gap-2">
                <Search className="h-4 w-4" />
                SQL
              </TabsTrigger>
              <TabsTrigger value="visual" className="flex items-center gap-2">
                <Wand2 className="h-4 w-4" />
                Visual
              </TabsTrigger>
            </TabsList>

            <TabsContent value="sql" className="flex-1 mt-0">
              <SqlEditor initialSql={sql} onSqlChange={setSql} />
            </TabsContent>

            <TabsContent value="visual" className="flex-1 mt-0">
              <VisualBuilder
                ref={visualBuilderRef}
                onSwitchToSql={(generatedSql) => {
                  setSql(generatedSql);
                  setMode("sql");
                }}
              />
            </TabsContent>
          </Tabs>
        </div>
      </div>

      {/* Drag overlay */}
      <DragOverlay>
        {activeDragItem && (
          <div className="bg-card border rounded-md px-3 py-2 shadow-lg">
            <span className="text-sm font-medium">{activeDragItem.table}</span>
          </div>
        )}
      </DragOverlay>
    </DndContext>
  );
}

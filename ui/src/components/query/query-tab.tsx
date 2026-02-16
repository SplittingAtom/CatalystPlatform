"use client";

import { useState, useRef, useEffect } from "react";
import { History, Bookmark } from "lucide-react";
import { DndContext, DragEndEvent, DragOverlay, DragStartEvent, useSensor, useSensors, PointerSensor } from "@dnd-kit/core";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { TableTree } from "./table-tree";
import { SqlEditor, createSqlWithTable } from "./sql-editor";
import type { SqlEditorHandle } from "./sql-editor";
import { VisualBuilder, VisualBuilderRef } from "./visual-builder";
import { QueryHistory } from "./query-history";
import { SavedQueries } from "./saved-queries";
import { QueryMode, DRAG_TYPES, DragTableData, DragColumnData } from "./types";

type RightPanel = "history" | "saved" | null;

interface QueryTabProps {
  initialSql?: string | null;
  onInitialSqlConsumed?: () => void;
}

import { STORAGE_KEYS } from "@/lib/constants";

const QUERY_MODE_KEY = STORAGE_KEYS.QUERY_MODE;

function loadPersistedMode(): QueryMode {
  if (typeof window === "undefined") return "sql";
  const stored = localStorage.getItem(QUERY_MODE_KEY);
  return stored === "visual" ? "visual" : "sql";
}

export function QueryTab({ initialSql, onInitialSqlConsumed }: QueryTabProps = {}) {
  const [mode, setModeState] = useState<QueryMode>(loadPersistedMode);

  function setMode(newMode: QueryMode) {
    setModeState(newMode);
    localStorage.setItem(QUERY_MODE_KEY, newMode);
  }
  const [sql, setSql] = useState("");
  const [activeDragItem, setActiveDragItem] = useState<DragTableData | null>(null);
  const [rightPanel, setRightPanel] = useState<RightPanel>(null);
  // Pending SQL to load into visual builder after it mounts
  const pendingSqlForVisualRef = useRef<string | null>(null);

  // Accept initial SQL from external navigation (e.g., catalog preview)
  useEffect(() => {
    if (initialSql) {
      setSql(initialSql);
      if (mode !== "sql") {
        setMode("sql");
      }
      onInitialSqlConsumed?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only react to initialSql changes
  }, [initialSql]);

  // Ref to access VisualBuilder's addTable method
  const visualBuilderRef = useRef<VisualBuilderRef>(null);
  // Ref to access SqlEditor's imperative methods
  const sqlEditorRef = useRef<SqlEditorHandle>(null);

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

  // Handle table double-click to add to visual canvas
  function handleTableDoubleClick(domain: string, database: string, table: string) {
    if (mode === "visual") {
      visualBuilderRef.current?.addTable(domain, database, table);
    } else {
      // In SQL mode, double-click generates a full SELECT query
      // Standard SQL format: catalog.namespace.table
      const tableName = `${domain}.${database}.${table}`;
      setSql(`SELECT *\nFROM ${tableName}\nLIMIT 1000`);
    }
  }

  // Handle field click from table tree - insert into SELECT clause if cursor is there
  function handleFieldClick(_domain: string, _database: string, _table: string, fieldName: string) {
    if (mode === "sql") {
      sqlEditorRef.current?.insertFieldInSelect(fieldName);
    }
  }

  // Handle generating a query from context menu
  function handleGenerateQuery(query: string) {
    setSql(query);
    if (mode !== "sql") {
      setMode("sql");
    }
  }

  // Handle loading a query from history or saved queries
  function handleLoadQuery(querySql: string) {
    setSql(querySql);
    if (mode === "visual") {
      setMode("sql");
    }
  }

  // Handle mode change with bidirectional SQL sync
  function handleModeChange(newMode: QueryMode) {
    if (mode === "visual" && newMode === "sql") {
      const generatedSql = visualBuilderRef.current?.getGeneratedSql();
      if (generatedSql && !generatedSql.startsWith("--")) {
        setSql(generatedSql);
      }
    } else if (mode === "sql" && newMode === "visual") {
      if (sql.trim()) {
        pendingSqlForVisualRef.current = sql;
      }
    }
    setMode(newMode);
  }

  // Load pending SQL into visual builder after the visual tab mounts.
  // Uses requestAnimationFrame as fallback in case the ref isn't set yet
  // (Radix Tabs may unmount/remount content on tab switch).
  useEffect(() => {
    if (mode !== "visual" || !pendingSqlForVisualRef.current) return;

    const sqlToLoad = pendingSqlForVisualRef.current;
    pendingSqlForVisualRef.current = null;

    if (visualBuilderRef.current) {
      visualBuilderRef.current.loadFromSql(sqlToLoad);
    } else {
      const rafId = requestAnimationFrame(() => {
        visualBuilderRef.current?.loadFromSql(sqlToLoad);
      });
      return () => cancelAnimationFrame(rafId);
    }
  }, [mode]);

  // Toggle right panel
  function toggleRightPanel(panel: RightPanel) {
    setRightPanel((prev) => (prev === panel ? null : panel));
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

    const data = active.data.current as DragTableData;

    // Handle drops on visual canvas
    if (over?.id === "visual-canvas" && data?.type === DRAG_TYPES.TABLE) {
      visualBuilderRef.current?.addTable(data.domain, data.database, data.table);
      // Switch to visual mode if not already
      if (mode !== "visual") {
        setMode("visual");
      }
      return;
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
      <div className="flex gap-4 h-full">
        {/* Tables Tree */}
        <TableTree
          onTableClick={handleTableClick}
          onTableDoubleClick={handleTableDoubleClick}
          onGenerateQuery={handleGenerateQuery}
          onFieldClick={handleFieldClick}
          mode={mode}
          onModeChange={handleModeChange}
        />

        {/* Query Interface */}
        <div className="flex-1 flex flex-col min-w-0">
          <Tabs
            value={mode}
            onValueChange={(v) => handleModeChange(v as QueryMode)}
            className="flex-1 flex flex-col min-h-0"
          >
            <TabsContent value="sql" className="flex-1 mt-0 min-h-0 flex flex-col">
              <div className="flex-1 min-h-0">
                <SqlEditor
                  ref={sqlEditorRef}
                  initialSql={sql}
                  onSqlChange={setSql}
                  rightPanel={rightPanel}
                  onToggleRightPanel={toggleRightPanel}
                />
              </div>
            </TabsContent>

            <TabsContent value="visual" className="flex-1 mt-0 min-h-0 flex flex-col">
              <VisualBuilder
                ref={visualBuilderRef}
                onSwitchToSql={(generatedSql) => {
                  setSql(generatedSql);
                  setMode("sql");
                }}
                rightPanel={rightPanel}
                onToggleRightPanel={toggleRightPanel}
              />
            </TabsContent>
          </Tabs>
        </div>

        {/* Right Panel - History / Saved Queries */}
        {rightPanel && (
          <div className="w-60 lg:w-72 border rounded-lg bg-card flex flex-col overflow-hidden">
            <Tabs
              value={rightPanel}
              onValueChange={(v) => setRightPanel(v as RightPanel)}
              className="flex-1 flex flex-col"
            >
              <TabsList className="w-full rounded-none border-b">
                <TabsTrigger value="history" className="flex-1 text-xs">
                  <History className="h-3 w-3 mr-1" />
                  History
                </TabsTrigger>
                <TabsTrigger value="saved" className="flex-1 text-xs">
                  <Bookmark className="h-3 w-3 mr-1" />
                  Saved
                </TabsTrigger>
              </TabsList>
              <TabsContent value="history" className="flex-1 mt-0 overflow-hidden">
                <QueryHistory onLoadQuery={handleLoadQuery} />
              </TabsContent>
              <TabsContent value="saved" className="flex-1 mt-0 overflow-hidden">
                <SavedQueries onLoadQuery={handleLoadQuery} currentSql={sql} />
              </TabsContent>
            </Tabs>
          </div>
        )}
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

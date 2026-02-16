"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { History, Bookmark } from "lucide-react";
import { toast } from "sonner";
import { DndContext, DragEndEvent, DragOverlay, DragStartEvent, useSensor, useSensors, PointerSensor } from "@dnd-kit/core";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { TableTree } from "./table-tree/index";
import { SqlEditor, createSqlWithTable } from "./sql-editor";
import type { SqlEditorHandle } from "./sql-editor";
import { VisualBuilder, VisualBuilderRef } from "./visual-builder";
import { QueryHistory } from "./query-history";
import { SavedQueries } from "./saved-queries";
import { QueryMode, DRAG_TYPES, DragTableData, DragColumnData } from "./types";
import { useQueryTabs } from "./use-query-tabs";
import { QueryTabsBar } from "./query-tabs-bar";

type RightPanel = "history" | "saved" | null;

interface QueryTabProps {
  initialSql?: string | null;
  onInitialSqlConsumed?: () => void;
}

export function QueryTab({ initialSql, onInitialSqlConsumed }: QueryTabProps = {}) {
  const {
    tabs,
    activeTab,
    createTab,
    closeTab,
    switchTab,
    updateTabState,
    renameTab,
    reorderTabs,
    duplicateTab,
    closeOtherTabs,
    closeAllTabs,
  } = useQueryTabs();

  const [activeDragItem, setActiveDragItem] = useState<DragTableData | null>(null);
  const [rightPanel, setRightPanel] = useState<RightPanel>(null);
  // Pending SQL to load into visual builder after it mounts
  const pendingSqlForVisualRef = useRef<string | null>(null);

  // Refs to access child component imperative methods
  const visualBuilderRef = useRef<VisualBuilderRef>(null);
  const sqlEditorRef = useRef<SqlEditorHandle>(null);

  // Snapshot active tab state from child refs before switching
  const snapshotActiveTab = useCallback(() => {
    const cursorPosition = sqlEditorRef.current?.getCursorPosition();
    const editorHeight = sqlEditorRef.current?.getEditorHeight();
    const viewMode = sqlEditorRef.current?.getViewMode();
    const chartConfig = sqlEditorRef.current?.getChartConfig();
    const visualState = activeTab.mode === "visual"
      ? visualBuilderRef.current?.getState()
      : activeTab.visualState;
    const generatedSql = activeTab.mode === "visual"
      ? visualBuilderRef.current?.getGeneratedSql()
      : undefined;

    updateTabState(activeTab.id, {
      cursorPosition: cursorPosition ?? activeTab.cursorPosition,
      editorHeight: editorHeight ?? activeTab.editorHeight,
      viewMode: viewMode ?? activeTab.viewMode,
      chartConfig: chartConfig ?? activeTab.chartConfig,
      visualState: visualState ?? activeTab.visualState,
      sql: generatedSql && !generatedSql.startsWith("--")
        ? generatedSql
        : activeTab.sql,
    });
  }, [activeTab, updateTabState]);

  // Wrap switchTab to snapshot before switching
  function handleSwitchTab(tabId: string) {
    if (tabId === activeTab.id) return;
    snapshotActiveTab();
    switchTab(tabId);
  }

  // Accept initial SQL from external navigation (e.g., catalog preview)
  useEffect(() => {
    if (initialSql) {
      if (activeTab.sql.trim()) {
        // Active tab has content — create a new tab
        createTab(initialSql);
      } else {
        // Active tab is empty — load into it
        updateTabState(activeTab.id, { sql: initialSql, mode: "sql" });
      }
      onInitialSqlConsumed?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only react to initialSql changes
  }, [initialSql]);

  // Keyboard shortcuts
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      const mod = e.metaKey || e.ctrlKey;

      // Ctrl+T — new tab
      if (mod && e.key === "t" && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        createTab();
        return;
      }

      // Ctrl+W — close active tab
      if (mod && e.key === "w" && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        snapshotActiveTab();
        closeTab(activeTab.id);
        return;
      }

      // Ctrl+Tab / Ctrl+Shift+Tab — cycle tabs
      if (e.ctrlKey && e.key === "Tab") {
        e.preventDefault();
        const currentIndex = tabs.findIndex((t) => t.id === activeTab.id);
        const direction = e.shiftKey ? -1 : 1;
        const nextIndex = (currentIndex + direction + tabs.length) % tabs.length;
        handleSwitchTab(tabs[nextIndex].id);
      }
    }

    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabs, activeTab.id, createTab, closeTab, snapshotActiveTab]);

  // Configure drag sensors
  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 8,
      },
    })
  );

  // Convenience accessors for active tab state
  const mode = activeTab.mode;

  function setMode(newMode: QueryMode) {
    updateTabState(activeTab.id, { mode: newMode });
  }

  function setSql(sqlOrUpdater: string | ((prev: string) => string)) {
    if (typeof sqlOrUpdater === "function") {
      updateTabState(activeTab.id, { sql: sqlOrUpdater(activeTab.sql) });
    } else {
      updateTabState(activeTab.id, { sql: sqlOrUpdater });
    }
  }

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
      const tableName = `${domain}.${database}.${table}`;
      setSql(`SELECT *\nFROM ${tableName}\nLIMIT 1000`);
    }
  }

  // Handle field click from table tree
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

  // Handle file import completion from table tree drop zone
  function handleImportComplete(tableIdentifier: string, rowCount: number) {
    const sanitized = tableIdentifier.replace(/[^a-zA-Z0-9_.]/g, "");
    setSql(`SELECT *\nFROM ${sanitized}\nLIMIT 1000`);
    if (mode !== "sql") setMode("sql");
    toast.success(`Imported ${rowCount.toLocaleString()} rows into ${sanitized}`);
  }

  // Handle mode change with bidirectional SQL sync
  function handleModeChange(newMode: QueryMode) {
    if (mode === "visual" && newMode === "sql") {
      const generatedSql = visualBuilderRef.current?.getGeneratedSql();
      if (generatedSql && !generatedSql.startsWith("--")) {
        setSql(generatedSql);
      }
    } else if (mode === "sql" && newMode === "visual") {
      if (activeTab.sql.trim()) {
        pendingSqlForVisualRef.current = activeTab.sql;
      }
    }
    setMode(newMode);
  }

  // Load pending SQL into visual builder after the visual tab mounts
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
          onImportComplete={handleImportComplete}
        />

        {/* Query Interface */}
        <div className="flex-1 flex flex-col min-w-0">
          {/* Tab Strip */}
          <QueryTabsBar
            tabs={tabs}
            activeTabId={activeTab.id}
            onSwitch={handleSwitchTab}
            onClose={(tabId) => {
              snapshotActiveTab();
              closeTab(tabId);
            }}
            onCreate={() => createTab()}
            onRename={renameTab}
            onReorder={reorderTabs}
            onDuplicate={duplicateTab}
            onCloseOthers={closeOtherTabs}
            onCloseAll={closeAllTabs}
          />

          {/* SQL / Visual Mode Tabs */}
          <Tabs
            value={mode}
            onValueChange={(v) => handleModeChange(v as QueryMode)}
            className="flex-1 flex flex-col min-h-0"
          >
            <TabsContent value="sql" className="flex-1 mt-0 min-h-0 flex flex-col">
              <div className="flex-1 min-h-0 flex flex-col">
                <SqlEditor
                  key={activeTab.id}
                  ref={sqlEditorRef}
                  initialSql={activeTab.sql}
                  onSqlChange={(newSql) => updateTabState(activeTab.id, { sql: newSql })}
                  rightPanel={rightPanel}
                  onToggleRightPanel={toggleRightPanel}
                  initialCursorPosition={activeTab.cursorPosition}
                  initialQueryBackend={activeTab.queryBackend}
                  initialEditorHeight={activeTab.editorHeight}
                  initialViewMode={activeTab.viewMode}
                  initialChartConfig={activeTab.chartConfig}
                  onQueryBackendChange={(backend) => updateTabState(activeTab.id, { queryBackend: backend })}
                  onEditorHeightChange={(height) => updateTabState(activeTab.id, { editorHeight: height })}
                  onViewModeChange={(mode) => updateTabState(activeTab.id, { viewMode: mode })}
                  onChartConfigChange={(config) => updateTabState(activeTab.id, { chartConfig: config })}
                />
              </div>
            </TabsContent>

            <TabsContent value="visual" className="flex-1 mt-0 min-h-0 flex flex-col">
              <VisualBuilder
                key={activeTab.id}
                ref={visualBuilderRef}
                onSwitchToSql={(generatedSql) => {
                  setSql(generatedSql);
                  setMode("sql");
                }}
                rightPanel={rightPanel}
                onToggleRightPanel={toggleRightPanel}
                initialState={activeTab.visualState}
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
                <SavedQueries onLoadQuery={handleLoadQuery} currentSql={activeTab.sql} />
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

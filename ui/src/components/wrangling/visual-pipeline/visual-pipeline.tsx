"use client";

/**
 * Visual Pipeline Builder
 * Main container component that brings together all pipeline components
 */

import {
  forwardRef,
  useImperativeHandle,
  useCallback,
  useState,
  useRef,
  useEffect,
} from "react";
import {
  DndContext,
  DragEndEvent,
  DragOverlay,
  DragStartEvent,
  PointerSensor,
  useSensor,
  useSensors,
  closestCenter,
} from "@dnd-kit/core";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { AlertCircle, GripHorizontal } from "lucide-react";
import { LassoIcon } from "@/components/icons/lasso-icon";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { getCatalogTree, saveToTable } from "@/lib/api";
import { listViews } from "@/lib/views-api";

import { PipelineProvider, usePipeline } from "./context/pipeline-context";
import { EngineToggle } from "./engine-toggle";
import { OperationPalette } from "./operation-palette";
import { PipelineCanvas } from "./pipeline-canvas";
import { PipelineToolbar } from "./pipeline-toolbar";
import { PreviewPanel } from "./preview-panel";
import { PropertiesPanel } from "./properties-panel";
import { VisualPipelineRef, VisualPipelineProps, OperationType, PIPELINE_DRAG_TYPES } from "./types";
import { getOperationMeta } from "./utils/operation-registry";

// ============================================================================
// Inner Component (uses context)
// ============================================================================

interface VisualPipelineInnerProps {
  onSessionChange?: (sessionId: string | null) => void;
  onPreviewUpdate?: (data: Record<string, unknown[]>, rowCount: number) => void;
}

const VisualPipelineInner = forwardRef<VisualPipelineRef, VisualPipelineInnerProps>(
  function VisualPipelineInner({ onSessionChange }, ref) {
    const {
      state,
      selectedNode,
      addNode,
      moveNode,
      selectNode,
      setSourceTable,
      clearSource,
      executePreview,
      getOperationsForApi,
    } = usePipeline();

    const [catalogTree, setCatalogTree] = useState<Record<string, { namespaces: Record<string, { tables: string[]; views: string[]; quality?: string }> }> | null>(null);
    const [selectedTable, setSelectedTable] = useState("");
    const [loadingTables, setLoadingTables] = useState(false);
    const [saving, setSaving] = useState(false);
    const [draggedOperation, setDraggedOperation] = useState<OperationType | null>(null);
    const [propertiesPanelHeight, setPropertiesPanelHeight] = useState(280);
    const [isResizing, setIsResizing] = useState(false);
    const rightPanelRef = useRef<HTMLDivElement>(null);

    // DnD sensors
    const sensors = useSensors(
      useSensor(PointerSensor, {
        activationConstraint: {
          distance: 8,
        },
      })
    );

    // Load tables and views on mount
    const loadTables = useCallback(async () => {
      setLoadingTables(true);
      try {
        const [treeResult, viewsResult] = await Promise.all([
          getCatalogTree(),
          listViews({ limit: 1000 }),
        ]);

        if (treeResult.data) {
          const merged: Record<string, { namespaces: Record<string, { tables: string[]; views: string[]; quality?: string }> }> = {};
          for (const [catalog, data] of Object.entries(treeResult.data.tree)) {
            merged[catalog] = { namespaces: {} };
            for (const [namespace, nsData] of Object.entries(data.namespaces)) {
              merged[catalog].namespaces[namespace] = {
                ...nsData,
                views: [],
              };
            }
          }

          if (viewsResult.data?.views) {
            for (const view of viewsResult.data.views) {
              if (!merged[view.catalog]) {
                merged[view.catalog] = { namespaces: {} };
              }
              if (!merged[view.catalog].namespaces[view.namespace]) {
                merged[view.catalog].namespaces[view.namespace] = {
                  tables: [],
                  views: [],
                };
              }
              const ns = merged[view.catalog].namespaces[view.namespace];
              if (!ns.views.includes(view.name)) {
                ns.views.push(view.name);
              }
            }
          }

          setCatalogTree(merged);
        }
      } finally {
        setLoadingTables(false);
      }
    }, []);

    // Handle table selection
    const handleTableSelect = useCallback(async (table: string) => {
      setSelectedTable(table);
      if (table) {
        await setSourceTable(table);
        onSessionChange?.(state.sessionId);
      } else {
        clearSource();
        onSessionChange?.(null);
      }
    }, [setSourceTable, clearSource, state.sessionId, onSessionChange]);

    // Handle save
    const handleSave = useCallback(async () => {
      if (!state.sessionId || state.nodes.length === 0) return;

      const targetTable = prompt("Enter target table name (format: catalog.namespace.table):");
      if (!targetTable) return;

      setSaving(true);
      try {
        const result = await saveToTable(state.sessionId, targetTable, "overwrite");
        if (result.error) {
          alert(`Error saving: ${result.error}`);
        } else if (result.data?.success) {
          alert(`Saved ${result.data.rows_written} rows to ${targetTable}`);
        }
      } finally {
        setSaving(false);
      }
    }, [state.sessionId, state.nodes.length]);

    // Drag handlers
    const handleDragStart = useCallback((event: DragStartEvent) => {
      const { active } = event;
      const data = active.data.current;

      if (data?.type === PIPELINE_DRAG_TYPES.OPERATION) {
        setDraggedOperation(data.operationType as OperationType);
      }
    }, []);

    const handleDragEnd = useCallback((event: DragEndEvent) => {
      const { active, over } = event;
      setDraggedOperation(null);

      if (!over) return;

      const activeData = active.data.current;
      const overId = over.id;

      // Handle dropping operation from palette onto canvas
      if (activeData?.type === PIPELINE_DRAG_TYPES.OPERATION) {
        const operationType = activeData.operationType as OperationType;

        // Check if dropped on canvas
        if (overId === "pipeline-canvas") {
          addNode(operationType);
          return;
        }

        // Check if dropped on a specific node (insert after)
        if (String(overId).startsWith("node-")) {
          addNode(operationType, String(overId));
          return;
        }

        // Default: add at end
        addNode(operationType);
        return;
      }

      // Handle reordering nodes within canvas
      if (String(active.id).startsWith("node-") && String(overId).startsWith("node-")) {
        const oldIndex = state.nodes.findIndex((n) => n.id === active.id);
        const newIndex = state.nodes.findIndex((n) => n.id === overId);

        if (oldIndex !== -1 && newIndex !== -1 && oldIndex !== newIndex) {
          moveNode(String(active.id), newIndex);
        }
      }
    }, [addNode, moveNode, state.nodes]);

    // Resize handler for properties panel
    const handleResizeStart = useCallback((e: React.MouseEvent) => {
      e.preventDefault();
      setIsResizing(true);

      const startY = e.clientY;
      const startHeight = propertiesPanelHeight;

      const handleMouseMove = (moveEvent: MouseEvent) => {
        const deltaY = moveEvent.clientY - startY;
        const newHeight = Math.max(150, Math.min(500, startHeight + deltaY));
        setPropertiesPanelHeight(newHeight);
      };

      const handleMouseUp = () => {
        setIsResizing(false);
        document.removeEventListener("mousemove", handleMouseMove);
        document.removeEventListener("mouseup", handleMouseUp);
      };

      document.addEventListener("mousemove", handleMouseMove);
      document.addEventListener("mouseup", handleMouseUp);
    }, [propertiesPanelHeight]);

    // Expose methods via ref
    useImperativeHandle(ref, () => ({
      getOperations: getOperationsForApi,
      setSourceTable: handleTableSelect,
      execute: executePreview,
      clear: clearSource,
      getSessionId: () => state.sessionId,
    }), [getOperationsForApi, handleTableSelect, executePreview, clearSource, state.sessionId]);

    // Load tables on mount
    useEffect(() => {
      loadTables();
    }, [loadTables]);

    return (
      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        onDragStart={handleDragStart}
        onDragEnd={handleDragEnd}
      >
        <div className="flex flex-col h-full">
          {/* Toolbar */}
          <PipelineToolbar onSave={handleSave} saving={saving} />

          {/* Error display */}
          {state.error && (
            <Alert variant="destructive" className="m-2">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{state.error}</AlertDescription>
            </Alert>
          )}

          {/* Main content - Three panel layout */}
          <div className="flex-1 flex overflow-hidden">
            {/* Left panel: Palette */}
            <Card className="w-64 flex-shrink-0 rounded-none border-0 border-r flex flex-col">
              <CardHeader className="py-2 px-3 flex-shrink-0">
                <CardTitle className="text-sm flex items-center gap-2">
                  <LassoIcon className="h-4 w-4" />
                  Operations
                </CardTitle>
              </CardHeader>
              <div className="border-b">
                <EngineToggle />
              </div>
              <CardContent className="p-0 flex-1 overflow-y-auto">
                <OperationPalette
                  phase1Only={false}
                  disabled={!state.sourceTable}
                />
              </CardContent>
            </Card>

            {/* Center panel: Canvas + Table selector */}
            <div className="flex-1 flex flex-col p-2 min-w-0">
              {/* Table selector */}
              <div className="mb-2 flex-shrink-0">
                <select
                  className="w-full p-2 border rounded-md bg-background text-sm"
                  value={selectedTable}
                  onChange={(e) => handleTableSelect(e.target.value)}
                  disabled={loadingTables}
                >
                  <option value="">
                    {loadingTables ? "Loading tables..." : "Select source table or view..."}
                  </option>
                  {catalogTree &&
                    Object.entries(catalogTree).flatMap(([catalog, catalogData]) =>
                      Object.entries(catalogData.namespaces).map(([namespace, nsData]) => (
                        <optgroup key={`${catalog}.${namespace}`} label={`${catalog}.${namespace}`}>
                          {nsData.tables.map((table) => (
                            <option key={`${catalog}.${namespace}.${table}`} value={`${catalog}.${namespace}.${table}`}>
                              {table}
                            </option>
                          ))}
                          {nsData.views.map((view) => (
                            <option key={`view-${catalog}.${namespace}.${view}`} value={`${catalog}.${namespace}.${view}`}>
                              [View] {view}
                            </option>
                          ))}
                        </optgroup>
                      ))
                    )}
                </select>
              </div>

              {/* Canvas */}
              <PipelineCanvas className="flex-1 min-h-0" />
            </div>

            {/* Right panel: Properties + Preview */}
            <div ref={rightPanelRef} className="w-[450px] flex-shrink-0 flex flex-col border-l">
              {/* Properties panel (when node selected) */}
              {selectedNode && (
                <>
                  <div
                    className="flex-shrink-0 p-2"
                    style={{ height: propertiesPanelHeight }}
                  >
                    <PropertiesPanel onClose={() => selectNode(null)} />
                  </div>
                  {/* Resize handle */}
                  <div
                    className={cn(
                      "h-2 flex-shrink-0 cursor-row-resize flex items-center justify-center border-y bg-muted/50 hover:bg-muted transition-colors",
                      isResizing && "bg-primary/20"
                    )}
                    onMouseDown={handleResizeStart}
                  >
                    <GripHorizontal className="h-3 w-3 text-muted-foreground" />
                  </div>
                </>
              )}

              {/* Preview panel */}
              <div className="flex-1 p-2 min-h-0">
                <PreviewPanel maxRows={100} enablePopout />
              </div>
            </div>
          </div>
        </div>

        {/* Drag overlay */}
        <DragOverlay>
          {draggedOperation && (
            <div className="px-3 py-2 bg-primary text-primary-foreground rounded-md shadow-lg text-sm font-medium">
              {getOperationMeta(draggedOperation).label}
            </div>
          )}
        </DragOverlay>
      </DndContext>
    );
  }
);

// ============================================================================
// Main Component with Provider
// ============================================================================

export const VisualPipeline = forwardRef<VisualPipelineRef, VisualPipelineProps>(
  function VisualPipeline(props, ref) {
    return (
      <PipelineProvider
        onSessionChange={props.onSessionChange}
        onPreviewUpdate={props.onPreviewUpdate}
      >
        <VisualPipelineInner ref={ref} {...props} />
      </PipelineProvider>
    );
  }
);

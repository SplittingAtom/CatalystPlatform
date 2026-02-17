"use client";

import { useState, useCallback, useRef, useEffect, useMemo } from "react";
import { DndContext, DragEndEvent } from "@dnd-kit/core";
import { Loader2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";
import { getFullTableInfo, updateNamespaceProperties } from "@/lib/api";
import {
  detectAllJoinSuggestions,
  type JoinDetectionTable,
} from "@/lib/join-detection";
import { ErdCanvas } from "./erd-canvas";
import { ErdSidebar } from "./erd-sidebar";
import { ErdToolbar } from "./erd-toolbar";
import { ErdMermaidPanel } from "./erd-mermaid-panel";
import { erdToMermaid } from "./erd-to-mermaid";
import { autoLayoutNodes, nextNodePosition } from "./erd-layout";
import {
  ERD_DRAG_TYPES,
  CARDINALITY_CYCLE,
} from "./erd-types";
import type {
  ErdNode,
  ErdRelationship,
  ErdCanvasState,
  ErdLayoutData,
  ErdDragSidebarData,
  ErdDragColumnData,
  Cardinality,
} from "./erd-types";

interface ErdEditorDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  catalogName: string;
  namespaceName: string;
  tables: string[];
  views: string[];
  existingLayout?: ErdLayoutData | null;
}

function createInitialState(layout?: ErdLayoutData | null): ErdCanvasState {
  if (layout) {
    return {
      version: layout.version,
      nodes: layout.nodes.map((n) => ({
        ...n,
        schema: [],
        warning: undefined,
      })),
      relationships: layout.relationships,
      zoom: layout.zoom || 100,
      pan: layout.pan || { x: 0, y: 0 },
    };
  }
  return {
    version: 1,
    nodes: [],
    relationships: [],
    zoom: 100,
    pan: { x: 0, y: 0 },
  };
}

export function ErdEditorDialog({
  open,
  onOpenChange,
  catalogName,
  namespaceName,
  tables,
  views,
  existingLayout,
}: ErdEditorDialogProps) {
  const [state, setState] = useState<ErdCanvasState>(() =>
    createInitialState(existingLayout)
  );
  const [showGrid, setShowGrid] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(false);
  const [selectedRelId, setSelectedRelId] = useState<string | undefined>();
  const isMounted = useRef(true);

  useEffect(() => {
    isMounted.current = true;
    return () => { isMounted.current = false; };
  }, []);

  // On open, restore schemas for existing layout nodes
  useEffect(() => {
    if (!open) return;

    const newState = createInitialState(existingLayout);
    setState(newState);

    if (newState.nodes.length > 0) {
      setLoading(true);
      Promise.all(
        newState.nodes.map(async (node) => {
          try {
            const result = await getFullTableInfo(catalogName, namespaceName, node.id);
            if (!result.data) throw new Error("No data");
            return {
              id: node.id,
              schema: result.data.schema.map((s) => ({
                field_id: s.field_id,
                name: s.name,
                type: s.type,
                nullable: s.nullable,
              })),
              warning: undefined,
            };
          } catch {
            return { id: node.id, schema: [], warning: "Table not found in namespace" };
          }
        })
      ).then((results) => {
        if (!isMounted.current) return;
        setState((prev) => ({
          ...prev,
          nodes: prev.nodes.map((node) => {
            const result = results.find((r) => r.id === node.id);
            return result ? { ...node, schema: result.schema, warning: result.warning } : node;
          }),
        }));
        setLoading(false);
      });
    }
  }, [open, existingLayout, catalogName, namespaceName]);

  const canvasNodeIds = new Set(state.nodes.map((n) => n.id));

  // Add a table/view node to the canvas
  const addNode = useCallback(
    async (name: string, type: "table" | "view") => {
      if (canvasNodeIds.has(name)) return;

      const position = nextNodePosition(state.nodes);
      const placeholder: ErdNode = {
        id: name,
        type,
        position,
        collapsed: false,
        schema: [],
      };

      setState((prev) => ({ ...prev, nodes: [...prev.nodes, placeholder] }));

      // Fetch schema
      try {
        const result = await getFullTableInfo(catalogName, namespaceName, name);
        if (!isMounted.current) return;

        const schema = result.data?.schema
          ? result.data.schema.map((s) => ({
              field_id: s.field_id,
              name: s.name,
              type: s.type,
              nullable: s.nullable,
            }))
          : [];

        setState((prev) => {
          const updatedNodes = prev.nodes.map((n) =>
            n.id === name ? { ...n, schema } : n
          );

          if (schema.length === 0) {
            return { ...prev, nodes: updatedNodes };
          }

          // Auto-detect relationships (errors here won't block schema update)
          try {
            const detectionTable: JoinDetectionTable = {
              id: name,
              columns: schema,
              tableName: name,
            };

            const existingDetectionTables: JoinDetectionTable[] = updatedNodes
              .filter((n) => n.id !== name && n.schema.length > 0)
              .map((n) => ({
                id: n.id,
                columns: n.schema,
                tableName: n.id,
              }));

            const suggestions = detectAllJoinSuggestions(detectionTable, existingDetectionTables);
            const newRels: ErdRelationship[] = [];

            for (const suggestion of suggestions) {
              if (suggestion.confidence === "high") {
                const exists = prev.relationships.some(
                  (r) =>
                    (r.source === suggestion.leftTableId &&
                      r.sourceField === suggestion.leftColumn &&
                      r.target === suggestion.rightTableId &&
                      r.targetField === suggestion.rightColumn) ||
                    (r.source === suggestion.rightTableId &&
                      r.sourceField === suggestion.rightColumn &&
                      r.target === suggestion.leftTableId &&
                      r.targetField === suggestion.leftColumn)
                );
                if (!exists) {
                  newRels.push({
                    id: `rel-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                    source: suggestion.leftTableId,
                    sourceField: suggestion.leftColumn,
                    target: suggestion.rightTableId,
                    targetField: suggestion.rightColumn,
                    cardinality: "many-to-one",
                  });
                }
              } else if (suggestion.confidence === "medium") {
                toast.info(`Suggested: ${suggestion.leftTableId}.${suggestion.leftColumn} → ${suggestion.rightTableId}.${suggestion.rightColumn}`, {
                  action: {
                    label: "Add",
                    onClick: () => {
                      setState((s) => ({
                        ...s,
                        relationships: [
                          ...s.relationships,
                          {
                            id: `rel-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                            source: suggestion.leftTableId,
                            sourceField: suggestion.leftColumn,
                            target: suggestion.rightTableId,
                            targetField: suggestion.rightColumn,
                            cardinality: "many-to-one" as Cardinality,
                          },
                        ],
                      }));
                    },
                  },
                  duration: 8000,
                });
              }
            }

            return {
              ...prev,
              nodes: updatedNodes,
              relationships: [...prev.relationships, ...newRels],
            };
          } catch {
            // Join detection failed — still apply the schema update
            return { ...prev, nodes: updatedNodes };
          }
        });
      } catch {
        if (!isMounted.current) return;
        setState((prev) => ({
          ...prev,
          nodes: prev.nodes.map((n) =>
            n.id === name ? { ...n, warning: "Failed to load schema" } : n
          ),
        }));
      }
    },
    [catalogName, namespaceName, canvasNodeIds, state.nodes]
  );

  const removeNode = useCallback((nodeId: string) => {
    setState((prev) => ({
      ...prev,
      nodes: prev.nodes.filter((n) => n.id !== nodeId),
      relationships: prev.relationships.filter(
        (r) => r.source !== nodeId && r.target !== nodeId
      ),
    }));
  }, []);

  // DnD handler
  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    if (!over) return;

    const data = active.data.current;
    if (!data) return;

    // Sidebar item dropped on canvas (accept canvas itself or any droppable within it)
    if (
      data.type === ERD_DRAG_TYPES.SIDEBAR_TABLE ||
      data.type === ERD_DRAG_TYPES.SIDEBAR_VIEW
    ) {
      const sidebarData = data as ErdDragSidebarData;
      const nodeType = data.type === ERD_DRAG_TYPES.SIDEBAR_TABLE ? "table" : "view";
      addNode(sidebarData.name, nodeType);
      return;
    }

    // Column-to-column relationship creation
    if (data.type === ERD_DRAG_TYPES.ERD_COLUMN && over.data.current?.type === ERD_DRAG_TYPES.ERD_COLUMN) {
      const sourceData = data as ErdDragColumnData;
      const targetData = over.data.current as ErdDragColumnData;

      if (sourceData.nodeId === targetData.nodeId) return; // Same table

      // Check duplicate
      const exists = state.relationships.some(
        (r) =>
          r.source === sourceData.nodeId &&
          r.sourceField === sourceData.column &&
          r.target === targetData.nodeId &&
          r.targetField === targetData.column
      );
      if (exists) return;

      setState((prev) => ({
        ...prev,
        relationships: [
          ...prev.relationships,
          {
            id: `rel-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
            source: sourceData.nodeId,
            sourceField: sourceData.column,
            target: targetData.nodeId,
            targetField: targetData.column,
            cardinality: "many-to-one" as Cardinality,
          },
        ],
      }));
    }
  }

  function handleCycleCardinality(relId: string) {
    setState((prev) => ({
      ...prev,
      relationships: prev.relationships.map((r) => {
        if (r.id !== relId) return r;
        const idx = CARDINALITY_CYCLE.indexOf(r.cardinality);
        const next = CARDINALITY_CYCLE[(idx + 1) % CARDINALITY_CYCLE.length];
        return { ...r, cardinality: next };
      }),
    }));
  }

  function handleRelationshipClick(relId: string) {
    setSelectedRelId((prev) => (prev === relId ? undefined : relId));
  }

  function handleDeleteRelationship() {
    if (!selectedRelId) return;
    setState((prev) => ({
      ...prev,
      relationships: prev.relationships.filter((r) => r.id !== selectedRelId),
    }));
    setSelectedRelId(undefined);
  }

  const MAX_DIAGRAM_SIZE = 500_000; // 500KB

  async function handleSave() {
    setSaving(true);
    try {
      const mermaidSave = erdToMermaid(state);
      const layout: ErdLayoutData = {
        version: 1,
        nodes: state.nodes.map((n) => ({
          id: n.id,
          type: n.type,
          position: n.position,
          collapsed: n.collapsed,
        })),
        relationships: state.relationships,
        zoom: state.zoom,
        pan: state.pan,
      };

      const layoutJson = JSON.stringify(layout);
      if (mermaidSave.length > MAX_DIAGRAM_SIZE || layoutJson.length > MAX_DIAGRAM_SIZE) {
        toast.error("Diagram too large. Reduce the number of entities.");
        return;
      }

      await updateNamespaceProperties(catalogName, namespaceName, {
        er_diagram: mermaidSave,
        er_diagram_layout: layoutJson,
      });

      toast.success("ER diagram saved");
      onOpenChange(false);
    } catch (err) {
      toast.error(`Failed to save: ${String(err)}`);
    } finally {
      setSaving(false);
    }
  }

  const mermaidCode = useMemo(() => erdToMermaid(state), [state]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[95vw] sm:max-w-[95vw] w-[95vw] h-[90vh] flex flex-col p-0 gap-0">
        <DialogHeader className="px-4 py-3 border-b flex-shrink-0">
          <div className="flex items-center justify-between">
            <DialogTitle className="text-sm font-semibold">
              ER Diagram: {catalogName}.{namespaceName}
            </DialogTitle>
            <div className="flex items-center gap-2">
              {selectedRelId && (
                <Button variant="destructive" size="sm" onClick={handleDeleteRelationship}>
                  Delete Relationship
                </Button>
              )}
              <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button size="sm" onClick={handleSave} disabled={saving}>
                {saving && <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />}
                Save
              </Button>
            </div>
          </div>
        </DialogHeader>

        <DndContext onDragEnd={handleDragEnd}>
          <div className="flex flex-1 min-h-0">
            <ErdSidebar
              tables={tables}
              views={views}
              canvasNodeIds={canvasNodeIds}
              onAddNode={addNode}
            />
            <div className="flex flex-col flex-1 min-w-0">
              {loading ? (
                <div className="flex-1 flex items-center justify-center">
                  <div className="flex flex-col items-center gap-2 text-muted-foreground">
                    <Loader2 className="h-6 w-6 animate-spin" />
                    <p className="text-sm">Loading diagram...</p>
                  </div>
                </div>
              ) : (
                <ErdCanvas
                  nodes={state.nodes}
                  relationships={state.relationships}
                  zoom={state.zoom}
                  showGrid={showGrid}
                  onRemoveNode={removeNode}
                  onRelationshipClick={handleRelationshipClick}
                  onRelationshipCycleCardinality={handleCycleCardinality}
                  selectedRelationshipId={selectedRelId}
                />
              )}
              <ErdToolbar
                zoom={state.zoom}
                showGrid={showGrid}
                hasNodes={state.nodes.length > 0}
                onZoomIn={() =>
                  setState((prev) => ({ ...prev, zoom: Math.min(200, prev.zoom + 25) }))
                }
                onZoomOut={() =>
                  setState((prev) => ({ ...prev, zoom: Math.max(50, prev.zoom - 25) }))
                }
                onFitAll={() =>
                  setState((prev) => ({ ...prev, zoom: 100 }))
                }
                onToggleGrid={() => setShowGrid(!showGrid)}
                onAutoLayout={() =>
                  setState((prev) => ({ ...prev, nodes: autoLayoutNodes(prev.nodes) }))
                }
                onClearCanvas={() => {
                  if (state.nodes.length === 0) return;
                  if (window.confirm("Clear all entities from the canvas?")) {
                    setState((prev) => ({
                      ...prev,
                      nodes: [],
                      relationships: [],
                    }));
                  }
                }}
              />
              <ErdMermaidPanel mermaidCode={mermaidCode} />
            </div>
          </div>
        </DndContext>
      </DialogContent>
    </Dialog>
  );
}

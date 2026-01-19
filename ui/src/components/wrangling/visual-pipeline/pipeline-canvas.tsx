"use client";

/**
 * Pipeline Canvas
 * Droppable area for pipeline nodes with vertical layout
 */

import { Fragment } from "react";
import { useDroppable } from "@dnd-kit/core";
import {
  SortableContext,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePipeline } from "./context/pipeline-context";
import { NodeCard } from "./node-card";
import { NodeConnection, SourceNode, OutputNode } from "./node-connection";

interface PipelineCanvasProps {
  className?: string;
}

export function PipelineCanvas({ className }: PipelineCanvasProps) {
  const {
    state,
    selectedNode,
    currentSchema,
    selectNode,
    removeNode,
    toggleNode,
  } = usePipeline();

  const { setNodeRef, isOver } = useDroppable({
    id: "pipeline-canvas",
  });

  const nodeIds = state.nodes.map((n) => n.id);

  return (
    <div
      ref={setNodeRef}
      className={`
        flex-1 rounded-lg border-2 border-dashed
        transition-colors
        ${isOver ? "border-primary bg-primary/5" : "border-muted-foreground/25"}
        ${className}
      `}
    >
      <ScrollArea className="h-full">
        <div className="p-4">
          {/* Source node */}
          <SourceNode
            tableName={state.sourceTable}
            rowCount={state.previewRowCount}
            columnCount={state.sourceSchema.length}
          />

          {/* Nodes */}
          {state.sourceTable && (
            <>
              {state.nodes.length === 0 ? (
                /* Empty state */
                <div className="flex justify-center py-8">
                  <div className="text-center">
                    <p className="text-muted-foreground text-sm">
                      Drag operations here to build your pipeline
                    </p>
                    <p className="text-muted-foreground text-xs mt-1">
                      or click on operations in the palette
                    </p>
                  </div>
                </div>
              ) : (
                /* Node list */
                <SortableContext
                  items={nodeIds}
                  strategy={verticalListSortingStrategy}
                >
                  <div className="space-y-1">
                    {state.nodes.map((node, index) => (
                      <Fragment key={node.id}>
                        {/* Connection from previous */}
                        <NodeConnection disabled={!node.enabled} />

                        {/* Node card */}
                        <NodeCard
                          node={node}
                          index={index}
                          isSelected={state.selectedNodeId === node.id}
                          onSelect={() => selectNode(node.id)}
                          onRemove={() => removeNode(node.id)}
                          onToggle={() => toggleNode(node.id)}
                        />
                      </Fragment>
                    ))}
                  </div>
                </SortableContext>
              )}

              {/* Output node */}
              {state.nodes.length > 0 && (
                <>
                  <NodeConnection disabled={false} />
                  <OutputNode
                    rowCount={state.previewRowCount}
                    columnCount={currentSchema.length}
                    hasOperations={state.nodes.some((n) => n.enabled)}
                  />
                </>
              )}
            </>
          )}

          {/* Drop zone hint when dragging */}
          {isOver && state.nodes.length === 0 && state.sourceTable && (
            <div className="flex justify-center py-4">
              <div className="px-4 py-2 rounded-md bg-primary/20 text-primary text-sm font-medium">
                Drop to add operation
              </div>
            </div>
          )}
        </div>
      </ScrollArea>
    </div>
  );
}

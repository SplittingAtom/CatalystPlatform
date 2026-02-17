"use client";

import { useDroppable } from "@dnd-kit/core";
import { ErdTableNode } from "./erd-table-node";
import { ErdRelationshipEdges } from "./erd-relationship-edge";
import type { ErdNode, ErdRelationship } from "./erd-types";

interface ErdCanvasProps {
  nodes: ErdNode[];
  relationships: ErdRelationship[];
  zoom: number;
  showGrid: boolean;
  onRemoveNode: (nodeId: string) => void;
  onRelationshipClick?: (relId: string) => void;
  onRelationshipCycleCardinality?: (relId: string) => void;
  selectedRelationshipId?: string;
}

export function ErdCanvas({
  nodes,
  relationships,
  zoom,
  showGrid,
  onRemoveNode,
  onRelationshipClick,
  onRelationshipCycleCardinality,
  selectedRelationshipId,
}: ErdCanvasProps) {
  const { setNodeRef, isOver } = useDroppable({ id: "erd-canvas" });

  return (
    <div
      ref={setNodeRef}
      className={`relative flex-1 rounded-lg border-2 border-dashed transition-colors overflow-auto ${
        isOver ? "border-primary bg-primary/5" : "border-muted-foreground/25"
      } ${showGrid ? "bg-[length:20px_20px] bg-[image:radial-gradient(circle,_hsl(var(--muted-foreground)/0.15)_1px,_transparent_1px)]" : ""}`}
      style={{ minHeight: 300 }}
    >
      {nodes.length === 0 ? (
        <div className="absolute inset-0 flex items-center justify-center">
          <div className="text-center text-muted-foreground">
            <p className="text-lg font-medium">Drag tables here</p>
            <p className="text-sm mt-1">
              Drag tables from the sidebar to begin building the ER diagram
            </p>
          </div>
        </div>
      ) : (
        <div
          className="relative min-w-full min-h-full p-4"
          style={{
            transform: `scale(${zoom / 100})`,
            transformOrigin: "top left",
          }}
        >
          {/* Relationship edges (SVG) */}
          <ErdRelationshipEdges
            relationships={relationships}
            nodes={nodes}
            selectedRelationshipId={selectedRelationshipId}
            onRelationshipClick={onRelationshipClick}
            onCycleCardinality={onRelationshipCycleCardinality}
          />

          {/* Table/view nodes */}
          {nodes.map((node) => (
            <ErdTableNode
              key={node.id}
              node={node}
              relationships={relationships}
              onRemove={onRemoveNode}
            />
          ))}
        </div>
      )}
    </div>
  );
}

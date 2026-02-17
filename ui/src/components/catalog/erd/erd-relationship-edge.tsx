"use client";

import { Z_INDEX } from "@/lib/constants";
import {
  CARDINALITY_LABELS,
  CARDINALITY_COLORS,
  ERD_CARD_WIDTH,
  ERD_CARD_HEADER_HEIGHT,
} from "./erd-types";
import type { ErdNode, ErdRelationship } from "./erd-types";

const BOX_WIDTH = 70;
const BOX_HEIGHT = 42;

interface SingleEdgeProps {
  rel: ErdRelationship;
  nodes: ErdNode[];
  selected: boolean;
  renderMode: "lines" | "labels";
  onRelationshipClick?: (relId: string) => void;
  onCycleCardinality?: (relId: string) => void;
}

function SingleEdge({
  rel,
  nodes,
  selected,
  renderMode,
  onRelationshipClick,
  onCycleCardinality,
}: SingleEdgeProps) {
  const sourceNode = nodes.find((n) => n.id === rel.source);
  const targetNode = nodes.find((n) => n.id === rel.target);
  if (!sourceNode || !targetNode) return null;

  // Connection points: right side of source -> left side of target
  const leftX = sourceNode.position.x + ERD_CARD_WIDTH;
  const leftY = sourceNode.position.y + ERD_CARD_HEADER_HEIGHT;
  const rightX = targetNode.position.x;
  const rightY = targetNode.position.y + ERD_CARD_HEADER_HEIGHT;

  // Swap if target is to the left
  const swapped = rightX < leftX - ERD_CARD_WIDTH;
  const startX = swapped ? sourceNode.position.x : leftX;
  const startY = leftY;
  const endX = swapped ? targetNode.position.x + ERD_CARD_WIDTH : rightX;
  const endY = rightY;

  const centerX = (startX + endX) / 2;
  const centerY = (startY + endY) / 2;
  const boxX = centerX - BOX_WIDTH / 2;
  const boxY = centerY - BOX_HEIGHT / 2;
  const boxLeftX = boxX;
  const boxRightX = boxX + BOX_WIDTH;
  const boxCenterY = centerY;

  const colors = CARDINALITY_COLORS[rel.cardinality];
  const strokeWidth = selected ? 2.5 : 1.5;

  if (renderMode === "lines") {
    return (
      <g>
        <line
          x1={startX} y1={startY}
          x2={boxLeftX} y2={boxCenterY}
          stroke="#ffffff" strokeWidth={strokeWidth} strokeOpacity={0.8}
        />
        <line
          x1={boxRightX} y1={boxCenterY}
          x2={endX} y2={endY}
          stroke="#ffffff" strokeWidth={strokeWidth} strokeOpacity={0.8}
        />
        <circle cx={startX} cy={startY} r={4} fill="#ffffff" fillOpacity={0.9} />
        <circle cx={endX} cy={endY} r={4} fill="#ffffff" fillOpacity={0.9} />
      </g>
    );
  }

  // Labels mode
  function handleContextMenu(e: React.MouseEvent) {
    e.preventDefault();
    e.stopPropagation();
    onCycleCardinality?.(rel.id);
  }

  return (
    <g
      onClick={() => onRelationshipClick?.(rel.id)}
      onContextMenu={handleContextMenu}
      className="cursor-pointer"
    >
      <rect
        x={boxX - 5} y={boxY - 5}
        width={BOX_WIDTH + 10} height={BOX_HEIGHT + 10}
        fill="transparent"
      />
      <rect
        x={boxX} y={boxY}
        width={BOX_WIDTH} height={BOX_HEIGHT}
        rx={6} ry={6}
        fill={colors.bg}
        stroke={selected ? "#ffffff" : colors.border}
        strokeWidth={selected ? 2 : 1}
        className="transition-all"
      />
      <text
        x={centerX} y={centerY - 6}
        textAnchor="middle"
        fill={colors.text}
        className="text-[11px] font-semibold"
        style={{ pointerEvents: "none" }}
      >
        {CARDINALITY_LABELS[rel.cardinality]}
      </text>
      <text
        x={centerX} y={centerY + 8}
        textAnchor="middle"
        fill="#94a3b8"
        className="text-[8px] font-mono"
        style={{ pointerEvents: "none" }}
      >
        {rel.sourceField} = {rel.targetField}
      </text>
    </g>
  );
}

interface ErdRelationshipEdgesProps {
  relationships: ErdRelationship[];
  nodes: ErdNode[];
  selectedRelationshipId?: string;
  onRelationshipClick?: (relId: string) => void;
  onCycleCardinality?: (relId: string) => void;
}

export function ErdRelationshipEdges({
  relationships,
  nodes,
  selectedRelationshipId,
  onRelationshipClick,
  onCycleCardinality,
}: ErdRelationshipEdgesProps) {
  if (relationships.length === 0 || nodes.length === 0) return null;

  // Calculate SVG bounds
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.position.x);
    minY = Math.min(minY, node.position.y);
    maxX = Math.max(maxX, node.position.x + ERD_CARD_WIDTH);
    maxY = Math.max(maxY, node.position.y + 200);
  }

  const padding = 80;
  const width = maxX - minX + padding * 2;
  const height = maxY - minY + padding * 2;

  const svgStyle = {
    left: minX - padding,
    top: minY - padding,
    width,
    height,
  };

  return (
    <>
      {/* Lines layer (behind cards) */}
      <svg
        className="absolute inset-0 pointer-events-none"
        style={{ ...svgStyle, zIndex: Z_INDEX.ERD_RELATIONSHIP_LINES }}
      >
        <g transform={`translate(${-minX + padding}, ${-minY + padding})`}>
          {relationships.map((rel) => (
            <SingleEdge
              key={`line-${rel.id}`}
              rel={rel}
              nodes={nodes}
              selected={selectedRelationshipId === rel.id}
              renderMode="lines"
            />
          ))}
        </g>
      </svg>

      {/* Labels layer (in front of cards) */}
      <svg
        className="absolute inset-0 pointer-events-none"
        style={{ ...svgStyle, zIndex: Z_INDEX.ERD_RELATIONSHIP_LABELS }}
      >
        <g
          transform={`translate(${-minX + padding}, ${-minY + padding})`}
          style={{ pointerEvents: "auto" }}
        >
          {relationships.map((rel) => (
            <SingleEdge
              key={`label-${rel.id}`}
              rel={rel}
              nodes={nodes}
              selected={selectedRelationshipId === rel.id}
              renderMode="labels"
              onRelationshipClick={onRelationshipClick}
              onCycleCardinality={onCycleCardinality}
            />
          ))}
        </g>
      </svg>
    </>
  );
}

"use client";

import { JoinConfig, CanvasTable, JoinType } from "../types";

interface JoinLineProps {
  join: JoinConfig;
  tables: CanvasTable[];
  onJoinClick?: (joinId: string) => void;
  selected?: boolean;
}

const JOIN_COLORS: Record<JoinType, string> = {
  INNER: "#3b82f6", // blue
  LEFT: "#22c55e", // green
  RIGHT: "#f59e0b", // amber
  FULL: "#8b5cf6", // purple
};

const CARD_WIDTH = 224; // w-56 = 14rem = 224px
const CARD_HEADER_HEIGHT = 40;

export function JoinLine({ join, tables, onJoinClick, selected }: JoinLineProps) {
  const leftTable = tables.find((t) => t.id === join.leftTableId);
  const rightTable = tables.find((t) => t.id === join.rightTableId);

  if (!leftTable || !rightTable) return null;

  // Calculate connection points (right side of left table, left side of right table)
  const leftX = leftTable.position.x + CARD_WIDTH;
  const leftY = leftTable.position.y + CARD_HEADER_HEIGHT;

  const rightX = rightTable.position.x;
  const rightY = rightTable.position.y + CARD_HEADER_HEIGHT;

  // If right table is to the left of left table, swap the connection points
  const swapped = rightX < leftX - CARD_WIDTH;
  const startX = swapped ? leftTable.position.x : leftX;
  const endX = swapped ? rightTable.position.x + CARD_WIDTH : rightX;

  // Create a curved path
  const midX = (startX + endX) / 2;
  const controlOffset = Math.min(80, Math.abs(endX - startX) / 3);

  const path = `M ${startX} ${leftY}
                C ${startX + controlOffset} ${leftY},
                  ${endX - controlOffset} ${rightY},
                  ${endX} ${rightY}`;

  const color = JOIN_COLORS[join.joinType];

  return (
    <g
      onClick={() => onJoinClick?.(join.id)}
      className="cursor-pointer"
      style={{ pointerEvents: "stroke" }}
    >
      {/* Invisible wider path for easier clicking */}
      <path
        d={path}
        fill="none"
        stroke="transparent"
        strokeWidth={20}
      />
      {/* Visible path */}
      <path
        d={path}
        fill="none"
        stroke={color}
        strokeWidth={selected ? 3 : 2}
        strokeDasharray={join.joinType === "FULL" ? "5,5" : undefined}
        className="transition-all"
      />
      {/* Join type label */}
      <text
        x={midX}
        y={(leftY + rightY) / 2 - 10}
        textAnchor="middle"
        className="text-[10px] fill-muted-foreground font-medium"
      >
        {join.joinType}
      </text>
      {/* Column names */}
      <text
        x={midX}
        y={(leftY + rightY) / 2 + 5}
        textAnchor="middle"
        className="text-[9px] fill-muted-foreground font-mono"
      >
        {join.leftColumn} = {join.rightColumn}
      </text>
      {/* Start dot */}
      <circle
        cx={startX}
        cy={leftY}
        r={4}
        fill={color}
      />
      {/* End dot */}
      <circle
        cx={endX}
        cy={rightY}
        r={4}
        fill={color}
      />
    </g>
  );
}

interface JoinLinesProps {
  joins: JoinConfig[];
  tables: CanvasTable[];
  selectedJoinId?: string;
  onJoinClick?: (joinId: string) => void;
}

export function JoinLines({ joins, tables, selectedJoinId, onJoinClick }: JoinLinesProps) {
  if (joins.length === 0 || tables.length === 0) return null;

  // Calculate SVG bounds
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity;

  for (const table of tables) {
    minX = Math.min(minX, table.position.x);
    minY = Math.min(minY, table.position.y);
    maxX = Math.max(maxX, table.position.x + CARD_WIDTH);
    maxY = Math.max(maxY, table.position.y + 200); // Approximate card height
  }

  const padding = 50;
  const width = maxX - minX + padding * 2;
  const height = maxY - minY + padding * 2;

  return (
    <svg
      className="absolute inset-0 pointer-events-none"
      style={{
        left: minX - padding,
        top: minY - padding,
        width,
        height,
      }}
    >
      <g transform={`translate(${-minX + padding}, ${-minY + padding})`}>
        {joins.map((join) => (
          <JoinLine
            key={join.id}
            join={join}
            tables={tables}
            onJoinClick={onJoinClick}
            selected={selectedJoinId === join.id}
          />
        ))}
      </g>
    </svg>
  );
}

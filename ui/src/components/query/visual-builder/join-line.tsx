"use client";

import { JoinConfig, CanvasTable, JoinType } from "../types";
import { Z_INDEX } from "@/lib/constants";

interface JoinLineProps {
  join: JoinConfig;
  tables: CanvasTable[];
  onJoinClick?: (joinId: string) => void;
  onJoinTypeToggle?: (joinId: string) => void;
  selected?: boolean;
  renderMode: "lines" | "boxes";
}

const JOIN_TYPE_LABELS: Record<JoinType, string> = {
  INNER: "INNER",
  LEFT: "LEFT",
  RIGHT: "RIGHT",
  FULL: "FULL",
};

const JOIN_TYPE_COLORS: Record<JoinType, { bg: string; border: string; text: string }> = {
  INNER: { bg: "#1e3a5f", border: "#3b82f6", text: "#93c5fd" },
  LEFT: { bg: "#14532d", border: "#22c55e", text: "#86efac" },
  RIGHT: { bg: "#451a03", border: "#f59e0b", text: "#fcd34d" },
  FULL: { bg: "#2e1065", border: "#8b5cf6", text: "#c4b5fd" },
};

const CARD_WIDTH = 224; // w-56 = 14rem = 224px
const CARD_HEADER_HEIGHT = 40;
const BOX_WIDTH = 90;
const BOX_HEIGHT = 50;

function JoinLine({ join, tables, onJoinClick, onJoinTypeToggle, selected, renderMode }: JoinLineProps) {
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
  const startY = leftY;
  const endX = swapped ? rightTable.position.x + CARD_WIDTH : rightX;
  const endY = rightY;

  // Calculate center point for the join box
  const centerX = (startX + endX) / 2;
  const centerY = (startY + endY) / 2;

  // Box position (centered on the midpoint)
  const boxX = centerX - BOX_WIDTH / 2;
  const boxY = centerY - BOX_HEIGHT / 2;

  // Line endpoints at box edges
  const boxLeftX = boxX;
  const boxRightX = boxX + BOX_WIDTH;
  const boxCenterY = centerY;

  const colors = JOIN_TYPE_COLORS[join.joinType];
  const strokeColor = "#ffffff";
  const strokeWidth = selected ? 2.5 : 1.5;

  // Render only lines
  if (renderMode === "lines") {
    return (
      <g>
        {/* Line from left table to box */}
        <line
          x1={startX}
          y1={startY}
          x2={boxLeftX}
          y2={boxCenterY}
          stroke={strokeColor}
          strokeWidth={strokeWidth}
          strokeOpacity={0.8}
        />

        {/* Line from box to right table */}
        <line
          x1={boxRightX}
          y1={boxCenterY}
          x2={endX}
          y2={endY}
          stroke={strokeColor}
          strokeWidth={strokeWidth}
          strokeOpacity={0.8}
        />

        {/* Connection dots at table edges */}
        <circle
          cx={startX}
          cy={startY}
          r={4}
          fill={strokeColor}
          fillOpacity={0.9}
        />
        <circle
          cx={endX}
          cy={endY}
          r={4}
          fill={strokeColor}
          fillOpacity={0.9}
        />
      </g>
    );
  }

  // Handle right-click to toggle join type
  function handleContextMenu(e: React.MouseEvent) {
    e.preventDefault();
    e.stopPropagation();
    onJoinTypeToggle?.(join.id);
  }

  // Render only boxes
  return (
    <g
      onClick={() => onJoinClick?.(join.id)}
      onContextMenu={handleContextMenu}
      className="cursor-pointer"
    >
      {/* Invisible wider area for easier clicking */}
      <rect
        x={boxX - 5}
        y={boxY - 5}
        width={BOX_WIDTH + 10}
        height={BOX_HEIGHT + 10}
        fill="transparent"
      />

      {/* Join details box */}
      <rect
        x={boxX}
        y={boxY}
        width={BOX_WIDTH}
        height={BOX_HEIGHT}
        rx={6}
        ry={6}
        fill={colors.bg}
        stroke={selected ? "#ffffff" : colors.border}
        strokeWidth={selected ? 2 : 1}
        className="transition-all"
      />

      {/* Join type label */}
      <text
        x={centerX}
        y={centerY - 8}
        textAnchor="middle"
        fill={colors.text}
        className="text-[11px] font-semibold"
        style={{ pointerEvents: "none" }}
      >
        {JOIN_TYPE_LABELS[join.joinType]} JOIN
      </text>

      {/* Column names */}
      <text
        x={centerX}
        y={centerY + 8}
        textAnchor="middle"
        fill="#94a3b8"
        className="text-[9px] font-mono"
        style={{ pointerEvents: "none" }}
      >
        {join.leftColumn}
      </text>
      <text
        x={centerX}
        y={centerY + 18}
        textAnchor="middle"
        fill="#64748b"
        className="text-[9px] font-mono"
        style={{ pointerEvents: "none" }}
      >
        = {join.rightColumn}
      </text>
    </g>
  );
}

interface JoinLinesProps {
  joins: JoinConfig[];
  tables: CanvasTable[];
  selectedJoinId?: string;
  onJoinClick?: (joinId: string) => void;
  onJoinTypeToggle?: (joinId: string) => void;
}

export function JoinLines({ joins, tables, selectedJoinId, onJoinClick, onJoinTypeToggle }: JoinLinesProps) {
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

  const padding = 80; // Increased padding for join boxes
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
      {/* Lines layer - behind table cards (z-index: 10) */}
      <svg
        className="absolute inset-0 pointer-events-none"
        style={{ ...svgStyle, zIndex: Z_INDEX.JOIN_LINES }}
      >
        <g transform={`translate(${-minX + padding}, ${-minY + padding})`}>
          {joins.map((join) => (
            <JoinLine
              key={`line-${join.id}`}
              join={join}
              tables={tables}
              selected={selectedJoinId === join.id}
              renderMode="lines"
            />
          ))}
        </g>
      </svg>

      {/* Boxes layer - in front of table cards (z-index: 30) */}
      <svg
        className="absolute inset-0 pointer-events-none"
        style={{ ...svgStyle, zIndex: Z_INDEX.JOIN_BOXES }}
      >
        <g
          transform={`translate(${-minX + padding}, ${-minY + padding})`}
          style={{ pointerEvents: "auto" }}
        >
          {joins.map((join) => (
            <JoinLine
              key={`box-${join.id}`}
              join={join}
              tables={tables}
              onJoinClick={onJoinClick}
              onJoinTypeToggle={onJoinTypeToggle}
              selected={selectedJoinId === join.id}
              renderMode="boxes"
            />
          ))}
        </g>
      </svg>
    </>
  );
}

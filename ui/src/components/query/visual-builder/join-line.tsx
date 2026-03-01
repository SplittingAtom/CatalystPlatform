"use client";

import { useMemo } from "react";
import { JoinConfig, CanvasTable, JoinType } from "../types";
import { Z_INDEX, TABLE_CARD } from "@/lib/constants";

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

const BOX_WIDTH = 90;
const BOX_HEIGHT = 50;

// Get the bounding rectangle of a table card
function getTableRect(table: CanvasTable): { x: number; y: number; w: number; h: number } {
  const h = TABLE_CARD.HEADER_HEIGHT + TABLE_CARD.SELECT_ALL_HEIGHT
    + (table.height ?? TABLE_CARD.DEFAULT_SCROLL_HEIGHT) + TABLE_CARD.FOOTER_HEIGHT;
  return { x: table.position.x, y: table.position.y, w: TABLE_CARD.WIDTH, h };
}

// Check if two rectangles overlap
function rectsOverlap(
  ax: number, ay: number, aw: number, ah: number,
  bx: number, by: number, bw: number, bh: number,
): boolean {
  return ax < bx + bw && ax + aw > bx && ay < by + bh && ay + ah > by;
}

interface ResolvedJoinBox {
  joinId: string;
  boxX: number;
  boxY: number;
  centerX: number;
  centerY: number;
  startX: number;
  startY: number;
  endX: number;
  endY: number;
}

// Resolve join box positions, shifting to avoid overlapping table cards and other boxes
function resolveJoinBoxPositions(joins: JoinConfig[], tables: CanvasTable[]): ResolvedJoinBox[] {
  const resolved: ResolvedJoinBox[] = [];
  const tableRects = tables.map(getTableRect);

  for (const join of joins) {
    const leftTable = tables.find((t) => t.id === join.leftTableId);
    const rightTable = tables.find((t) => t.id === join.rightTableId);
    if (!leftTable || !rightTable) continue;

    // Calculate connection points
    const leftX = leftTable.position.x + TABLE_CARD.WIDTH;
    const leftY = leftTable.position.y + TABLE_CARD.HEADER_HEIGHT;
    const rightX = rightTable.position.x;
    const rightY = rightTable.position.y + TABLE_CARD.HEADER_HEIGHT;

    const swapped = rightX < leftX - TABLE_CARD.WIDTH;
    const startX = swapped ? leftTable.position.x : leftX;
    const startY = leftY;
    const endX = swapped ? rightTable.position.x + TABLE_CARD.WIDTH : rightX;
    const endY = rightY;

    let boxCenterX = (startX + endX) / 2;
    let boxCenterY = (startY + endY) / 2;
    let boxX = boxCenterX - BOX_WIDTH / 2;
    let boxY = boxCenterY - BOX_HEIGHT / 2;

    // Shift box vertically if it overlaps any table card or other join box
    // Pattern: 0, +10, -10, +20, -20, +30, -30, ...
    const shiftStep = 10;
    const maxShifts = 40;
    let shifts = 0;

    while (shifts < maxShifts) {
      let overlaps = false;

      // Check against table card rects
      for (const tr of tableRects) {
        if (rectsOverlap(boxX, boxY, BOX_WIDTH, BOX_HEIGHT, tr.x, tr.y, tr.w, tr.h)) {
          overlaps = true;
          break;
        }
      }

      // Check against already-resolved join boxes
      if (!overlaps) {
        for (const prev of resolved) {
          if (rectsOverlap(boxX, boxY, BOX_WIDTH, BOX_HEIGHT, prev.boxX, prev.boxY, BOX_WIDTH, BOX_HEIGHT)) {
            overlaps = true;
            break;
          }
        }
      }

      if (!overlaps) break;

      // Symmetric alternation: +1, -1, +2, -2, ...
      shifts++;
      const magnitude = Math.ceil(shifts / 2) * shiftStep;
      const sign = shifts % 2 === 1 ? 1 : -1;
      boxCenterY = (startY + endY) / 2 + magnitude * sign;
      boxY = boxCenterY - BOX_HEIGHT / 2;
      boxX = boxCenterX - BOX_WIDTH / 2;
    }

    resolved.push({
      joinId: join.id,
      boxX,
      boxY,
      centerX: boxCenterX,
      centerY: boxCenterY,
      startX,
      startY,
      endX,
      endY,
    });
  }

  return resolved;
}

interface JoinLineProps {
  join: JoinConfig;
  box: ResolvedJoinBox;
  onJoinClick?: (joinId: string) => void;
  onJoinTypeToggle?: (joinId: string) => void;
  selected?: boolean;
  renderMode: "lines" | "boxes";
}

function JoinLine({ join, box, onJoinClick, onJoinTypeToggle, selected, renderMode }: JoinLineProps) {
  const { boxX, boxY, centerX, centerY, startX, startY, endX, endY } = box;

  const boxLeftX = boxX;
  const boxRightX = boxX + BOX_WIDTH;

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
          y2={centerY}
          stroke={strokeColor}
          strokeWidth={strokeWidth}
          strokeOpacity={0.8}
        />

        {/* Line from box to right table */}
        <line
          x1={boxRightX}
          y1={centerY}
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

  // Compute resolved box positions in a single pass
  const resolvedBoxes = useMemo(
    () => resolveJoinBoxPositions(joins, tables),
    [joins, tables]
  );

  // Calculate SVG bounds including resolved box positions
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity;

  for (const table of tables) {
    const rect = getTableRect(table);
    minX = Math.min(minX, table.position.x);
    minY = Math.min(minY, table.position.y);
    maxX = Math.max(maxX, table.position.x + rect.w);
    maxY = Math.max(maxY, table.position.y + rect.h);
  }

  // Include resolved box positions in bounds
  for (const box of resolvedBoxes) {
    minX = Math.min(minX, box.boxX);
    minY = Math.min(minY, box.boxY);
    maxX = Math.max(maxX, box.boxX + BOX_WIDTH);
    maxY = Math.max(maxY, box.boxY + BOX_HEIGHT);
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
      {/* Lines layer - behind table cards (z-index: 10) */}
      <svg
        className="absolute inset-0 pointer-events-none"
        style={{ ...svgStyle, zIndex: Z_INDEX.JOIN_LINES }}
      >
        <g transform={`translate(${-minX + padding}, ${-minY + padding})`}>
          {resolvedBoxes.map((box) => {
            const join = joins.find((j) => j.id === box.joinId);
            if (!join) return null;
            return (
              <JoinLine
                key={`line-${join.id}`}
                join={join}
                box={box}
                selected={selectedJoinId === join.id}
                renderMode="lines"
              />
            );
          })}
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
          {resolvedBoxes.map((box) => {
            const join = joins.find((j) => j.id === box.joinId);
            if (!join) return null;
            return (
              <JoinLine
                key={`box-${join.id}`}
                join={join}
                box={box}
                onJoinClick={onJoinClick}
                onJoinTypeToggle={onJoinTypeToggle}
                selected={selectedJoinId === join.id}
                renderMode="boxes"
              />
            );
          })}
        </g>
      </svg>
    </>
  );
}

"use client";

/**
 * Node Connection
 * SVG arrow connecting sequential nodes
 */

import { ArrowDown } from "lucide-react";

interface NodeConnectionProps {
  disabled?: boolean;
}

export function NodeConnection({ disabled }: NodeConnectionProps) {
  return (
    <div className="flex justify-center py-1">
      <div
        className={`
          flex flex-col items-center
          ${disabled ? "opacity-30" : "opacity-60"}
        `}
      >
        {/* Vertical line */}
        <div className="w-0.5 h-3 bg-border" />
        {/* Arrow */}
        <ArrowDown className="h-4 w-4 text-muted-foreground -my-0.5" />
        {/* Vertical line */}
        <div className="w-0.5 h-3 bg-border" />
      </div>
    </div>
  );
}

/**
 * Drop Zone
 * Indicates where a new operation can be inserted
 */
interface DropZoneProps {
  isOver?: boolean;
  onClick?: () => void;
}

export function DropZone({ isOver, onClick }: DropZoneProps) {
  return (
    <div
      className={`
        flex justify-center py-2
        transition-all duration-200
        ${isOver ? "py-4" : ""}
      `}
      onClick={onClick}
    >
      <div
        className={`
          flex items-center justify-center
          w-full max-w-[200px] h-8
          border-2 border-dashed rounded-md
          transition-all
          ${isOver
            ? "border-primary bg-primary/10"
            : "border-transparent hover:border-muted-foreground/25"
          }
        `}
      >
        {isOver && (
          <span className="text-xs text-primary font-medium">Drop here</span>
        )}
      </div>
    </div>
  );
}

/**
 * Source Node
 * Visual representation of the data source
 */
interface SourceNodeProps {
  tableName: string | null;
  rowCount: number;
  columnCount: number;
}

export function SourceNode({ tableName, rowCount, columnCount }: SourceNodeProps) {
  if (!tableName) {
    return (
      <div className="flex justify-center p-3">
        <div className="px-4 py-3 rounded-lg border-2 border-dashed border-muted-foreground/25 text-center">
          <p className="text-sm text-muted-foreground">
            Select a source table to begin
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex justify-center p-3">
      <div className="px-4 py-3 rounded-lg bg-primary/10 border border-primary/30">
        <div className="text-sm font-medium text-primary truncate max-w-[200px]">
          {tableName}
        </div>
        <div className="text-xs text-muted-foreground mt-0.5">
          {rowCount.toLocaleString()} rows, {columnCount} columns
        </div>
      </div>
    </div>
  );
}

/**
 * Output Node
 * Visual representation of the pipeline output
 */
interface OutputNodeProps {
  rowCount: number;
  columnCount: number;
  hasOperations: boolean;
}

export function OutputNode({ rowCount, columnCount, hasOperations }: OutputNodeProps) {
  if (!hasOperations) {
    return null;
  }

  return (
    <div className="flex justify-center p-3">
      <div className="px-4 py-3 rounded-lg bg-green-500/10 border border-green-500/30">
        <div className="text-sm font-medium text-green-600 dark:text-green-400">
          Output
        </div>
        <div className="text-xs text-muted-foreground mt-0.5">
          {rowCount.toLocaleString()} rows, {columnCount} columns
        </div>
      </div>
    </div>
  );
}

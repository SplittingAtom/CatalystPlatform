"use client";

import type { ReactNode } from "react";
import { cn } from "./lib/cn";

export interface DataTableColumn<T> {
  key: string;
  header: ReactNode;
  /** Cell renderer; defaults to reading `row[key]`. */
  cell?: (row: T) => ReactNode;
  className?: string;
  align?: "left" | "center" | "right";
}

export interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  /** Rendered instead of the body when there are no rows. */
  empty?: ReactNode;
  className?: string;
}

const ALIGN_CLASSES = { left: "text-left", center: "text-center", right: "text-right" };

function defaultCell<T>(row: T, key: string): ReactNode {
  const value = (row as Record<string, unknown>)[key];
  return value === null || value === undefined ? "" : String(value);
}

export function DataTable<T>({ columns, rows, rowKey, onRowClick, empty, className }: DataTableProps<T>) {
  if (rows.length === 0 && empty) {
    return <div className={className}>{empty}</div>;
  }
  return (
    <div className={cn("rounded-lg border overflow-auto", className)}>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b bg-muted/50">
            {columns.map((column) => (
              <th
                key={column.key}
                className={cn(
                  "px-3 py-2 font-medium text-muted-foreground",
                  ALIGN_CLASSES[column.align ?? "left"],
                  column.className
                )}
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={rowKey(row)}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              className={cn(
                "border-b last:border-b-0 transition-colors",
                onRowClick && "cursor-pointer hover:bg-secondary/50"
              )}
            >
              {columns.map((column) => (
                <td
                  key={column.key}
                  className={cn("px-3 py-2", ALIGN_CLASSES[column.align ?? "left"], column.className)}
                >
                  {column.cell ? column.cell(row) : defaultCell(row, column.key)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

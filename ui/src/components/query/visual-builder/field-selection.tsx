"use client";

import { X, ListChecks } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea, ScrollBar } from "@/components/ui/scroll-area";
import { CanvasTable, SelectedColumn } from "../types";

interface FieldSelectionProps {
  tables: CanvasTable[];
  selectedColumns: SelectedColumn[];
  onRemoveColumn: (tableId: string, column: string) => void;
  onClearAll: () => void;
}

export function FieldSelection({
  tables,
  selectedColumns,
  onRemoveColumn,
  onClearAll,
}: FieldSelectionProps) {
  if (selectedColumns.length === 0) {
    return (
      <div className="flex items-center gap-2 px-3 py-2 text-xs text-muted-foreground bg-muted/30 rounded-lg">
        <ListChecks className="h-4 w-4" />
        <span>No columns selected - query will use SELECT *</span>
      </div>
    );
  }

  const tableMap = new Map(tables.map((t) => [t.id, t]));

  // Group columns by table for display
  const columnsByTable = selectedColumns.reduce((acc, col) => {
    const table = tableMap.get(col.tableId);
    if (!table) return acc;
    const key = table.schema.table;
    if (!acc[key]) {
      acc[key] = [];
    }
    acc[key].push({ ...col, tableName: table.schema.table });
    return acc;
  }, {} as Record<string, (SelectedColumn & { tableName: string })[]>);

  return (
    <div className="px-3 py-2 bg-muted/30 rounded-lg">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-2">
          <ListChecks className="h-4 w-4 text-muted-foreground" />
          <span className="text-xs font-medium">
            Selected Fields ({selectedColumns.length})
          </span>
        </div>
        <Button
          variant="ghost"
          size="sm"
          className="h-6 text-xs text-muted-foreground hover:text-destructive"
          onClick={onClearAll}
        >
          Clear all
        </Button>
      </div>
      <ScrollArea className="w-full whitespace-nowrap">
        <div className="flex gap-1.5 pb-2">
          {selectedColumns.map((col) => {
            const table = tableMap.get(col.tableId);
            if (!table) return null;
            return (
              <Badge
                key={`${col.tableId}-${col.column}`}
                variant="secondary"
                className="flex items-center gap-1 pl-2 pr-1 py-0.5 text-xs font-mono"
              >
                <span className="text-muted-foreground">{table.schema.table}.</span>
                <span>{col.column}</span>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-4 w-4 ml-1 hover:bg-destructive/20"
                  onClick={() => onRemoveColumn(col.tableId, col.column)}
                  aria-label={`Remove ${col.column} column`}
                >
                  <X className="h-3 w-3" />
                </Button>
              </Badge>
            );
          })}
        </div>
        <ScrollBar orientation="horizontal" />
      </ScrollArea>
    </div>
  );
}

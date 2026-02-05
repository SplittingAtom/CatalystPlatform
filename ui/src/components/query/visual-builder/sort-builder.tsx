"use client";

import { useState, useMemo } from "react";
import { Plus, X, ArrowUpDown, ArrowUp, ArrowDown, GripVertical } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { CanvasTable, SortConfig } from "../types";

interface SortBuilderProps {
  tables: CanvasTable[];
  sorts: SortConfig[];
  onChange: (sorts: SortConfig[]) => void;
}

function generateId(): string {
  return `sort-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
}

export function SortBuilder({ tables, sorts, onChange }: SortBuilderProps) {
  const [expanded, setExpanded] = useState(sorts.length > 0);

  // Collect all columns from all tables
  const allColumns = useMemo(() => {
    const columns: { tableId: string; tableName: string; column: string; type: string }[] = [];
    for (const table of tables) {
      for (const col of table.schema.columns) {
        columns.push({
          tableId: table.id,
          tableName: table.schema.table,
          column: col.name,
          type: col.type,
        });
      }
    }
    return columns;
  }, [tables]);

  function handleAddSort() {
    if (allColumns.length === 0) return;

    const firstCol = allColumns[0];

    const newSort: SortConfig = {
      id: generateId(),
      tableId: firstCol.tableId,
      column: firstCol.column,
      direction: "ASC",
    };

    onChange([...sorts, newSort]);

    if (!expanded) setExpanded(true);
  }

  function handleRemoveSort(sortId: string) {
    onChange(sorts.filter((s) => s.id !== sortId));
  }

  function handleUpdateSort(sortId: string, updates: Partial<SortConfig>) {
    onChange(
      sorts.map((s) => (s.id === sortId ? { ...s, ...updates } : s))
    );
  }

  function handleColumnChange(sortId: string, columnKey: string) {
    const [tableId, column] = columnKey.split("::");
    handleUpdateSort(sortId, { tableId, column });
  }

  function handleToggleDirection(sortId: string) {
    const sort = sorts.find((s) => s.id === sortId);
    if (!sort) return;
    handleUpdateSort(sortId, {
      direction: sort.direction === "ASC" ? "DESC" : "ASC",
    });
  }

  // Move sort up in priority
  function handleMoveUp(index: number) {
    if (index === 0) return;
    const newSorts = [...sorts];
    [newSorts[index - 1], newSorts[index]] = [newSorts[index], newSorts[index - 1]];
    onChange(newSorts);
  }

  // Move sort down in priority
  function handleMoveDown(index: number) {
    if (index === sorts.length - 1) return;
    const newSorts = [...sorts];
    [newSorts[index], newSorts[index + 1]] = [newSorts[index + 1], newSorts[index]];
    onChange(newSorts);
  }

  if (tables.length === 0) {
    return null;
  }

  return (
    <Card className="border-dashed">
      <CardHeader className="py-2 px-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-xs flex items-center gap-2">
            <ArrowUpDown className="h-3.5 w-3.5" />
            Sort (ORDER BY)
            {sorts.length > 0 && (
              <Badge variant="secondary" className="text-[10px]">
                {sorts.length}
              </Badge>
            )}
          </CardTitle>
          <Button
            variant="outline"
            size="sm"
            className="h-6 text-xs"
            onClick={handleAddSort}
            disabled={allColumns.length === 0}
          >
            <Plus className="h-3 w-3 mr-1" />
            Add Sort
          </Button>
        </div>
      </CardHeader>
      {expanded && sorts.length > 0 && (
        <CardContent className="py-2 px-3">
          <div className="space-y-2">
            {sorts.map((sort, index) => (
              <div key={sort.id} className="flex items-center gap-2">
                {/* Priority controls */}
                {sorts.length > 1 && (
                  <div className="flex flex-col">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-4 w-4"
                      onClick={() => handleMoveUp(index)}
                      disabled={index === 0}
                      aria-label="Move sort up"
                    >
                      <ArrowUp className="h-2 w-2" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-4 w-4"
                      onClick={() => handleMoveDown(index)}
                      disabled={index === sorts.length - 1}
                      aria-label="Move sort down"
                    >
                      <ArrowDown className="h-2 w-2" />
                    </Button>
                  </div>
                )}

                {/* Priority badge */}
                <Badge variant="outline" className="text-[10px] w-6 justify-center">
                  {index + 1}
                </Badge>

                {/* Column selector */}
                <Select
                  value={`${sort.tableId}::${sort.column}`}
                  onValueChange={(val) => handleColumnChange(sort.id, val)}
                >
                  <SelectTrigger className="h-7 text-xs w-40">
                    <SelectValue placeholder="Select column" />
                  </SelectTrigger>
                  <SelectContent>
                    {allColumns.map((col) => (
                      <SelectItem
                        key={`${col.tableId}::${col.column}`}
                        value={`${col.tableId}::${col.column}`}
                      >
                        <span className="text-muted-foreground">{col.tableName}.</span>
                        {col.column}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>

                {/* Direction toggle */}
                <Button
                  variant={sort.direction === "ASC" ? "outline" : "secondary"}
                  size="sm"
                  className="h-7 text-xs gap-1 w-20"
                  onClick={() => handleToggleDirection(sort.id)}
                >
                  {sort.direction === "ASC" ? (
                    <>
                      <ArrowUp className="h-3 w-3" />
                      ASC
                    </>
                  ) : (
                    <>
                      <ArrowDown className="h-3 w-3" />
                      DESC
                    </>
                  )}
                </Button>

                {/* Remove button */}
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6 text-muted-foreground hover:text-destructive"
                  onClick={() => handleRemoveSort(sort.id)}
                  aria-label="Remove sort"
                >
                  <X className="h-3 w-3" />
                </Button>
              </div>
            ))}
          </div>
        </CardContent>
      )}
    </Card>
  );
}

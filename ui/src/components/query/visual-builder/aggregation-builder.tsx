"use client";

import { useState, useMemo } from "react";
import { Plus, X, Calculator, Layers } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  CanvasTable,
  AggregationConfig,
  AggregateColumn,
  AggregateFunction,
  SelectedColumn,
} from "../types";

interface AggregationBuilderProps {
  tables: CanvasTable[];
  aggregation: AggregationConfig;
  onChange: (aggregation: AggregationConfig) => void;
}

const AGGREGATE_FUNCTIONS: { value: AggregateFunction; label: string; numericOnly: boolean }[] = [
  { value: "COUNT", label: "COUNT", numericOnly: false },
  { value: "COUNT_DISTINCT", label: "COUNT DISTINCT", numericOnly: false },
  { value: "SUM", label: "SUM", numericOnly: true },
  { value: "AVG", label: "AVG", numericOnly: true },
  { value: "MIN", label: "MIN", numericOnly: false },
  { value: "MAX", label: "MAX", numericOnly: false },
];

function isNumericType(type: string): boolean {
  const lowerType = type.toLowerCase();
  return (
    lowerType.includes("int") ||
    lowerType.includes("long") ||
    lowerType.includes("float") ||
    lowerType.includes("double") ||
    lowerType.includes("decimal") ||
    lowerType.includes("number") ||
    lowerType.includes("numeric")
  );
}

function generateId(): string {
  return `agg-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
}

export function AggregationBuilder({
  tables,
  aggregation,
  onChange,
}: AggregationBuilderProps) {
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

  function handleToggleEnabled(enabled: boolean) {
    onChange({ ...aggregation, enabled });
  }

  function handleAddGroupByColumn() {
    if (allColumns.length === 0) return;

    const firstCol = allColumns[0];
    const newGroupBy: SelectedColumn = {
      tableId: firstCol.tableId,
      column: firstCol.column,
    };

    onChange({
      ...aggregation,
      groupByColumns: [...aggregation.groupByColumns, newGroupBy],
    });
  }

  function handleRemoveGroupByColumn(index: number) {
    onChange({
      ...aggregation,
      groupByColumns: aggregation.groupByColumns.filter((_, i) => i !== index),
    });
  }

  function handleUpdateGroupByColumn(index: number, columnKey: string) {
    const [tableId, column] = columnKey.split("::");
    const newGroupBy = [...aggregation.groupByColumns];
    newGroupBy[index] = { tableId, column };
    onChange({ ...aggregation, groupByColumns: newGroupBy });
  }

  function handleAddAggregate() {
    if (allColumns.length === 0) return;

    const firstCol = allColumns[0];
    const newAggregate: AggregateColumn = {
      id: generateId(),
      tableId: firstCol.tableId,
      column: firstCol.column,
      function: "COUNT",
    };

    onChange({
      ...aggregation,
      aggregates: [...aggregation.aggregates, newAggregate],
    });
  }

  function handleRemoveAggregate(aggId: string) {
    onChange({
      ...aggregation,
      aggregates: aggregation.aggregates.filter((a) => a.id !== aggId),
    });
  }

  function handleUpdateAggregate(aggId: string, updates: Partial<AggregateColumn>) {
    onChange({
      ...aggregation,
      aggregates: aggregation.aggregates.map((a) =>
        a.id === aggId ? { ...a, ...updates } : a
      ),
    });
  }

  function handleAggColumnChange(aggId: string, columnKey: string) {
    const [tableId, column] = columnKey.split("::");
    handleUpdateAggregate(aggId, { tableId, column });
  }

  if (tables.length === 0) {
    return null;
  }

  return (
    <Card className="border-dashed">
      <CardHeader className="py-2 px-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-xs flex items-center gap-2">
            <Calculator className="h-3.5 w-3.5" />
            Aggregation (GROUP BY)
            {aggregation.enabled && (
              <Badge variant="secondary" className="text-[10px]">
                Active
              </Badge>
            )}
          </CardTitle>
          <div className="flex items-center gap-2">
            <Label htmlFor="agg-toggle" className="text-xs text-muted-foreground">
              Enable
            </Label>
            <Switch
              id="agg-toggle"
              checked={aggregation.enabled}
              onCheckedChange={handleToggleEnabled}
            />
          </div>
        </div>
      </CardHeader>
      {aggregation.enabled && (
        <CardContent className="py-2 px-3 space-y-4">
          {/* Group By Columns */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <Label className="text-xs flex items-center gap-1">
                <Layers className="h-3 w-3" />
                Group By
              </Label>
              <Button
                variant="outline"
                size="sm"
                className="h-6 text-xs"
                onClick={handleAddGroupByColumn}
                disabled={allColumns.length === 0}
              >
                <Plus className="h-3 w-3 mr-1" />
                Add Column
              </Button>
            </div>
            {aggregation.groupByColumns.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                No group by columns - aggregates will compute over all rows
              </p>
            ) : (
              <div className="space-y-1">
                {aggregation.groupByColumns.map((col, index) => (
                  <div key={index} className="flex items-center gap-2">
                    <Select
                      value={`${col.tableId}::${col.column}`}
                      onValueChange={(val) => handleUpdateGroupByColumn(index, val)}
                    >
                      <SelectTrigger className="h-7 text-xs flex-1">
                        <SelectValue placeholder="Select column" />
                      </SelectTrigger>
                      <SelectContent>
                        {allColumns.map((c) => (
                          <SelectItem
                            key={`${c.tableId}::${c.column}`}
                            value={`${c.tableId}::${c.column}`}
                          >
                            <span className="text-muted-foreground">{c.tableName}.</span>
                            {c.column}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6 text-muted-foreground hover:text-destructive"
                      onClick={() => handleRemoveGroupByColumn(index)}
                      aria-label="Remove group by column"
                    >
                      <X className="h-3 w-3" />
                    </Button>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Aggregate Functions */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <Label className="text-xs flex items-center gap-1">
                <Calculator className="h-3 w-3" />
                Measures
              </Label>
              <Button
                variant="outline"
                size="sm"
                className="h-6 text-xs"
                onClick={handleAddAggregate}
                disabled={allColumns.length === 0}
              >
                <Plus className="h-3 w-3 mr-1" />
                Add Measure
              </Button>
            </div>
            {aggregation.aggregates.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                Add measures (COUNT, SUM, AVG, etc.) to aggregate data
              </p>
            ) : (
              <div className="space-y-2">
                {aggregation.aggregates.map((agg) => {
                  const colInfo = allColumns.find(
                    (c) => c.tableId === agg.tableId && c.column === agg.column
                  );
                  const isNumeric = colInfo ? isNumericType(colInfo.type) : true;
                  const availableFunctions = AGGREGATE_FUNCTIONS.filter(
                    (f) => !f.numericOnly || isNumeric
                  );

                  return (
                    <div key={agg.id} className="flex items-center gap-2">
                      {/* Function selector */}
                      <Select
                        value={agg.function}
                        onValueChange={(val) =>
                          handleUpdateAggregate(agg.id, {
                            function: val as AggregateFunction,
                          })
                        }
                      >
                        <SelectTrigger className="h-7 text-xs w-32">
                          <SelectValue placeholder="Function" />
                        </SelectTrigger>
                        <SelectContent>
                          {availableFunctions.map((f) => (
                            <SelectItem key={f.value} value={f.value}>
                              {f.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>

                      {/* Column selector */}
                      <Select
                        value={`${agg.tableId}::${agg.column}`}
                        onValueChange={(val) => handleAggColumnChange(agg.id, val)}
                      >
                        <SelectTrigger className="h-7 text-xs w-36">
                          <SelectValue placeholder="Select column" />
                        </SelectTrigger>
                        <SelectContent>
                          {allColumns.map((c) => (
                            <SelectItem
                              key={`${c.tableId}::${c.column}`}
                              value={`${c.tableId}::${c.column}`}
                            >
                              <span className="text-muted-foreground">{c.tableName}.</span>
                              {c.column}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>

                      {/* Alias input */}
                      <Input
                        placeholder="Alias"
                        value={agg.alias || ""}
                        onChange={(e) =>
                          handleUpdateAggregate(agg.id, { alias: e.target.value || undefined })
                        }
                        className="h-7 text-xs w-24"
                      />

                      {/* Remove button */}
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-6 w-6 text-muted-foreground hover:text-destructive"
                        onClick={() => handleRemoveAggregate(agg.id)}
                        aria-label="Remove aggregate"
                      >
                        <X className="h-3 w-3" />
                      </Button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </CardContent>
      )}
    </Card>
  );
}

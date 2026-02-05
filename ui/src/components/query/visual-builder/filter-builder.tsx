"use client";

import { useState, useMemo } from "react";
import { Plus, X, Filter, ToggleLeft, ToggleRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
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
  FilterGroup,
  FilterCondition,
  FilterOperator,
  FilterLogic,
} from "../types";

interface FilterBuilderProps {
  tables: CanvasTable[];
  filters: FilterGroup;
  onChange: (filters: FilterGroup) => void;
}

// Operator labels and types
const OPERATORS: Record<FilterOperator, { label: string; types: string[] }> = {
  eq: { label: "=", types: ["string", "number", "date", "boolean"] },
  ne: { label: "!=", types: ["string", "number", "date", "boolean"] },
  gt: { label: ">", types: ["number", "date"] },
  gte: { label: ">=", types: ["number", "date"] },
  lt: { label: "<", types: ["number", "date"] },
  lte: { label: "<=", types: ["number", "date"] },
  contains: { label: "contains", types: ["string"] },
  not_contains: { label: "not contains", types: ["string"] },
  starts_with: { label: "starts with", types: ["string"] },
  ends_with: { label: "ends with", types: ["string"] },
  is_null: { label: "is null", types: ["string", "number", "date", "boolean"] },
  is_not_null: { label: "is not null", types: ["string", "number", "date", "boolean"] },
  in: { label: "in", types: ["string", "number"] },
  not_in: { label: "not in", types: ["string", "number"] },
  between: { label: "between", types: ["number", "date"] },
};

// Map Iceberg types to simple types for operator filtering
function getSimpleType(icebergType: string): string {
  const lowerType = icebergType.toLowerCase();
  if (lowerType.includes("string") || lowerType.includes("varchar") || lowerType.includes("char") || lowerType.includes("text")) {
    return "string";
  }
  if (lowerType.includes("int") || lowerType.includes("long") || lowerType.includes("float") || lowerType.includes("double") || lowerType.includes("decimal") || lowerType.includes("number")) {
    return "number";
  }
  if (lowerType.includes("timestamp") || lowerType.includes("date")) {
    return "date";
  }
  if (lowerType.includes("bool")) {
    return "boolean";
  }
  return "string"; // default
}

// Get available operators for a column type
function getOperatorsForType(type: string): FilterOperator[] {
  const simpleType = getSimpleType(type);
  return (Object.entries(OPERATORS) as [FilterOperator, { label: string; types: string[] }][])
    .filter(([, config]) => config.types.includes(simpleType))
    .map(([op]) => op);
}

function generateId(): string {
  return `filter-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
}

export function FilterBuilder({ tables, filters, onChange }: FilterBuilderProps) {
  const [expanded, setExpanded] = useState(filters.conditions.length > 0);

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

  function handleAddCondition() {
    if (allColumns.length === 0) return;

    const firstCol = allColumns[0];
    const availableOps = getOperatorsForType(firstCol.type);

    const newCondition: FilterCondition = {
      id: generateId(),
      tableId: firstCol.tableId,
      column: firstCol.column,
      operator: availableOps[0] || "eq",
      value: "",
    };

    onChange({
      ...filters,
      conditions: [...filters.conditions, newCondition],
    });

    if (!expanded) setExpanded(true);
  }

  function handleRemoveCondition(conditionId: string) {
    onChange({
      ...filters,
      conditions: filters.conditions.filter((c) => c.id !== conditionId),
    });
  }

  function handleUpdateCondition(conditionId: string, updates: Partial<FilterCondition>) {
    onChange({
      ...filters,
      conditions: filters.conditions.map((c) =>
        c.id === conditionId ? { ...c, ...updates } : c
      ),
    });
  }

  function handleToggleLogic() {
    onChange({
      ...filters,
      logic: filters.logic === "AND" ? "OR" : "AND",
    });
  }

  function handleColumnChange(conditionId: string, columnKey: string) {
    const [tableId, column] = columnKey.split("::");
    const colInfo = allColumns.find((c) => c.tableId === tableId && c.column === column);
    if (!colInfo) return;

    const condition = filters.conditions.find((c) => c.id === conditionId);
    if (!condition) return;

    const availableOps = getOperatorsForType(colInfo.type);
    const currentOpValid = availableOps.includes(condition.operator);

    handleUpdateCondition(conditionId, {
      tableId,
      column,
      operator: currentOpValid ? condition.operator : availableOps[0],
      value: "",
      value2: undefined,
    });
  }

  if (tables.length === 0) {
    return null;
  }

  return (
    <Card className="border-dashed">
      <CardHeader className="py-2 px-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-xs flex items-center gap-2">
            <Filter className="h-3.5 w-3.5" />
            Filters (WHERE)
            {filters.conditions.length > 0 && (
              <Badge variant="secondary" className="text-[10px]">
                {filters.conditions.length}
              </Badge>
            )}
          </CardTitle>
          <div className="flex items-center gap-2">
            {filters.conditions.length > 1 && (
              <Button
                variant="ghost"
                size="sm"
                className="h-6 text-xs gap-1"
                onClick={handleToggleLogic}
              >
                {filters.logic === "AND" ? (
                  <ToggleLeft className="h-3 w-3" />
                ) : (
                  <ToggleRight className="h-3 w-3" />
                )}
                {filters.logic}
              </Button>
            )}
            <Button
              variant="outline"
              size="sm"
              className="h-6 text-xs"
              onClick={handleAddCondition}
              disabled={allColumns.length === 0}
            >
              <Plus className="h-3 w-3 mr-1" />
              Add Filter
            </Button>
          </div>
        </div>
      </CardHeader>
      {expanded && filters.conditions.length > 0 && (
        <CardContent className="py-2 px-3">
          <div className="space-y-2">
            {filters.conditions.map((condition, index) => {
              const colInfo = allColumns.find(
                (c) => c.tableId === condition.tableId && c.column === condition.column
              );
              const availableOps = colInfo
                ? getOperatorsForType(colInfo.type)
                : Object.keys(OPERATORS) as FilterOperator[];
              const needsValue = !["is_null", "is_not_null"].includes(condition.operator);
              const needsTwoValues = condition.operator === "between";

              return (
                <div key={condition.id} className="flex items-center gap-2">
                  {/* Logic indicator for multi-condition */}
                  {index > 0 && (
                    <Badge variant="outline" className="text-[10px] w-10 justify-center">
                      {filters.logic}
                    </Badge>
                  )}
                  {index === 0 && filters.conditions.length > 1 && (
                    <div className="w-10" /> // Spacer
                  )}

                  {/* Column selector */}
                  <Select
                    value={`${condition.tableId}::${condition.column}`}
                    onValueChange={(val) => handleColumnChange(condition.id, val)}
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

                  {/* Operator selector */}
                  <Select
                    value={condition.operator}
                    onValueChange={(val) =>
                      handleUpdateCondition(condition.id, {
                        operator: val as FilterOperator,
                        value: ["is_null", "is_not_null"].includes(val) ? null : condition.value,
                        value2: val === "between" ? condition.value2 : undefined,
                      })
                    }
                  >
                    <SelectTrigger className="h-7 text-xs w-28">
                      <SelectValue placeholder="Op" />
                    </SelectTrigger>
                    <SelectContent>
                      {availableOps.map((op) => (
                        <SelectItem key={op} value={op}>
                          {OPERATORS[op].label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>

                  {/* Value input(s) */}
                  {needsValue && (
                    <>
                      <Input
                        type={
                          colInfo && getSimpleType(colInfo.type) === "number"
                            ? "number"
                            : "text"
                        }
                        placeholder={
                          condition.operator === "in" || condition.operator === "not_in"
                            ? "val1, val2, ..."
                            : "Value"
                        }
                        value={String(condition.value ?? "")}
                        onChange={(e) =>
                          handleUpdateCondition(condition.id, { value: e.target.value })
                        }
                        className="h-7 text-xs w-32"
                      />
                      {needsTwoValues && (
                        <>
                          <span className="text-xs text-muted-foreground">and</span>
                          <Input
                            type={
                              colInfo && getSimpleType(colInfo.type) === "number"
                                ? "number"
                                : "text"
                            }
                            placeholder="Value 2"
                            value={String(condition.value2 ?? "")}
                            onChange={(e) =>
                              handleUpdateCondition(condition.id, { value2: e.target.value })
                            }
                            className="h-7 text-xs w-32"
                          />
                        </>
                      )}
                    </>
                  )}

                  {/* Remove button */}
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6 text-muted-foreground hover:text-destructive"
                    onClick={() => handleRemoveCondition(condition.id)}
                    aria-label="Remove filter condition"
                  >
                    <X className="h-3 w-3" />
                  </Button>
                </div>
              );
            })}
          </div>
        </CardContent>
      )}
    </Card>
  );
}

// Helper function to generate WHERE clause SQL
export function generateWhereClause(
  filters: FilterGroup,
  tables: CanvasTable[]
): string {
  if (filters.conditions.length === 0) return "";

  const tableMap = new Map(tables.map((t) => [t.id, t]));

  const clauses = filters.conditions
    .map((cond) => {
      const table = tableMap.get(cond.tableId);
      if (!table) return null;

      const columnRef = `${table.schema.sqlName}.${cond.column}`;

      switch (cond.operator) {
        case "eq":
          return `${columnRef} = ${formatValue(cond.value)}`;
        case "ne":
          return `${columnRef} != ${formatValue(cond.value)}`;
        case "gt":
          return `${columnRef} > ${formatValue(cond.value)}`;
        case "gte":
          return `${columnRef} >= ${formatValue(cond.value)}`;
        case "lt":
          return `${columnRef} < ${formatValue(cond.value)}`;
        case "lte":
          return `${columnRef} <= ${formatValue(cond.value)}`;
        case "contains":
          return `${columnRef} LIKE ${formatValue(`%${cond.value}%`)}`;
        case "not_contains":
          return `${columnRef} NOT LIKE ${formatValue(`%${cond.value}%`)}`;
        case "starts_with":
          return `${columnRef} LIKE ${formatValue(`${cond.value}%`)}`;
        case "ends_with":
          return `${columnRef} LIKE ${formatValue(`%${cond.value}`)}`;
        case "is_null":
          return `${columnRef} IS NULL`;
        case "is_not_null":
          return `${columnRef} IS NOT NULL`;
        case "in": {
          const values = String(cond.value)
            .split(",")
            .map((v) => formatValue(v.trim()));
          return `${columnRef} IN (${values.join(", ")})`;
        }
        case "not_in": {
          const values = String(cond.value)
            .split(",")
            .map((v) => formatValue(v.trim()));
          return `${columnRef} NOT IN (${values.join(", ")})`;
        }
        case "between":
          return `${columnRef} BETWEEN ${formatValue(cond.value)} AND ${formatValue(cond.value2)}`;
        default:
          return null;
      }
    })
    .filter(Boolean);

  if (clauses.length === 0) return "";

  return `WHERE ${clauses.join(`\n  ${filters.logic} `)}`;
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "number") return String(value);
  if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
  // Escape single quotes and wrap in quotes
  return `'${String(value).replace(/'/g, "''")}'`;
}

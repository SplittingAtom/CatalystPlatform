"use client";

/**
 * Filter Form
 * Configuration form for filter operation
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { FilterOperator } from "../types";

interface FilterFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const OPERATORS: { value: FilterOperator; label: string; needsValue: boolean; needsValue2: boolean }[] = [
  { value: "eq", label: "equals (=)", needsValue: true, needsValue2: false },
  { value: "ne", label: "not equals (!=)", needsValue: true, needsValue2: false },
  { value: "gt", label: "greater than (>)", needsValue: true, needsValue2: false },
  { value: "gte", label: "greater or equal (>=)", needsValue: true, needsValue2: false },
  { value: "lt", label: "less than (<)", needsValue: true, needsValue2: false },
  { value: "lte", label: "less or equal (<=)", needsValue: true, needsValue2: false },
  { value: "contains", label: "contains", needsValue: true, needsValue2: false },
  { value: "not_contains", label: "not contains", needsValue: true, needsValue2: false },
  { value: "starts_with", label: "starts with", needsValue: true, needsValue2: false },
  { value: "ends_with", label: "ends with", needsValue: true, needsValue2: false },
  { value: "in", label: "in (comma-separated)", needsValue: true, needsValue2: false },
  { value: "not_in", label: "not in", needsValue: true, needsValue2: false },
  { value: "between", label: "between", needsValue: true, needsValue2: true },
  { value: "is_null", label: "is null", needsValue: false, needsValue2: false },
  { value: "is_not_null", label: "is not null", needsValue: false, needsValue2: false },
  { value: "regex", label: "regex", needsValue: true, needsValue2: false },
];

export function FilterForm({ config, onChange, columns, columnTypes }: FilterFormProps) {
  const column = (config.column as string) || "";
  const operator = (config.operator as FilterOperator) || "eq";
  const value = config.value ?? "";
  const value2 = config.value2 ?? "";

  const currentOp = OPERATORS.find((op) => op.value === operator);
  const needsValue = currentOp?.needsValue ?? true;
  const needsValue2 = currentOp?.needsValue2 ?? false;

  return (
    <div className="space-y-4">
      {/* Column */}
      <div className="space-y-2">
        <Label>Column</Label>
        <Select
          value={column}
          onValueChange={(val) => onChange({ ...config, column: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {columns.map((col) => (
              <SelectItem key={col} value={col}>
                {col}
                <span className="text-xs text-muted-foreground ml-2">
                  ({columnTypes[col] || "unknown"})
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Operator */}
      <div className="space-y-2">
        <Label>Operator</Label>
        <Select
          value={operator}
          onValueChange={(val) => onChange({ ...config, operator: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select operator" />
          </SelectTrigger>
          <SelectContent>
            {OPERATORS.map((op) => (
              <SelectItem key={op.value} value={op.value}>
                {op.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Value */}
      {needsValue && (
        <div className="space-y-2">
          <Label>{needsValue2 ? "From Value" : "Value"}</Label>
          <Input
            value={String(value)}
            onChange={(e) => onChange({ ...config, value: e.target.value })}
            placeholder={operator === "in" ? "val1, val2, val3" : "Enter value"}
          />
        </div>
      )}

      {/* Value 2 (for between) */}
      {needsValue2 && (
        <div className="space-y-2">
          <Label>To Value</Label>
          <Input
            value={String(value2)}
            onChange={(e) => onChange({ ...config, value2: e.target.value })}
            placeholder="Enter end value"
          />
        </div>
      )}
    </div>
  );
}
